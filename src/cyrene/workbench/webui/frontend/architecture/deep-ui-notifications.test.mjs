import assert from "node:assert/strict"
import fs from "node:fs"
import path from "node:path"
import test from "node:test"
import vm from "node:vm"
import { fileURLToPath } from "node:url"
import { transformSync } from "esbuild"

import { inferPlatform, isMacPlatform } from "../shared/runtime/platform.mjs"

const FRONTEND_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")
const plain = (value) => JSON.parse(JSON.stringify(value))

function loadModule(relPath, deps = {}, globals = {}) {
  const source = fs.readFileSync(path.join(FRONTEND_ROOT, relPath), "utf8")
  const { code } = transformSync(source, { loader: "jsx", format: "cjs" })
  const mod = { exports: {} }
  const ctx = {
    module: mod,
    exports: mod.exports,
    require: (id) => deps[id] || deps["*"] || {},
    React: {
      Component: class Component { constructor(p) { this.props = p; this.state = {} } setState(s) { this.state = { ...this.state, ...s } } },
      useState: (v) => [typeof v === "function" ? v() : v, () => {}],
      useEffect: () => {},
      useSyncExternalStore: (_subscribe, snapshot) => snapshot(),
      useRef: (v) => ({ current: v }),
      createElement: (type, props, ...children) => ({ type, props, children }),
      Fragment: Symbol("Fragment"),
    },
    window: { CyreneUI: { register: (_n, s) => s }, addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => {}, location: { search: "", origin: "http://localhost:8000" } },
    document: { documentElement: { dataset: { theme: "dark" }, style: { setProperty: () => {}, removeProperty: () => {} }, lang: "en" } },
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    CustomEvent: class CustomEvent { constructor(t, o) { this.type = t; this.detail = o && o.detail } },
    setTimeout, clearTimeout, URLSearchParams, Set, Map, Promise, Object, Array,
    ...globals,
  }
  vm.runInNewContext(code, ctx, { filename: relPath })
  return mod.exports
}

test("shared platform helper detects darwin/win32/linux cleanly", () => {
  assert.equal(typeof inferPlatform(), "string")
  assert.equal(typeof isMacPlatform(), "boolean")
})

test("unified icon registry builds safe pack asset URLs and blocks traversal", () => {
  const reg = loadModule("shared/icons/icon-registry.jsx")
  assert.ok(reg.WORKBENCH_ICON_NAMES.includes("bell"))
  assert.ok(reg.WORKBENCH_ICON_NAMES.includes("palette"))
  assert.equal(reg.resolvePackAssetUrl("demo", "ui/icon.svg"), "/api/plugins/packs/demo/assets/ui/icon.svg")
  assert.equal(reg.resolvePackAssetUrl("demo", "../secret.py"), "")
  assert.equal(reg.resolvePackAssetUrl("demo", "/abs.svg"), "")
})

test("theme service builds dark/light CSS tokens, font-face, and background overlay", () => {
  const theme = loadModule("platform/theme.jsx", {
    "../shared/theme/contrast.mjs": { pickReadableTextColor: () => "#ffffff" },
    "../shared/icons/icon-registry.jsx": { resolvePackAssetUrl: (p, a) => `/api/plugins/packs/${p}/assets/${a}` },
    "../shared/runtime/services.jsx": { workbenchServices: {} },
  })
  const css = theme.buildThemeCss({
    pack_id: "aurora",
    tokens: { dark: { "--accent": "#5eead4" }, light: { "--accent": "#0d9488" } },
    fonts: [{ family: "Aurora Sans", asset: "fonts/aurora.woff2", weight: "500" }],
    background: { dark: { asset: "bg.png", opacity: 0.25, blur_px: 4 } },
  }, "dark")
  assert.match(css, /@font-face\{font-family:"Aurora Sans"/)
  assert.match(css, /--accent:#5eead4/)
  assert.match(css, /blur\(4px\)/)
})

test("notification service maps severities and merges plugin categories sorted by order", () => {
  const mod = loadModule("platform/notifications.jsx", {
    "../shared/runtime/services.jsx": {
      workbenchServices: {
        plugins: () => ({
          snapshot: () => ({
            notificationCategories: [
              { id: "p/z", pack_id: "p", title: "Zeta", order: 50 },
              { id: "p/a", pack_id: "p", title: "Alpha", order: 10 },
            ],
          }),
        }),
      },
    },
    "./plugins.jsx": { pluginLocalizedField: (item, f) => item[f] || "" },
  })
  assert.equal(mod.mapSeverityToToastType("urgent"), "error")
  assert.equal(mod.mapSeverityToToastType("warning"), "warning")
  assert.equal(mod.mapSeverityToToastType("success"), "success")
  const cats = mod.listNotificationCategories((k) => k)
  assert.deepEqual(plain(cats.map((c) => c.id)), ["all", "mention", "comment", "system", "p/a", "p/z"])
})

test("sandbox bridge enforces host capability gating and height clamping", async () => {
  const toasts = []
  const mod = loadModule("shared/iframe/sandbox-bridge.jsx", {
    "../runtime/services.jsx": {
      workbenchServices: {
        feedback: () => ({ showToast: (...a) => toasts.push(a) }),
        theme: () => ({ getSnapshot: () => ({ tokens: { "--accent": "#5eead4" }, pluginThemeId: "demo/aurora" }) }),
      },
    },
    "../overlay/anchored-popover.jsx": { useBrowserOverlayGuard: () => {} },
  })
  assert.equal(mod.clampIframeHeight(10), 48)
  assert.equal(mod.clampIframeHeight(99999), 4096)
  assert.equal(mod.isAllowedPluginEventTopic("notification_toast"), true)
  assert.equal(mod.isAllowedPluginEventTopic("plugin.custom.ping"), true)
  assert.equal(mod.isAllowedPluginEventTopic("llm_call"), false)

  assert.throws(() => mod.dispatchPluginHostCall("feedback.toast", { message: "hi" }, { hostCapabilities: [] }), /denied/)
  await mod.dispatchPluginHostCall("feedback.toast", { message: "hello", type: "success" }, { hostCapabilities: ["ui_feedback"] })
  assert.equal(toasts.length, 1)
  const themeTokens = await mod.dispatchPluginHostCall("theme.getTokens", {}, { hostCapabilities: ["theme_tokens"] })
  assert.equal(themeTokens.pluginThemeId, "demo/aurora")
})

test("plugin contributions filter menu predicates, sort tool renderers, and dispatch slash commands", () => {
  const navigated = []
  const snapshot = {
    workbenchSlashCommands: [{ id: "aurora", pack_id: "p", client_action: "open_settings:dashboard" }],
    workbenchMenuItems: [
      { id: "p/py", pack_id: "p", location: "file_context_menu", title: "Lint", when: { extensions: [".py"] }, order: 10 },
      { id: "p/md", pack_id: "p", location: "file_context_menu", title: "MD", when: { extensions: [".md"] }, order: 20 },
    ],
    toolResultRenderers: [
      { id: "p/low", tool_names: ["Run"], priority: 10, view: "v1" },
      { id: "p/high", tool_names: ["Run"], priority: 90, view: "v2" },
    ],
    markdownRenderers: [{ id: "p/mdr", fence_languages: ["aurora-card"], view: "v3" }],
  }
  const mod = loadModule("platform/plugin-contributions.jsx", {
    "../shared/runtime/services.jsx": {
      workbenchServices: { navigation: () => ({ navigate: (t) => navigated.push(t) }) },
    },
    "./plugins.jsx": {
      PluginFrontendService: { snapshot: () => snapshot, call: () => Promise.resolve({}) },
      pluginLocalizedField: (i, f) => i[f] || "",
    },
  })
  const svc = mod.PluginContributionsService
  assert.deepEqual(plain(svc.menuItems("file_context_menu", { path: "app.py" }).map((i) => i.id)), ["p/py"])
  assert.equal(svc.toolResultRendererFor("Run").view, "v2")
  assert.equal(svc.markdownRendererForFence("aurora-card").view, "v3")
  assert.equal(svc.runClientSlashCommand({ pack_id: "p", client_action: "open_page:hub" }, "", {}), true)
  assert.deepEqual(plain(navigated[0]), { type: "plugin_page", packId: "p", pageId: "hub" })
  assert.equal(svc.runClientSlashCommand(svc.clientSlashCommand("/aurora"), "", {}), true)
  assert.deepEqual(plain(navigated[1]), { type: "plugin_settings", packId: "p", pageId: "dashboard" })
})

test("plugin slots registry loads ESM register(sdk), freezes SDK, disposes on removal, and honors safe mode", async () => {
  let disposedCount = 0
  let receivedSdk = null
  const store = new Map()
  const snapHolder = {
    workbenchUiSlots: [{ id: "p/s1", pack_id: "p", entry: "ui/slots.mjs", slots: ["topbar.left"], trusted: true, order: 1 }],
  }
  const sdkMod = loadModule("platform/plugin-sdk.jsx", {
    "../shared/overlay/anchored-popover.jsx": { AnchoredPopoverPortal: () => null, useAnchoredPopover: () => ({}) },
    "../shared/icons/icon-registry.jsx": { WorkbenchIcon: () => null },
    "../shared/iframe/sandbox-bridge.jsx": { isAllowedPluginEventTopic: () => true },
    "../shared/runtime/services.jsx": {
      workbenchServices: {
        events: () => ({ subscribe: () => () => {} }),
        theme: () => ({ getSnapshot: () => ({}), subscribe: () => () => {} }),
        notifications: () => ({ sendFromPlugin: () => Promise.resolve({}) }),
        feedback: () => ({ showToast: () => {}, confirmModal: () => Promise.resolve(true) }),
        navigation: () => ({ navigate: () => true }),
        i18n: () => ({ t: (k, _p, f) => f || k }),
      },
    },
    "./plugins.jsx": { PluginFrontendService: { call: () => Promise.resolve({}) }, PluginView: () => null },
  })
  const slotsMod = loadModule("platform/plugin-slots.jsx", {
    "../shared/runtime/services.jsx": { workbenchServices: {} },
    "./plugins.jsx": { PluginFrontendService: { snapshot: () => snapHolder, subscribe: () => () => {} } },
    "./plugin-sdk.jsx": sdkMod,
  }, {
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    },
  })

  const reg = slotsMod.createPluginSlotRegistry(async () => ({
    register(sdk) {
      receivedSdk = sdk
      return { slots: { "topbar.left": () => "ok" }, dispose() { disposedCount += 1 } }
    },
  }))
  const entries = reg.listEntriesForSlot("topbar.left")
  assert.equal(entries.length, 1)
  const loaded = await reg.loadSlotContribution(entries[0])
  assert.equal(loaded.status, "ready")
  assert.equal(receivedSdk.sdkVersion, 1)
  assert.equal(Object.isFrozen(receivedSdk), true)

  // Reconciling after untrust/disable triggers dispose()
  reg.reconcileWithRegistry({ workbenchUiSlots: [] })
  assert.equal(disposedCount, 1)

  // Safe mode pauses all elevated UI slots
  slotsMod.setSafeModeActive(true)
  assert.equal(slotsMod.isSafeModeActive(), true)
  assert.deepEqual(plain(reg.listEntriesForSlot("topbar.left")), [])
  slotsMod.setSafeModeActive(false)
})

test("empty plugin UI hooks render zero DOM nodes and preserve built-in notification styles", () => {
  const emptyContrib = {
    menuItems: () => [],
    composerItems: () => [],
    messageDecoratorsFor: () => [],
  }
  const emptySlots = { hasEntriesForSlot: () => false, PluginSlot: () => null }
  const chatExt = loadModule("features/chat/plugin-chat-extensions.jsx", {
    "../../platform/plugins.jsx": { PluginFrontendService: { snapshot: () => ({}) }, PluginView: () => null, pluginLocalizedField: () => "" },
    "../../shared/icons/icon-registry.jsx": { WorkbenchIcon: () => null },
    "../../shared/runtime/services.jsx": {
      workbenchServices: {
        plugins: () => ({ subscribe: () => () => {} }),
        pluginContributions: () => emptyContrib,
        pluginSlots: () => emptySlots,
      },
    },
  })
  assert.equal(chatExt.WbcPluginMessageDecorators({ msg: { role: "assistant" }, position: "footer" }), null)
  assert.equal(chatExt.WbcPluginComposerItems({ projectId: "p1", chatId: "c1" }), null)
  assert.equal(chatExt.WbcPluginMenuItems({ location: "message_actions", context: {} }), null)

  const themeSel = loadModule("features/settings/plugin-theme-selector.jsx", {
    "./shared.jsx": { FieldRow: () => "row" },
    "../../platform/plugins.jsx": { pluginLocalizedField: () => "" },
    "../../shared/runtime/services.jsx": {
      workbenchServices: { theme: () => ({ getSnapshot: () => ({ pluginThemeId: "", themes: [] }), subscribe: () => () => {} }) },
    },
  })
  assert.equal(themeSel.PluginThemeSelector({ t: (k) => k, actualTheme: "dark" }), null)

  const trustSec = loadModule("features/settings/plugin-trust-section.jsx", {
    "./shared.jsx": { Toggle: () => null },
  })
  assert.equal(trustSec.PackElevatedTrustSection({ isPack: true, pack: { id: "plain", elevated_capabilities: [] }, t: (k) => k }), null)

  const css = fs.readFileSync(path.join(FRONTEND_ROOT, "workbench.css"), "utf8")
  assert.equal(/\.workbench-notif-tabs\s*\{[^}]*overflow-x:\s*auto/.test(css), false)
  assert.match(css, /\.workbench-notif-tabs\.has-extra-tabs\s*\{[^}]*overflow-x:\s*auto/)
})

test("mention providers receive only their trailing query and return bounded insertion choices", async () => {
  const { matchPluginMention, pluginMentionChoices } = await import("../features/chat/plugin-mentions.mjs")
  const item = { id: "demo/issues", local_id: "issues", pack_id: "demo", method: "lookup" }
  assert.equal(matchPluginMention("foo#123", "#"), null)
  assert.equal(matchPluginMention("#123 more", "#"), null)
  const match = matchPluginMention("private text #工单", "#")
  const choices = await pluginMentionChoices(item, match, "chat", "project", async (...args) => {
    assert.deepEqual(args, ["demo", "lookup", { query: "工单", item_id: "issues", chat_id: "chat" }, "project"])
    return { items: [{ label: "Fix", insert_text: "#42" }, null, ...Array(25).fill("#43")] }
  })
  assert.ok(choices.length <= 20)
  assert.equal(choices[0].displayName, "Fix")
  assert.equal("private text #工单".slice(0, choices[0].start) + choices[0].insertText, "private text #42")
})

test("expanded tool traces render available plugin views and retain native failures", async () => {
  const { default: React } = await import("react")
  const { renderToStaticMarkup } = await import("react-dom/server")
  const snapshot = {
    frontendViews: [{ pack_id: "p", id: "detail" }],
    toolResultRenderers: [{ pack_id: "p", tool_names: ["Run"], view: "detail" }],
    messageDecorators: [{ id: "p/header", position: "header", roles: ["user"], badge_label: "Verified" }],
  }
  const plugins = {
    PluginFrontendService: { snapshot: () => snapshot },
    pluginLocalizedField: (item, field) => item[field],
    PluginView: ({ payload, projectId }) => React.createElement("b", null, projectId + "/" + payload.state.result),
  }
  const service = loadModule("platform/plugin-contributions.jsx", { "./plugins.jsx": plugins }).PluginContributionsService
  const extensions = loadModule("features/chat/plugin-chat-extensions.jsx", {
    "./trace-presentation.mjs": await import("../features/chat/trace-presentation.mjs"),
    "../../platform/plugins.jsx": plugins,
    "../../shared/runtime/services.jsx": { workbenchServices: { pluginContributions: () => service } },
  }, { React })
  const cards = loadModule("features/chat/trace-cards.jsx", {
    "./trace-detail.mjs": await import("../features/chat/trace-detail.mjs"),
    "./plugin-chat-extensions.jsx": extensions,
    "./message-actions.jsx": { useWbcMessageActions: () => ({ projectId: "project" }) },
    "../../workbench-chat.jsx": {
      WBC_ICONS: {}, useWbcState: React.useState, useWbcRef: React.useRef,
      useWbcEffect: React.useEffect, useWbcLayoutEffect: React.useEffect, wbcT: (_k, v) => v,
    },
  }, { React })
  const render = (failed) => renderToStaticMarkup(React.createElement(cards.WbcTraceDetailsList, {
    items: [{ kind: "trace", index: 0, entry: { kind: "tool", status: "completed", tool: "Run", failed, preview: "native", output: "report" } }],
  }))
  assert.match(render(false), /project\/report/)
  assert.match(render(true), /native/)
  snapshot.frontendViews = []
  assert.match(render(false), /native/)
  const badge = (position) => renderToStaticMarkup(React.createElement(extensions.WbcPluginMessageDecorators, { msg: { role: "user" }, position }))
  assert.match(badge("header"), /Verified/)
  assert.equal(badge("footer"), "")
})
