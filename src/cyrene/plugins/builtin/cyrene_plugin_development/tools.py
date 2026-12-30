"""Authoring tools for the unified editable PluginPack framework."""

from __future__ import annotations

import ast
import difflib
import hashlib
import html
import json
import re
import secrets
import time
from pathlib import Path
from typing import Any

from cyrene.core.permission import run_has_full_access
from cyrene.core.plugin.context import run_context_data
from cyrene.core.plugin import PluginContext, application_plugin_scope
from cyrene.core.plugin.extensions import SETUP_SYNC_ERROR
from cyrene.plugins.management import (
    pack_status, plugin_status,
    delete_source, update_activation,
)
from cyrene.plugins.native_runtime import (
    plugin_language,
    plugin_localized,
    resolve_workspace_path,
)

from cyrene.plugins.validation import (
    LEGACY_PROTOCOL_ERROR, validate_pack_directory, validate_plugin_source,
    validate_standalone_plugin,
)

SCAFFOLD_TYPES = (
    "standalone_tool",
    "tool_pack",
    "model_plugin",
    "context_plugin",
    "application_plugin",
    "ui_plugin",
    "full_pack",
)


AUTHORING_GUIDE = """# Create a Cyrene Plugin

## Fast path

1. Call `PluginScaffold` with a new workspace path, `pack_id`, display `name`, and one type below.
2. Use `Read` / `Write` to edit generated workspace files. Use `PluginSourceManager` only for installed source files.
3. Call `PluginValidate`; fix every reported error.
4. Call `PluginInstall`. Use `PluginManager` to check or change the installed activation state.
   Check loaded/enabled separately: installation preserves existing activation switches.
   other_failures belong to other sources. PluginManager list reports application_running,
   restart_required and setup/startup errors; enabled alone does not mean operational.
   A failed installation remains editable through PluginSourceManager; use failed_sources
   from PluginManager list and delete with kind="source", id=<listed id> before reinstalling.
5. Verify the installed contribution according to its type below. Static validation or a
   Python script with FakeContext does not prove host integration. Report load failures,
   unverified behavior, and required restart explicitly.

Do not use obsolete `activate(context)` entry points, create `plugin.json`, or write the obsolete `custom-tools/.cyrene-tool-index.json`. A standalone file exports `plugin`; a pack directory exports
`plugin_pack` from `__init__.py`. Keep stable ids ASCII and add English/Chinese `metadata.i18n`.

Setup functions (`setup` and `application_setup`) must use synchronous `def`.
Use async tool handlers for network requests; setup only registers services and prepares state.
If asynchronous application initialization is necessary, register it with `context.on_startup`.

## Choose exactly one scaffold type

- `standalone_tool`: one model-callable `.py` tool.
- `tool_pack`: a pack with a tool and room for more tools.
- `model_plugin`: an OpenAI-compatible model Provider with model discovery and completion.
- `context_plugin`: a `SessionStart` Hook that mounts Agent context.
- `application_plugin`: routes, services, startup, and shutdown.
- `ui_plugin`: application backend plus sandboxed Workbench UI and RPC example.
- `full_pack`: tool + model Provider + context Hook + application backend + UI in one pack.

Generated pack files are intentionally small: `tool.py` exposes `TOOL_PLUGIN`, `model.py`
exposes `MODEL_PLUGIN`, `context.py` registers the Hook, `application.py` registers backend
services/RPC, and `ui/index.html` is the sandboxed view. `__init__.py` composes them.

## Show a tool result inside a chat

For a tool with its own interactive UI, start with
`PluginScaffold({"path":"reports","pack_id":"reports","name":"Reports","plugin_type":"ui_plugin","plugin_name":"ShowReport","chat_inline_view":true})`.
The same option works with `full_pack`. Edit the generated `tool.py` and `ui/index.html`.
The successful handler returns `{"presentation":{"kind":"plugin_view","view_id":"main","state":{"message":"Ready"}}}`
alongside the business result. Match `view_id` to an enabled `frontend_views[].id` in the same pack.
The host binds the pack, project and instance for direct calls and `toolbox.invoke`.

The existing PluginView sends `init` from `cyrene-host`. Read `event.data.context.state` for initial
or restored inputs. On edits, send a JSON object patch with
`parent.postMessage({source:"cyrene-plugin",type:"state",state:{message:input.value}}, "*")`.
The host restores that instance in chat history and keeps edits in the same browser.
Persist shared business data via a registered frontend RPC. Keep assets inside the pack.
`project_tools` adds a sidebar entry and `WORKBENCH_SURFACE` adds a dynamic split pane;
both are optional for inline views. Application contribution changes may require restart.

## Plugin Topbar Islands (`metadata.topbar_islands`)

A pack can declare one or more declarative topbar islands in `metadata["topbar_islands"]` that
peel out leftward from the right-side Plugin Menu island using the Workbench Gooey animation.
Each item declares `id`, `title`, `width` (`"dot"` for a 36px circular droplet or `"full"` for an
adaptive 36-148px content-sized pill), `compact_fallback` (`"dot"` or `"menu"`), `mode` (`"ephemeral"` or
`"persistent"`), `priority` (0-100), `accent` (`"accent"|"green"|"amber"|"blue"|"red"|"neutral"`),
optional icon fields (`icon_asset` relative `.svg`/`.png`/`.webp` inside the pack, `icon_name` from built-in icons:
`monitor`, `terminal`, `code`, `cpu`, `database`, `server`, `git`, `bug`, `wrench`, `plug`, `chart`, `gauge`,
`activity`, `zap`, `flame`, `clock`, `timer`, `battery`, `coins`, `wallet`, `globe`, `cloud`, `wifi`,
`download`, `upload`, `link`, `sun`, `cloud-sun`, `bell`, `mail`, `calendar`, `file`, `folder`, `music`,
`shield`, `key`, `sparkles`, or 1-2 char `icon_text`), optional `show_icon` (`bool` or `{"dot": bool, "full": bool}`;
defaults to hidden in `dot` mode and shown in `full` mode), optional `dot_label` for custom content in `dot` mode
when the icon is hidden, optional `popover` (`{"mode": "native"|"view", "view": "<frontend_view_id>"}`), and optional
`actions`. When an island hides its icon, its text is directly tinted by `tone`. Never render an iframe inside the
36px topbar pill; update live state from Python via
`context.topbar_island.update(island_id, label=..., dot_label=..., badge=..., indicator=..., tone=..., show_icon=..., popover_data=...)`
and `context.topbar_island.dismiss(island_id)`, or from a sandboxed `PluginView` via
`parent.postMessage({source: "cyrene-plugin", type: "topbar-island:update", islandId, state}, "*")`.
Viewport width determines how many islands fit on the topbar; overflow stays in the Plugin Menu.
`project_tools` entries also support `icon_asset` and all built-in `icon_name` values.

## Deep UI & Unified Notifications (M1–M3)

In addition to `frontend_views`, `project_tools`, and `topbar_islands`, a `PluginPack` can declare
typed extension points in `contributions=(...)` (note: the field name is `contributions`, not `extensions`):

- **Unified Notifications**:
  - Call `await context.notifications.send(title, body, category=..., severity="info|success|warning|error|urgent", dedupe_key=..., progress=0.0..1.0, target={...}, actions=[...], delivery={"persist": True, "toast": True, "desktop": False, "channels": [...]})` inside `application_setup` handlers, plus `update(...)` and `dismiss(...)`.
  - Contribute custom notification tabs via `ExtensionContribution(NOTIFICATION_CATEGORY, NotificationCategoryContribution(...))`, external delivery adapters via `NOTIFICATION_CHANNEL`, and elevated routing/DND rules via `NOTIFICATION_INTERCEPTOR` (requires user trust for `notification_interceptor`; `system_critical` notifications cannot be suppressed).
- **Themes & Settings**:
  - `WORKBENCH_THEME` (`WorkbenchThemeContribution`): declarative CSS variable tokens (`dark`/`light`), custom fonts, background image/blur/opacity, code highlight tokens, preview swatches, and optional elevated `stylesheet` (requires `theme_stylesheet` trust).
  - `WORKBENCH_SETTINGS_PAGE` (`WorkbenchSettingsPageContribution`): plugin-owned Settings tab with native schema-driven form (from `PluginSettingsContribution` + `plugin_setting_spec(..., tab="plugin:<pack>/<page>", ui={...})`), or embedded `PluginView` / `slot_id`.
- **Deep Workbench Surfaces**:
  - `WORKBENCH_PAGE` (full-page dock module), `WORKBENCH_MENU_ITEM` (`file_context_menu`, `url_context_menu`, `selection_menu`, `message_actions`, `chat_menu`), `WORKBENCH_COMPOSER_ITEM` (`toggle`, `action`, `mention_provider`), `WORKBENCH_SHORTCUT` (integrated with Settings → Shortcuts), `WORKBENCH_SEARCH_PRESENTER`, `MARKDOWN_RENDERER`, `TOOL_RESULT_RENDERER`, `MESSAGE_DECORATOR`, and client slash commands via `WorkbenchSlashCommandContribution(id=..., title=..., execution="client", client_action="open_page:<id>"|"open_view:<id>"|"open_settings:<id>"|"rpc:<method>")`.
  - `PluginView v2`: `frontend_views[]` supports `network_origins` (explicit `https://` / loopback origins for CSP `connect-src`), expanded `host_capabilities` (`clipboard_text`, `theme_tokens`, `ui_feedback`, `notifications`, `navigation`, `context_read`, `composer_draft`, `events_subscribe`), auto-height `resize` messages, and `/static/app/plugin-bridge.js`.
- **Elevated Runtime ESM `<PluginSlot>` (`WORKBENCH_UI_SLOT`)**:
  - Register `ExtensionContribution(WORKBENCH_UI_SLOT, WorkbenchUiSlotContribution(id=..., entry="ui/slots.mjs", slots=(...)))`.
  - Module exports `register(sdk)` receiving frozen `CyrenePluginSDK v1` (`sdk.React`, `sdk.ui`, `sdk.rpc`, `sdk.notifications`, `sdk.feedback`, `sdk.nav`, `sdk.events`, `sdk.theme`, `sdk.i18n`, `sdk.getContext()`) and returns `{ slots: { "<slot>": Component }, dispose() {} }`.
  - Requires explicit user trust (`ui_slots`) in Plugin Center (`PUT /api/plugins/packs/{id}/trust`), is isolated per slot by ErrorBoundary, and pauses automatically in Safe Mode (`?safe_mode=1`).
- See `examples/plugins/deep_ui_notifications` for a complete end-to-end reference pack covering all M1–M3 contributions.

For standalone automatic triggers outside a pack, call `HookManager(action="generate")` with
`hook={name, event, action_instruction, matcher?}`. For `PreToolUse`/`PostToolUse`, set
`matcher` to an exact runtime tool name; omit it or use `*` to match every tool. System source changes require exact diff review;
system Hook changes additionally require the matching one-time confirmation token.
## Tool contract

A tool is `Plugin(name, description, input_schema, handler)`; its sync or async handler
receives `(arguments: dict, context: PluginContext)`. Declare an object input_schema with
properties, required fields and additionalProperties=False; the Runtime validates inputs.
Prefer JSON-serializable return values. An `{ok: False}` business result is still a returned
value: inspect it during verification. For runtime failure use PluginExecutionError with
PluginFailure; choose retry_scope/circuit_scope deliberately. Do not expose secrets in errors.
Set timeout_seconds for bounded work and HTTP timeouts for network requests. Use async I/O
in async handlers; a runtime timeout cannot undo external side effects. Set allow_parallel=True
only if concurrent calls are safe, especially when sharing files or mutable state.
metadata.read_only=True is only for tools without writes; privileged effects should declare
permission_boundary rather than assuming arbitrary Python I/O inherits Read/Write review.

## Context, storage, and existing models

PluginContext has workspace, data and services; it does NOT have the old context.data_dir.
Keep user deliverables in context.workspace, checking that it is available and constraining
user-controlled paths. For plugin-owned persistent state, use application_setup's
PluginApplicationContext.data_directory / "plugin_data" / <pack_id>. This is a shared host
root, so namespace your files and publish the path/service with context.provide("<pack_id>.state", path).
The handler consumes context.services["<pack_id>.state"]. Create directories explicitly;
never write state into installed Python source or guess a user's Library path. Application
setup adds an application contribution and may require restart. A session setup may publish
session-local services via PluginSetupContext.provide; its data_directory belongs to that
session host and should not be assumed identical to the application root. Services can be
absent in standalone tests or disabled configurations; report the missing requirement.

To use a configured model, keep an ordinary tool and call context.services["model"].complete;
model_plugin is for implementing a Provider, not for every tool that calls a model.
For helper output consumed by the tool, remove only model_stream from a copied context:

```python
from dataclasses import replace

async def summarize(arguments, context):
    gateway = context.services.get("model")
    if gateway is None:
        raise RuntimeError("Configured model service is unavailable")
    helper_context = replace(context, services={
        key: value for key, value in context.services.items() if key != "model_stream"
    })
    response = await gateway.complete(
        [{"role": "user", "content": arguments["text"]}],
        route="secondary", caller="plugin:example_summary",
        session_id=str(context.data.get("session_id") or context.tree_id or ""),
        max_tokens=600, context=helper_context,
    )
    return {"summary": str(response.get("content") or "")}
```

primary follows the selected conversation model; secondary uses the configured helper route;
vision is for image-capable requests. Do not read API keys for this Gateway path. Returned tool
calls are not automatically executed by the Gateway.

## Editing and review

Use PluginManager list and PluginSourceManager list/read to find installed source. Before
replacing or deleting an existing file, submit its read-time expected_sha256; on mismatch,
read again and reconcile the changes. SourceManager takes paths relative to plugin_directory,
or @core/<path> when editable core sources exist. PluginInstall refuses an existing target.
Each source mutation reloads immediately (core changes require restart); complete the edit
plan first and avoid incompatible intermediate files. There is no automatic rollback: retain
the original content, inspect failures, and repair through the same source tools.

Outside full-access mode, system source edits require review of the exact diff before user_confirmed=True; system Hook
changes also require the returned matching confirmation_token. These fields do not replace
actual user approval. If a preview is truncated, show the remaining diff before confirmation.
For pending permission approval, resume the exact approved operation; do not rewrite the
command, switch to Bash, or edit an obsolete index to evade a denial. Report a denied action
and its reason; inspect the correct supported workflow or request genuinely missing approval.

## Verify by contribution type

- Tool: check PluginManager activation, discover with toolbox.list/describe, and invoke with
  suitable authorized arguments through toolbox.invoke or the direct entry. Check both Runtime
  failure and the returned business result. Read-only verification should be preferred.
- Context: open a session with the pack enabled and verify the actual Hook output/context.
  SessionStart runs once; TurnStart is for per-turn values. Keep Hook ids stable on rebind.
- Application: after any required restart, verify the registered service/route and startup;
  check shutdown cleanup when applicable. Registry loading alone does not prove startup worked.
- UI: verify the registered frontend RPC. For inline views, invoke the installed tool in ordinary
  chat, edit the generated field and reopen the conversation. Verify one view under that tool
  message with the edited value. A second invocation should start with its own inputs.
- Model Provider: configure its connection, verify discovery when supported and a completion.
- Full pack: verify each contributed capability; a pack with no executable tools need not
  invent a dummy tool for acceptance.

"""

AUTHORING_GUIDE_ZH = """# 创建 Cyrene 插件

## 最短流程

1. 调用 `PluginScaffold`，提供新的工作区路径、`pack_id`、显示名称和下列一种类型。
2. 用 `Read` / `Write` 编辑工作区生成文件；`PluginSourceManager` 仅用于已安装的源码。
3. 调用 `PluginValidate`，修复全部错误。
4. 调用 `PluginInstall`；用 `PluginManager` 检查或修改安装后的启用状态。
   分别检查 loaded/enabled，安装会保留原有启停设置；other_failures 属于其他源码。
   PluginManager list 返回 application_running、restart_required 和 setup/startup 错误，
   enabled 不等于实际运行。失败安装可通过 PluginSourceManager 修复；需要重装时，从
   PluginManager list 的 failed_sources 获取 id，以 kind="source" 删除该条目后再安装。
5. 按下方贡献类型验收。静态校验或 FakeContext 脚本不等于宿主集成成功；
   如实报告加载失败、尚未验证的行为和需要重启的状态。

不要使用废弃的 `activate(context)` 入口、创建 `plugin.json`，也不要写入废弃的 `custom-tools/.cyrene-tool-index.json`。独立文件必须导出 `plugin`；插件包目录必须从 `__init__.py`
导出 `plugin_pack`。稳定 ID 使用 ASCII，并提供中英文 `metadata.i18n`。

## 选择一种脚手架

`setup` 和 `application_setup` 必须使用同步 `def`。网络请求可直接放在异步工具 handler 中；
setup 只注册服务和准备状态。确需异步应用初始化时，通过 `context.on_startup` 注册。

- `standalone_tool`：单个可被模型调用的 `.py` 工具。
- `tool_pack`：包含一个工具、可继续扩展多个工具的插件包。
- `model_plugin`：支持模型发现与补全的 OpenAI-compatible Provider。
- `context_plugin`：通过 `SessionStart` Hook 挂载 Agent 上下文。
- `application_plugin`：路由、服务、启动与关闭逻辑。
- `ui_plugin`：应用后端、沙箱化 Workbench UI 和 RPC 示例。
- `full_pack`：在同一个包中包含工具、模型 Provider、Context Hook、应用后端和 UI。

生成文件保持精简：`tool.py` 导出 `TOOL_PLUGIN`，`model.py` 导出 `MODEL_PLUGIN`，
`context.py` 注册 Hook，`application.py` 注册后端服务/RPC，`ui/index.html` 提供沙箱
视图，最后由 `__init__.py` 组合。

## 在聊天消息下展示工具界面

需要让工具在普通聊天中展示交互界面时，调用
`PluginScaffold({"path":"reports","pack_id":"reports","name":"报表","plugin_type":"ui_plugin","plugin_name":"ShowReport","chat_inline_view":true})`。
`full_pack` 也支持这个选项。编辑生成的 `tool.py` 和 `ui/index.html`：
工具成功时随业务结果返回 `{"presentation":{"kind":"plugin_view","view_id":"main","state":{"message":"就绪"}}}`。
`view_id` 对应本包已启用的 `frontend_views[].id`。直接调用和 `toolbox.invoke` 都由宿主绑定插件包、项目和调用实例。

页面收到 `cyrene-host` 的 `init` 消息时，从 `event.data.context.state` 读取初始值或恢复值。
用户编辑后，用 `parent.postMessage({source:"cyrene-plugin",type:"state",state:{message:input.value}}, "*")`
发送 JSON 对象补丁。重开对话会恢复该实例，同一浏览器保留编辑进度。跨设备的业务数据通过已注册的 RPC 持久化。
UI 资源放在插件包内。`project_tools` 用于侧栏入口，`WORKBENCH_SURFACE` 用于动态分屏，两者对聊天内联展示均为可选。
修改应用贡献后可能需要重启。

## 顶栏插件岛（`metadata.topbar_islands`）

插件包可在 `metadata["topbar_islands"]` 中声明顶栏插件岛，活跃时会以水滴分裂动画从右侧插件菜单岛向左展开。
每项支持 `id`、`title`、`width`（`"dot"` 36px 圆形小点或 `"full"` 36-148px 按内容自适应胶囊）、
`compact_fallback`（`"dot"` 或 `"menu"`）、`mode`（`"ephemeral"` 或 `"persistent"`）、
`priority`（0-100）、`accent`、图标字段（`icon_asset` 包内 `.svg`/`.png`/`.webp` 相对路径、内置 `icon_name`：
`monitor`/`terminal`/`code`/`cpu`/`database`/`server`/`git`/`bug`/`wrench`/`plug`/`chart`/`gauge`/
`activity`/`zap`/`flame`/`clock`/`timer`/`battery`/`coins`/`wallet`/`globe`/`cloud`/`wifi`/
`download`/`upload`/`link`/`sun`/`cloud-sun`/`bell`/`mail`/`calendar`/`file`/`folder`/`music`/
`shield`/`key`/`sparkles`，或 1-2 字 `icon_text`）、`show_icon`（布尔值或 `{"dot": bool, "full": bool}`，
默认 `dot` 隐藏图标、`full` 显示图标）、`dot_label`（`dot` 无图标时的自定义显示内容）、
可选 `popover`（`{"mode": "native"|"view", "view": "<视图id>"}`）以及 `actions`。
隐藏图标时，胶囊内文字直接按 `tone` 着色。顶栏胶囊由宿主声明式渲染（禁止直接塞入 iframe），后端可通过
`context.topbar_island.update(island_id, label=..., dot_label=..., badge=..., indicator=..., tone=..., show_icon=..., popover_data=...)`
/ `dismiss(island_id)` 更新实时状态，前端视图也可通过
`parent.postMessage({source: "cyrene-plugin", type: "topbar-island:update", islandId, state}, "*")` 推送。
窗口宽度决定可上岛数量，超出部分自动收纳在插件菜单中。`project_tools` 同样支持 `icon_asset` 和上述内置 `icon_name`。

## 深度 UI 扩展与统一通知体系（M1–M3）

除 `frontend_views`、`project_tools`、`topbar_islands` 外，`PluginPack` 可在 `contributions=(...)`（注意参数名是 `contributions`，不是 `extensions`）中声明以下类型化扩展点：

- **统一通知系统**：
  - 在 `application_setup` 注册的后端逻辑中通过 `await context.notifications.send(...)` / `update(...)` / `dismiss(...)` 发送富通知，支持 `dedupe_key` 幂等覆盖、`progress` 进度条、`severity`、最多 3 个交互按钮 `actions`（`rpc`/`navigate`/`dismiss`）、统一跳转目标 `target` 及 `delivery`（持久化、Toast、桌面通知、外部渠道）。
  - 可通过 `NOTIFICATION_CATEGORY` 注册自定义通知分类标签、通过 `NOTIFICATION_CHANNEL` 扩展外部投递通道、通过 `NOTIFICATION_INTERCEPTOR` 注册通知拦截/免打扰规则（高级能力，需用户在插件中心显式授权 `notification_interceptor`，且禁止静默 `system_critical` 通知）。
- **主题包与专属设置页**：
  - `WORKBENCH_THEME`（`WorkbenchThemeContribution`）：声明式深浅色 CSS 变量、自定义字体、背景图与模糊度、代码高亮主题及预览色卡；可选高级 `stylesheet` 需授权 `theme_stylesheet`。
  - `WORKBENCH_SETTINGS_PAGE`：在设置侧栏新增插件专属设置页，结合 `PluginSettingsContribution` 与 `plugin_setting_spec(..., tab="plugin:<pack>/<page>", ui={...})` 自动生成原生表单，也可嵌入 `PluginView` 或 `slot_id`。
- **深度工作台 UI 表面**：
  - 支持 `WORKBENCH_PAGE`（一级全屏页）、`WORKBENCH_MENU_ITEM`（文件/链接/选区/消息/会话 5 类菜单）、`WORKBENCH_COMPOSER_ITEM`（输入框工具栏开关/按钮/补全）、`WORKBENCH_SHORTCUT`（联动设置→快捷键）、`WORKBENCH_SEARCH_PRESENTER`、`MARKDOWN_RENDERER`、`TOOL_RESULT_RENDERER`、`MESSAGE_DECORATOR`，以及客户端斜杠命令 `WorkbenchSlashCommandContribution(id=..., title=..., execution="client", client_action="open_page:<id>"|"open_view:<id>"|"open_settings:<id>"|"rpc:<method>")`。
  - `PluginView v2`：`frontend_views[]` 支持 `network_origins` 动态 CSP 白名单、8 项 `host_capabilities`、自动高度 `resize` 与主题同步，并可引入 `/static/app/plugin-bridge.js`。
- **高级运行时 ESM `<PluginSlot>`（`WORKBENCH_UI_SLOT`）**：
  - 导出 `register(sdk)` 接收只读冻结的 `CyrenePluginSDK v1` 并返回 `{ slots, dispose }`；运行前需在插件中心显式授予 `ui_slots` 信任，每个插槽均由 ErrorBoundary 隔离，支持 `?safe_mode=1` 安全模式一键暂停。
- 完整端到端参考示例见 `examples/plugins/deep_ui_notifications`。

若要创建包外的自动触发，调用 `HookManager(action="generate")`，并传入
`hook={name, event, action_instruction, matcher?}`。对于 `PreToolUse`/`PostToolUse`，
`matcher` 填运行时工具名称；省略或填 `*` 表示所有工具。系统源码修改必须先审核完整差异；系统 Hook
修改还必须携带与该修改完全匹配的一次性确认令牌。
## 工具契约

工具定义为 `Plugin(name, description, input_schema, handler)`；同步或异步 handler
接收 `(arguments: dict, context: PluginContext)`。input_schema 使用 object，明确 properties、
required 和 additionalProperties=False；Runtime 会校验输入。返回值优先使用可 JSON 序列化数据。
`{ok: False}` 仍是正常返回值，验收时必须检查业务结果；需要 Runtime 失败时使用
PluginExecutionError 和 PluginFailure，并明确选择 retry_scope/circuit_scope，错误中不要暴露凭据。
为有界操作设置 timeout_seconds，网络请求另设 HTTP 超时；异步 handler 使用异步 I/O。
超时无法撤销外部副作用。只有并发安全时才设置 allow_parallel=True，尤其注意共享文件和状态。
metadata.read_only=True 只适用于无写入工具；需要权限提升的副作用应声明 permission_boundary，
不能假设任意 Python 文件操作自动继承 Read/Write 的审核。

## Context、数据与现有模型

PluginContext 提供 workspace、data、services，没有旧接口 context.data_dir。
用户交付物放在 context.workspace，先检查工作区可用，并约束用户输入路径。插件私有持久数据可放在
application_setup 收到的 PluginApplicationContext.data_directory / "plugin_data" / <pack_id>。
这是共享宿主根，必须按包隔离；用 context.provide("<pack_id>.state", path) 发布路径或服务，
handler 从 context.services["<pack_id>.state"] 获取。显式创建目录，不把数据写进已安装源码，
不猜测用户 Library 路径。增加 application_setup 属于应用贡献，可能需要重启。
会话 setup 可通过 PluginSetupContext.provide 发布会话服务；其 data_directory 属于会话宿主，
不能假定与应用数据根相同。独立测试或配置禁用时服务可能缺失，应明确报告缺少的条件。

调用已配置模型只需普通工具使用 context.services["model"].complete；model_plugin 用于实现
Provider，并非所有调用模型的工具都需要创建 Provider。辅助模型输出由工具消费时，复制 Context，
仅移除 model_stream，避免流式内容进入主回复：

```python
from dataclasses import replace

async def summarize(arguments, context):
    gateway = context.services.get("model")
    if gateway is None:
        raise RuntimeError("已配置的模型服务不可用")
    helper_context = replace(context, services={
        key: value for key, value in context.services.items() if key != "model_stream"
    })
    response = await gateway.complete(
        [{"role": "user", "content": arguments["text"]}],
        route="secondary", caller="plugin:example_summary",
        session_id=str(context.data.get("session_id") or context.tree_id or ""),
        max_tokens=600, context=helper_context,
    )
    return {"summary": str(response.get("content") or "")}
```

primary 沿用对话模型，secondary 使用辅助路由，vision 用于需要图像能力的请求。
使用 Gateway 不需要读取 API Key；Gateway 返回的工具调用不会被自动执行。

## 修改与审核

用 PluginManager list 和 PluginSourceManager list/read 定位已安装源码。替换或删除现有文件时
提交读取时的 expected_sha256；不匹配就重新读取并合并变化。SourceManager 路径相对
plugin_directory；存在可编辑核心源码时可使用 @core/<path>。PluginInstall 不覆盖已有目标。
每次源码修改立即重载，核心源码修改需要重启；先完成修改计划，避免不兼容的中间文件状态。
没有自动回滚：保留原内容，检查 failures，并通过同一源码工具修复。

在完全访问模式以外，系统源码必须让用户审核具体 diff 后才能设置 user_confirmed=True；系统 Hook 修改还需匹配返回的
confirmation_token。这些字段不能代替实际用户授权。预览被截断时，确认前补齐剩余差异。
权限等待获准后恢复原操作，不要改写命令、换用 Bash 或写旧索引来规避拒绝。被拒绝时说明具体操作
和原因，检查正确的受支持流程，或仅在确实缺少授权时请求用户补充。

## 按贡献类型验收

- 工具：检查 PluginManager 启用状态，toolbox.list/describe 发现后，以合适且获授权的参数通过
  toolbox.invoke 或直接入口调用；同时检查 Runtime 失败和业务返回值，优先采用只读验收。
- Context：启用后打开会话，检查真实 Hook 输出和上下文。SessionStart 只运行一次，动态每轮内容
  使用 TurnStart；恢复绑定时保持 Hook id 稳定。
- 应用：完成必要重启后，验证服务/路由和 startup；适用时检查 shutdown 清理。注册成功不代表启动成功。
- UI：验证实际的前端 RPC。对内联视图，在普通聊天中调用安装后的工具，修改字段，再重开对话。确认调用消息下只有一份视图且保留修改，再次调用应使用新实例的输入。
- 模型 Provider：配置连接后，验证支持的模型发现和一次补全。
- 组合包：逐项验收贡献；没有可执行工具的包不需要为了验收增加虚拟工具。

"""


def _json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)





_VALIDATION_ZH = {
    SETUP_SYNC_ERROR: "setup/application_setup 必须是同步函数（使用 def，不使用 async def）；异步操作放在工具 handler、Hook 或应用 startup 回调中。",
    LEGACY_PROTOCOL_ERROR: "旧版 plugin.json 协议已废弃；请读取 PluginAuthoringGuide，将源码迁移为 Plugin / PluginPack。",
    "standalone Plugin must be a Python file": "独立 Plugin 必须是 Python 文件",
    "standalone module must construct Plugin and expose it as plugin": "独立模块必须构造 Plugin，并通过 plugin 导出",
    "Plugin kind must be tool or model": "Plugin kind 必须是 tool 或 model",
    "metadata is dynamic; i18n requires runtime validation": "metadata 为动态值；i18n 需要在运行时验证",
    "Plugin metadata.i18n must be an object": "Plugin metadata.i18n 必须是对象",
    "standalone Plugin filename cannot start with . or _": "独立 Plugin 文件名不能以 . 或 _ 开头",
    "PluginPack directory requires __init__.py": "PluginPack 目录必须包含 __init__.py",
    "__init__.py must construct PluginPack and expose it as plugin_pack": "__init__.py 必须构造 PluginPack，并通过 plugin_pack 导出",
    "metadata is dynamic; frontend contributions require runtime validation": "metadata 为动态值；前端贡献需要在运行时验证",
    "__init__.py must expose the PluginPack as plugin_pack": "__init__.py 必须通过 plugin_pack 导出 PluginPack",
    "PluginPack id contains unsupported characters": "PluginPack id 包含不支持的字符",
    "metadata.frontend_views must be an array": "metadata.frontend_views 必须是数组",
    "each frontend view must be an object": "每个前端视图都必须是对象",
    "metadata.project_tools must be an array": "metadata.project_tools 必须是数组",
    "each project tool must be an object": "每个项目工具都必须是对象",
    "Plugin source does not exist": "Plugin 源码不存在",
}


def _validation_message(message: Any, context: PluginContext) -> str:
    english = str(message or "")
    chinese = _VALIDATION_ZH.get(english)
    dynamic = (
        ("invalid or duplicate frontend view id: ", "前端视图 id 无效或重复："),
        ("frontend view entry does not exist inside the pack: ", "PluginPack 内不存在该前端视图入口："),
        ("invalid or duplicate project tool id: ", "项目工具 id 无效或重复："),
    )
    if chinese is None:
        for prefix, translated in dynamic:
            if english.startswith(prefix):
                chinese = translated + english[len(prefix):]
                break
    if chinese is None and english.startswith("frontend view ") and english.endswith(" i18n must be an object"):
        identity = english[len("frontend view "):-len(" i18n must be an object")]
        chinese = f"前端视图 {identity} 的 i18n 必须是对象"
    if chinese is None and english.startswith("project tool "):
        chinese = "项目工具验证失败：" + english[len("project tool "):]
    if chinese is None:
        chinese = "Plugin 验证详情：" + english
    return plugin_localized(context, english, chinese)


def _localized_validation(value: dict[str, Any], context: PluginContext) -> dict[str, Any]:
    result = dict(value)
    for field in ("errors", "warnings"):
        items = result.get(field)
        if isinstance(items, list):
            result[field] = [_validation_message(item, context) for item in items]
    return result


def _component_identifier(value: str, suffix: str = "") -> str:
    words = re.findall(r"[A-Za-z0-9]+", value)
    base = "".join(word[:1].upper() + word[1:] for word in words) or "Custom"
    if base[0].isdigit():
        base = f"Plugin{base}"
    return f"{base}{suffix}"


def _plugin_i18n(name: str, description: str) -> str:
    return repr({
        "en": {"name": name, "description": description},
        "zh": {"name": name, "description": description},
    })


def _tool_source(plugin_name: str, name: str, description: str, *, standalone: bool, inline_view: bool = False) -> str:
    export = "plugin" if standalone else "TOOL_PLUGIN"
    presentation = (
        '        "presentation": {"kind": "plugin_view", "view_id": "main", "state": {"message": arguments["message"]}},\n'
        if inline_view else ""
    )
    return f'''"""Tool Plugin generated by Cyrene."""

from cyrene.core.plugin import Plugin, PluginContext


async def run(arguments: dict, context: PluginContext) -> dict:
    """Replace this starter behavior with the tool implementation."""
    return {{
        "ok": True,
        "message": str(arguments.get("message") or ""),
        "workspace": str(context.workspace or ""),
{presentation}    }}


{export} = Plugin(
    name={plugin_name!r},
    description={description!r},
    input_schema={{
        "type": "object",
        "properties": {{"message": {{"type": "string"}}}},
        "required": ["message"],
        "additionalProperties": False,
    }},
    handler=run,
    allow_parallel=True,
    metadata={{
        "agent_exposure": "discoverable",
        "i18n": {_plugin_i18n(name, description)},
    }},
)

__all__ = [{export!r}, "run"]
'''


def _model_source(plugin_name: str, provider_id: str, name: str, description: str) -> str:
    return f'''"""OpenAI-compatible model Provider generated by Cyrene."""

from __future__ import annotations

import time
from collections.abc import Mapping

import httpx

from cyrene.core.plugin import Plugin, PluginContext


def _connection(context: PluginContext) -> Mapping:
    value = context.services.get("model_connection") or context.data.get("model_connection")
    return value if isinstance(value, Mapping) else {{}}


async def run(arguments: dict, context: PluginContext) -> dict:
    connection = _connection(context)
    base_url = str(connection.get("base_url") or "http://localhost:8000/v1").rstrip("/")
    api_key = str(connection.get("api_key") or "")
    headers = {{"Content-Type": "application/json"}}
    if api_key:
        headers["Authorization"] = f"Bearer {{api_key}}"
    operation = str(arguments.get("operation") or "complete")
    timeout = float(connection.get("timeout") or 180)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        if operation == "list_models":
            response = await client.get(f"{{base_url}}/models", headers=headers)
            response.raise_for_status()
            body = response.json()
            items = body.get("data", []) if isinstance(body, Mapping) else []
            models = [
                {{"id": str(item.get("id")), "model": str(item.get("id")), "name": str(item.get("id"))}}
                for item in items if isinstance(item, Mapping) and item.get("id")
            ]
            return {{"provider": {provider_id!r}, "models": models}}
        payload = {{
            "model": str(arguments.get("model") or connection.get("model") or ""),
            "messages": arguments["messages"],
            "stream": False,
        }}
        for key in ("tools", "tool_choice", "max_tokens", "temperature", "response_format"):
            if arguments.get(key) is not None:
                payload[key] = arguments[key]
        started = time.perf_counter()
        endpoint = f"{{base_url}}/chat/completions"
        response = await client.post(endpoint, headers=headers, json=payload)
        response.raise_for_status()
        body = response.json()
    choices = body.get("choices", []) if isinstance(body, Mapping) else []
    choice = choices[0] if choices and isinstance(choices[0], Mapping) else {{}}
    message = choice.get("message") if isinstance(choice.get("message"), Mapping) else {{}}
    return {{
        "content": str(message.get("content") or ""),
        "reasoning": str(message.get("reasoning_content") or ""),
        "tool_calls": list(message.get("tool_calls") or []),
        "finish_reason": str(choice.get("finish_reason") or ""),
        "usage": dict(body.get("usage") or {{}}),
        "model": str(body.get("model") or payload["model"]),
        "response_id": str(body.get("id") or ""),
        "latency_ms": (time.perf_counter() - started) * 1000,
        "endpoint": endpoint,
    }}


MODEL_PLUGIN = Plugin(
    name={plugin_name!r},
    description={description!r},
    kind="model",
    handler=run,
    timeout_seconds=180,
    input_schema={{
        "type": "object",
        "properties": {{
            "operation": {{"type": "string", "enum": ["complete", "list_models"], "default": "complete"}},
            "messages": {{"type": "array"}}, "model": {{"type": "string"}},
            "tools": {{"type": "array"}}, "tool_choice": {{}},
            "max_tokens": {{"type": "integer"}}, "temperature": {{"type": "number"}},
            "response_format": {{"type": "object"}},
        }},
        "anyOf": [
            {{"required": ["messages"], "properties": {{"operation": {{"const": "complete"}}}}}},
            {{"required": ["operation"], "properties": {{"operation": {{"const": "list_models"}}}}}},
        ],
        "additionalProperties": False,
    }},
    metadata={{
        "provider": {{
            "id": {provider_id!r}, "name": {name!r}, "adapter": "openai_compatible",
            "default_base_url": "http://localhost:8000/v1", "auth_type": "optional",
            "capabilities": ["chat", "tools"], "supports_discovery": True,
        }},
        "i18n": {_plugin_i18n(name, description)},
    }},
)

__all__ = ["MODEL_PLUGIN", "run"]
'''


def _context_source(pack_id: str, name: str) -> str:
    hook_id = f"{pack_id}-session-start"
    plugin_id = f"{pack_id}.mount"
    mounted = f"## {name}\nReplace this text with plugin context."
    return f'''"""Session context Plugin generated by Cyrene."""

from cyrene.core.hook import SESSION_START, HookEvent
from cyrene.core.plugin import PluginSetupContext


def setup_context(context: PluginSetupContext) -> None:
    async def mount(_event: HookEvent) -> dict[str, str]:
        # Keep SessionStart output stable. Use TurnStart for per-turn values;
        # attach a cache fingerprint provider for mutable stable dependencies.
        return {{"context": {mounted!r}}}

    existing = {{item.id for item in context.hooks.list()}}
    if {hook_id!r} in existing:
        context.hooks.bind_plugin({plugin_id!r}, mount, replace=True)
        return
    context.hooks.register(
        SESSION_START,
        mount,
        plugin_id={plugin_id!r},
        hook_id={hook_id!r},
        root_only=True,
        failure_policy="open",
    )


__all__ = ["setup_context"]
'''


def _initializer_source(
    pack_id: str,
    name: str,
    description: str,
    *,
    include_tool: bool,
    include_model: bool,
    include_context: bool,
    include_application: bool,
    include_ui: bool,
) -> str:
    imports = ["from cyrene.core.plugin import PluginPack"]
    plugin_names: list[str] = []
    exports = ["plugin_pack"]
    if include_tool:
        imports.append("from .tool import TOOL_PLUGIN")
        plugin_names.append("TOOL_PLUGIN")
        exports.append("TOOL_PLUGIN")
    if include_model:
        imports.append("from .model import MODEL_PLUGIN")
        plugin_names.append("MODEL_PLUGIN")
        exports.append("MODEL_PLUGIN")
    if include_context:
        imports.append("from .context import setup_context")
        exports.append("setup_context")
    if include_application:
        imports.append("from .application import setup_application")
        exports.append("setup_application")
    metadata_lines = [
        '"i18n": {',
        f'    "en": {{"name": {name!r}, "description": {description!r}}},',
        f'    "zh": {{"name": {name!r}, "description": {description!r}}},',
        "},",
    ]
    if include_ui:
        imports[0] = "from cyrene.core.plugin import ExtensionContribution, PluginPack"
        imports.append(
            "from cyrene.plugins import WORKBENCH_SURFACE, WorkbenchSurfaceContribution, WorkbenchSurfaceRenderer"
        )
        metadata_lines.extend([
            '"frontend_views": ({',
            f'    "id": "main", "entry": "ui/index.html", "title": {name!r},',
            f'    "i18n": {{"en": {{"title": {name!r}}}, "zh": {{"title": {name!r}}}}},',
            "},),",
            '"project_tools": ({',
            f'    "id": "main", "view": "main", "title": {name!r},',
            '    "subtitle": "Plugin view", "icon_text": "◇",',
            f'    "i18n": {{"en": {{"title": {name!r}, "subtitle": "Plugin view"}}, "zh": {{"title": {name!r}, "subtitle": "插件视图"}}}},',
            "},),",
        ])
    setup = "setup_context" if include_context else "None"
    application_setup = "setup_application" if include_application else "None"
    plugins = ", ".join(plugin_names)
    if len(plugin_names) == 1:
        plugins += ","
    contributions = (
        "(ExtensionContribution(WORKBENCH_SURFACE, WorkbenchSurfaceContribution(\n"
        "        id=\"main\",\n"
        "        title=" + repr(name) + ",\n"
        "        renderer=WorkbenchSurfaceRenderer(\"plugin_view\", \"main\"),\n"
        "        resource_kinds=(\"file\", \"directory\",),\n"
        "        preferred_side=\"right\",\n"
        "    )),)"
        if include_ui
        else "()"
    )
    return f'''"""PluginPack generated by Cyrene."""

{chr(10).join(imports)}


plugin_pack = PluginPack(
    id={pack_id!r},
    description={description!r},
    plugins=({plugins}),
    setup={setup},
    application_setup={application_setup},
    contributions={contributions},
    metadata={{
        {chr(10).join(metadata_lines).replace(chr(10), chr(10) + "        ")}
    }},
)

__all__ = {exports!r}
'''


def _application_source(pack_id: str, *, include_ui: bool) -> str:
    frontend_registration = (
        '    context.provide_frontend_method("ping", ping)\n'
        if include_ui
        else ""
    )
    return f'''"""Application contribution for the PluginPack."""

from cyrene.plugins.context import PluginApplicationContext


async def ping(arguments, request_context):
    return {{"ok": True, "echo": arguments, "project_id": request_context["project_id"]}}


async def startup() -> None:
    pass


async def shutdown() -> None:
    pass


def setup_application(context: PluginApplicationContext) -> None:
    # Keep setup synchronous; register async initialization with on_startup.
    @context.router.get({f'/{pack_id}/status'!r})
    async def status():
        return {{"ok": True}}

    context.provide({f'{pack_id}.starter_service'!r}, {{"ready": True}})
    context.on_startup(startup)
    context.on_shutdown(shutdown)
{frontend_registration.rstrip()}
'''


def _ui_source(name: str) -> str:
    title = html.escape(name, quote=True)
    return f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{title}</title>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui,sans-serif; }}
    body {{ margin:0; padding:24px; color:CanvasText; background:transparent; }}
    main {{ padding:20px; border:1px solid color-mix(in srgb,CanvasText 16%,transparent); border-radius:16px; }}
    button {{ font:inherit; padding:8px 14px; }} pre {{ white-space:pre-wrap; }}
  </style>
</head>
<body>
  <main><h1>{title}</h1><label>Message <input id="message"></label> <button id="ping">Test backend</button><pre id="output">Ready</pre></main>
  <script>
    const input = document.querySelector('#message');
    input.addEventListener('input', () => {{
      parent.postMessage({{source:'cyrene-plugin',type:'state',state:{{message:input.value}}}}, '*');
    }});
    const pending = new Map();
    function call(method,args) {{
      const requestId = crypto.randomUUID();
      parent.postMessage({{source:'cyrene-plugin',type:'call',requestId,method,args}}, '*');
      return new Promise((resolve,reject) => pending.set(requestId,{{resolve,reject}}));
    }}
    addEventListener('message', event => {{
      const message = event.data || {{}};
      if (event.source !== parent || message.source !== 'cyrene-host') return;
      if (message.type === 'init') {{
        window.pluginContext = message.context;
        input.value = message.context.state?.message ?? '';
        return;
      }}
      if (message.type !== 'response') return;
      const request = pending.get(message.requestId); if (!request) return;
      pending.delete(message.requestId);
      message.ok ? request.resolve(message.result) : request.reject(new Error(message.error));
    }});
    document.querySelector('#ping').addEventListener('click', async () => {{
      try {{ document.querySelector('#output').textContent = JSON.stringify(await call('ping',{{from:'ui',message:input.value}}),null,2); }}
      catch (error) {{ document.querySelector('#output').textContent = String(error); }}
    }});
  </script>
</body>
</html>
'''


async def authoring_guide(_arguments: dict[str, Any], _context: PluginContext) -> str:
    return _json({
        "ok": True,
        "protocol": "PluginPack",
        "guide": (
            AUTHORING_GUIDE_ZH
            if plugin_language(_context) == "zh"
            else AUTHORING_GUIDE
        ),
    })


async def scaffold(arguments: dict[str, Any], context: PluginContext) -> str:
    target = resolve_workspace_path(str(arguments.get("path") or ""), context)
    plugin_type = str(arguments.get("plugin_type") or "").strip()
    if plugin_type not in SCAFFOLD_TYPES:
        return _json({"ok": False, "error": plugin_localized(
            context,
            "plugin_type must be one of: {values}",
            "plugin_type 必须是以下值之一：{values}",
            values=", ".join(SCAFFOLD_TYPES),
        )})
    inline_view = arguments.get("chat_inline_view") is True
    if inline_view and plugin_type not in {"ui_plugin", "full_pack"}:
        return _json({"ok": False, "error": plugin_localized(
            context, "chat_inline_view requires ui_plugin or full_pack.",
            "chat_inline_view 仅适用于 ui_plugin 或 full_pack。",
        )})
    pack_id = str(arguments.get("pack_id") or "").strip()
    name = str(arguments.get("name") or pack_id).strip()
    description = str(arguments.get("description") or name).strip()
    if not pack_id or not name:
        return _json({"ok": False, "error": plugin_localized(
            context,
            "pack_id and name are required.",
            "必须提供 pack_id 和 name。",
        )})
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", pack_id):
        return _json({"ok": False, "error": plugin_localized(
            context,
            "pack_id contains unsupported characters.",
            "pack_id 包含不支持的字符。",
        )})
    tool_name = str(arguments.get("plugin_name") or _component_identifier(pack_id, "Tool")).strip()
    model_name = str(arguments.get("model_plugin_name") or _component_identifier(pack_id, "Model")).strip()
    provider_id = str(arguments.get("provider_id") or pack_id).strip().lower()
    for label, value in (("plugin_name", tool_name), ("model_plugin_name", model_name)):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
            return _json({"ok": False, "error": plugin_localized(
                context,
                "{label} contains unsupported characters.",
                "{label} 包含不支持的字符。",
                label=label,
            )})
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,127}", provider_id):
        return _json({"ok": False, "error": plugin_localized(
            context,
            "provider_id contains unsupported characters.",
            "provider_id 包含不支持的字符。",
        )})

    if plugin_type == "standalone_tool":
        if target.suffix != ".py":
            return _json({"ok": False, "error": plugin_localized(
                context,
                "A standalone_tool path must end in .py.",
                "standalone_tool 路径必须以 .py 结尾。",
            )})
        if target.exists():
            return _json({"ok": False, "error": plugin_localized(context, "The scaffold target must be new.", "脚手架目标必须是新文件。")})
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_tool_source(tool_name, name, description, standalone=True), encoding="utf-8")
        validation = _localized_validation(validate_standalone_plugin(target), context)
        return _json({
            "ok": validation["ok"], "plugin_type": plugin_type,
            "path": str(target), "files": [target.name], "validation": validation,
        })

    root = target
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        return _json({"ok": False, "error": plugin_localized(context, "The scaffold target must be new or empty.", "脚手架目标必须是新目录或空目录。")})
    flags = {
        "tool_pack": (True, False, False, False, False),
        "model_plugin": (False, True, False, False, False),
        "context_plugin": (False, False, True, False, False),
        "application_plugin": (False, False, False, True, False),
        "ui_plugin": (inline_view, False, False, True, True),
        "full_pack": (True, True, True, True, True),
    }
    include_tool, include_model, include_context, include_application, include_ui = flags[plugin_type]
    root.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {
        "__init__.py": _initializer_source(
            pack_id, name, description,
            include_tool=include_tool,
            include_model=include_model,
            include_context=include_context,
            include_application=include_application,
            include_ui=include_ui,
        ),
    }
    if include_tool:
        files["tool.py"] = _tool_source(tool_name, name, description, standalone=False, inline_view=inline_view)
    if include_model:
        files["model.py"] = _model_source(model_name, provider_id, name, description)
    if include_context:
        files["context.py"] = _context_source(pack_id, name)
    if include_application:
        files["application.py"] = _application_source(pack_id, include_ui=include_ui)
    if include_ui:
        files["ui/index.html"] = _ui_source(name)
    for relative, content in files.items():
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")
    validation = _localized_validation(validate_pack_directory(root), context)
    return _json({
        "ok": validation["ok"], "plugin_type": plugin_type,
        "path": str(root), "files": list(files), "validation": validation,
    })


async def validate(arguments: dict[str, Any], context: PluginContext) -> str:
    source = resolve_workspace_path(str(arguments.get("path") or ""), context)
    return _json(_localized_validation(validate_plugin_source(source), context))


def _pack_status(host: Any, pack_id: str) -> dict[str, Any]:
    pack = next(p for p in host.registry.list_packs() if p.id == pack_id)
    return pack_status(host.registry, pack, host)


def _plugin_status(host: Any, registered: Any) -> dict[str, Any]:
    return plugin_status(host.registry, registered, host)


def _failed_sources(host: Any) -> list[dict[str, Any]]:
    """Only expose failed top-level plugin entries as deletion targets."""
    root = Path(host.plugin_directory).resolve()
    entries = []
    for failure in getattr(host, "load_failures", ()):
        path = Path(failure.path).resolve()
        if (path.parent != root or path.name.startswith((".", "_"))
                or not (path.is_dir() or (path.is_file() and path.suffix == ".py"))):
            continue
        entries.append({"kind": "source", "id": path.name, "source": str(path),
                        "loaded": False, "error": failure.error})
    return entries


async def install(arguments: dict[str, Any], context: PluginContext) -> str:
    from cyrene.plugins.installation import install_source

    source = resolve_workspace_path(str(arguments.get("path") or ""), context)
    result = await install_source(application_plugin_scope(), source)
    result = _localized_validation(result, context)
    messages = {
        "The Plugin application host is unavailable.": "Plugin 应用宿主当前不可用。",
        "Plugin source already exists; edit or delete it instead.": "插件源码已存在；请改用编辑或删除。",
    }
    if result.get("error") in messages:
        result["error"] = plugin_localized(context, result["error"], messages[result["error"]])
    return _json(result)


async def update_plugin(arguments: dict[str, Any], context: PluginContext) -> str:
    from zipfile import BadZipFile
    from cyrene.plugins.update import update_source

    try:
        source = resolve_workspace_path(str(arguments.get("path") or ""), context)
        result = await update_source(application_plugin_scope(), source, str(arguments.get("id") or ""))
    except (ValueError, OSError, BadZipFile) as exc:
        result = {"ok": False, "error": str(exc)}
    return _json(_localized_validation(result, context))


async def reload_plugins(_arguments: dict[str, Any], _context: PluginContext) -> str:
    host = application_plugin_scope()
    if host is None:
        return _json({"ok": False, "error": plugin_localized(
            _context,
            "The Plugin application host is unavailable.",
            "Plugin 应用宿主当前不可用。",
        )})
    _seed, failures = await host.reload_user_plugins()
    return _json({
        "ok": not failures,
        "failures": [{
            "path": str(item.path),
            "error": plugin_localized(
                _context,
                "Plugin source failed to load: {detail}",
                "Plugin 源码加载失败：{detail}",
                detail=item.error,
            ),
        } for item in failures],
        "restart_required_packs": list(host.restart_required_packs),
    })


async def manage_plugins(arguments: dict[str, Any], context: PluginContext) -> str:
    """Manage the installed state without introducing update/rollback semantics."""


    host = application_plugin_scope()
    if host is None:
        return _json({"ok": False, "error": plugin_localized(
            context, "Plugin application host is unavailable.", "插件应用宿主当前不可用。"
        )})
    action = str(arguments.get("action") or "list").strip().lower()
    kind = str(arguments.get("kind") or "").strip().lower()
    identity = str(arguments.get("id") or "").strip()
    registry = host.registry
    if action == "list":
        packs = [{
            "kind": "pack",
            "id": pack.id,
            "description": pack.description,
            **_pack_status(host, pack.id),
            "locked": registry.pack_locked(pack.id),
            "source": registry.pack_source(pack.id),
            "plugins": [plugin.canonical_name for plugin in pack.plugins],
        } for pack in registry.list_packs()]
        plugins = [{
            "kind": "plugin",
            "id": item.plugin.canonical_name,
            "name": item.plugin.name,
            "plugin_kind": item.plugin.kind,
            "pack_id": item.pack_id or "",
            **_plugin_status(host, item),
            "locked": registry.plugin_locked(item.plugin.name),
            "source": item.source,
        } for item in registry.list_plugins()]
        return _json({"ok": True, "packs": packs, "plugins": plugins, "failed_sources": _failed_sources(host),
                      "load_failures": [{"path": str(item.path), "error": item.error}
                                        for item in getattr(host, "load_failures", ())]})
    if action not in {"enable", "disable", "delete"}:
        return _json({"ok": False, "error": "action must be list, enable, disable, or delete"})
    if kind not in {"pack", "plugin", "source"} or not identity:
        return _json({"ok": False, "error": "kind and id are required"})
    if action in {"enable", "disable"}:
        if kind == "source":
            return _json({"ok": False, "error": "Repair failed source with PluginSourceManager, then PluginReload before enabling it."})
        enabled = action == "enable"
        try:
            if kind == "pack":
                plugin_updates, pack_updates = {}, {identity: enabled}
            else:
                match = next(
                    (
                        item for item in registry.list_plugins()
                        if item.plugin.canonical_name == identity or item.plugin.name == identity
                    ),
                    None,
                )
                if match is None:
                    raise ValueError("Plugin not found")
                plugin_updates, pack_updates = {match.plugin.name: enabled}, {}
            await update_activation(registry, host, plugins=plugin_updates,
                                    packs=pack_updates, actor="agent")
        except Exception as exc:
            return _json({"ok": False, "error": str(exc)})
        return _json({"ok": True, "action": action, "kind": kind, "id": identity,
                      **(_pack_status(host, identity) if kind == "pack" else _plugin_status(host, match))})

    plugin_root = Path(host.plugin_directory).resolve()
    if kind == "source":
        failed = next((item for item in _failed_sources(host) if item["id"] == identity), None)
        if failed is None:
            return _json({"ok": False, "error": "Not a failed installed source; use an id from PluginManager.failed_sources."})
        source_path = Path(failed["source"])
    elif kind == "pack":
        try:
            source = registry.pack_source(identity)
        except Exception as exc:
            return _json({"ok": False, "error": str(exc)})
        source_path = Path(source).resolve() if source != "core" else Path()
        if source == "core" or source_path.parent != plugin_root:
            return _json({"ok": False, "error": "PluginPack is not a managed installed pack"})
    else:
        match = next(
            (
                item for item in registry.list_plugins()
                if item.plugin.canonical_name == identity or item.plugin.name == identity
            ),
            None,
        )
        if match is None:
            return _json({"ok": False, "error": "Plugin not found"})
        if match.pack_id is not None:
            return _json({
                "ok": False,
                "error": "This Plugin belongs to a PluginPack; delete the pack instead.",
                "pack_id": match.pack_id,
            })
        source_path = Path(match.source).resolve() if match.source != "core" else Path()
        if match.source == "core" or source_path.parent != plugin_root:
            return _json({"ok": False, "error": "Plugin is not a managed installed Plugin"})
    try:
        _seed, failures = await delete_source(host, source_path)
    except Exception as exc:
        return _json({"ok": False, "error": str(exc)})
    return _json({
        "ok": not source_path.exists(),
        "action": "delete",
        "kind": kind,
        "id": identity,
        "restart_required": source_path.name in host.restart_required_packs,
        "other_failures": [{"path": str(item.path), "error": item.error} for item in failures],
    })


_EDITABLE_SUFFIXES = frozenset({
    ".py", ".json", ".html", ".css", ".js", ".jsx", ".mjs", ".md", ".txt", ".svg",
})
_SYSTEM_HOOK_CONFIRMATION_TTL_SECONDS = 600
_PENDING_SYSTEM_HOOK_CONFIRMATIONS: dict[str, tuple[str, float]] = {}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stable_digest(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    ).encode("utf-8")
    return _sha256(encoded)


def _issue_system_hook_confirmation(value: Any) -> str:
    now = time.monotonic()
    for token, (_digest, expires_at) in tuple(
        _PENDING_SYSTEM_HOOK_CONFIRMATIONS.items()
    ):
        if expires_at <= now:
            _PENDING_SYSTEM_HOOK_CONFIRMATIONS.pop(token, None)
    token = secrets.token_urlsafe(24)
    _PENDING_SYSTEM_HOOK_CONFIRMATIONS[token] = (
        _stable_digest(value),
        now + _SYSTEM_HOOK_CONFIRMATION_TTL_SECONDS,
    )
    return token


def _consume_system_hook_confirmation(token: Any, value: Any) -> bool:
    normalized = str(token or "").strip()
    pending = _PENDING_SYSTEM_HOOK_CONFIRMATIONS.pop(normalized, None)
    if pending is None:
        return False
    digest, expires_at = pending
    return expires_at > time.monotonic() and secrets.compare_digest(
        digest,
        _stable_digest(value),
    )


def _core_source_root() -> Path:
    from cyrene.core.plugin import core_impl

    source = Path(getattr(core_impl, "__file__", None) or "").resolve()
    if not source.is_file() or source.suffix != ".py":
        raise RuntimeError("Editable core Plugin sources are unavailable in this installation")
    return source.parent


def _source_target(raw_path: Any) -> tuple[Path, Path, str, bool]:
    value = str(raw_path or "").strip().replace("\\", "/")
    if not value:
        raise ValueError("path is required")
    host = application_plugin_scope()
    if host is None:
        raise RuntimeError("Plugin application host is unavailable")
    is_core = value.startswith("@core/")
    if is_core:
        root = _core_source_root()
        relative = value.removeprefix("@core/")
        system = True
    else:
        root = Path(host.plugin_directory).resolve()
        relative = value
        manifest = root / ".upstream-hashes.json"
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            seeded = payload.get("files") if isinstance(payload, dict) else {}
        except (OSError, UnicodeError, json.JSONDecodeError):
            seeded = {}
        parts = Path(relative).parts
        top = parts[0] if parts else ""
        system = isinstance(seeded, dict) and any(
            str(item).replace("\\", "/").split("/", 1)[0] == top
            for item in seeded
        )
    target = (root / relative).resolve()
    if target == root or root not in target.parents:
        raise ValueError("path must stay inside the selected Plugin source root")
    if target.suffix.lower() not in _EDITABLE_SUFFIXES:
        raise ValueError("file type is not editable through PluginSourceManager")
    relative_public = target.relative_to(root).as_posix()
    return root, target, f"@core/{relative_public}" if is_core else relative_public, system


def _confirmation_required(
    context: PluginContext,
    *,
    target: str,
    kind: str,
    preview: Any = None,
    confirmation_token: str = "",
) -> str:
    return _json({
        "ok": False,
        "code": "user_confirmation_required",
        "requires_user_review": True,
        "target": target,
        "target_kind": kind,
        "preview": preview,
        "confirmation_token": confirmation_token,
        "error": plugin_localized(
            context,
            "This system-level change requires the user to review the exact diff and confirm it.",
            "这是系统级修改，必须先由用户审核具体差异并明确确认。",
        ),
    })


async def manage_plugin_source(arguments: dict[str, Any], context: PluginContext) -> str:
    """Read or precisely mutate editable Plugin source under central review."""

    action = str(arguments.get("action") or "list").strip().lower()
    host = application_plugin_scope()
    if host is None:
        return _json({"ok": False, "error": plugin_localized(
            context, "Plugin application host is unavailable.", "Plugin 应用宿主当前不可用。"
        )})
    if action == "list":
        user_root = Path(host.plugin_directory).resolve()
        try:
            core_root = _core_source_root()
        except RuntimeError:
            core_root = None
        items: list[dict[str, Any]] = []
        for root, prefix in ((user_root, ""), (core_root, "@core/")):
            if root is None or not root.is_dir():
                continue
            for candidate in sorted(root.rglob("*")):
                if len(items) >= 1000:
                    break
                if not candidate.is_file() or candidate.suffix.lower() not in _EDITABLE_SUFFIXES or "__pycache__" in candidate.parts:
                    continue
                _, _, public_path, system = _source_target(prefix + candidate.relative_to(root).as_posix())
                items.append({
                    "path": public_path,
                    "system": system,
                    "size": candidate.stat().st_size,
                    "sha256": _sha256(candidate.read_bytes()),
                })
        return _json({"ok": True, "count": len(items), "items": items})
    try:
        _root, target, public_path, system = _source_target(arguments.get("path"))
    except (TypeError, ValueError, RuntimeError) as exc:
        return _json({"ok": False, "error": str(exc)})
    if action == "read":
        if not target.is_file():
            return _json({"ok": False, "code": "plugin_source_not_found", "path": public_path})
        data = target.read_bytes()
        return _json({
            "ok": True, "path": public_path, "system": system,
            "sha256": _sha256(data), "content": data.decode("utf-8"),
        })
    if action not in {"write", "delete"}:
        return _json({"ok": False, "error": "action must be list, read, write, or delete"})
    existing = target.read_bytes() if target.is_file() else None
    expected = str(arguments.get("expected_sha256") or "").strip()
    if existing is not None and (not expected or expected != _sha256(existing)):
        return _json({
            "ok": False, "code": "source_revision_mismatch", "path": public_path,
            "current_sha256": _sha256(existing),
            "error": plugin_localized(
                context,
                "Read the current file and submit its exact sha256 before modifying it.",
                "修改前必须先读取当前文件，并提交完全匹配的 sha256。",
            ),
        })
    if system and arguments.get("user_confirmed") is not True and not run_has_full_access(run_context_data(context)):
        proposed = "" if action == "delete" else str(arguments.get("content") or "")
        current_text = existing.decode("utf-8", errors="replace") if existing is not None else ""
        diff = "".join(difflib.unified_diff(
            current_text.splitlines(keepends=True),
            proposed.splitlines(keepends=True),
            fromfile=f"a/{public_path}",
            tofile=f"b/{public_path}",
        ))
        return _confirmation_required(
            context,
            target=public_path,
            kind="system_plugin_source",
            preview={
                "action": action,
                "current_sha256": _sha256(existing) if existing is not None else "",
                "proposed_sha256": _sha256(proposed.encode("utf-8")),
                "diff": diff[:20000],
                "diff_truncated": len(diff) > 20000,
            },
        )
    if action == "delete":
        if existing is None:
            return _json({"ok": False, "code": "plugin_source_not_found", "path": public_path})
        target.unlink()
    else:
        content = arguments.get("content")
        if not isinstance(content, str):
            return _json({"ok": False, "error": "content must be a string"})
        if len(content.encode("utf-8")) > 2 * 1024 * 1024:
            return _json({"ok": False, "error": "content exceeds 2 MB"})
        if target.suffix.lower() == ".py":
            try:
                ast.parse(content, filename=str(target))
            except SyntaxError as exc:
                return _json({"ok": False, "code": "python_syntax_invalid", "error": str(exc)})
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    failures: list[dict[str, str]] = []
    restart_required = system and public_path.startswith("@core/")
    if not restart_required:
        _seed, loaded_failures = await host.reload_user_plugins()
        failures = [{"path": str(item.path), "error": item.error} for item in loaded_failures]
        from cyrene.plugins.maintenance import source_health
        restart_required = source_health(host, public_path.split("/", 1)[0])["restart_required"]
    return _json({
        "ok": not failures,
        "action": action,
        "path": public_path,
        "system": system,
        "sha256": _sha256(target.read_bytes()) if target.is_file() else "",
        "restart_required": restart_required,
        "failures": failures,
    })


async def manage_hooks(arguments: dict[str, Any], context: PluginContext) -> str:
    """Manage user Hooks and reviewed system-Hook overrides."""

    from cyrene.plugins.builtin.cyrene_cli.hooks import CliHookService, public_hook
    from cyrene.workbench.core_adapter.hook_listing import runtime_hook_listing, update_runtime_hook

    action = str(arguments.get("action") or "list").strip().lower()
    scope = str(arguments.get("scope") or "user").strip().lower()
    if scope not in {"user", "system", "all"}:
        return _json({"ok": False, "error": "scope must be user, system, or all"})
    host = application_plugin_scope()
    if host is None:
        return _json({"ok": False, "error": "Plugin application host is unavailable"})
    service = context.services.get("cli")
    user_hooks = getattr(service, "hooks", None) or CliHookService()
    if action == "list":
        result: dict[str, Any] = {"ok": True}
        if scope in {"user", "all"}:
            listing = service.hook_listing() if callable(
                getattr(service, "hook_listing", None)
            ) else {}
            result["user_hooks"] = listing.get("hooks") or [
                public_hook(item) for item in user_hooks.list()
            ]
            result["proposals"] = list(listing.get("proposals") or [])
            result["configuration_results"] = dict(
                listing.get("configuration_results") or {}
            )
        if scope in {"system", "all"}:
            result["system_hooks"] = runtime_hook_listing(host.db_path)
        return _json(result)
    mutation = arguments.get("hook", {})
    if not isinstance(mutation, dict):
        return _json({"ok": False, "error": "hook must be an object"})
    hook_id = str(arguments.get("hook_id") or mutation.get("id") or "").strip()
    if scope == "system":
        if action not in {"update", "disable"}:
            return _json({"ok": False, "error": "system Hooks support update or disable"})
        current_event = str(arguments.get("event") or "").strip()
        current_plugin_id = str(arguments.get("plugin_id") or "").strip()
        matches = [
            item for item in runtime_hook_listing(host.db_path)
            if item["id"] == hook_id
            and (not current_event or item["event"] == current_event)
            and (not current_plugin_id or item["plugin_id"] == current_plugin_id)
        ]
        if len(matches) != 1:
            return _json({"ok": False, "code": "system_hook_not_found_or_ambiguous"})
        current = matches[0]
        payload = {
            **dict(mutation),
            "event": current["event"],
            "plugin_id": current["plugin_id"],
            "enabled": False if action == "disable" else mutation.get("enabled", current["enabled"]),
            "acknowledge_risk": True,
        }
        proposed = dict(current)
        for key in (
            "enabled", "root_only", "matcher", "failure_policy", "config",
            "created_at", "action",
        ):
            if key in payload:
                proposed[key] = payload[key]
        proposed["id"] = str(payload.get("new_hook_id", current["id"]))
        proposed["event"] = str(payload.get("new_event", current["event"]))
        proposed["plugin_id"] = str(
            payload.get("new_plugin_id", current["plugin_id"])
        )
        confirmation_value = {
            "target": {
                "id": current["id"],
                "event": current["event"],
                "plugin_id": current["plugin_id"],
            },
            "action": action,
            "current": current,
            "proposed": proposed,
            "payload": payload,
        }
        full_access = run_has_full_access(run_context_data(context))
        if not full_access and arguments.get("user_confirmed") is not True:
            current_text = json.dumps(current, ensure_ascii=False, indent=2, sort_keys=True)
            proposed_text = json.dumps(proposed, ensure_ascii=False, indent=2, sort_keys=True)
            diff = "".join(difflib.unified_diff(
                current_text.splitlines(keepends=True),
                proposed_text.splitlines(keepends=True),
                fromfile="current-system-hook.json",
                tofile="proposed-system-hook.json",
            ))
            token = _issue_system_hook_confirmation(confirmation_value)
            return _confirmation_required(
                context,
                target=hook_id,
                kind="system_hook",
                preview={
                    "action": action,
                    "current": current,
                    "proposed": proposed,
                    "diff": diff,
                },
                confirmation_token=token,
            )
        if not full_access and not _consume_system_hook_confirmation(
            arguments.get("confirmation_token"),
            confirmation_value,
        ):
            return _json({
                "ok": False,
                "code": "system_hook_confirmation_invalid",
                "error": plugin_localized(
                    context,
                    "The confirmation is missing, expired, or does not match this exact change.",
                    "确认令牌缺失、已过期，或与本次具体修改不一致。",
                ),
            })
        return _json(update_runtime_hook(host.db_path, hook_id, payload))
    if scope != "user":
        return _json({"ok": False, "error": "mutations require scope=user or scope=system"})
    if action in {"approve_proposal", "reject_proposal"}:
        if not callable(getattr(service, "decide_hook_proposal", None)):
            return _json({"ok": False, "error": "CLI Hook proposal service is unavailable"})
        proposal_id = str(arguments.get("proposal_id") or "").strip()
        if not proposal_id:
            return _json({"ok": False, "error": "proposal_id is required"})
        return _json(service.decide_hook_proposal(
            proposal_id,
            action == "approve_proposal",
        ))
    if action == "generate":
        if not callable(getattr(service, "request_hook_generation", None)):
            return _json({"ok": False, "error": "Hook generation service is unavailable"})
        return _json(service.request_hook_generation(mutation))
    if action == "regenerate":
        if not hook_id or not callable(getattr(service, "retry_hook_generation", None)):
            return _json({"ok": False, "error": "Hook regeneration service is unavailable"})
        return _json(service.retry_hook_generation(hook_id, mutation))
    if action == "create":
        if not mutation:
            return _json({"ok": False, "error": "hook is required for create"})
        if callable(getattr(service, "save_hook", None)):
            return _json(service.save_hook(mutation))
        return _json({"ok": True, "hook": public_hook(user_hooks.save(mutation, actor="agent"))})
    if action == "update":
        if not mutation:
            return _json({"ok": False, "error": "hook is required for update"})
        if not hook_id or user_hooks.get(hook_id) is None:
            return _json({"ok": False, "code": "user_hook_not_found"})
        existing = user_hooks.get(hook_id) or {}
        if existing.get("configured_by_agent") is True and (
            set(mutation) - {"timeout_seconds", "priority"}
        ):
            unsupported = set(mutation) - {
                "name", "event", "action_instruction", "description",
                "timeout_seconds", "priority",
            }
            if unsupported:
                return _json({
                    "ok": False,
                    "error": "Agent-generated Hooks must change behavior through action_instruction",
                    "unsupported": sorted(unsupported),
                })
            if not callable(getattr(service, "retry_hook_generation", None)):
                return _json({"ok": False, "error": "Hook regeneration service is unavailable"})
            return _json(service.retry_hook_generation(hook_id, mutation))
        if callable(getattr(service, "save_hook", None)):
            return _json(service.save_hook(mutation, hook_id=hook_id))
        return _json({"ok": True, "hook": public_hook(user_hooks.save({**mutation, "id": hook_id}, actor="agent"))})
    if action in {"enable", "disable"}:
        if not hook_id or user_hooks.get(hook_id) is None:
            return _json({"ok": False, "code": "user_hook_not_found"})
        enabled = action == "enable"
        if callable(getattr(service, "set_hook_enabled", None)):
            return _json(service.set_hook_enabled(hook_id, enabled))
        return _json({"ok": True, "hook": public_hook(
            user_hooks.set_enabled(hook_id, enabled, actor="agent")
        )})
    if action == "test":
        if not hook_id or not callable(getattr(service, "test_hook", None)):
            return _json({"ok": False, "error": "Hook test service is unavailable"})
        return _json(await service.test_hook(hook_id, mutation))
    if action == "delete":
        if callable(getattr(service, "delete_hook", None)):
            return _json(service.delete_hook(hook_id))
        return _json({"ok": user_hooks.delete(hook_id, actor="agent")})
    return _json({"ok": False, "error": "unsupported user Hook action"})


__all__ = [
    "AUTHORING_GUIDE",
    "AUTHORING_GUIDE_ZH",
    "SCAFFOLD_TYPES",
    "authoring_guide",
    "install",
    "manage_hooks",
    "manage_plugins",
    "manage_plugin_source",
    "reload_plugins",
    "scaffold",
    "validate",
    "validate_pack_directory",
    "validate_plugin_source",
    "validate_standalone_plugin",
]
