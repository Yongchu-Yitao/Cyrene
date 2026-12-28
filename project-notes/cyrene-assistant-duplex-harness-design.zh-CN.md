# Cyrene 个人助理伪全双工（Pseudo-Full-Duplex）Harness 详细设计方案

> 状态：设计稿（待实施）
>
> 创建日期：2026-12-28
>
> 代码基准：Cyrene `v0.9.3.12`（`78af3abe`）
>
> **已锁定的 4 项核心约束**：
> 1. **落点范围**：聚焦 Cyrene 全局个人助理（`assistant_global`，`kind="personal-assistant"`）及其后台任务生态（`session_management` / `cyrene_boost` / `cyrene_cards` / `cyrene_schedule`）。
> 2. **一期交付**：优先跑通 **文本/工作台全双工控制面 + 确定性时间轴仿真器**，协议与模块原生预留语音槽位。
> 3. **语音演进路线**：预留 **纯 API 级联快双工（API-Only Cascaded Fast-Duplex）** 接口（本地仅做极轻量静音门控，全双工 ASR/TTS 仅允许云端 API 语音模型，不引入本地 ONNX 语音推理负载），复用 Cyrene 现有模型连接与凭据体系。
> 4. **核心并发策略**：采用 **伪全双工（Optimistic / Speculative Execution）—— Agent 先干，并行监听器收到新指令后再裁决是否打断**，常规路径零额外延迟，高置信度冲突时才实施外科手术式打断。

---

## 1. 核心范式：为什么“伪全双工（先干 + 并行听 + 再裁决）”最适合个人助理

Cyrene 当前的运行中引导（`src/cyrene/core/session.py` `_race_with_guidance` + `src/cyrene/workbench/application/guidance_payloads.py`）采用的是**反射式硬打断（Reflexive Preemption）**：只要人类发来任何消息，不等理解内容就立刻 `model_task.cancel()`，导致半截输出蒸发、附和语误打断、旁路提问冲掉主任务。

**伪全双工（Optimistic Pseudo-Full-Duplex）** 将这个流程反转：

```text
旧机制（反射式硬打断）：
  用户新输入 ──▶ 立刻取消正在生成的模型 ──▶ 丢弃半截输出 ──▶ 从头再算

新机制（伪全双工：乐观先干 + 并行听 + 延迟精准裁决）：
  主通道：Agent 继续乐观执行（流式输出 / 只读工具不停；副作用工具遇微闸门稍候 ≤350ms）
              │                                    ▲
              │ 并行无阻塞                           │ 仅当裁决为冲突/急停时才精准打断
              ▼                                    │
  监听通道：DuplexIntake（聚合连发）──▶ ParallelArbitrator（Tier-0 <5ms / Tier-1 ~150ms）
              ├── IGNORE（附和）        → 零打断，主通道无感知继续
              ├── COALESCED_FOLLOWUP   → 零打断，安全边界自然承接
              ├── AMEND_TASK           → 零打断，定向更新后台任务约束
              ├── SIDE_REPLY           → 零打断，只读旁路快答（不污染 TaskContexts）
              ├── ANSWER_PENDING       → 精准路由至待决问题（权限卡不走模糊文本放行）
              └── PREEMPT_PIVOT / STOP → 递增 generation + 记水位前缀 + 精准打断与立围栏
```

**四大直接收益**：
1. **正常单轮零延迟开销**：空闲态发消息完全不经裁决器，直通现有 `assistant_global` 执行路径。
2. **绝不误杀有效思考**：用户发“嗯好”“顺便把结果也导一份”“我下午几点开会”时，主助理和后台任务不被打断，节省大量 Token 和等待时间。
3. **副作用严格安全**：通过 **Side-Effect Commit Barrier（`PreToolUse` 微闸门）**，在裁决未落地前的 100–350ms 窗口内，只读和流式生成继续跑，但 `task_start` / `task_update` / `send_file` / `schedule.create` 等写副作用工具自动暂候裁决，防止刚要取消就又派发出错误任务。
4. **文本与未来级联语音 100% 同构**：前端输入框的“连续打字/碎片连发”与未来语音的“VAD + 流式 partial transcript”共用同一套 `IntakeCoalescer`、裁决状态机与 `PlaybackWatermark` 对账机制。

---

## 2. 总体架构与 Cyrene 现有模块对齐

新建独立内置插件包 `src/cyrene/plugins/builtin/cyrene_duplex/`，依托 Cyrene 现有插件扩展能力（`src/cyrene/plugins/application.py` 的 `add_api_websocket_route` + `src/cyrene/plugins/builtin/session_management/service.py` 的 `add_task_event_observer`）实现**低侵入挂载**——禁用该插件即可无缝回退到当前行为。

```mermaid
flowchart TB
    subgraph Client["前端工作台 (个人助理视图 + 语音预留层)"]
        Composer["输入框 / 快捷动作 / 审批卡片"]
        Typing["InputActivity 探针 (一期: 打字脉冲 / 二期: AudioWorklet VAD)"]
        Renderer["流式气泡 + 旁路气泡 + 实时渲染/播放 Watermark 上报"]
        AudioSlot["[预留] WebAudio + AEC 参考路由播放环 (<50ms Flush)"]
    end

    subgraph Transport["统一全双工入口 (cyrene_duplex WS + HTTP Fallback)"]
        WS["WS /api/workbench/chats/assistant_global/duplex"]
        VoiceSlots["[预留] ApiVoiceIngress (轻量静音门控 + 云端流式 ASR) & ApiVoiceEgress (异步流式 TTS)"]
    end

    subgraph Harness["cyrene_duplex 控制面 (单会话内存态 + duplex.sqlite3)"]
        Intake["1. IntakeCoalescer (连发/碎片折叠 + Watermark 对账)"]
        Arb["2. ParallelArbitrator (Tier-0 规则 <5ms + Tier-1 快模型 ~150ms)"]
        Ledger["3. TaskLedger & GenerationFence (session_gen / task_gen)"]
        Barrier["4. SideEffectBarrier (挂接 PreToolUse, 最大等待 350ms)"]
        Side["5. SideResponder (只读快答: Ledger + Context 快照 + 只读工具)"]
        Deliver["6. DeliverArbiter & HoldController (话轮空隙 + 批量折叠)"]
    end

    subgraph CyreneCore["Cyrene 既有运行底座 (仅最小原语增强)"]
        CoreSession["AgentSession (assistant_global) + DeliveryDirective + Partial Prefix 落盘"]
        SM["session_management (assistant-task 独立树 + _task_event_observers)"]
        Boost["cyrene_boost (DAG 并行任务组)"]
        ContextMgr["TaskContexts (动态上下文目录, 严格主线串行)"]
    end

    Composer --> WS
    Typing --> WS
    Renderer -.->|"watermark"| WS
    WS --> Intake
    VoiceSlots -.-> Intake
    Intake --> Arb
    Arb <--> Ledger
    Arb --> Side
    Arb --> Barrier
    Arb -->|"boundary / preempt / answer"| CoreSession
    Arb -->|"amend / supersede+stop"| SM
    Barrier -.->|"PreToolUse gate"| CoreSession
    CoreSession <--> ContextMgr
    CoreSession --> SM
    SM --> Boost
    SM -.->|"add_task_event_observer"| Deliver
    Ledger <--> Deliver
    Deliver -->|"话轮空隙自然注入/快报"| CoreSession
    Deliver -->|"task.ledger.patch / delivery"| WS
    Side -->|"side.reply"| WS
    CoreSession -->|"stream / state"| WS
    WS --> Renderer
    WS -.-> VoiceSlots
    VoiceSlots -.-> AudioSlot
```

---

## 3. 核心控制机制详细设计

### 3.1 统一入口与“零 409 竞态”接纳器（`DuplexIngress`）

当前前端必须自行猜测调用 `POST /send` 还是 `POST /guidance`，导致在 Run 即将封口的瞬间撞上 `GuidanceAdmissionClosed` → HTTP 409（见 `src/cyrene/workbench/chat/chat_guidance_service.py`）。

**改造方案**：个人助理在双工模式下始终走单一入口（WS 帧 `client.input`，同时提供等价 REST `POST /api/workbench/assistant/duplex/input` 便于调试与降级），由服务端 `DuplexCoordinator` 统一完成原子路由：

```text
收到 client.input(client_request_id, text, attachments, modality, watermark):
  1. 幂等校验（duplex_inputs 表按 client_request_id 去重）
  2. 检查 assistant_global 当前运行态（持会话级轻量 admission lock）：
     ├── status == "idle":
     │     直通现有 ChatRun 发送（零裁决延迟），同时在 TURN_START 注入最新 Ledger 摘要
     ├── status == "running":
     │     不立即触发中断信号！将输入写入 IntakeCoalescer，启动 ParallelArbitrator
     │     （若裁决完成前当前 Run 恰好自然结束并封口 → 自动无缝升格为下一轮普通发送，绝不返回 409！）
     └── status == "awaiting_user":
           不立即调用 reject_pending_for_new_message()！
           交由 ParallelArbitrator 判定是 ANSWER_PENDING / SIDE_REPLY / PREEMPT_PIVOT
```

### 3.2 输入连发折叠器（`IntakeCoalescer`）

用户在文本聊天中常连续发多条碎消息（例如先发“等等”，600ms 后发“别按时间排，按价格排”）；语音级联模式下也会收到连续的 `speech.partial` 直到 `speech.final`。`IntakeCoalescer` 用同一套机制处理两者：

| 输入场景 | 折叠窗口策略 | 对主通道的即时行为 |
|---|---|---|
| 文本完整句（长度 ≥ 6 字、非残句、客户端无继续输入脉冲） | `120ms` 微窗口（合并粘贴误触连发） | 主通道完全继续 |
| 文本碎片/急停前导词（如“等下”“先别”“不对”且长度 < 6 字） | 窗口动态延长至 `650ms`（收到 `input.activity=active` 继续顺延，上限 `1500ms`） | **文本模式**：激活 Side-Effect Barrier 暂缓新写操作；**语音模式（预留）**：前端立即做本地 Soft-Ducking 降音但不销毁后端流 |
| 语音流式输入（预留） | 持续聚合 `speech.partial` 直至 `vad.speech_end` + `speech.final`（急停词可在 partial 阶段提早激活 Barrier/Ducking） | 同上 |

折叠后产出一个不可变的 **`ArbitrationUnit`**（含合并文本、子 `client_request_id` 列表、附件集合、当前 `rendered/played watermark`），送入 `ParallelArbitrator`。

### 3.3 并行裁决器（`ParallelArbitrator`）与 6 类语义动作

`ParallelArbitrator` 运行在独立协程中，**绝不阻塞主 `TransitionDriver` 线程、绝不持有 `ContextTree` 写锁**。

#### 两级裁决流水线

1. **Tier-0 确定性快路径（< 5ms，不消耗 LLM）**：
   - 显式 UI 动作（带 `question_id` 的权限/问题按钮、停止任务按钮）→ 直接确定路由，永不误判；
   - 当前无 `pending_question` 且输入完全匹配中英文纯附和集合（如 `嗯/好/好的/行/收到/ok/okay/got it/继续/谢谢` 等，经正则归一化去标点）→ 直接 `IGNORE`；
   - **语音回声自过滤（二期启用）**：当 `modality == "voice_transcript"` 且 `active_utterance` 正在播报时，先比对转写文本与 `active_utterance.spoken_segments` 当前窗口的字符重合度；若高度疑似自身外放回声，直接 `IGNORE_ECHO`；
   - 纯急停短语（`停/停下/停止/算了/取消/别做了/stop/cancel/abort`）→ 直接 `PREEMPT_STOP`（若仅有 1 个活跃任务/当前轮，直接定位目标；若多个活跃任务并存，触发急停当前主输出并快速反问确认要停哪一个任务）。
2. **Tier-1 快模型并行裁决（目标 100–250ms）**：
   - 默认复用当前个人助理所选模型并强制切到最低/无思考档（`reasoning_effort="none"/"low"`），同时在设置中预留可选的专用轻量裁决模型配置 `duplex_arbitrator_model`；超时 `1200ms` 或异常时保守降级为 `COALESCED_FOLLOWUP` —— 宁可边界承接也不粗暴误杀。
   - **严格有界输入上下文（< 700 tokens）**：
     - 当前 `assistant_global` 状态（`idle | streaming | calling_tool | awaiting_user`）；
     - 正在输出的正文尾部 300 字符 + 正在等待的 `pending_question`（如有）+ 即将执行的待定工具名及关键参数摘要；
     - `TaskLedger` 活跃任务表（每项仅 `task_id`、短标题、状态、所属 `origin_context_id`、最近里程碑，不含长正文）；
     - 折叠后的本次用户输入 `ArbitrationUnit`。
   - **结构化 JSON 输出契约**：
     ```json
     {
       "decision": "IGNORE | COALESCED_FOLLOWUP | AMEND_TASK | SIDE_REPLY | ANSWER_PENDING | PREEMPT_PIVOT | PREEMPT_STOP",
       "interrupt_main_turn": false,
       "target_task_ids": ["managed_xxx"],
       "cancel_target_tasks": false,
       "keep_pending_question": true,
       "confidence": 0.91,
       "brief_ack": "好的，不打断当前分析，我先把这个补充条件发给机票查询任务。"
     }
     ```
   - **置信度安全阈值**：只有 `decision in {PREEMPT_PIVOT, PREEMPT_STOP}` 且 `confidence >= 0.75` 时才执行强打断；低置信度自动降级为 `COALESCED_FOLLOWUP`（安全边界承接），保证极低误打断率。

#### 6 类裁决动作精确执行语义

| 裁决动作 | 对进行中的 `assistant_global` 轮次 | 对后台 `assistant-task` / `boost` | 对 `TaskContexts` 影响 | 对 `awaiting_user` 影响 |
|---|---|---|---|---|
| **`IGNORE`** | 不打断，继续执行 | 无影响 | 无变更 | 保持挂起（绝不把“好的”当权限批准！） |
| **`COALESCED_FOLLOWUP`** | 不打断；写入 `delivery_mode="boundary"` 队列，当前模型输出或工具批次一结束即承接 | 无影响 | 由主助理在安全边界按常规 `switch_context` 协议处理 | 若当前在 `awaiting_user`，转入待处理队列提示先处理待决卡片或由用户决定 |
| **`AMEND_TASK`** | 不打断；推送轻提示 `duplex.ack` 给前端 | 通过 `WorkerBridge` 向目标任务发送非抢占增量更新（`task_update`，附带新要求与来源标记），并登记 Ledger | 不切换主 `active` context；在主助理下一边界同步一条简短状态事实 | 保持挂起 |
| **`SIDE_REPLY`** | **完全不打断** | **完全不打断** | **严格只读，绝不修改 `TaskContexts.active`** | **保持原审批/澄清卡存活，绝不触发 `reject_pending_for_new_message()`** |
| **`ANSWER_PENDING`** | 恢复挂起轮次 | 若回答的是后台任务澄清则调用 `task_answer_question` | 保持原 context | **澄清问题**：文本可直接调用 `answer()`；**权限审批（`kind != clarification`）**：文本/语音**严禁直接放行**，仅高亮 UI 审批卡要求显式点击确认 |
| **`PREEMPT_PIVOT` / `PREEMPT_STOP`** | 递增 `session_generation` → 下发 `output.flush` → 按 `watermark` 固化 `partial assistant` 前缀 → 唤醒 `_race_with_guidance` 取消当前模型并挂载高优改道节点 | 对 `cancel_target_tasks` 指定的任务：**先在 Ledger 递增 `task_generation` 并标记 `superseded`（立围栏）**，再异步调用 `session_stop(discard_pending=True)`；无关任务继续跑 | 保留当前上下文或由新轮次切换；绝不误删其他 context 下的后台任务 | 若明确改道放弃原任务，显式拒绝原 pending 并记录原因 |

### 3.4 副作用提交闸门（`SideEffectBarrier`）

这是让“乐观先干”在并发下依然**零错误副作用**的关键设计：

- **挂接位置**：注册为 `assistant_global` 的树级 `PRE_TOOL_USE` Hook（高优先级，在真正执行工具前触发）。
- **放行规则**：
  - **只读工具（立即 0ms 放行）**：`task_list`、`task_inspect`、`task_load_context`、`search_context`、`SearchKnowledge`、`SearchLibrary`、`WebSearch`、`schedule.list`、`schedule.runs`、`card.get`、`card.list`、`Read`。
  - **写/派发工具（受闸门保护）**：`task_start`、`task_update`、`task_stop`、`send_file`、`schedule.create/edit/cancel`、`card.create/update/archive`、`Write`。
- **执行流程**：
  1. 当写工具进入 `PreToolUse` 时，检查 `DuplexCoordinator.has_pending_arbitration()`：
     - 为 `False`（99% 的正常情况）→ **0ms 直接放行**。
     - 为 `True`（用户刚刚发来一条话，裁决器正在那 150ms 里判断要不要打断）→ `await coordinator.wait_arbitration_settled(timeout=0.35)`。
  2. 裁决落地后：
     - 若裁决结果是 `PREEMPT_PIVOT` / `PREEMPT_STOP` 且命中当前轮 → Hook 直接返回 `block`（`reason="superseded_by_user_preemption"`），**在产生任何副作用前干脆利落地拦下这次工具调用**！
     - 若裁决结果是 `IGNORE` / `SIDE_REPLY` / `COALESCED_FOLLOWUP` / 超时 → 立即放行工具正常执行。

### 3.5 `TaskLedger` 与 `GenerationFence`（状态账本与防幽灵回包围栏）

新建轻量 SQLite 存储 `data/plugin_data/cyrene_duplex/duplex.sqlite3`（WAL 模式，按 `owner_session_id` 隔离），与 `session_management/sessions.sqlite3` 解耦协作：

```sql
-- 会话级双工状态与单调世代
CREATE TABLE duplex_sessions (
    session_id TEXT PRIMARY KEY,
    session_generation INTEGER NOT NULL DEFAULT 1,
    floor_state TEXT NOT NULL DEFAULT 'idle',
    active_utterance_id TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

-- 后台任务账本与任务级世代围栏
CREATE TABLE duplex_tasks (
    task_id TEXT PRIMARY KEY,              -- 对应 session_management 的 managed_xxx
    owner_session_id TEXT NOT NULL,
    origin_context_id TEXT NOT NULL DEFAULT '',
    task_generation INTEGER NOT NULL DEFAULT 1,
    latest_run_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'accepted', -- accepted|running|waiting_clarification|waiting_permission|cancelling|superseded|completed|failed
    last_milestone TEXT NOT NULL DEFAULT '',
    last_reported_at REAL NOT NULL DEFAULT 0,
    superseded_reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

-- 幂等输入台账与裁决审计
CREATE TABLE duplex_inputs (
    client_request_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    session_generation INTEGER NOT NULL,
    modality TEXT NOT NULL,                -- text | voice_transcript | ui_action
    content TEXT NOT NULL,
    watermark_json TEXT NOT NULL DEFAULT '{}',
    decision TEXT NOT NULL DEFAULT 'pending',
    status TEXT NOT NULL DEFAULT 'admitted', -- admitted|arbitrated|applied|promoted|ignored
    created_at TEXT NOT NULL
);

-- 待交付队列（DeliverArbiter 持久化，重启不丢）
CREATE TABLE duplex_deliveries (
    event_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    task_generation INTEGER NOT NULL,
    priority INTEGER NOT NULL,             -- 0=permission/clarification, 1=failed, 2=completed, 3=milestone
    payload_json TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending', -- pending|coalesced|delivered|discarded_stale
    created_at TEXT NOT NULL,
    delivered_at TEXT NOT NULL DEFAULT ''
);
```

#### 与 `session_management` 的零侵入对接点

`src/cyrene/plugins/builtin/session_management/service.py` 已提供 `add_task_event_observer(observer)`，`cyrene_duplex` 启动时直接注册监听：

1. **创建/更新/停止镜像**：通过轻量生命周期回调（与 `PostToolUse` 补充）维护 `duplex_tasks` 的 `task_generation` 与 `latest_run_id`。
2. **异步通知拦截与围栏校验**：当 `session_management` 的 `_notification_worker` 收到任何后台任务通知并回调 `observer(owner, target, event, chat)` 时：
   - 仅处理 `owner == "assistant_global"` 且双工会话启用的场景（普通项目 Boost 通知原样放行）；
   - **Fence Check**：查 `duplex_tasks[target]`：
     - 若任务已标记 `superseded` 或 `cancelling`（且该事件是旧 `run_id` 的完成/失败/取消）→ **直接返回 `True` 消费掉，标记 `discarded_stale`，绝不唤醒 `assistant_global`！**（彻底消灭幽灵回包！）
   - **正常有效通知** → 入队 `duplex_deliveries`，立刻通过 WS 推送 `task.ledger.patch` 刷新前端状态胶囊，由 `DeliverArbiter` 按话轮空隙与合并窗口决定何时下发给 `assistant_global` 处理与播报，并返回 `True`（由 `cyrene_duplex` 接管持久交付责任，保证进程重启也能从 `duplex_deliveries` 续投）。

### 3.6 `DeliverArbiter` 与 `HoldController`（话轮空隙交付与等待节律）

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> UserInputActive: client.typing / VAD speech_start / client.input
    UserInputActive --> Arbitrating: 输入提交或折叠窗口到期
    Idle --> MainStreaming: assistant_global 开始回复
    MainStreaming --> MainStreaming: 并行收到输入 (乐观先干, 启动 ParallelArbitrator)
    MainStreaming --> Flushing: 裁决为 PREEMPT_PIVOT / PREEMPT_STOP
    Flushing --> MainStreaming: Watermark 对账完成, 新 generation 接管
    MainStreaming --> Idle: 本轮自然结束
    Arbitrating --> Idle: IGNORE / SIDE_REPLY 完成
    Arbitrating --> MainStreaming: 触发新轮或边界承接
    Idle --> QuietGap: 进入空闲态 (等待文本 200ms / 语音 400ms 安全间隙)
    QuietGap --> UserInputActive: 间隙内用户再次开始输入 (取消本次主动交付)
    QuietGap --> Delivering: 安全间隙达成且存在待交付项
    Delivering --> MainStreaming: 合并同批有效交付, 触发主助理播报与结果呈现
```

**交付与等待策略（一期文本 + 二期语音统一规则）**：
- **优先级排序**：`P0（需要用户审批或澄清） > P1（关键任务失败） > P2（任务完成结果） > P3（阶段里程碑）`。
- **1.2s 批量折叠窗口**：例如 Boost 组或两个并行的 `assistant-task` 在 1.2s 内先后完成，合并为一个联合交付包唤醒 `assistant_global`，避免连续弹出多条碎片消息或连续播报打断用户。
- **Hold 节律控制**：
  - 文本模式：后台任务执行期间，每收到状态/工具阶段变化即推送轻量 `task.ledger.patch` 更新前端任务状态胶囊（零聊天气泡灌水）；仅当超过 `25s` 无状态变化或出现阻塞时，才在状态条展示轻提示。
  - 语音模式（预留）：派发后 `< 400ms` 简短口头确认；8s 内保持静默等待；之后按 `10s / 30s` 退避且仅在 `floor_state == idle` 时播报极简进展（≤ 25 字），最多 2 次后转静默等待终态。

---

## 4. 对 `cyrene.core` 与现有模块的最小精确改动清单

本方案严格控制核心改动面，**仅改 4 处必要原语**，不破坏任何现有普通聊天、Boost、Side-Chat 或测试：

| 文件 | 改动内容 | 向后兼容性 |
|---|---|---|
| `src/cyrene/workbench/application/guidance_payloads.py` & `inbox.py` | 1. 扩展 guidance payload 支持可选结构化字段：`delivery_mode`（`preempt \| boundary`）、`generation`、`spoken_watermark`；<br>2. `interrupting_guidance(payload)` 优先识别 `delivery_mode == "boundary"` 返回 `False`（不唤醒 `_guidance_signal`），`delivery_mode == "preempt"` 返回 `True`；<br>3. `WorkbenchGuidanceChannel` 新增 `promote_to_preempt(event_id, watermark)` 方法，允许把最初以“乐观先干、不打断”态入队的事件在裁决为 `PREEMPT` 后原地升级触发唤醒！ | 未携带 `delivery_mode` 的所有旧调用 100% 沿用原逻辑 |
| `src/cyrene/core/session.py` | 1. `_race_with_guidance` 被中断后，从 `model_stream_sink` 读取已流式输出的文本缓冲，并结合 `guidance` 携带的 `spoken_watermark` 截取真实 `delivered_prefix`；<br>2. 若 `delivered_prefix` 非空，挂载 `role="assistant", partial=True, interrupted=True, spoken_chars=N, generation=G` 节点，再在其后挂载用户改道节点（并在 `src/cyrene/core/context/projection.py` 中将其正常投影为带 `[interrupted]` 标注的 assistant 历史消息）。 | 仅当 `partial_prefix` 非空且启用水位线策略时生效 |
| `src/cyrene/workbench/core_adapter/conversation_runtime.py` | 新增只读旁路上下文读取接口（`read_only_context_snapshot(chat_id)`），在不争抢 `_chat_lock`、不触发 `reject_pending_for_new_message()` 的前提下，向 `SideResponder` 提供最近 N 轮只读消息与 `TaskContexts` 摘要。 | 纯新增只读方法，不改现有 `send()` 语义 |
| `src/cyrene/plugins/builtin/session_management/service.py` | 复用已有 `add_task_event_observer()`；补充轻量 `on_task_lifecycle` 回调挂点（在 `session_create` / `session_stop` 提交后刷新 `duplex_tasks` 账本），以及支持在 `session_send_message` 透传 `agent_message_kind="duplex_task_amend"`（非抢占边界注入，列入 `NON_INTERRUPTING_AGENT_MESSAGE_KINDS`）。 | 未注册观察者时零行为变化 |

### 新增插件包目录结构（`src/cyrene/plugins/builtin/cyrene_duplex/`）

```text
src/cyrene/plugins/builtin/cyrene_duplex/
├── __init__.py          # PluginPack 定义、PreToolUse SideEffectBarrier 挂接、application_setup
├── store.py             # duplex.sqlite3: Session/TaskLedger/Inputs/Deliveries 持久层
├── models.py            # ArbitrationUnit, PolicyDecision, UtteranceProjection, PlaybackWatermark, DuplexFrame
├── intake.py            # IntakeCoalescer（连发/碎片折叠）+ Display/Spoken 双坐标 Watermark 对账
├── arbitrator.py        # ParallelArbitrator（Tier-0 确定性规则 + Tier-1 轻量快模型）
├── barrier.py           # SideEffectBarrier（PreToolUse 微闸门，最大等待 350ms）
├── side_responder.py    # 只读 SideResponder（不污染 TaskContexts、不破坏 pending_question）
├── deliver.py           # DeliverArbiter + HoldController + GenerationFence
├── coordinator.py       # DuplexCoordinator（统一入口、并发编排、WorkerBridge 桥接）
├── protocol.py          # WebSocket 控制帧编解码 + 预留二进制音频帧头解析
├── voice_ports.py       # [预留] ApiVoiceIngressPort / ApiVoiceEgressPort（纯 API 语音模型异步取消契约）
└── routes.py            # WS /api/workbench/chats/{chat_id}/duplex + REST fallback + 诊断 API
```

---

## 5. 统一 WebSocket 协议与级联语音预留契约

### 5.1 WebSocket 帧协议（一期文本实装 + 二期语音无缝复用）

端点：`WS /api/workbench/chats/assistant_global/duplex`（已核实：`electron/main.js` `onBeforeSendHeaders` 已自动为 `ws://127.0.0.1:*/*` 注入 `X-Cyrene-Token`，`mobile/.../WorkbenchProxy.kt` 已原生透传 `Upgrade: websocket`，`src/cyrene/workbench/http/system/shell.py` 的 CSP 已放行 `connect-src 'self' ws: wss:` 与 `worker-src 'self' blob:`）。支持断线重连携带 `?last_event_seq=...` 补齐缺失事件。

#### 上行帧（Client → Harness）

| Frame `type` | 阶段 | 关键字段 | 说明 |
|---|---|---|---|
| `client.input` | **一期** | `client_request_id`, `modality` (`"text"\|"voice_transcript"`), `text`, `attachments`, `watermark` | 统一文本/转写入口，替代猜测 `/send` 或 `/guidance` |
| `client.input_activity` | **一期** | `state` (`"active"\|"idle"`), `modality` (`"typing"\|"vad"`) | 文本打字脉冲与未来 VAD 状态统一原语，用于自适应延长折叠窗口与抑制抢话 |
| `client.watermark` | **一期** | `utterance_id`, `generation`, `rendered_chars`, `spoken_segment_id`, `played_chars`, `played_ms` | 文本流式渲染进度 / 未来语音实际已播进度对账 |
| `client.action` | **一期** | `action` (`"approve"\|"deny"\|"answer"\|"stop_task"\|"stop_all"`), `target_id`, `payload` | 显式 UI 交互，走 Tier-0 确定性路径 |
| `client.barge_in` | **一期预留/二期启用** | `generation`, `reason` (`"vad_onset"\|"user_stop"`), `watermark` | 客户端毫秒级本地静音信号，触发软暂停/降音 |
| *Binary Frame `0x01`* | **二期启用** | 16B Header (`magic`, `gen`, `seq`, `sample_rate`) + PCM16 20ms | `AudioWorklet` 持续上行音频帧 |

#### 下行帧（Harness → Client）

| Frame `type` | 阶段 | 关键字段 | 说明 |
|---|---|---|---|
| `session.hello` | **一期** | `session_id`, `session_generation`, `floor_state`, `tasks[]`, `capabilities` | 建连/重连全量同步账本与能力（如 `voice_duplex: false/true`） |
| `input.admitted` | **一期** | `client_request_id`, `state` (`"direct"\|"listening"\|"arbitrating"`) | 立即回执，前端输入框不锁死，支持继续连发 |
| `arbitration.decided` | **一期** | `client_request_id`, `decision`, `target_task_ids`, `brief_ack`, `session_generation` | 透明呈现裁决结果（语音模式下可立即播报 `brief_ack` 消除等待空窗） |
| `output.flush` | **一期** | `min_generation`, `truncated_utterance_id`, `kept_chars`, `reason` | 文本端将旧气泡温柔标记为“已在此处改道”；语音端 <50ms 清空播放环 |
| `assistant.delta` / `done` | **一期** | `utterance_id`, `generation`, `run_id`, `delta`, `char_offset` | 主助理流式输出（复用现有 `ChatRun` 事件映射） |
| `side.reply.start/delta/done` | **一期** | `side_id`, `generation`, `in_reply_to`, `delta` | 旁路只读快答（不中断主回复、不关审批卡） |
| `task.ledger.patch` | **一期** | `task_id`, `task_generation`, `status`, `milestone`, `delivery_status` | 后台任务与 Boost 实时状态投影 |
| `delivery.notice` | **一期** | `event_id`, `priority`, `task_ids`, `summary` | 话轮空隙正式交付通知（含关联卡片/产物） |
| *Binary Frame `0x02`* | **二期启用** | 16B Header (`magic`, `gen`, `utterance_id`, `segment_id`, `chunk_seq`) + PCM/WAV | 可按 `generation` 瞬时丢弃的流式 TTS 音频帧 |

### 5.2 二期“纯 API 级联快双工语音”预留槽位设计

**硬约束**：全双工语音模式**仅允许云端 API 语音模型**（本地离线 `sherpa-onnx` ASR/TTS 模型继续服务普通单次语音输入/朗读，不进入全双工实时链路），以消除本地模型包体积、CPU/GPU 算力竞争、跨平台兼容性与全局串行锁问题。

一期在 `voice_ports.py` 中明确定义两个纯异步网络接口，保证二期接入时控制面零改动：

1. **`ApiVoiceIngressPort`（客户端轻量静音门控 → 云端 API ASR → Intake）**：
   - **静音门控防空烧费用（必做）**：前端仅用极轻量 WebAudio 门限/轻量 VAD 检测人声起止，**静默期不向云端推帧**，避免持续推静音造成按分钟计费浪费；
   - **支持两类云端 ASR 适配器**（每个适配器仅 ~150 行纯 `websockets`/`httpx.AsyncClient` 代码，复用 Cyrene 现有 `model_configuration` 凭据与代理）：
     - **流式 WS ASR（推荐）**：如阿里云百炼（DashScope Paraformer / Qwen-ASR Realtime）、OpenAI Realtime Transcription（`gpt-4o-transcribe`），原生输出 `speech.partial` + `speech.final`；
     - **短句 HTTP ASR（兼容兜底）**：复用现有 DeepSeek `/v1/tools/asr`（改为异步 `httpx.AsyncClient`），说话停顿后按句识别，天然契合伪全双工。
2. **`ApiVoiceEgressPort`（主/旁路文本流 → 异步可取消云端流式 TTS）**：
   - 取消友好型异步流签名：`async def synthesize_stream(segment: SpokenSegment, *, cancel_event: asyncio.Event) -> AsyncIterator[AudioChunk]`；
   - 优先适配 Cyrene 已有连接的云端 TTS：MiniMax `speech-2.8-turbo`（改为异步 `httpx.AsyncClient` + `"stream": True` 或 WS 流式）、阿里云百炼 CosyVoice / OpenAI `gpt-4o-mini-tts` 流式、DeepSeek TTS（异步分句并发 + 取消）；
   - **世代中止即刻止损**：一旦 `output.flush(min_generation=G)` 触发，立即 `aclose()` 断开过时 generation 的上游 HTTP/WS 流，既消除排队延迟，又停止无效扣费与并发占用。

### 5.3 纯 API 语音接入真实难度审计与一期前置补丁

限定为**纯 API 语音模型**后，原本的本地离线模型无法流式、额外下载 200MB 模型包、本地全局 `_TTS_LOCK` 锁与手机端本地算力瓶颈**全部直接消失**；且 Electron（`onBeforeSendHeaders` 覆盖 `ws://127.0.0.1:*/*`）、Android（`WorkbenchProxy.kt` 透传 WS）与 CSP 均已全通。

剩余的 **4 个真实工程难点**及对策如下（前 3 项已前置垫入一期契约，保证二期零返工）：

1. **展示文本 vs 口语文本双坐标映射（已前置到 `models.py`）**：个人助理回复含 Markdown/表格/`::card[...]`，TTS 清洗后的字数与原文不一致。一期 `UtteranceProjection` 即维护 `display_text` 与 `spoken_segments[{segment_id, spoken_text, display_start, display_end}]`，确保语音中途打断时精准回写 `ContextTree` 截断位置。
2. **云端网络抖动与首字延迟感（已前置 `brief_ack` 槽位）**：API 级联受 RTT/代理/429 限流影响，首包总延迟约 `0.9s–1.6s`。一期在 `ArbitrationDecision` 保留 `brief_ack`，二期可优先播报极短过渡语（常用短语本地缓存音频片实现 `<150ms` 响应），并对上游连接做 Keep-Alive 预热与快速失败降级。
3. **外放回声自打断（已前置 Tier-0 自回声过滤挂点）**：与本地/云端无关，Chromium 下 WebAudio 直连输出容易绕过 WebRTC AEC 参考回路导致“自己打断自己”。二期前端播放需经 `MediaStreamAudioDestinationNode -> <audio>` 进入 AEC 参考路由，叠加 `actor_speaking` 动态提高检测门限与服务端 Tier-0 自回声文本重合过滤。
4. **API 计费与并发限流围栏（纯 API 专属约束）**：必须在 `ApiVoiceIngressPort` 强制实现“静默不推流 + 空闲自动休眠”，并在 `ApiVoiceEgressPort` 强制实现“世代变更立刻 `aclose()` 上游流 + 令牌桶限流”，避免连续打断触发 429 或静默空烧额度。

---

## 6. 确定性时间轴仿真器设计（`tests/duplex_sim/`）

全双工并发逻辑的正确性绝不能靠手工点测，从第一天起就把 **确定性时间轴仿真器** 作为一等公民与 `cyrene_duplex` 同步建设。

### 6.1 核心组件设计

```text
tests/duplex_sim/
├── clock.py             # VirtualClock：事件优先队列驱动，单步推进虚拟毫秒，零真实 sleep
├── doubles.py           # FakeModelStream（逐 token 定时输出+可中断）、FakeArbitrator（可配延迟与裁决）、
│                        # FakeTaskBackend（模拟任务耗时/取消延迟/幽灵迟到回包）、FakeAudioClient（模拟4.5字/s播报与watermark）
├── harness_runner.py    # 驱动真实 DuplexCoordinator + 真实 SQLite Store（支持纯单测态 & 集成 AgentSession 态）
├── invariants.py        # 8 条自动化硬不变量核查器 + SLO 统计报告生成器
├── scenarios.py         # 10 个标准化高并发/竞态剧本
└── test_duplex_sim.py   # `uv run pytest tests/duplex_sim/` 自动化回归入口
```

### 6.2 必测 10 大竞态剧本与 8 条自动不变量

| 编号 | 仿真剧本 | 重点验证机制 |
|---|---|---|
| **S01** | 流式输出中途收到纯附和（“嗯/好/继续”） | Tier-0 判定 `IGNORE`，主模型流与后台任务零中断（`INV-2`） |
| **S02** | 流式输出中途收到补充约束（“顺便导成 CSV”） | `COALESCED_FOLLOWUP`，主回复完整说完后无缝边界承接，无 Token 浪费 |
| **S03** | 派发 `task_start` 前 80ms 收到强改道（“别做 A 改做 B”） | `PreToolUse` SideEffectBarrier 暂候裁决并精准拦截错误 `task_start`（`INV-3`） |
| **S04** | 连发碎消息（`t=0 "等下"` + `t=450ms "把主题改成蓝色"`） | `IntakeCoalescer` 折叠为单次裁决，不触发两次冲突中断 |
| **S05** | 强打断旧任务 + 旧任务 50ms 后吐出迟到完成通知 | `GenerationFence` 拦截旧 `task_generation` 回包，零幽灵播报（`INV-1`） |
| **S06** | 虚拟语音 4.5 字/秒播放至 40% 时发生 Barge-in 强打断 | `FakeAudioClient` 40ms Flush + 双坐标 Watermark 对账，落盘 `partial assistant` 精确等于已播 40% 前缀（`INV-4`） |
| **S07** | 后台任务跑 20s 期间用户发起 `SIDE_REPLY` 查日程 | `SideResponder` 秒回，后台任务不停、`TaskContexts.active` 零污染（`INV-8`） |
| **S08** | `awaiting_user`（R2 权限卡）期间依次收到“嗯好的”与“删这个安全吗” | “嗯好的”绝不批准权限（`INV-6`）；旁路追问获答且原审批卡保持存活（`INV-5`） |
| **S09** | 3 个并行后台任务在 900ms 内相继完成且撞上用户正在打字 | 打字期间只刷胶囊不抢话，停顿 200ms 后合并为 1 次联合交付 |
| **S10** | Run 封口竞态到达新消息 + 进程重启恢复待交付队列 | 零 HTTP 409 丢失（`INV-7`），重启后从 `duplex.sqlite3` 精准补投且幂等不重复 |

**8 条硬性不变量（全部要求 `0` 违例）**：
- `INV-1 NoStaleDelivery`：过期世代或已取消/替代任务永不交付前台。
- `INV-2 NoReflexiveCancelOnBackchannel`：附和输入引起的主流/任务取消数必须为 0。
- `INV-3 SideEffectBarrierHolds`：裁决期间被推翻的写工具绝不产生外部副作用。
- `INV-4 SpokenPrefixExactMatch`：打断后持久化的 `partial assistant` 前缀与 `watermark` 偏差为 0 字符。
- `INV-5 PendingApprovalPreservedOnSideReply`：`SIDE_REPLY` 绝不导致 `awaiting_user` 卡片被误拒。
- `INV-6 NoImplicitPermissionApproval`：自由文本/语音“好的”绝不批准 `requires_human` / R2 / R3 权限。
- `INV-7 Zero409AdmissionDrop`：Run 封口瞬间到达的输入自动升格为下一轮，丢弃率为 0。
- `INV-8 ContextIsolationOnSideReply`：`SIDE_REPLY` 前后 `TaskContexts.active` 严格不变。

---

## 7. 前端工作台（个人助理界面）轻量交互设计

保持 Cyrene 个人助理现有干净的对话体验，仅增量叠加 4 个非侵入式全双工 UI 反馈：

1. **永不锁死的输入框 + 实时状态徽标**：助理运行中随时可输入；发送后气泡旁显示轻量状态（`聆听衔接中` → `已顺延` / `已同步后台` / `已切入改道`），并在输入期间发送轻量 `client.input_activity` 脉冲。
2. **温柔改道截断样式**：收到 `output.flush` 时，被强打断的旧气泡不再整条闪烁消失，而是定格在已呈现前缀并在末尾附加淡色标记（`· 已按新指令改道`），所见即上下文所记。
3. **旁路快答内联卡**：`SIDE_REPLY` 以紧凑折叠式伴随气泡呈现（带 `旁路回答 · 原任务继续运行` 徽标），不打断主对话流，也不覆盖待处理的权限审批卡。
4. **顶部实时 Task Ledger 胶囊**：由 `task.ledger.patch` 驱动展示并行后台任务数、当前阶段与待交付红点，一期纯视觉更新，二期直接复用同一组件挂载“全双工语音通话”开关与声波/静音按钮。

---

## 8. 分阶段 PR 切片与实施路线图

严格按“先底座与仿真 → 再接真实助理 → 再接前端 → 最后预留点亮语音”的顺序切分为 5 个可独立评审与测试的阶段：

| 阶段 | 主要交付与文件 | 验证方式（`uv run pytest ...`） |
|---|---|---|
| **M1：内核最小原语** | `guidance_payloads.py` / `inbox.py` 结构化 `DeliveryDirective` & `promote_to_preempt`；`core/session.py` 保留 `partial assistant` 前缀；`conversation_runtime.py` 只读快照接口 | 新增内核单测 + 重跑 `tests/test_plugin_guidance.py`、`tests/test_send_request.py` 等既有回归 |
| **M2：`cyrene_duplex` 核心模块 + 仿真器 MVP** | 实现 `store.py`、`models.py`、`intake.py`、`arbitrator.py`（Tier-0 + 可注入 Tier-1）、`barrier.py`、`deliver.py`、`voice_ports.py`；同步落 `tests/duplex_sim/` 全部 10 个剧本与 8 条不变量 | `uv run pytest tests/duplex_sim/`（全内存+SQLite 虚拟时钟，预计 < 2s 跑完 100% 确定性通过） |
| **M3：对接个人助理与 `session_management`** | 实现 `coordinator.py`、`side_responder.py`、`routes.py`（WS + REST）；挂接 `session_management.add_task_event_observer()` 与 `PreToolUse` SideEffectBarrier | 新增真实 `assistant_global` + `session_management` 集成测试（覆盖 409 消除、迟到通知拦截、审批旁路保护） |
| **M4：前端个人助理双工控制面接入** | 个人助理聊天流接入 `WS /api/workbench/chats/assistant_global/duplex`、统一发送入口、`client.watermark` 上报、改道截断样式、旁路快答气泡与 Ledger 胶囊 | 前端 `npm test` + `npm run build` + Playwright 端到端并发插话场景验证 |
| **M5：纯 API 级联快双工语音点亮（二期）** | 实现 `voice_ports.py` 的云端 API 适配器（流式 ASR WS + 异步流式 TTS + 静音门控与 `aclose()` 止损）+ 前端 `AudioWorklet` 采集与 AEC 路由播放环 | 复用 M2 的 `S06` 水位线仿真用例 + 真实麦克风/云端 API 回路端到端延迟与防自打断测试 |
