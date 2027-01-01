"""Topic-focused authoring guides for PluginPack."""

from __future__ import annotations

from .scaffold_templates import EXTRA_SCAFFOLD_TYPES, SCAFFOLD_UI_SLOTS, build_extra_scaffold_files

_WIDGET_SLOTS = ", ".join(f"`{slot}`" for slot in SCAFFOLD_UI_SLOTS)

GUIDE_TOPICS = (
    "overview", "overlay_widget", "ui_slots", "runtime_observer", "notifications",
    "audio", "plugin_view_v2", "themes_settings", "topbar_islands",
)

_SETTINGS_EXAMPLE = """from cyrene.platform import settings_store
from cyrene.platform.settings_service import PluginSettingsContribution, plugin_setting_spec

SETTINGS_TAB_ID = f"plugin:{PACK_ID}/preferences"

context.provide(
    f"{PACK_ID}.settings",
    PluginSettingsContribution(
        specs=(
            plugin_setting_spec(
                f"{PACK_ID}_enabled", "boolean", True,
                namespace="runtime", tab=SETTINGS_TAB_ID,
                ui={"label": "Enabled", "i18n": {"zh": {"label": "启用"}}},
            ),
            plugin_setting_spec(
                f"{PACK_ID}_threshold", "integer", 5,
                namespace="runtime", tab=SETTINGS_TAB_ID,
                minimum=1, maximum=100,
                ui={"widget": "slider", "label": "Threshold", "i18n": {"zh": {"label": "阈值"}}},
            ),
        ),
    ),
)

"""

_TOPICS_EN: dict[str, str] = {
    "overlay_widget": """# Floating Overlay Widget / Desktop Pet Guide (`WORKBENCH_UI_SLOT` + `shell.overlay`)

Use `PluginScaffold(plugin_type="overlay_widget")` whenever building a floating corner widget,
mascot/pet, live progress bubble, or draggable HUD inside Cyrene.

## Architecture
- Register `ExtensionContribution(WORKBENCH_UI_SLOT, WorkbenchUiSlotContribution(id="overlay", entry="ui/slots.mjs", slots=("shell.overlay",)))` in `PluginPack.contributions`.
- Never stuff a floating mascot/pet solely into a 36px `topbar_islands` pill when it should float over the workspace.
- You may optionally declare a lightweight `topbar_islands` entry as a zero-trust fallback before the user grants `ui_slots` trust.
- Because `ui_slots` is an advanced permission, calling `PluginInstall` (with default `grant_permissions=True`) automatically shows an inline elevation card right inside the chat so the user can approve and enable **Custom UI Components** with one click (no Settings detour, no restart needed). For an already-installed pack, call `PluginManager({"action": "grant_permissions", "kind": "pack", "id": "<pack_id>"})` to pop the same inline card. Never say internal jargon like "ESM" or "ui_slots" to end users.

## Pack Assets & Persistence
- Load transparent PNG/SVG/WebP sprites from `assets/` or `ui/` via `sdk.assets.url("assets/pet.png")` (served automatically by the host).
- Persist dragged `(x, y)` coordinates, scale, and collapsed state with `sdk.storage.get("pos", default)` / `sdk.storage.set("pos", value)`.
- Use `position: fixed; inset: 0; pointer-events: none; z-index: 880` on the outer layer and `pointer-events: auto` only on the pet/bubble so clicks pass through everywhere else.
- Call `sdk.ui.useBrowserOverlayGuard(menuOpen)` if your widget opens a floating menu over an embedded Electron browser view.

## Minimal `ui/slots.mjs`
```js
export function register(sdk) {
  const { React } = sdk;
  const { useEffect, useState, useRef } = React;

  function FloatingWidget() {
    const [snap, setSnap] = useState(null);
    const [open, setOpen] = useState(false);
    const [pos, setPos] = useState(() => sdk.storage.get("pos", { right: 20, bottom: 20 }));
    const dragRef = useRef(null);

    useEffect(() => {
      sdk.rpc.call("get_snapshot", {}).then(setSnap).catch(() => {});
      return sdk.events.subscribe((ev) => {
        if (ev && ev.type === `plugin.${sdk.packId}.state` && ev.payload) setSnap(ev.payload);
      });
    }, []);

    const onPointerDown = (e) => {
      dragRef.current = { x: e.clientX, y: e.clientY, right: pos.right, bottom: pos.bottom, moved: false };
      const onMove = (m) => {
        const dx = m.clientX - dragRef.current.x;
        const dy = m.clientY - dragRef.current.y;
        if (Math.abs(dx) + Math.abs(dy) > 4) dragRef.current.moved = true;
        const next = {
          right: Math.max(8, Math.min(window.innerWidth - 80, dragRef.current.right - dx)),
          bottom: Math.max(8, Math.min(window.innerHeight - 80, dragRef.current.bottom - dy)),
        };
        setPos(next);
        sdk.storage.set("pos", next);
      };
      const onUp = () => {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        if (!dragRef.current.moved) setOpen((v) => !v);
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    };

    const running = snap?.counts?.running || 0;
    return React.createElement(
      "div",
      { style: { position: "fixed", inset: 0, pointerEvents: "none", zIndex: 880 } },
      React.createElement(
        "div",
        {
          onPointerDown,
          style: {
            position: "fixed", right: pos.right + "px", bottom: pos.bottom + "px",
            pointerEvents: "auto", cursor: "grab", userSelect: "none",
            padding: "8px 12px", borderRadius: "14px",
            background: "var(--wb-flyout-bg, #1b2230)", border: "1px solid var(--wb-line, rgba(255,255,255,0.14))",
            boxShadow: "0 10px 28px rgba(0,0,0,0.28)", color: "var(--wb-text, #eef2f8)",
          },
        },
        open ? JSON.stringify(snap?.counts || {}, null, 0) : `Running: ${running}`,
      ),
    );
  }

  return { slots: { "shell.overlay": FloatingWidget }, dispose() {} };
}
```
""",
    "ui_slots": """# Elevated Runtime ESM `<PluginSlot>` & `CyrenePluginSDK v1`

## Valid Slot Names (`WorkbenchUiSlotContribution.slots`)
- Standalone scaffold slots: """ + _WIDGET_SLOTS + """.
- Dynamic slots require a matching contribution: `page.<id>`, `settings.<id>`, `markdown.<id>`, `tool_result.<id>`.

## Frozen `CyrenePluginSDK v1` API
- `sdk.sdkVersion` (`1`), `sdk.packId`, `sdk.React`, `sdk.ReactDOM`
- `sdk.ui`: `{ Icon, PluginView, AnchoredPopoverPortal, useAnchoredPopover, useBrowserOverlayGuard }`
- `sdk.assets.url(relativePath)` — builds safe `/api/plugins/packs/<pack>/assets/<path>` URLs (images, icons, and audio `.mp3`/`.wav`/`.ogg`/`.m4a`/`.webm` ≤ 10 MB under `assets/`, `sounds/`, `audio/`, `ui/`)
- `sdk.audio`: `{ playCue(preset, opts), playAsset(relPath, opts), speak(text, opts), stop(), listCues() }` — built-in synthesized cues (`chime`, `bell`, `success`, `warning`, `error`, `urgent`, `pop`), pack audio SFX, and Cyrene Voice TTS (rate-limited, respects mute, auto-stopped on `dispose()`)
- `sdk.composer`: `{ getDraft(), setDraft(text), insertText(text), attachChip(chip), focus() }` — read/edit/insert into the active chat input box
- `sdk.storage`: `{ get(key, fallback), set(key, value), remove(key) }` — pack-namespaced persistence
- `sdk.rpc.call(method, args, projectId)` — calls `context.provide_frontend_method(method, ...)`
- `sdk.notifications`: `{ send(payload), update(id, patch), dismiss(id) }`
- `sdk.feedback`: `{ toast(msg, type, opts), confirm(opts) }`
- `sdk.nav.open(target)` — supports `chat`, `plugin_page`, `plugin_settings`, `plugin_view`, `external_url`
- `sdk.events.subscribe(fn)` — receives safe host events + `plugin.<pack>.*` push events (auto-disposed)
- `sdk.theme`: `{ getSnapshot(), subscribe(fn) }`
- `sdk.i18n`: `{ t(key, params, fallback), getLang() }`
- `sdk.getContext()` — `{ activePage, theme, language }`

## Lifecycle & Safety
- Module exports `export function register(sdk)` returning `{ slots: { "<slot>": Component }, dispose() {} }`.
- Requires user approval for **Custom UI Components** (`ui_slots`): triggered automatically via an inline chat elevation card on `PluginInstall`, or on demand via `PluginManager(action="grant_permissions", kind="pack", id="<pack_id>")` (also manageable in Settings -> Plugins). Never mention "ESM" or "ui_slots" to end users.
- Each slot is wrapped in `PluginSlotErrorBoundary`, calls `dispose()` automatically on disable/reload/untrust, and pauses in Safe Mode (`?safe_mode=1`).
""",
    "runtime_observer": """# Read-Only Runtime Observation & Push Events (`context.runtime`)

Never reverse-engineer `chat_runs.py`, `session.py`, or SQLite tables via Bash.
Every `PluginApplicationContext` exposes `context.runtime` (`PluginRuntimeObserver`):

## Methods
- `context.runtime.get_active_snapshot(limit=10, project_id="", include_idle=True)` -> dict:
  `{"ok": True, "now_ms": int, "counts": {"live": int, "running": int, "awaiting_user": int, "total_sessions": int}, "approvals": [...], "sessions": [...]}`
  Each session contains: `id`, `project_id`, `title`, `kind`, `status`, `running`, `phase` (`queued|thinking|streaming|tool|awaiting_user|done|error|idle`), `turn`, `step`, `tool_count`, `error_count`, `elapsed_ms`, `current_tool` (`{name, target}|None`), `plan` (`{title, steps, done, total}|None`), `goal` (`{objective, status, phase, round, max_rounds}|None`), `subagents` (`[{id, role, status, task}]`), `pending_question` (`{id, kind, title, tool_name, reason, created_at}|None`), `updated_at`.
- `context.runtime.list_sessions(limit=20, project_id="", active_only=False)` -> list[dict]
- `context.runtime.get_session(chat_id)` -> dict | None
- `context.runtime.list_projects()` -> list[{id, name, description, icon, color, updated_at}]
- `context.runtime.get_workbench_summary()` -> {now_ms, project_count, running_sessions, awaiting_approvals, total_sessions}
- `context.runtime.recent_events(limit=50, event_types=None)` -> list[dict] (safe events only)
- `context.runtime.subscribe_events(callback, event_types=None)` -> `unsubscribe()` (call inside `on_startup`; auto-cleaned on pack stop/reload)
- `context.runtime.publish_plugin_event(topic, payload)` -> bool: pushes `{"type": "plugin.<pack_id>.<topic>", "pack_id": ..., "topic": ..., "payload": ...}` directly to all subscribed `PluginView` iframes and ESM `<PluginSlot>` components over SSE!

## Safe Event Types (`event_types` whitelist)
`notification`, `notification_changed`, `notification_toast`, `plugin_registry_changed`, `plugin_topbar_island_update`, `settings_changed`, `workspace_changes`, `workbench_chat_changed`, `plan`, `plan_progress`, `phase_transition`, `subagent_update`, plus `plugin.<pack_id>.*`.
""",
    "notifications": """# Unified Notification System (`context.notifications` + Extension Points)

## Sending / Upserting / Dismissing
```python
await context.notifications.send(
    title="Build #42",
    body="Running tests...",
    category=f"{PACK_ID}/deployments",  # or "system" | "mention" | "comment"
    severity="info",                    # info | success | warning | error | urgent
    dedupe_key="build-42",              # same key updates in place
    progress=0.5,                       # optional 0.0..1.0
    expires_in_seconds=3600,            # optional auto-expiry
    target={"type": "plugin_page", "packId": PACK_ID, "pageId": "hub"},
    actions=[
        {"id": "ack", "label": "Acknowledge", "kind": "rpc", "method": "ack_alert", "tone": "primary"},
        {"id": "open", "label": "Open", "kind": "navigate", "target": {"type": "chat", "chatId": cid}},
    ],
    delivery={"persist": True, "toast": True, "desktop": False, "channels": []},
    sound="success",                    # optional cue ("chime"|"bell"|"success"|"warning"|"error"|"urgent"|"pop") or pack asset "assets/ding.wav"
)
await context.notifications.update("build-42", progress=1.0, body="Done", severity="success")
await context.notifications.dismiss("build-42")
```
- Extension points (in `PluginPack.contributions`):
  - `NOTIFICATION_CATEGORY` (`NotificationCategoryContribution(id, title, icon_name, tone, order, i18n)`)
  - `NOTIFICATION_CHANNEL` (`NotificationChannelContribution(id, title, handler, is_configured, default_enabled, i18n)`)
  - `NOTIFICATION_INTERCEPTOR` (`NotificationInterceptorContribution(id, handler, priority, title, i18n)`) — elevated (`notification_interceptor` trust required); 500ms fail-open timeout; `system_critical=True` notifications can NEVER be suppressed.
""",
    "audio": """# Plugin Audio, Sound Effects & Voice (`sdk.audio`, `audio` capability, Notification Sound, `voice` service)

## 1. Notification Sound (Zero Frontend Code)
Pass `sound=` (or `delivery={"sound": ...}`) when calling `context.notifications.send(...)` or `sdk.notifications.send(...)`:
- Built-in synthesized cues (zero external files): `"chime"` (or `"default"`), `"bell"`, `"success"`, `"warning"`, `"error"`, `"urgent"`, `"pop"`.
- Pack audio asset path: e.g. `"assets/ding.wav"` or `"sounds/complete.mp3"` (`.mp3`, `.wav`, `.ogg`, `.m4a`, `.webm` up to 10 MB under `assets/`, `sounds/`, `audio/`, or `ui/`).
- Omit `sound` to stay silent.

## 2. Frontend Playback in Elevated `<PluginSlot>` (`sdk.audio`)
```js
await sdk.audio.playCue("success", { volume: 0.6 });
await sdk.audio.playAsset("sounds/meow.mp3", { volume: 0.8 });
await sdk.audio.speak("Build finished.", { volume: 0.9 }); // uses Cyrene Voice (/api/voice/tts)
sdk.audio.stop(); // also called automatically when the slot disposes
```
All calls respect user mute (`localStorage["cyrene-plugin-audio-muted"] === "1"`), per-pack throttling, and clean URL revocation.

## 3. Frontend Playback in Sandboxed `PluginView v2`
Declare `"host_capabilities": ("audio",)` in `metadata["frontend_views"]` and use `/static/app/plugin-bridge.js`:
```js
const bridge = window.CyrenePluginBridge.connect();
await bridge.audio.playCue("chime");
await bridge.audio.playAsset("assets/ding.wav", { volume: 0.7 });
await bridge.audio.speak("Task complete.");
await bridge.audio.stop();
```
(Alternatively, an iframe can play its own pack audio asset directly via `<audio src="...">` because CSP includes `media-src 'self' data: blob: https:;`.)

## 4. Backend Voice Service (TTS / STT)
If the built-in `cyrene_voice` pack is enabled, Python handlers can reuse `context.services.get("voice")`:
- `voice.status()` -> current TTS/STT readiness
- `voice.synthesize(text)` / `await voice.synthesize_api_stream_async(text)` -> WAV audio synthesis
- `voice.transcribe(audio_bytes)` / `await voice.transcribe_api_async(audio_bytes)` -> speech-to-text
Always check `voice is None` and degrade gracefully when voice is not configured.
""",
    "plugin_view_v2": """# PluginView v2 & Host Bridge (`/static/app/plugin-bridge.js`)

## `metadata["frontend_views"]` Fields
- `id`, `entry` (relative HTML path inside pack), `title`, `i18n`
- `network_origins`: explicit `https://` or loopback origins added to CSP `connect-src` (no wildcards)
- `host_capabilities`: opt-in list from:
  - `clipboard_text`: `clipboard.readText`, `clipboard.writeText`
  - `theme_tokens`: `theme.getTokens`
  - `ui_feedback`: `feedback.toast`, `feedback.confirm`
  - `notifications`: `notifications.send`, `notifications.update`, `notifications.dismiss`
  - `navigation`: `nav.openChat`, `nav.openPage`, `nav.openSettings`, `nav.openView`, `nav.openExternal`
  - `context_read`: `context.getWorkbenchState`
  - `composer_draft`: `composer.getDraft`, `composer.setDraft`, `composer.insertText`, `composer.attachChip`, `composer.focus` (helper: `bridge.composer.*`)
  - `events_subscribe`: `events.subscribe`, `events.unsubscribe`
  - `audio`: `audio.playCue`, `audio.playAsset`, `audio.speak`, `audio.stop`, `audio.listCues` (helper: `bridge.audio.*`)

## Usage in `ui/index.html`
```html
<script src="/static/app/plugin-bridge.js"></script>
<script>
  const bridge = window.CyrenePluginBridge.connect(); // auto theme sync + auto resize
  bridge.onInit((ctx) => console.log(ctx.packId, ctx.theme, ctx.tokens));
  bridge.onEvent((ev) => console.log("SSE event:", ev));
  const res = await bridge.call("my_rpc", { hello: 1 });
  await bridge.hostCall("nav.openChat", { chatId: "wbchat_xxx" });
  await bridge.notify({ title: "Done", body: "Saved", severity: "success" });
</script>
```
""",
    "themes_settings": """# Themes (`WORKBENCH_THEME`) & Dynamic Settings Pages (`WORKBENCH_SETTINGS_PAGE`)

## Theme Pack (`WORKBENCH_THEME`)
- `from cyrene.plugins import WORKBENCH_THEME, WorkbenchThemeContribution`
- Fields: `id`, `title`, `description`, `appearance="both"|"dark"|"light"`, `tokens={"dark": {...}, "light": {...}}` (safe CSS custom properties only, no `url()`/`@import`), `fonts=({"family": "...", "asset": "assets/font.woff2"},)`, `background={"dark": {"asset": "assets/bg.webp", "opacity": 0.2, "blur_px": 4}}`, `code_theme`, `preview_swatches=("#0b1220", ...)`, optional elevated `stylesheet="ui/theme.css"` (requires `theme_stylesheet` trust).

## Plugin Settings Page (`WORKBENCH_SETTINGS_PAGE`) + Native Schema Form
Pass `include_settings=True` to `PluginScaffold` to generate this wiring automatically.

1. In `__init__.py` (`PluginPack.contributions`):
```python
from cyrene.core.plugin import ExtensionContribution
from cyrene.plugins import WORKBENCH_SETTINGS_PAGE, WorkbenchSettingsPageContribution

ExtensionContribution(
    WORKBENCH_SETTINGS_PAGE,
    WorkbenchSettingsPageContribution(
        id="preferences",
        title="My Plugin",
        description="Plugin settings",
        icon_name="settings",  # or any built-in Workbench icon name
        order=50,
        i18n={"en": {"title": "My Plugin"}, "zh": {"title": "我的插件"}},
    ),
)
```
2. In `application.py` (`setup_application`):
```python
""" + _SETTINGS_EXAMPLE + """# Read persisted values anywhere in backend handlers:
enabled = bool(settings_store.get(f"{PACK_ID}_enabled", True))
# React to live changes in on_startup:
context.runtime.subscribe_events(on_settings_changed, event_types=("settings_changed",))
```
""",
    "topbar_islands": """# Topbar Plugin Islands (`metadata["topbar_islands"]`)

Best for compact 36px status pills in the topbar (NOT for full floating corner pets — use `shell.overlay` for those).
- Fields: `id`, `title`, `subtitle`, `width` (`"dot"` | `"full"`), `compact_fallback` (`"dot"` | `"menu"`), `mode` (`"ephemeral"` | `"persistent"`), `priority` (0–100), `accent`, `icon_asset` / `icon_name` / `icon_text`, `show_icon`, `dot_label`, `popover` (`{"mode": "native"}` or `{"mode": "view", "view": "<view_id>", "width": 380, "height": 420}`), `actions`, `i18n`.
- Backend updates: `context.topbar_island.update(island_id, label=..., dot_label=..., badge=..., indicator="idle"|"spinner"|"pulse"|"dot", tone="accent"|"blue"|"green"|"amber"|"red"|"purple"|"neutral", show_icon=..., popover_data=..., state=...)` and `context.topbar_island.dismiss(island_id)`.
- Verify live island state & RPC via `PluginManager(action="inspect", id="<pack_id>")` and `PluginManager(action="call_rpc", id="<pack_id>", method="...", args={})`.
""",
}

_TOPICS_ZH: dict[str, str] = {
    "overlay_widget": """# 悬浮挂件 / 桌宠开发指南（`WORKBENCH_UI_SLOT` + `shell.overlay`）

凡是“桌面悬浮挂件、桌宠、角落气泡、可拖拽实时 HUD、贴在界面上的透明小人/鱼娘”类需求，**优先使用 `PluginScaffold(plugin_type="overlay_widget")`**，不要硬塞进 36px 顶栏胶囊。

## 架构要点
- 在 `PluginPack.contributions` 中注册 `ExtensionContribution(WORKBENCH_UI_SLOT, WorkbenchUiSlotContribution(id="overlay", entry="ui/slots.mjs", slots=("shell.overlay",)))`。
- 可选同时保留一个轻量 `topbar_islands` 作为用户尚未授权 `ui_slots` 时的回退入口。
- `ui_slots` 属于高级权限：直接调用 `PluginInstall`（默认 `grant_permissions=True`）会自动在对话里弹出原生提权确认卡片，用户点一下「允许」即可直接安装、启用并即时显示，无需再去设置页手动寻找；对已安装的插件，直接调用 `PluginManager({"action": "grant_permissions", "kind": "pack", "id": "<pack_id>"})` 即可在对话内弹出提权卡片。对普通用户严禁说「ESM」「ui_slots」「插槽」等内部术语。

## 素材加载、拖拽定位与点击穿透
- 包内透明 PNG/SVG/WebP 素材放在 `assets/` 或 `ui/` 下，在 `slots.mjs` 中直接调用 `sdk.assets.url("assets/fish.png")` 加载（宿主自动提供路由与路径校验）。
- 拖拽坐标 `(right, bottom)`、尺寸档位与展开状态直接用 `sdk.storage.get("pos", default)` / `sdk.storage.set("pos", value)` 持久化（自动按插件包隔离）。
- 外层容器使用 `position: fixed; inset: 0; pointer-events: none; z-index: 880`，仅在挂件本体与气泡上设置 `pointer-events: auto`，保证其余区域完全点击穿透不遮挡交互。
- 若挂件弹出菜单可能覆盖内置 Electron 浏览器面板，调用 `sdk.ui.useBrowserOverlayGuard(menuOpen)`。
- 数据获取直接用 `context.runtime.get_active_snapshot()` + `context.runtime.publish_plugin_event("state", snap)` 推送到 `sdk.events.subscribe(...)`，不要去逆向 Cyrene 内部源码。

## 最小可运行 `ui/slots.mjs` 模板
```js
export function register(sdk) {
  const { React } = sdk;
  const { useEffect, useState, useRef } = React;

  function FloatingWidget() {
    const [snap, setSnap] = useState(null);
    const [open, setOpen] = useState(false);
    const [pos, setPos] = useState(() => sdk.storage.get("pos", { right: 20, bottom: 20 }));
    const dragRef = useRef(null);

    useEffect(() => {
      sdk.rpc.call("get_snapshot", {}).then(setSnap).catch(() => {});
      return sdk.events.subscribe((ev) => {
        if (ev && ev.type === `plugin.${sdk.packId}.state` && ev.payload) setSnap(ev.payload);
      });
    }, []);

    const onPointerDown = (e) => {
      dragRef.current = { x: e.clientX, y: e.clientY, right: pos.right, bottom: pos.bottom, moved: false };
      const onMove = (m) => {
        const dx = m.clientX - dragRef.current.x;
        const dy = m.clientY - dragRef.current.y;
        if (Math.abs(dx) + Math.abs(dy) > 4) dragRef.current.moved = true;
        const next = {
          right: Math.max(8, Math.min(window.innerWidth - 80, dragRef.current.right - dx)),
          bottom: Math.max(8, Math.min(window.innerHeight - 80, dragRef.current.bottom - dy)),
        };
        setPos(next);
        sdk.storage.set("pos", next);
      };
      const onUp = () => {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        if (!dragRef.current.moved) setOpen((v) => !v);
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    };

    const running = snap?.counts?.running || 0;
    return React.createElement(
      "div",
      { style: { position: "fixed", inset: 0, pointerEvents: "none", zIndex: 880 } },
      React.createElement(
        "div",
        {
          onPointerDown,
          style: {
            position: "fixed", right: pos.right + "px", bottom: pos.bottom + "px",
            pointerEvents: "auto", cursor: "grab", userSelect: "none",
            padding: "8px 12px", borderRadius: "14px",
            background: "var(--wb-flyout-bg, #1b2230)", border: "1px solid var(--wb-line, rgba(255,255,255,0.14))",
            boxShadow: "0 10px 28px rgba(0,0,0,0.28)", color: "var(--wb-text, #eef2f8)",
          },
        },
        open ? JSON.stringify(snap?.counts || {}, null, 0) : `运行中: ${running}`,
      ),
    );
  }

  return { slots: { "shell.overlay": FloatingWidget }, dispose() {} };
}
```
""",
    "ui_slots": """# 高级运行时 ESM `<PluginSlot>` 与 `CyrenePluginSDK v1`

## 全部可用槽位名（`WorkbenchUiSlotContribution.slots`）
- 脚手架可独立挂载的槽位为 """ + _WIDGET_SLOTS + """。
- 动态槽位需配套声明页面或渲染器，包括 `page.<id>`、`settings.<id>`、`markdown.<id>`、`tool_result.<id>`。

## 冻结 `CyrenePluginSDK v1` 全部接口
- `sdk.sdkVersion`（`1`）、`sdk.packId`、`sdk.React`、`sdk.ReactDOM`
- `sdk.ui`：`{ Icon, PluginView, AnchoredPopoverPortal, useAnchoredPopover, useBrowserOverlayGuard }`
- `sdk.assets.url(relativePath)`：安全生成包内图片/SVG/音频（`assets/`、`sounds/`、`audio/`、`ui/` 下 ≤10MB `.mp3`/`.wav`/`.ogg`/`.m4a`/`.webm`）静态资源 URL
- `sdk.audio`：`{ playCue(preset, opts), playAsset(relPath, opts), speak(text, opts), stop(), listCues() }`（内置提示音、包内自定义音效与 Cyrene 语音朗读，内置频控/静音尊重与卸载自动停播）
- `sdk.composer`：`{ getDraft(), setDraft(text), insertText(text), attachChip(chip), focus() }`（直接读写/插入/聚焦当前聊天输入框）
- `sdk.storage`：`{ get(key, fallback), set(key, value), remove(key) }`（按插件包隔离的本地存储）
- `sdk.rpc.call(method, args, projectId)`：调用后端 `context.provide_frontend_method` 注册的 RPC
- `sdk.notifications`：`{ send(payload), update(id, patch), dismiss(id) }`
- `sdk.feedback`：`{ toast(msg, type, opts), confirm(opts) }`
- `sdk.nav.open(target)`：支持 `chat` / `plugin_page` / `plugin_settings` / `plugin_view` / `external_url`
- `sdk.events.subscribe(fn)`：订阅安全宿主事件及 `plugin.<pack>.*` 实时推送（禁用/重载自动退订）
- `sdk.theme`：`{ getSnapshot(), subscribe(fn) }`、`sdk.i18n`：`{ t(key, params, fallback), getLang() }`、`sdk.getContext()`

## 生命周期与安全
- ESM 模块导出 `export function register(sdk)` 返回 `{ slots: { "<slot>": Component }, dispose() {} }`。
- 需用户通过对话内提权卡片审批「自定义界面组件」（`PluginInstall` 自动触发，已安装包可调 `PluginManager(action="grant_permissions", kind="pack", id="<pack_id>")`，亦可在「设置 → 插件」中管理；对普通用户禁止说“ESM/槽位”）；单组件由 ErrorBoundary 隔离，支持 `?safe_mode=1` 一键暂停。
""",
    "runtime_observer": """# 只读运行态观察与实时事件推送（`context.runtime`）

**禁止用 Bash 去翻 Cyrene 内部源码或直连 SQLite 查对话运行态！**
每个 `PluginApplicationContext` 自动注入 `context.runtime`（`PluginRuntimeObserver`）：

## 可用方法
- `context.runtime.get_active_snapshot(limit=10, project_id="", include_idle=True)`：
  返回 `{"ok": True, "now_ms": int, "counts": {"live", "running", "awaiting_user", "total_sessions"}, "approvals": [...], "sessions": [...]}`。
  每条 session 含：`id`、`project_id`、`title`、`kind`、`status`、`running`、`phase`（`queued|thinking|streaming|tool|awaiting_user|done|error|idle`）、`turn`、`step`、`tool_count`、`error_count`、`elapsed_ms`、`current_tool`（`{name, target}|None`）、`plan`（`{title, steps, done, total}|None`）、`goal`（`{objective, status, phase, round, max_rounds}|None`）、`subagents`（`[{id, role, status, task}]`）、`pending_question`（`{id, kind, title, tool_name, reason, created_at}|None`）、`updated_at`。
- `context.runtime.list_sessions(limit=20, project_id="", active_only=False)`：返回脱敏会话列表。
- `context.runtime.get_session(chat_id)`：返回单个会话进度快照或 `None`。
- `context.runtime.list_projects()`：返回项目摘要列表。
- `context.runtime.get_workbench_summary()`：返回轻量汇总计数。
- `context.runtime.recent_events(limit=50, event_types=None)`：返回近期安全运行时事件。
- `context.runtime.subscribe_events(callback, event_types=None)`：在 `on_startup` 中订阅实时安全事件（返回 `unsubscribe()`，插件停用/热重载自动清理）。
- `context.runtime.publish_plugin_event(topic, payload)`：通过现有 SSE 总线直接向前端 `PluginView` iframe 与 `<PluginSlot>` 推送 `plugin.<pack_id>.<topic>` 事件，无需高频轮询！

## 安全事件白名单（`event_types` 可订阅）
`notification`、`notification_changed`、`notification_toast`、`plugin_registry_changed`、`plugin_topbar_island_update`、`settings_changed`、`workspace_changes`、`workbench_chat_changed`、`plan`、`plan_progress`、`phase_transition`、`subagent_update`，以及 `plugin.<pack_id>.*`。
""",
    "notifications": """# 统一通知系统（`context.notifications` 与通知扩展点）

## 发送 / 幂等更新 / 撤回
```python
await context.notifications.send(
    title="构建 #42",
    body="正在运行测试…",
    category=f"{PACK_ID}/deployments",  # 或 "system" | "mention" | "comment"
    severity="info",                    # info | success | warning | error | urgent
    dedupe_key="build-42",              # 同 key 原地更新，不重复堆积
    progress=0.5,                       # 可选 0.0..1.0 进度条
    expires_in_seconds=3600,            # 可选自动过期
    target={"type": "plugin_page", "packId": PACK_ID, "pageId": "hub"},
    actions=[
        {"id": "ack", "label": "确认", "kind": "rpc", "method": "ack_alert", "tone": "primary"},
        {"id": "open", "label": "打开", "kind": "navigate", "target": {"type": "chat", "chatId": cid}},
    ],
    delivery={"persist": True, "toast": True, "desktop": False, "channels": []},
    sound="success",                    # 可选内置提示音 ("chime"|"bell"|"success"|"warning"|"error"|"urgent"|"pop") 或包内音频 "assets/ding.wav"
)
await context.notifications.update("build-42", progress=1.0, body="已完成", severity="success")
await context.notifications.dismiss("build-42")
```
- 通知扩展点（声明在 `PluginPack.contributions`）：
  - `NOTIFICATION_CATEGORY`：自定义通知分类 Tab；
  - `NOTIFICATION_CHANNEL`：扩展外部推送渠道；
  - `NOTIFICATION_INTERCEPTOR`：通知拦截/免打扰规则（需 `notification_interceptor` 信任，500ms fail-open，不可静默 `system_critical=True`）。
""",
    "audio": """# 音频、音效与语音能力指南（`sdk.audio`、`audio` 宿主能力、通知音效、`voice` 服务）

## 1. 通知提示音（无需写前端代码）
调用 `context.notifications.send(...)` 或 `sdk.notifications.send(...)` 时传入 `sound=`（或 `delivery={"sound": ...}`）：
- 内置合成提示音（零音频文件依赖）：`"chime"`（或 `"default"`）、`"bell"`、`"success"`、`"warning"`、`"error"`、`"urgent"`、`"pop"`。
- 包内自定义音频路径：如 `"assets/ding.wav"` 或 `"sounds/complete.mp3"`（支持 `assets/`、`sounds/`、`audio/`、`ui/` 下 ≤ 10 MB 的 `.mp3`/`.wav`/`.ogg`/`.m4a`/`.webm`）。
- 不传 `sound` 则保持静音。

## 2. 高级 `<PluginSlot>` 播放音频与 TTS（`sdk.audio`）
```js
await sdk.audio.playCue("success", { volume: 0.6 });
await sdk.audio.playAsset("sounds/meow.mp3", { volume: 0.8 });
await sdk.audio.speak("任务已经完成。", { volume: 0.9 }); // 复用 Cyrene 语音服务 (/api/voice/tts)
sdk.audio.stop(); // 槽位卸载/禁用时也会自动停止
```
统一走宿主 `AudioService`：自动做按包频控防刷屏、遵循全局静音开关（`localStorage["cyrene-plugin-audio-muted"] === "1"`）、自动释放 Blob URL。

## 3. 沙箱 `PluginView v2` 播放音频
在 `metadata["frontend_views"]` 中声明 `"host_capabilities": ("audio",)` 并引入 `/static/app/plugin-bridge.js`：
```js
const bridge = window.CyrenePluginBridge.connect();
await bridge.audio.playCue("chime");
await bridge.audio.playAsset("assets/ding.wav", { volume: 0.7 });
await bridge.audio.speak("构建完成。");
await bridge.audio.stop();
```
（iframe 的 CSP 也已默认允许 `media-src 'self' data: blob: https:;`，亦可直接使用 `<audio>` 播放包内音频。）

## 4. 后端语音服务（TTS / STT）
当内置 `cyrene_voice` 启用时，Python 侧可直接读取 `voice = context.services.get("voice")`：
- `voice.status()`：查看语音引擎是否就绪；
- `voice.synthesize(text)` / `await voice.synthesize_api_stream_async(text)`：文本转语音；
- `voice.transcribe(audio_bytes)` / `await voice.transcribe_api_async(audio_bytes)`：语音转文本。
务必判空 `voice is None`，在未配置语音时优雅降级。
""",
    "plugin_view_v2": """# PluginView v2 与 Host Bridge（`/static/app/plugin-bridge.js`）

## `metadata["frontend_views"]` 字段
- `id`、`entry`（包内相对 HTML 路径）、`title`、`i18n`
- `network_origins`：显式 `https://` 或回环 origin 白名单，注入动态 CSP `connect-src`（禁止通配符）
- `host_capabilities`（按需声明）：
  - `clipboard_text`：`clipboard.readText`、`clipboard.writeText`
  - `theme_tokens`：`theme.getTokens`
  - `ui_feedback`：`feedback.toast`、`feedback.confirm`
  - `notifications`：`notifications.send` / `update` / `dismiss`
  - `navigation`：`nav.openChat` / `nav.openPage` / `nav.openSettings` / `nav.openView` / `nav.openExternal`
  - `context_read`：`context.getWorkbenchState`
  - `composer_draft`：`composer.getDraft` / `composer.setDraft` / `composer.insertText` / `composer.attachChip` / `composer.focus`（快捷封装：`bridge.composer.*`）
  - `events_subscribe`：`events.subscribe` / `events.unsubscribe`
  - `audio`：`audio.playCue` / `audio.playAsset` / `audio.speak` / `audio.stop` / `audio.listCues`（快捷封装：`bridge.audio.*`）

## 在 `ui/index.html` 中接入
```html
<script src="/static/app/plugin-bridge.js"></script>
<script>
  const bridge = window.CyrenePluginBridge.connect(); // 自动同步主题 token + 自动上报高度 resize
  bridge.onInit((ctx) => console.log(ctx.packId, ctx.theme, ctx.tokens));
  bridge.onEvent((ev) => console.log("SSE 事件:", ev));
  const res = await bridge.call("my_rpc", { hello: 1 });
  await bridge.hostCall("nav.openChat", { chatId: "wbchat_xxx" });
  await bridge.notify({ title: "完成", body: "已保存", severity: "success" });
</script>
```
""",
    "themes_settings": """# 主题包（`WORKBENCH_THEME`）与专属设置页（`WORKBENCH_SETTINGS_PAGE`）

## 主题包（`WORKBENCH_THEME`）
- `from cyrene.plugins import WORKBENCH_THEME, WorkbenchThemeContribution`
- 字段：`id`、`title`、`description`、`appearance="both"|"dark"|"light"`、`tokens={"dark": {...}, "light": {...}}`（仅允许安全 CSS 变量值，禁止 `url()`/`@import`）、`fonts`、`background`、`code_theme`、`preview_swatches`，可选高级 `stylesheet="ui/theme.css"`（需 `theme_stylesheet` 信任）。

## 插件专属设置页（`WORKBENCH_SETTINGS_PAGE`）+ 原生表单
调用 `PluginScaffold` 时传 `include_settings=True` 可自动生成以下完整骨架：

1. 在 `__init__.py` 的 `PluginPack.contributions` 中注册设置页：
```python
from cyrene.core.plugin import ExtensionContribution
from cyrene.plugins import WORKBENCH_SETTINGS_PAGE, WorkbenchSettingsPageContribution

ExtensionContribution(
    WORKBENCH_SETTINGS_PAGE,
    WorkbenchSettingsPageContribution(
        id="preferences",
        title="My Plugin",
        description="插件设置",
        icon_name="settings",  # 支持任意内置工作台 icon_name
        order=50,
        i18n={"en": {"title": "My Plugin"}, "zh": {"title": "我的插件"}},
    ),
)
```
2. 在 `application.py` 的 `setup_application` 中注册字段并读取/响应变更：
```python
""" + _SETTINGS_EXAMPLE + """# 后端读取当前设置值：
enabled = bool(settings_store.get(f"{PACK_ID}_enabled", True))
# 在 on_startup 中监听设置变更并推送前端：
context.runtime.subscribe_events(on_settings_changed, event_types=("settings_changed",))
```
""",
    "topbar_islands": """# 顶栏插件岛（`metadata["topbar_islands"]`）

适用于 36px 顶栏紧凑状态胶囊（悬浮桌宠/角落气泡请改用 `overlay_widget` / `shell.overlay`）。
- 字段：`id`、`title`、`subtitle`、`width`（`"dot"` | `"full"`）、`compact_fallback`（`"dot"` | `"menu"`）、`mode`（`"ephemeral"` | `"persistent"`）、`priority`（0–100）、`accent`、`icon_asset`/`icon_name`/`icon_text`、`show_icon`、`dot_label`、`popover`（`{"mode":"native"}` 或 `{"mode":"view","view":"<id>","width":380,"height":420}`）、`actions`、`i18n`。
- 后端实时更新：`context.topbar_island.update(island_id, label=..., badge=..., indicator=..., tone=..., popover_data=..., state=...)` 与 `dismiss(island_id)`。
- 验收工具：调用 `PluginManager(action="inspect", id="<pack_id>")` 查看实时顶栏岛状态，调用 `PluginManager(action="call_rpc", id="<pack_id>", method="...", args={})` 直接验证 RPC。
""",
}


def get_topic_guide(topic: str, language: str) -> str | None:
    key = str(topic or "").strip().lower()
    catalog = _TOPICS_ZH if language == "zh" else _TOPICS_EN
    return catalog.get(key)


AUTHORING_GUIDE = """# Create a Cyrene Plugin

## Fast path

1. Call `PluginScaffold` with a new workspace path, `pack_id`, display `name`, and one type below (pass `ui_slots=[...]` on `overlay_widget` for a supported standalone slot, and `include_settings=True` to wire a native settings page automatically).
2. Use `Read` / `Write` / `Edit` to edit generated workspace files—batch multiple changes to the same file via `Edit(edits=[...])` and issue independent file reads/writes in parallel. Use `PluginSourceManager` only for installed source files.
3. Use `PluginInstall` for new packs or `PluginUpdate` for edits. Both validate Python and slot entries, check local ESM exports when Node.js is available, and return runtime details. Check warnings and `ui_slot_runtime.live_available` before treating the slot snapshot as verified.
   - **Do NOT waste turns** running extra `Bash` `node --check` / `python -m py_compile` commands, calling `PluginValidate` right before `PluginUpdate`, or following a successful `PluginInstall`/`PluginUpdate` with an immediate redundant `PluginManager(action="inspect")` unless you need to re-check after a later UI interaction.
   - Check `loaded`/`enabled`/`ui_slot_runtime` directly from the returned payload. If `ui_slot_runtime.slots` reports `load_error`, `render_error`, `missing_slot_export`, or misaligned `anchor.gap_bottom_to_anchor_top`, fix it directly from that diagnostic—**do NOT spawn Playwright probe scripts** to inspect slots or DOM alignment.
   - Use `PluginValidate` standalone only when checking a draft without installing yet. Use `PluginManager` (`list`, `inspect`, `call_rpc`, `grant_permissions`, `enable`, `disable`, `delete`) for runtime management. A failed installation remains editable through `PluginSourceManager`; delete `failed_sources` entries with `kind="source", id=<listed id>` before reinstalling.
4. Verify the installed contribution according to its type below. Static validation or a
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
- `overlay_widget`: floating corner widget / mascot / pet in `shell.overlay` (`WORKBENCH_UI_SLOT`) backed by `context.runtime` live push.
- `theme_pack`: declarative light/dark `WORKBENCH_THEME` palette & swatches.
- `workbench_page`: full-page `WORKBENCH_PAGE` + `WORKBENCH_SETTINGS_PAGE` + `PluginView v2`.
- `full_pack`: tool + model Provider + context Hook + application backend + UI in one pack.

## Choose the right UI surface (CRITICAL)

| User intent / original plugin form | Recommended Cyrene surface | Scaffold / API |
|---|---|---|
| Floating desktop widget / mascot / pet / corner bubble / draggable HUD | `WORKBENCH_UI_SLOT` (`slots=("shell.overlay",)`) — transparent draggable overlay over the entire UI; `PluginInstall` pops an inline elevation card for **Custom UI Components** so it activates immediately on approval | `overlay_widget`, `PluginAuthoringGuide(topic="overlay_widget")` |
| Input box buttons / toggles / `@` mentions / draft editing / bar above composer | Zero-permission `WORKBENCH_COMPOSER_ITEM` + `PluginView v2` `composer_draft` (`bridge.composer.*`); for custom UI above/inside the composer use `chat.composer.above` / `chat.composer.toolbar` (`sdk.composer.*`, requires **Custom UI Components**) | `PluginAuthoringGuide(topic="ui_slots")` |
| Compact 36px status pill in topbar | `metadata["topbar_islands"]` + optional popover view | `PluginAuthoringGuide(topic="topbar_islands")` |
| Full-page dashboard / dedicated workspace | `WORKBENCH_PAGE` + `PluginView v2` (`/static/app/plugin-bridge.js`) | `workbench_page`, `PluginAuthoringGuide(topic="plugin_view_v2")` |
| Theme / colors / fonts / background | `WORKBENCH_THEME` | `theme_pack`, `PluginAuthoringGuide(topic="themes_settings")` |
| Plugin preferences / native form | `WORKBENCH_SETTINGS_PAGE` + `PluginSettingsContribution` | `PluginAuthoringGuide(topic="themes_settings")` |
| Interactive card inside chat tool result | `chat_inline_view=True` (`presentation.kind="plugin_view"`) | `ui_plugin` |
| Live session progress / tool / plan / approvals / projects | **`context.runtime` (`PluginRuntimeObserver`)** — NEVER reverse-engineer internal `chat_runs.py` or SQLite via Bash | `PluginAuthoringGuide(topic="runtime_observer")` |
| Rich notifications / progress / action buttons | `context.notifications` + `NOTIFICATION_CATEGORY`/`CHANNEL`/`INTERCEPTOR` | `PluginAuthoringGuide(topic="notifications")` |
| Sound cues / custom SFX / TTS voice playback | `sdk.audio`, `host_capabilities: ("audio",)`, `context.notifications.send(..., sound=...)`, backend `context.services["voice"]` | `PluginAuthoringGuide(topic="audio")` |

Call `PluginAuthoringGuide({"topics": ["ui_slots", "themes_settings", ...]})` (or single `topic`) to load all needed templates in one call (`overlay_widget`, `ui_slots`, `runtime_observer`, `notifications`, `audio`, `plugin_view_v2`, `themes_settings`, `topbar_islands`).
Use `PluginManager({"action": "inspect", "id": "<pack_id>"})` and `PluginManager({"action": "call_rpc", "id": "<pack_id>", "method": "...", "args": {}})` to verify running state, live island states, trust flags, and frontend RPC directly in one call.

Generated pack files are intentionally small: `tool.py` exposes `TOOL_PLUGIN`, `model.py`
exposes `MODEL_PLUGIN`, `context.py` registers the Hook, `application.py` registers backend
services/RPC, and `ui/index.html` is the sandboxed view. `__init__.py` composes them.

## Permission Model Quick Reference (CRITICAL)

- **Ready out-of-the-box (NO extra user permission needed)**: Tools, Model Providers, Hooks, Backend Routes/RPC, `WORKBENCH_COMPOSER_ITEM` (input-bar buttons/toggles/mentions), `WORKBENCH_MENU_ITEM`, `WORKBENCH_PAGE`, `WORKBENCH_SETTINGS_PAGE`, `WORKBENCH_THEME` (palette/fonts/background), `WORKBENCH_SHORTCUT`, `WORKBENCH_SEARCH_PRESENTER`, `MARKDOWN_RENDERER`, `TOOL_RESULT_RENDERER`, `MESSAGE_DECORATOR`, `topbar_islands`, `PluginView v2` (`composer_draft`, `audio`, `notifications`, `navigation`, `theme_tokens`, `ui_feedback`, `context_read`, `events_subscribe`, `clipboard_text`), `context.notifications`, `context.runtime`.
- **Exactly 3 Advanced Permissions (approved via inline chat elevation card—or manually in Settings -> Plugins)**:
  1. `ui_slots` -> tell users: **"Custom UI Components"**
  2. `theme_stylesheet` -> tell users: **"Custom Appearance Styles"**
  3. `notification_interceptor` -> tell users: **"Manage App Notifications"**
  - **1-click inline activation**: `PluginInstall` (default `grant_permissions=True`) automatically shows the native inline elevation card when the pack declares any of these 3 permissions—once the user approves, the pack is installed, enabled, and live immediately (no Settings trip!). For already-installed packs (or after `PluginUpdate` reports `pending_elevated_capabilities`), call `PluginManager({"action": "grant_permissions", "kind": "pack", "id": "<pack_id>"})` to pop the inline card directly. Pass `grant_permissions=False` on `PluginInstall` only if the user explicitly wants to install without granting advanced permissions.
- **User communication & capability checks**: NEVER use internal jargon (`ESM`, `ui_slots`, `CSS stylesheet`, `PluginSlot`) when explaining steps to end users—always use the friendly Settings labels above. When asked whether Cyrene plugins can extend a UI area (such as the input box), answer directly from `PluginAuthoringGuide`—NEVER inspect `/Applications/Cyrene.app`, `app.asar`, or compiled frontend bundles via Bash.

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
  - `PluginView v2`: `frontend_views[]` supports `network_origins` (explicit `https://` / loopback origins for CSP `connect-src`), expanded `host_capabilities` (`clipboard_text`, `theme_tokens`, `ui_feedback`, `notifications`, `navigation`, `context_read`, `composer_draft`, `events_subscribe`, `audio`), auto-height `resize` messages, and `/static/app/plugin-bridge.js`.
- **Elevated Runtime ESM `<PluginSlot>` (`WORKBENCH_UI_SLOT`)**:
  - Register `ExtensionContribution(WORKBENCH_UI_SLOT, WorkbenchUiSlotContribution(id=..., entry="ui/slots.mjs", slots=(...)))`.
  - Module exports `register(sdk)` receiving frozen `CyrenePluginSDK v1` (`sdk.React`, `sdk.ui`, `sdk.assets`, `sdk.audio`, `sdk.storage`, `sdk.rpc`, `sdk.notifications`, `sdk.feedback`, `sdk.nav`, `sdk.events`, `sdk.theme`, `sdk.i18n`, `sdk.getContext()`) and returns `{ slots: { "<slot>": Component }, dispose() {} }`.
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

1. 调用 `PluginScaffold`，提供新的工作区路径、`pack_id`、显示名称和下列一种类型（`overlay_widget` 可通过 `ui_slots=[...]` 指定支持独立挂载的槽位，带应用后端的包可传 `include_settings=True` 一键生成原生设置页骨架）。
2. 用 `Read` / `Write` / `Edit` 编辑工作区生成文件——同一文件多处修改请用 `Edit(edits=[...])` 原子批量提交，独立的多文件读写尽量并行发出；`PluginSourceManager` 仅用于已安装的源码。
3. 新装调用 `PluginInstall`，迭代调用 `PluginUpdate`。两者均检查 Python 和槽位入口，在 Node.js 可用时静态检查本地 ESM 导出，并返回运行状态。请检查警告与 `ui_slot_runtime.live_available` 后再判断是否已完成实时验证。
   - **禁止浪费轮次**：不要再额外用 `Bash` 跑 `node --check` / `python -m py_compile`，不要每次 `PluginUpdate` 前都先调一次 `PluginValidate`，也不要在 `PluginInstall`/`PluginUpdate` 成功后立刻重复调 `PluginManager(action="inspect")`（仅在后续需要二次查看状态时再调）。
   - 直接看返回中的 `loaded`、`enabled` 与 `ui_slot_runtime`；若槽位报错或错位，根据 `ui_slot_runtime.slots[].error` 和 `instances[].anchor` 定位修复，**不要手写 Playwright 探测脚本**反复冷启动浏览器查 DOM。
   - 仅在不准备安装时单独调用 `PluginValidate`。失败安装可通过 `PluginSourceManager` 修复，重装前先从 `PluginManager(action="list")` 的 `failed_sources` 获取 id 并以 `kind="source"` 删除。
4. 按下方贡献类型验收。静态校验或 FakeContext 脚本不等于宿主集成成功；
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
- `overlay_widget`：基于 `WORKBENCH_UI_SLOT`（`shell.overlay`）+ `context.runtime` 实时推送的可拖拽悬浮挂件 / 桌宠模板。
- `theme_pack`：声明式深浅色 `WORKBENCH_THEME` 主题包。
- `workbench_page`：一级全屏页面 `WORKBENCH_PAGE` + 专属设置页 `WORKBENCH_SETTINGS_PAGE` + `PluginView v2`。
- `full_pack`：在同一个包中包含工具、模型 Provider、Context Hook、应用后端和 UI。

## UI 形态选型矩阵（必读）

| 需求 / 原版形态 | 推荐 Cyrene 扩展形态 | 脚手架 / 专题文档 |
|---|---|---|
| 桌面悬浮挂件 / 桌宠 / 角落气泡 / 自由拖拽透明浮层 | **`WORKBENCH_UI_SLOT`（`slots=("shell.overlay",)`）**——直接在主界面上透明悬浮拖拽，不要硬塞进 36px 顶栏胶囊！调用 `PluginInstall` 会直接在对话里弹出「自定义界面组件」提权卡片，用户一点允许即刻生效 | `overlay_widget`，`PluginAuthoringGuide(topic="overlay_widget")` |
| 聊天输入框扩展（按钮 / 开关 / `@` 补全 / 读写草稿 / 输入框上方自定义条） | 免授权：`WORKBENCH_COMPOSER_ITEM` + `PluginView v2` `composer_draft`（`bridge.composer.*`）；自定义输入框组件用 `chat.composer.above` / `chat.composer.toolbar`（`sdk.composer.*`，需用户开启「自定义界面组件」） | `PluginAuthoringGuide(topic="ui_slots")` |
| 顶栏 36px 紧凑状态胶囊 | `metadata["topbar_islands"]` + 可选弹层 | `PluginAuthoringGuide(topic="topbar_islands")` |
| 一级全屏工作台页面 | `WORKBENCH_PAGE` + `PluginView v2`（`/static/app/plugin-bridge.js`） | `workbench_page`，`PluginAuthoringGuide(topic="plugin_view_v2")` |
| 换肤 / 配色 / 字体 / 背景 | `WORKBENCH_THEME` | `theme_pack`，`PluginAuthoringGuide(topic="themes_settings")` |
| 插件专属设置页（原生表单） | `WORKBENCH_SETTINGS_PAGE` + `PluginSettingsContribution` | `PluginAuthoringGuide(topic="themes_settings")` |
| 聊天消息内联工具交互卡 | `chat_inline_view=True`（`presentation.kind="plugin_view"`） | `ui_plugin` |
| 实时读取会话进度 / 工具 / 计划 / 目标 / 子代理 / 待审批 | **直接用 `context.runtime`（`PluginRuntimeObserver`）**——严禁用 Bash 去逆向 Cyrene 源码或直连 SQLite！ | `PluginAuthoringGuide(topic="runtime_observer")` |
| 富通知 / 进度条 / 交互按钮 / 外部渠道 | `context.notifications` + `NOTIFICATION_CATEGORY`/`CHANNEL`/`INTERCEPTOR` | `PluginAuthoringGuide(topic="notifications")` |
| 音效提示 / 自定义音频 / 语音朗读（TTS） | `sdk.audio`、`host_capabilities: ("audio",)`、`context.notifications.send(..., sound=...)`、后端 `context.services["voice"]` | `PluginAuthoringGuide(topic="audio")` |

需要多个能力的模板与字段清单时，直接一次调用 `PluginAuthoringGuide({"topics": ["ui_slots", "themes_settings", ...]})`（或单个 `topic`）批量拉取（可选：`overlay_widget`、`ui_slots`、`runtime_observer`、`notifications`、`audio`、`plugin_view_v2`、`themes_settings`、`topbar_islands`）。
验收时直接调用 `PluginManager({"action": "inspect", "id": "<pack_id>"})` 查看注册与实时顶栏岛/槽位状态，调用 `PluginManager({"action": "call_rpc", "id": "<pack_id>", "method": "...", "args": {}})` 直接测试后端前端 RPC，无需翻日志或截屏绕路。

生成文件保持精简：`tool.py` 导出 `TOOL_PLUGIN`，`model.py` 导出 `MODEL_PLUGIN`，
`context.py` 注册 Hook，`application.py` 注册后端服务/RPC，`ui/index.html` 提供沙箱
视图，最后由 `__init__.py` 组合。

## 权限边界速查表（必读）

- **以下全部能力免额外授权（安装启用即可用）**：普通工具、模型 Provider、Hook、后端路由/RPC、`WORKBENCH_COMPOSER_ITEM`（输入框按钮/开关/补全）、`WORKBENCH_MENU_ITEM`（右键菜单）、`WORKBENCH_PAGE`（一级页面）、`WORKBENCH_SETTINGS_PAGE`（设置页）、`WORKBENCH_THEME`（配色/字体/背景）、`WORKBENCH_SHORTCUT`、`WORKBENCH_SEARCH_PRESENTER`、`MARKDOWN_RENDERER`、`TOOL_RESULT_RENDERER`、`MESSAGE_DECORATOR`、`topbar_islands`、`PluginView v2`（含 `composer_draft`、`audio`、`notifications`、`navigation` 等全部 9 项桥接能力）、`context.notifications`、`context.runtime`。
- **整个系统只有 3 项高级权限（支持在对话内弹出提权卡片一键授权，也可在「设置 → 插件」中管理）**：
  1. `ui_slots` → 向用户统称：**「自定义界面组件」**
  2. `theme_stylesheet` → 向用户统称：**「自定义外观样式」**
  3. `notification_interceptor` → 向用户统称：**「管理应用内通知」**
  - **一键提权启用流程**：安装包含上述权限的新插件时，直接调 `PluginInstall`（默认 `grant_permissions=True`）就会在对话里自动弹出原生提权卡片，用户点允许后立即安装、启用并渲染生效，无需让用户去设置页翻找；对于已安装但未授权/未启用的插件（或 `PluginUpdate` 返回 `pending_elevated_capabilities` 后），直接调 `PluginManager({"action": "grant_permissions", "kind": "pack", "id": "<pack_id>"})` 弹出对话内提权卡片即可。仅当用户明确要求“先装但暂不授权”时才传 `grant_permissions=False`。
- **沟通与自查规范**：向普通用户解释操作步骤时，**严禁使用 `ESM`、`ui_slots`、`CSS 样式表`、`PluginSlot` 等内部技术黑话**，必须直接使用上面的界面中文名称；当用户询问「插件能不能修改输入框/通知/界面某区域」时，直接以本指南为准作答，**禁止用 Bash 去反编译 `/Applications/Cyrene.app`、`app.asar` 或前端打包文件**。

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
  - `PluginView v2`：`frontend_views[]` 支持 `network_origins` 动态 CSP 白名单、9 项 `host_capabilities`（含 `audio`）、自动高度 `resize` 与主题同步，并可引入 `/static/app/plugin-bridge.js`。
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


__all__ = [
    "AUTHORING_GUIDE",
    "AUTHORING_GUIDE_ZH",
    "EXTRA_SCAFFOLD_TYPES",
    "GUIDE_TOPICS",
    "build_extra_scaffold_files",
    "get_topic_guide",
]
