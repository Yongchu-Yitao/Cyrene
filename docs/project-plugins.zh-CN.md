# Cyrene PluginPack 自定义界面

Cyrene 只有一套插件框架。自定义工具、应用服务、上下文 Hook、模型和 Workbench 界面都由 `Plugin` / `PluginPack` 提供。

[English](project-plugins.md) · [简体中文](project-plugins.zh-CN.md)

## 目录格式

用户插件位于应用数据目录的 `plugin_impl/`。一个工具可以是直接暴露 `plugin` 的 Python 文件；包含应用界面时使用目录包，并从 `__init__.py` 暴露 `plugin_pack`。

```python
from cyrene.core.plugin import PluginPack
from cyrene.plugins import PluginApplicationContext
from .application import setup_application

plugin_pack = PluginPack(
    id="example_dashboard",
    description="Example dashboard.",
    plugins=(),
    application_setup=setup_application,
    metadata={
        "frontend_views": ({
            "id": "main",
            "entry": "ui/index.html",
            "title": "Dashboard",
            "i18n": {"zh": {"title": "仪表盘"}},
        },),
        "project_tools": ({
            "id": "main",
            "view": "main",
            "title": "Dashboard",
            "subtitle": "Plugin view",
            "icon_text": "◇",
            "i18n": {"zh": {"title": "仪表盘", "subtitle": "插件视图"}},
        },),
    },
)
```

## Agent 组装与 Context Hook

创建 Agent 时，Cyrene 会加载已启用的插件包。
应用启动时，`application_setup` 可以贡献 Route、Service、Background Job 与界面；
打开对话时，`setup` 收到 `PluginSetupContext`，可以发布 Session Service 并把 Hook
绑定到当前 ContextTree；每一轮运行再由这些 Tree-local Hook 构建 Context、审核工具、
记录结果和完成收尾。

一个最小 Context 插件只需在 `SessionStart` 返回一个 Block：

```python
from cyrene.core.hook import SESSION_START, HookEvent
from cyrene.core.plugin import PluginPack, PluginSetupContext


def setup(context: PluginSetupContext) -> None:
    async def mount(_event: HookEvent) -> dict[str, str]:
        return {
            "context": "## Project rules\nOnly edit files in this workspace.",
            "context_position": "",
        }

    context.hooks.register(
        SESSION_START,
        mount,
        plugin_id="project_rules.mount",
        hook_id="project-rules-session-start",
        root_only=True,
        failure_policy="closed",
    )


plugin_pack = PluginPack(
    id="project_rules",
    description="Mount project rules into the Agent context.",
    plugins=(),
    setup=setup,
)
```

`context_position="system"` 用于基础 System Prompt，`"top"` 用于紧随其后的高
优先级 Block（例如 SOUL），空值用于普通 Context。普通 Block 保持确定性的注册顺序。
同一 Hook ID 会随 Tree 持久化；恢复 Session 时插件应通过 `bind_plugin(...,
replace=True)` 重新绑定实现，沿用已保存的状态。

| Hook | 适合处理的工作 |
|---|---|
| `SessionStart` | 对话开始时只运行一次并冻结稳定 Context |
| `TurnStart` | 为每个用户轮次构建动态 Context |
| `ContextChange` / `ContextUsed` | 响应 Tree 变化，记录真实 Token 使用与触发压缩/记忆逻辑 |
| `PreToolUse` | 归一化、允许或阻止工具参数；需要阻止时使用 Fail Closed |
| `PostToolUse` | 持久化 Tool Result、Learning Evidence 或 Activity |
| `SessionEnd` | 最终结果落盘后的异步收尾 |
| `Stop` | 用户取消或 Session 关闭时停止插件拥有的任务 |

如果 `SessionStart` Callable 的输出依赖可能变化的稳定输入，应通过
`with_session_start_cache_fingerprint(hook, provider)` 挂载 Provider；Provider
返回任意可 JSON 序列化的依赖投影。绑定方法的宿主对象也可以直接实现
`session_start_cache_fingerprint(event)`。Kernel 将其视为不透明值，与 Hook 拓扑及
插件包实现版本一起计算指纹；值变化时只重建一次稳定前缀。SOUL、Memory、已学习
技能、CLI Hook 与第三方 Provider 的依赖逻辑因此仍归各自插件所有。

`cyrene_composer_context` 是唯一的输入框
上下文插件：它持久化当前对话选择，再在 `TurnStart` 读取已启用的 Workspace、
MCP 与 Skills Provider 并生成一个明确的 Mount。Plugin Center 负责插件是否可用；
Composer 菜单负责本对话选中什么；工具菜单负责“Agent 直接可见”或“Agent 寻找使用”。
三者职责互不重复。

工具包和独立工具共享同一个 `Plugin` 协议。直接可见工具的 Schema 进入即时 Tool
List；其他工具仍由 `toolbox.list → describe → invoke` 发现。两种方式都会使用当前
插件的 `input_schema`、Runtime 校验、`PreToolUse` 与 `PostToolUse` Hook。

## 调用 Cyrene 已配置的模型

可执行插件不需要自己创建 Provider Client，也不需要读取 API Key。在正常的
Agent 或后台调用中，宿主会通过 `PluginContext.services["model"]` 提供现有的模型
Gateway。Gateway 会通过已启用的模型 Provider Plugin 调用用户在 Cyrene 中配置的模型。

```python
from dataclasses import replace

from cyrene.core.plugin import Plugin, PluginContext


async def summarize(arguments: dict, context: PluginContext) -> dict:
    gateway = context.services.get("model")
    if gateway is None:
        raise RuntimeError("Cyrene 已配置的模型服务不可用")

    # 这次辅助模型的结果由插件自身消费，不应把流式 Delta 投影到主回复。
    # 保留其他 Context，使用量和 Runtime Event 仍归属于当前插件调用。
    model_context = replace(
        context,
        services={
            name: service
            for name, service in context.services.items()
            if name != "model_stream"
        },
    )
    session_id = str(context.data.get("session_id") or context.tree_id or "")
    response = await gateway.complete(
        [
            {
                "role": "system",
                "content": "用一个段落概括用户提供的文本。",
            },
            {"role": "user", "content": str(arguments["text"])},
        ],
        route="secondary",
        caller="plugin:example_summary",
        session_id=session_id,
        max_tokens=600,
        temperature=0.2,
        context=model_context,
    )
    return {
        "summary": str(response.get("content") or ""),
        "model": str(response.get("model") or ""),
        "usage": dict(response.get("usage") or {}),
    }


plugin = Plugin(
    name="ExampleSummary",
    description="使用 Cyrene 中已配置的模型概括文本。",
    input_schema={
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
        "additionalProperties": False,
    },
    handler=summarize,
)
```

`primary` 会沿用当前对话选中的模型，`secondary` 使用 Cyrene 配置的辅助路由，
`vision` 用于需要图像能力的请求。传入当前 Session ID 后，对话级的模型选择会继续
生效。响应包含标准化的 `content`、`reasoning`、`tool_calls`、`usage`、`model` 和
`model_identity` 字段。传入 `tools` 可以让模型返回 Tool Call，但 Gateway 不会代替插件
执行它们。Provider 凭据始终留在选中的 Provider Plugin 内，Gateway 不会返回凭据。

## Contribution Scope

`PluginPack` 的贡献有三种明确生命周期：

| Scope | API | 归属 |
|---|---|---|
| Application | `application_setup` / `APPLICATION_SETUP` | Cyrene Plugin Application Host；Route、进程 Service、Search、Frontend RPC、Startup/Shutdown |
| Session | `setup` / `SESSION_SETUP` | `cyrene.core.AgentSession`；ContextTree Hook 与对话级 Service |
| Run | `PluginContext.services` 与 `RUN_SERVICE` | 单次调用/Run；Request Data 与临时 Service Binding |

两个 Callback Field 只是统一 Typed Extension 系统的便利写法，Host 最终消费
归一化的 `ExtensionContribution`。Core 不得依赖 Workbench 或 FastAPI Type。
Application Callback 使用 `cyrene.plugins.PluginApplicationContext`，Session 和
Run 则使用 `cyrene.core.plugin` 中与 Host 无关的 Context。

原 `agent.*`、`route.*`、`webui.*` Python 包已删除，也不提供兼容 Alias。
插件必须使用本文的 `cyrene.core`、`cyrene.plugins` 与 `cyrene.workbench` API。

`project_tools[].view` 必须指向同一包的 `frontend_views[].id`。View 的 `entry` 必须位于插件包内部。启用插件包后，入口显示在 Workbench 左侧栏，打开后成为普通 Pane，支持上下/左右分屏、拖动、恢复和独立窗口。

### Dynamic Workspace Contribution

Workbench Workspace Capability 使用同一 Typed Extension 系统：

| Extension Point | Contribution |
|---|---|
| `WORKBENCH_SURFACE` | 在 Conversation Split 中呈现已验证资源的 Native 或 Sandboxed Pane |
| `WORKSPACE_FILE_TYPE` | Plugin Pack 拥有的 File Extension、Viewer/Editor Mode 与 Language Metadata |
| `WORKSPACE_ACTION` | Handler 归贡献包所有的固定 Build、Run、Test 或 Preview Action |
| `WORKSPACE_PROJECT_TYPE` | 基于 Marker 的 Project Detection、Action Discovery 与对应 Runtime Extension ID |

依赖 Runtime 的 Project-type Pack 应默认关闭，并在 `runtime_extensions` 中列出
对应 Runtime。Extensions Service 在 Runtime 被安装或已存在于系统时安装/启用该
Pack。Detection 必须只读，并返回 Workspace-relative Action Profile。Project
Action 必须解析为 Program 与 Argument Vector，不能暴露任意 Shell String；全部
Path 必须留在已验证的 Project Workspace 内。

产生资源的 Tool 可在 `Plugin` 定义中声明 `resource_effects`。Runtime 会把成功的
Effect 转换为已验证的 Presentation Location。Effect 默认可更新已有 Surface；打开
新的 Editor 或 Files Surface 应要求用户明确提出显示或编辑某个具名文件，避免普通
Read/Search 不断改变用户布局。

## 聊天正文中的插件视图

使用 `PluginScaffold` 时，选择 `ui_plugin` 或 `full_pack` 并传入 `"chat_inline_view": true`。生成的 `tool.py` 返回 `main` 视图，`ui/index.html` 演示初始值、编辑恢复与后端 RPC。

工具可以在成功结果中返回下面的引用。宿主根据实际工具绑定所属包、项目和本次调用实例，并从该包已启用的 `frontend_views` 解析 `view_id`。直接调用和 `toolbox.invoke` 均支持。重新打开对话时，宿主从历史工具记录恢复同一实例，并在 iframe 的 `init.context.state` 中传入初始状态。页面可通过 `{source:"cyrene-plugin", type:"state", state:{...}}` 发送状态补丁，在当前浏览器恢复交互进度。需要跨设备保存的业务数据由插件通过 RPC 持久化。

```python
return {"presentation": {"kind": "plugin_view", "view_id": "usage", "state": {"days": 7}}}
```

## 后端 RPC

```python
async def load(arguments, request_context):
    return {"ok": True, "project_id": request_context["project_id"]}

def setup_application(context: PluginApplicationContext) -> None:
    context.provide_frontend_method("dashboard.load", load)
```

iframe 使用 `postMessage` 发送：

```js
parent.postMessage({source:'cyrene-plugin',type:'call',requestId,method,args}, '*')
```

宿主返回 `source: "cyrene-host"` 的 `init` 和 `response` 消息。iframe 默认使用 sandbox，不能直接访问宿主 React 或 DOM。

## 深度 UI 扩展与统一通知体系

除基础 `frontend_views`、`project_tools`、`topbar_islands` 与 `WORKBENCH_SURFACE` 外，`PluginPack` 可在 `contributions=(...)` 中声明以下类型化扩展点：

| Extension Point | 能力说明 |
|---|---|
| `WORKBENCH_THEME` | 声明式深浅色 CSS token 主题包、自定义字体、背景图与预览色卡（可选高级 `stylesheet` 需授权 `theme_stylesheet`） |
| `WORKBENCH_SETTINGS_PAGE` | 设置侧栏中的插件专属设置页，可结合 `PluginSettingsContribution` 自动生成原生表单，或挂载 `PluginView` / `slot_id` |
| `WORKBENCH_PAGE` | 左侧模块栏一级入口及独立全屏页面 |
| `WORKBENCH_MENU_ITEM` | 注入 `file_context_menu`、`url_context_menu`、`selection_menu`、`message_actions`、`chat_menu` 五处上下文菜单 |
| `WORKBENCH_COMPOSER_ITEM` | 聊天输入框工具栏开关/按钮/补全项 |
| `WORKBENCH_SHORTCUT` | 全局或对话快捷键，自动联动“设置 → 快捷键”支持自定义改键 |
| `WORKBENCH_SEARCH_PRESENTER` | 全局搜索自定义结果分类与跳转行为 |
| `MARKDOWN_RENDERER` | 针对指定代码围栏语言的富媒体块渲染器 |
| `TOOL_RESULT_RENDERER` | 针对指定工具名的自定义结果展示视图 |
| `MESSAGE_DECORATOR` | 在消息头/底渲染状态徽章与快捷动作 |
| `WORKBENCH_SLASH_COMMAND` | 支持 `execution="client"` 与 `client_action`（`open_page:*` / `open_view:*` / `open_settings:*` / `rpc:*`）的客户端斜杠命令 |
| `NOTIFICATION_CATEGORY` / `NOTIFICATION_CHANNEL` / `NOTIFICATION_INTERCEPTOR` | 自定义通知分类 Tab、外部投递渠道、以及通知路由/免打扰拦截器（拦截器需授权 `notification_interceptor`，不可静默 `system_critical`） |
| `WORKBENCH_UI_SLOT` | 高级运行时原生 React ESM 槽位（需授权 `ui_slots`） |

`mention_provider` 声明的前端方法会收到 `{query, chat_id, item_id}`，其中 `query` 仅包含草稿末尾 `trigger_prefix` 后的查询词。返回数组或 `{"items": [...]}`，元素可为字符串或 `{"label": "工单 42", "insert_text": "#42"}`。选中后，插入文本会替换前缀和查询词。

### 统一通知 SDK（`context.notifications`）

`update(id_or_dedupe_key, ...)` 保留通知 ID 和原过期时间。传入 `ttl_seconds=0` 可取消过期。拦截器可返回 `{"decision": "defer", "deliver_at": unix_seconds}`，按 Unix 秒级时间戳延迟投递一次，届时跳过重复拦截。待投递通知仅存于内存，过期或宿主关闭时丢弃。

在 `application_setup` 中可通过 `context.notifications` 发送、按 `dedupe_key` 原地更新进度或移除通知：

```python
await context.notifications.send(
    title="Build #42 Ready",
    body="All checks passed.",
    category=f"{PACK_ID}/deployments",
    severity="success",
    dedupe_key="build-42",
    progress=1.0,
    target={"type": "plugin_page", "packId": PACK_ID, "pageId": "hub"},
    actions=[
        {"id": "ack", "label": "确认", "kind": "rpc", "method": "acknowledge_alert", "tone": "primary"},
    ],
    delivery={"persist": True, "toast": True, "desktop": False, "channels": [f"{PACK_ID}/demo_sink"]},
)
```

### PluginView v2 与 `/static/app/plugin-bridge.js`

`metadata["frontend_views"]` 每项支持：
- `network_origins`：显式 `https://` 或本机回环 origin 白名单，用于生成动态 CSP `connect-src`。
- `host_capabilities`：按需声明 9 项宿主桥接能力（`clipboard_text`、`theme_tokens`、`ui_feedback`、`notifications`、`navigation`、`context_read`、`composer_draft`、`events_subscribe`、`audio`）。
- 引入 `<script src="/static/app/plugin-bridge.js"></script>` 后，通过 `window.CyrenePluginBridge.connect()` 自动同步深浅色主题 token、上报自适应高度 `resize`，并调用 `bridge.call(...)`、`bridge.hostCall(...)`、`bridge.notify(...)`、`bridge.audio.{playCue, playAsset, speak, stop, listCues}` 及 `bridge.composer.{getDraft, setDraft, insertText, attachChip, focus}`。

### 高级权限与运行时 ESM `<PluginSlot>`（含全局悬浮挂件 `shell.overlay`）

声明 `ui_slots`（界面显示为「**自定义界面组件**」）、`theme_stylesheet`（界面显示为「**自定义外观样式**」）或 `notification_interceptor`（界面显示为「**管理应用内通知**」）的第三方插件包默认**未开启**。安装时 `PluginInstall` 会自动在对话内弹出原生提权审批卡片（已安装的包可通过 `PluginManager(action="grant_permissions", kind="pack", id="<pack_id>")` 弹出），用户点击允许后立即启用并生效，无需跳转设置页；后续也可随时在“设置 → 插件”中查看或关闭（`PUT /api/plugins/packs/{pack_id}/trust`）。

ESM 槽位模块（例如 `ui/slots.mjs`）导出 `register(sdk)`，接收冻结的 `CyrenePluginSDK v1`（包含 `sdk.React`、`sdk.ui.{Icon, PluginView, AnchoredPopoverPortal, useAnchoredPopover, useBrowserOverlayGuard}`、`sdk.assets.url(relPath)`、`sdk.audio.{playCue, playAsset, speak, stop, listCues}`、`sdk.composer.{getDraft, setDraft, insertText, attachChip, focus}`、`sdk.storage.{get, set, remove}`、`sdk.rpc.call`、`sdk.notifications`、`sdk.feedback`、`sdk.nav.open`、`sdk.events.subscribe`、`sdk.theme`、`sdk.i18n`、`sdk.getContext`）并返回 `{ slots, dispose }`（支持 `shell.overlay`、`chat.composer.above`、`chat.composer.toolbar` 等位置）。

- **界面内透明悬浮挂件 / 桌宠**：注册 `slots=("shell.overlay",)`（可用 `PluginScaffold(plugin_type="overlay_widget")` 一键生成），外层使用 `position: fixed; inset: 0; pointer-events: none; z-index: 880`，仅宠物/气泡本身 `pointer-events: auto`，配合 `sdk.assets.url(...)` 加载透明素材、`sdk.storage` 持久化拖拽位置，即可在 Cyrene 主界面上自由悬浮与拖拽。每个槽位由独立 `ErrorBoundary` 隔离，禁用或撤回信任时自动执行 `dispose()`，打开 `?safe_mode=1` 可一键暂停全部高级 UI 槽位。

### 只读运行态观察与实时推送（`context.runtime`）

`PluginApplicationContext` 自动提供 `context.runtime`（`PluginRuntimeObserver`），无需逆向宿主内部模块或直连 SQLite：

- `context.runtime.get_active_snapshot(limit=10)` 返回脱敏会话列表（`phase`、`turn`、`step`、`current_tool`、`plan`、`goal`、`subagents`、`pending_question`）及对应的 `approvals`。`limit` 限制返回的会话条数，`counts` 统计所有符合筛选条件的会话。同时处于运行和待审批状态的会话在 `live` 中只计一次。
- `context.runtime.list_sessions(...)`、`get_session(chat_id)`、`list_projects()`、`get_workbench_summary()`；
- `context.runtime.subscribe_events(cb, event_types=...)`（停用/热重载自动清理）与 `context.runtime.publish_plugin_event(topic, payload)`（直接通过 SSE 推送 `plugin.<pack_id>.<topic>` 到前端视图与 `<PluginSlot>`）。

### 音频、音效与语音能力（`sdk.audio` / `audio` 能力）

- **通知音效**：调用 `context.notifications.send(...)` 或 `sdk.notifications.send(...)` 时可传 `sound="chime"|"bell"|"success"|"warning"|"error"|"urgent"|"pop"` 或包内音频路径（如 `"assets/ding.wav"`），亦可写入 `delivery={"sound": ...}`；未指定时默认静音。
- **包内音频资源**：插件包 `assets/`、`sounds/`、`audio/`、`ui/` 目录下 ≤ 10 MB 的 `.mp3`/`.wav`/`.ogg`/`.m4a`/`.webm` 文件自动通过 `/api/plugins/packs/<pack_id>/assets/<path>` 暴露。
- **前端播放与 TTS**：`<PluginSlot>` 使用 `sdk.audio.{playCue, playAsset, speak, stop, listCues}`，沙箱 `PluginView v2` 声明 `"host_capabilities": ("audio",)` 后使用 `bridge.audio.*`；统一由宿主 `AudioService` 负责按包频控、静音开关（`localStorage["cyrene-plugin-audio-muted"] === "1"`）与卸载停播。
- **后端语音服务**：启用内置 `cyrene_voice` 后，Python 侧可直接调用 `context.services.get("voice")` 进行 TTS 合成与 STT 识别。

## 创建流程

Agent 使用 `PluginAuthoringGuide(topic=...) → PluginScaffold → Read/Write → PluginValidate → PluginInstall → PluginManager(action="inspect"|"call_rpc") / toolbox 实际调用` 创建并验收插件。工作区草稿使用 Read/Write；PluginSourceManager 只编辑已安装源码。静态验证或 FakeContext 测试不等于宿主调用成功；加载失败和需要重启必须如实报告。`PluginScaffold.plugin_type` 支持：

- `standalone_tool`：直接注册的独立工具文件；
- `tool_pack`：包含一个或多个普通工具的工具包；
- `model_plugin`：支持模型发现和补全的 Provider；
- `context_plugin`：通过 Hook 构建上下文；
- `application_plugin`：应用路由、服务和生命周期；
- `ui_plugin`：带后端 RPC 的 Workbench 分屏界面；
- `overlay_widget`：基于 `WORKBENCH_UI_SLOT`（`shell.overlay`）+ `context.runtime` 的可拖拽悬浮挂件/桌宠模板；
- `theme_pack`：声明式深浅色 `WORKBENCH_THEME` 主题包；
- `workbench_page`：一级全屏 `WORKBENCH_PAGE` + 专属设置页 `WORKBENCH_SETTINGS_PAGE` + `PluginView v2`；
- `full_pack`：组合以上能力的完整插件包。

生成结果均带英文、中文元数据。`PluginReload` 重新扫描唯一的插件目录。新增或修改 `application_setup` 需要重启应用；纯前端资源由宿主直接读取。

完整示例见 `examples/plugins/model-usage`（基础视图与 RPC）以及 `examples/plugins/deep_ui_notifications`（完整深度 UI、主题、设置页、统一通知与 ESM 槽位参考包）。
