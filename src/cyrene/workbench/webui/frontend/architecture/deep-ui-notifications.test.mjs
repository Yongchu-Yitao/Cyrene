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
    "../../platform/composer-bridge.mjs": { getComposerDraft: () => "" },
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
    "../shared/overlay/anchored-popover.jsx": { AnchoredPopoverPortal: () => null, useAnchoredPopover: () => ({}), useBrowserOverlayGuard: () => {} },
    "../shared/icons/icon-registry.jsx": { WorkbenchIcon: () => null, resolvePackAssetUrl: (p, a) => `/api/plugins/packs/${p}/assets/${a}` },
    "../shared/iframe/sandbox-bridge.jsx": { isAllowedPluginEventTopic: () => true },
    "./composer-bridge.mjs": { getComposerDraft: () => "", setComposerDraft: () => true, insertComposerText: () => true, attachComposerChip: () => true, focusComposer: () => true },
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
  }, {
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    },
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
  assert.equal(receivedSdk.assets.url("assets/fish.png"), "/api/plugins/packs/p/assets/assets/fish.png")
  assert.equal(typeof receivedSdk.ui.useBrowserOverlayGuard, "function")
  receivedSdk.storage.set("pos", { right: 24, bottom: 32 })
  assert.deepEqual(plain(receivedSdk.storage.get("pos", null)), { right: 24, bottom: 32 })
  assert.equal(store.has("cyrene-plugin:p:pos"), true)
  receivedSdk.storage.remove("pos")
  assert.equal(receivedSdk.storage.get("pos", "missing"), "missing")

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
    "../../platform/composer-bridge.mjs": { formatComposerChip: () => "", registerComposerBridge: () => () => {} },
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
  assert.equal(chatExt.WbcPluginComposerAbove({ projectId: "p1", chatId: "c1" }), null)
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
    "../../platform/composer-bridge.mjs": { formatComposerChip: () => "", registerComposerBridge: () => () => {} },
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

test("AudioService plays cues, pack assets, TTS, enforces mute/throttle, and integrates with SDK, bridge, and notifications", async () => {
  const store = new Map()
  const oscillators = []
  const playedMedia = []
  const revokedUrls = []

  class FakeAudioContext {
    constructor() { this.state = "running"; this.currentTime = 1; this.destination = {} }
    createOscillator() {
      const o = { type: "", frequency: { setValueAtTime() {} }, connect() {}, start() { o.started = true }, stop() { o.stopped = true } }
      oscillators.push(o)
      return o
    }
    createGain() {
      return { gain: { setValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {} }
    }
  }
  class FakeAudio {
    constructor(src) { this.src = src; this.volume = 1; this.paused = false; playedMedia.push(this) }
    play() { return Promise.resolve() }
    pause() { this.paused = true }
  }

  const audioMod = loadModule("platform/audio.jsx", {
    "../shared/icons/icon-registry.jsx": {
      resolvePackAssetUrl: (p, rel) => rel.includes("..") ? "" : `/api/plugins/packs/${p}/assets/${rel}`,
    },
  }, {
    window: { CyreneUI: { register: (_n, s) => s }, AudioContext: FakeAudioContext },
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    },
    Audio: FakeAudio,
    URL: {
      createObjectURL: () => "blob:tts-1",
      revokeObjectURL: (u) => revokedUrls.push(u),
    },
    fetch: async (url, init) => {
      assert.equal(url, "/api/voice/tts")
      assert.equal(JSON.parse(init.body).text, "Hello Cyrene")
      return { ok: true, status: 200, blob: async () => ({ size: 128 }) }
    },
  })

  const svc = audioMod.AudioService
  assert.ok(svc.listCues().includes("chime"))
  assert.ok(svc.listCues().includes("warning"))

  // Play cue + per-pack throttle
  const cueRes = await svc.playCue("default", { packId: "p1", volume: 0.5 })
  assert.equal(cueRes.ok, true)
  assert.equal(cueRes.preset, "chime")
  assert.ok(oscillators.length >= 2)
  const throttled = await svc.playCue("bell", { packId: "p1" })
  assert.equal(throttled.skipped, "throttled")

  // Invalid cue rejected
  const badCue = await svc.playCue("nonexistent", { packId: "p2" })
  assert.equal(badCue.ok, false)

  // Play pack asset & block non-audio / traversal
  const assetRes = await svc.playAsset("p_asset", "assets/ding.wav", { volume: 0.6 })
  assert.equal(assetRes.ok, true)
  assert.equal(assetRes.url, "/api/plugins/packs/p_asset/assets/assets/ding.wav")
  assert.equal((await svc.playAsset("p_asset2", "assets/evil.py")).ok, false)
  assert.equal((await svc.playAsset("p_asset2", "../secret.wav")).ok, false)

  // TTS speak + stop revokes blob URL
  const ttsRes = await svc.speak("Hello Cyrene", { packId: "p_tts", volume: 0.8 })
  assert.equal(ttsRes.ok, true)
  assert.equal(playedMedia[playedMedia.length - 1].src, "blob:tts-1")
  svc.stop("p_tts")
  assert.deepEqual(revokedUrls, ["blob:tts-1"])

  // Mute skips playback
  svc.setMuted(true)
  assert.equal(svc.isMuted(), true)
  assert.equal((await svc.playCue("success", { packId: "p_muted" })).skipped, "muted")
  svc.setMuted(false)

  // Sandbox bridge gates audio.* behind "audio" capability
  const bridgeCalls = []
  const bridgeMod = loadModule("shared/iframe/sandbox-bridge.jsx", {
    "../../platform/composer-bridge.mjs": { getComposerDraft: () => "" },
    "../runtime/services.jsx": {
      workbenchServices: {
        audio: () => ({
          playCue: (p, o) => { bridgeCalls.push(["cue", p, o]); return Promise.resolve({ ok: true }) },
          playAsset: (id, rel, o) => { bridgeCalls.push(["asset", id, rel, o]); return Promise.resolve({ ok: true }) },
          speak: (t, o) => { bridgeCalls.push(["speak", t, o]); return Promise.resolve({ ok: true }) },
          stop: (id) => { bridgeCalls.push(["stop", id]); return true },
          listCues: () => ["chime"],
        }),
      },
    },
    "../overlay/anchored-popover.jsx": { useBrowserOverlayGuard: () => {} },
  })
  assert.throws(() => bridgeMod.dispatchPluginHostCall("audio.playCue", { preset: "chime" }, { packId: "p1", hostCapabilities: [] }), /denied: audio/)
  await bridgeMod.dispatchPluginHostCall("audio.playCue", { preset: "warning", volume: 0.4 }, { packId: "p1", hostCapabilities: ["audio"] })
  await bridgeMod.dispatchPluginHostCall("audio.playAsset", { path: "sounds/pop.mp3" }, { packId: "p1", hostCapabilities: ["audio"] })
  await bridgeMod.dispatchPluginHostCall("audio.speak", { text: "Done" }, { packId: "p1", hostCapabilities: ["audio"] })
  await bridgeMod.dispatchPluginHostCall("audio.stop", {}, { packId: "p1", hostCapabilities: ["audio"] })
  assert.deepEqual(bridgeCalls.map((c) => c[0]), ["cue", "asset", "speak", "stop"])

  // CyrenePluginSDK v1 exposes frozen sdk.audio and stops pack audio on dispose
  const sdkStops = []
  const sdkMod = loadModule("platform/plugin-sdk.jsx", {
    "../shared/overlay/anchored-popover.jsx": { AnchoredPopoverPortal: () => null, useAnchoredPopover: () => ({}), useBrowserOverlayGuard: () => {} },
    "../shared/icons/icon-registry.jsx": { WorkbenchIcon: () => null, resolvePackAssetUrl: (p, a) => `/api/plugins/packs/${p}/assets/${a}` },
    "../shared/iframe/sandbox-bridge.jsx": { isAllowedPluginEventTopic: () => true },
    "./composer-bridge.mjs": { getComposerDraft: () => "", setComposerDraft: () => true, insertComposerText: () => true, attachComposerChip: () => true, focusComposer: () => true },
    "./plugins.jsx": { PluginFrontendService: { call: async () => ({}) }, PluginView: () => null },
    "../shared/runtime/services.jsx": {
      workbenchServices: {
        audio: () => ({
          playCue: async (preset, opts) => ({ ok: true, preset, packId: opts.packId }),
          playAsset: async (pid, rel) => ({ ok: true, pid, rel }),
          speak: async (text, opts) => ({ ok: true, text, packId: opts.packId }),
          stop: (pid) => { sdkStops.push(pid); return true },
          listCues: () => ["chime"],
        }),
      },
    },
  })
  const handle = sdkMod.createPluginSdk("fish_pet")
  assert.equal((await handle.sdk.audio.playCue("pop")).packId, "fish_pet")
  assert.equal((await handle.sdk.audio.playAsset("assets/blub.wav")).pid, "fish_pet")
  handle.dispose()
  assert.deepEqual(sdkStops, ["fish_pet"])

  // Notification bridge triggers sound ONLY when sound is specified (built-in stays silent)
  const notifSounds = []
  let eventListener = null
  const notifMod = loadModule("platform/notifications.jsx", {
    "./plugins.jsx": { pluginLocalizedField: () => "" },
    "../shared/runtime/services.jsx": {
      workbenchServices: {
        events: () => ({ subscribe: (fn) => { eventListener = fn; return () => {} } }),
        feedback: () => ({ showToast: () => {} }),
        audio: () => ({ playNotificationSound: (sound, packId) => notifSounds.push([sound, packId]) }),
      },
    },
  })
  notifMod.NotificationService.startBridge()
  eventListener({ type: "notification_toast", notification: { id: "n1", title: "Built-in", delivery: { sound: "" } } })
  assert.equal(notifSounds.length, 0)
  eventListener({ type: "notification_toast", notification: { id: "n2", title: "Plugin", packId: "fish_pet", delivery: { sound: "chime" } } })
  assert.deepEqual(notifSounds, [["chime", "fish_pet"]])
})

test("user-facing permission labels avoid ESM/CSS jargon and composer bridge supports full draft API", async () => {
  const { PLUGIN_UI_TRANSLATIONS } = await import("../shared/i18n/plugin-ui-translations.mjs")
  for (const locale of ["en", "zh"]) {
    const dict = PLUGIN_UI_TRANSLATIONS[locale]
    for (const key of Object.keys(dict)) {
      if (key.startsWith("plugins.")) {
        assert.equal(/\b(ESM|CSS)\b/i.test(dict[key]), false, `${locale}.${key} leaked jargon: ${dict[key]}`)
      }
    }
  }
  assert.equal(PLUGIN_UI_TRANSLATIONS.zh["plugins.trust.ui_slots"], "自定义界面组件")
  assert.equal(PLUGIN_UI_TRANSLATIONS.en["plugins.trust.ui_slots"], "Custom UI Components")

  const bridge = await import("../platform/composer-bridge.mjs")
  let draft = "hello"
  let focused = false
  const unregister = bridge.registerComposerBridge({
    getDraft: () => draft,
    setDraft: (t) => { draft = t },
    insertText: (t) => { draft = (draft ? draft + " " : "") + t },
    focus: () => { focused = true },
  })
  assert.equal(bridge.getComposerDraft(), "hello")
  assert.equal(bridge.insertComposerText("world"), true)
  assert.equal(draft, "hello world")
  assert.equal(bridge.attachComposerChip({ label: "PR #42" }), true)
  assert.equal(draft, "hello world [PR #42]")
  assert.equal(bridge.setComposerDraft("replaced"), true)
  assert.equal(draft, "replaced")
  assert.equal(bridge.focusComposer(), true)
  assert.equal(focused, true)

  const dispatched = []
  const sb = loadModule("shared/iframe/sandbox-bridge.jsx", {
    "../../platform/composer-bridge.mjs": bridge,
    "../runtime/services.jsx": { workbenchServices: {} },
    "../overlay/anchored-popover.jsx": { useBrowserOverlayGuard: () => {} },
  }, {
    window: { dispatchEvent: (ev) => dispatched.push(ev.detail) },
  })
  assert.throws(() => sb.dispatchPluginHostCall("composer.getDraft", {}, { packId: "p", hostCapabilities: [] }), /denied: composer_draft/)
  assert.deepEqual(plain(await sb.dispatchPluginHostCall("composer.getDraft", {}, { packId: "p", hostCapabilities: ["composer_draft"] })), { text: "replaced" })
  await sb.dispatchPluginHostCall("composer.setDraft", { text: "new" }, { packId: "p", hostCapabilities: ["composer_draft"] })
  await sb.dispatchPluginHostCall("composer.attachChip", { label: "Bug" }, { packId: "p", hostCapabilities: ["composer_draft"] })
  await sb.dispatchPluginHostCall("composer.focus", {}, { packId: "p", hostCapabilities: ["composer_draft"] })
  assert.deepEqual(dispatched.map((d) => d.kind), ["set_draft", "attach_chip", "focus"])
  unregister()
})

test("plugin-slots avoids eval/new Function, normalizes relative URLs, logs errors, and supports retry", async () => {
  const src = fs.readFileSync(path.join(FRONTEND_ROOT, "platform/plugin-slots.jsx"), "utf8")
  const compiled = transformSync(src, { loader: "jsx", legalComments: "none" }).code
  assert.equal(/new\s+Function\s*\(|\beval\s*\(/.test(compiled), false, "plugin-slots.jsx must not use eval/new Function (blocked by CSP)")
  const chunksDir = path.join(FRONTEND_ROOT, "../static/app/compiled/chunks")
  if (fs.existsSync(chunksDir)) {
    const offending = fs.readdirSync(chunksDir).filter((f) => /^workbench-app-.*\.js$/.test(f)).filter((f) => /new\s+Function\s*\(/.test(fs.readFileSync(path.join(chunksDir, f), "utf8")))
    assert.deepEqual(offending, [], "compiled workbench-app chunk must not contain new Function()")
  }

  const errors = []
  let attempts = 0
  const slotsMod = loadModule("platform/plugin-slots.jsx", {
    "../shared/runtime/services.jsx": { workbenchServices: { i18n: () => ({ t: (_k, _p, f) => f }), feedback: () => ({ showToast: () => {} }) } },
    "./plugins.jsx": { PluginFrontendService: { snapshot: () => ({ workbenchUiSlots: [] }), subscribe: () => () => {} } },
    "./plugin-sdk.jsx": { createPluginSdk: () => ({ sdk: {}, dispose: () => {} }) },
  }, {
    console: { error: (...args) => errors.push(args.join(" ")) },
    window: { CyreneUI: { register: (_n, s) => s }, location: { href: "http://127.0.0.1:4242/chat", search: "" } },
    URL,
  })

  assert.equal(slotsMod.resolveRuntimeModuleUrl("/api/plugins/packs/p/esm/ui/slots.mjs?v=1"), "/api/plugins/packs/p/esm/ui/slots.mjs?v=1")
  assert.equal(slotsMod.resolveRuntimeModuleUrl("ui/slots.mjs"), "http://127.0.0.1:4242/ui/slots.mjs")
  assert.equal(slotsMod.resolveRuntimeModuleUrl("data:text/javascript,export%20const%20x=1"), "data:text/javascript,export%20const%20x=1")

  const reg = slotsMod.createPluginSlotRegistry(async () => {
    attempts += 1
    if (attempts === 1) throw new Error("syntax boom")
    return { register: () => ({ slots: { "chat.composer.above": () => "ok" } }) }
  })
  const entry = { id: "p/pet", pack_id: "p", entry: "ui/slots.mjs", slots: ["chat.composer.above"], trusted: true }
  const first = await reg.loadSlotContribution(entry)
  assert.equal(first.status, "error")
  assert.ok(errors.some((line) => line.includes("Cyrene PluginSlot load failed") && line.includes("p::ui/slots.mjs")))

  const retried = await reg.retrySlotContribution(entry)
  assert.equal(retried.status, "ready")
  assert.equal(attempts, 2)
})

test("pending speech cannot resume after stop, SDK disposal, mute or replacement", async () => {
  const requests = []
  const played = []
  let now = 1000
  const audio = loadModule("platform/audio.jsx", {}, {
    AbortController,
    Date: { now: () => now },
    // Deliberately resolve even after abort to cover already-queued callbacks.
    fetch: (_url, { signal }) => new Promise(resolve => requests.push({ signal, resolve })),
    URL: { createObjectURL: blob => blob.url },
    Audio: class {
      constructor(url) { this.url = url }
      play() { played.push(this.url); return Promise.resolve() }
      pause() {}
    },
  }).AudioService
  const { createPluginSdk } = loadModule("platform/plugin-sdk.jsx", {
    "../shared/runtime/services.jsx": { workbenchServices: { audio: () => audio } },
  })
  const handle = createPluginSdk("pet")
  const first = handle.sdk.audio.speak("first")
  const other = audio.speak("unrelated", { packId: "other" })
  handle.dispose()
  assert.equal(requests[0].signal.aborted, true)
  assert.equal(requests[1].signal.aborted, false)
  const response = url => ({ ok: true, blob: async () => ({ size: 1, url }) })
  requests[0].resolve(response("disposed"))
  requests[1].resolve(response("other"))
  assert.equal((await first).skipped, "cancelled")
  await other

  const decoding = audio.speak("decoding", { packId: "decode" })
  let finishBlob
  await new Promise(started => {
    requests[2].resolve({ ok: true, blob: () => new Promise(resolve => {
      finishBlob = resolve
      started()
    }) })
  })
  audio.stop("decode")
  finishBlob({ size: 1, url: "stopped" })
  assert.equal((await decoding).skipped, "cancelled")

  const muted = audio.speak("mute", { packId: "mute" })
  audio.setMuted(true)
  audio.setMuted(false)
  requests[3].resolve(response("muted"))
  assert.equal((await muted).skipped, "cancelled")

  const older = audio.speak("older", { packId: "replace" })
  now += 500
  const newer = audio.speak("newer", { packId: "replace" })
  requests[4].resolve(response("older"))
  assert.equal((await older).skipped, "cancelled")
  requests[5].resolve(response("newer"))
  await newer
  assert.deepEqual(played, ["other", "newer"])
})

test("sandbox draft commands target one split and restore focus after closing it", async (t) => {
  const bridge = await import("../platform/composer-bridge.mjs")
  const cleanups = []
  t.after(() => cleanups.reverse().forEach(cleanup => cleanup()))
  const listeners = new Set()
  const window = {
    addEventListener: (_, fn) => listeners.add(fn),
    removeEventListener: (_, fn) => listeners.delete(fn),
    dispatchEvent: event => listeners.forEach(fn => fn(event)),
  }
  const React = {
    useState: value => [value, () => {}],
    useEffect: effect => cleanups.push(effect()),
    useSyncExternalStore: (_, snapshot) => snapshot(),
  }
  const chat = loadModule("features/chat/plugin-chat-extensions.jsx", {
    "../../platform/composer-bridge.mjs": bridge,
    "../../platform/plugins.jsx": { PluginFrontendService: { snapshot: () => ({}) } },
    "../../shared/runtime/services.jsx": { workbenchServices: {} },
  }, { window, React })
  const sandbox = loadModule("shared/iframe/sandbox-bridge.jsx", {
    "../../platform/composer-bridge.mjs": bridge,
  }, { window })
  function mount(chatId) {
    const element = Object.assign(new EventTarget(), { ownerDocument: { activeElement: null }, contains: () => false })
    const draftRef = { current: chatId }
    chat.WbcPluginComposerItems({
      projectId: "p", chatId, draftRef, setDraft: text => { draftRef.current = text },
      taRef: { current: { closest: () => element } },
    })
    return { element, draftRef }
  }
  const a = mount("a")
  const b = mount("b")
  const ctx = { projectId: "p", packId: "demo", hostCapabilities: ["composer_draft"] }
  b.element.dispatchEvent(new Event("focusin"))
  await sandbox.dispatchPluginHostCall("composer.setDraft", { text: "changed" }, ctx)
  assert.equal(b.draftRef.current, "changed")
  assert.equal(a.draftRef.current, "a")
  const scoped = { ...ctx, composerElement: a.element }
  assert.equal((await sandbox.dispatchPluginHostCall("composer.getDraft", {}, scoped)).text, "a")
  await sandbox.dispatchPluginHostCall("composer.insertText", { text: "extra" }, scoped)
  assert.equal(a.draftRef.current, "a extra")
  assert.equal(bridge.getComposerDraft(), "changed")
  cleanups.pop()()
  assert.equal(bridge.getComposerDraft(), "a extra")
})

test("plugin slots inspectSlots reports load/render/missing errors, untrusted/safe-mode, and mounted geometry", async () => {
  const store = new Map()
  const reported = []
  const snapHolder = {
    workbenchUiSlots: [
      { id: "p/ok", pack_id: "p", entry: "ui/ok.mjs", slots: ["chat.composer.above"], trusted: true, order: 1 },
      { id: "p/bad", pack_id: "p", entry: "ui/bad.mjs", slots: ["shell.overlay"], trusted: true, order: 2 },
      { id: "p/miss", pack_id: "p", entry: "ui/miss.mjs", slots: ["topbar.left"], trusted: true, order: 3 },
      { id: "p/untrusted", pack_id: "p", entry: "ui/u.mjs", slots: ["topbar.right"], trusted: false, order: 4 },
    ],
  }
  const sdkMod = loadModule("platform/plugin-sdk.jsx", {
    "../shared/overlay/anchored-popover.jsx": { AnchoredPopoverPortal: () => null, useAnchoredPopover: () => ({}), useBrowserOverlayGuard: () => {} },
    "../shared/icons/icon-registry.jsx": { WorkbenchIcon: () => null, resolvePackAssetUrl: (p, a) => `/api/plugins/packs/${p}/assets/${a}` },
    "../shared/iframe/sandbox-bridge.jsx": { isAllowedPluginEventTopic: () => true },
    "./composer-bridge.mjs": { getComposerDraft: () => "", setComposerDraft: () => true, insertComposerText: () => true, attachComposerChip: () => true, focusComposer: () => true },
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
  }, {
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    },
  })

  const fakeBox = { getBoundingClientRect: () => ({ left: 80, top: 660, right: 920, bottom: 740, width: 840, height: 80 }) }
  const fakePetChild = {
    getBoundingClientRect: () => ({ left: 450, top: 571, right: 590, bottom: 660, width: 140, height: 89 }),
  }
  const fakeEnd = {}
  const fakeRoot = {
    tagName: "DIV",
    className: "cpb-slot",
    nextElementSibling: fakeEnd,
    getBoundingClientRect: () => ({ left: 80, top: 626, right: 920, bottom: 660, width: 840, height: 34 }),
    querySelectorAll: () => [fakePetChild],
    closest: (sel) => (sel === ".wbc-composer" ? { querySelector: (s) => (s === ".wbc-composer-box" ? fakeBox : null) } : null),
  }
  const fakeStart = { nextElementSibling: fakeRoot }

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
    window: {
      innerWidth: 1200,
      innerHeight: 800,
      location: { search: "" },
      getComputedStyle: () => ({ position: "relative", zIndex: "2", overflow: "visible", pointerEvents: "none", opacity: "1", display: "block", visibility: "visible", animationName: "none" }),
      dispatchEvent: () => {},
    },
  })

  const reg = slotsMod.createPluginSlotRegistry(
    async (url) => {
      if (url.includes("bad.mjs")) throw new EvalError("CSP blocked eval")
      if (url.includes("miss.mjs")) return { register: () => ({ slots: { "wrong.slot": () => null } }) }
      return { register: () => ({ slots: { "chat.composer.above": () => "pet" } }) }
    },
    { reportDiagnostic: (packId, payload) => reported.push({ packId, payload }) },
  )

  await reg.loadSlotContribution(snapHolder.workbenchUiSlots[0])
  await reg.loadSlotContribution(snapHolder.workbenchUiSlots[1])
  await reg.loadSlotContribution(snapHolder.workbenchUiSlots[2])

  const inst = { packId: "p", entry: "ui/ok.mjs", slotName: "chat.composer.above", startRef: { current: fakeStart }, endRef: { current: fakeEnd } }
  reg.registerMountedInstance(inst)

  const snap = plain(reg.inspectSlots("p"))
  assert.equal(snap.ok, true)
  assert.equal(snap.safe_mode, false)
  const byEntry = Object.fromEntries(snap.slots.map((s) => [s.entry, s]))
  assert.equal(byEntry["ui/ok.mjs"].status, "ready")
  assert.equal(byEntry["ui/ok.mjs"].mounted_count, 1)
  assert.equal(byEntry["ui/ok.mjs"].instances[0].visible, true)
  assert.equal(byEntry["ui/ok.mjs"].instances[0].visual_rect.height, 89)
  assert.equal(byEntry["ui/ok.mjs"].instances[0].anchor.gap_bottom_to_anchor_top, 0)

  assert.equal(byEntry["ui/bad.mjs"].status, "load_error")
  assert.equal(byEntry["ui/bad.mjs"].error.name, "EvalError")
  assert.equal(byEntry["ui/miss.mjs"].status, "missing_slot_export")
  assert.equal(byEntry["ui/u.mjs"].status, "untrusted")

  // Passive reports were sent for load_error and missing_slot_export
  assert.equal(reported.some((r) => r.payload.status === "load_error" && r.payload.error.name === "EvalError"), true)
  assert.equal(reported.some((r) => r.payload.status === "missing_slot_export"), true)

  // Render error overrides ready status
  reg.recordRenderError("p", "ui/ok.mjs", "chat.composer.above", new TypeError("boom"))
  const afterErr = plain(reg.inspectSlots("p")).slots.find((s) => s.entry === "ui/ok.mjs")
  assert.equal(afterErr.status, "render_error")
  assert.equal(afterErr.error.name, "TypeError")
  reg.clearRenderError("p", "ui/ok.mjs", "chat.composer.above")
  assert.equal(plain(reg.inspectSlots("p")).slots.find((s) => s.entry === "ui/ok.mjs").status, "ready")
  reg.unregisterMountedInstance(inst)
})

function slotHarness() {
  const item = { id: "p/widget", pack_id: "p", entry: "ui/slots.mjs", slots: ["shell.overlay"], trusted: true, revision: "v1" }
  const snap = { workbenchUiSlots: [item] }
  const service = { snapshot: () => snap, subscribe: () => () => {} }
  const mod = loadModule("platform/plugin-slots.jsx", {
    "./plugins.jsx": { PluginFrontendService: service },
    "./plugin-sdk.jsx": { createPluginSdk: () => ({ sdk: {}, dispose() {} }) },
  })
  return { item, snap, service, mod }
}

test("a same-path widget update invalidates the entry and its relative imports but a refresh does not", async () => {
  const { item, snap, mod } = slotHarness()
  const urls = [], disposed = [], reports = []
  const reg = mod.createPluginSlotRegistry(async url => {
    urls.push(url)
    const version = urls.length
    return { register: () => ({ slots: { "shell.overlay": () => version }, dispose: () => disposed.push(version) }) }
  }, { reportDiagnostic: (_, payload) => reports.push(payload) })
  await reg.loadSlotContribution(item)
  reg.reconcileWithRegistry(snap)
  await reg.loadSlotContribution({ ...item })
  assert.equal(urls.length, 1)
  reg.recordRenderError("p", item.entry, "shell.overlay", new Error("v1 failed"))
  const next = { ...item, revision: "v2" }
  snap.workbenchUiSlots = [next]
  reg.reconcileWithRegistry(snap)
  assert.deepEqual(disposed, [1])
  assert.equal(reg.inspectSlots("p").slots[0].status, "not_loaded")
  const record = await reg.loadSlotContribution(next)
  assert.equal(record.slots["shell.overlay"](), 2)
  const relative = url => new URL("./impl.mjs", "https://example.org" + url).href
  assert.notEqual(relative(urls[0]), relative(urls[1]))
  assert.equal(reg.inspectSlots("p").slots[0].revision, "v2")
  assert.equal(reports.at(-1).revision, "v2")
  assert.equal(reports.at(-1).status, "ready")
})

test("a superseded import cannot register, publish diagnostics or replace its successor", async () => {
  const { item, snap, mod } = slotHarness()
  const reports = []
  let finish, staleRegistrations = 0
  const reg = mod.createPluginSlotRegistry(url => url.includes("/v1/")
    ? new Promise(resolve => { finish = resolve })
    : {register: () => ({slots: {"shell.overlay": () => "new"}})},
    {reportDiagnostic: (_, payload) => reports.push(payload.revision)})
  const pending = reg.loadSlotContribution(item)
  const next = { ...item, revision: "v2" }
  snap.workbenchUiSlots = [next]
  reg.reconcileWithRegistry(snap)
  await reg.loadSlotContribution(next)
  finish({ register() { staleRegistrations++ } })
  await pending
  assert.equal(staleRegistrations, 0)
  assert.deepEqual(reports, ["v2"])
  assert.equal(reg.getRecord(next).slots["shell.overlay"](), "new")
})

test("re-enabling a recovered widget clears passive render and missing-export errors", async () => {
  const { item, snap, mod } = slotHarness()
  let missing = true
  const reports = []
  const reg = mod.createPluginSlotRegistry(async () => ({
    register: () => ({ slots: missing ? {} : { "shell.overlay": () => null } }),
  }), { reportDiagnostic: (_, payload) => reports.push([payload.slot, payload.status]) })
  await reg.loadSlotContribution(item)
  assert.deepEqual(reports.at(-1), ["shell.overlay", "missing_slot_export"])
  missing = false
  for (const expected of ["missing_slot_export", "render_error"]) {
    assert.equal(reg.inspectSlots("p").slots[0].status, expected)
    reg.reconcileWithRegistry({ workbenchUiSlots: [] })
    reg.reconcileWithRegistry(snap)
    await reg.loadSlotContribution(item)
    assert.deepEqual(reports.at(-1), ["", "ready"])
    assert.equal(reg.inspectSlots("p").slots[0].status, "ready")
    if (expected === "missing_slot_export") reg.recordRenderError("p", item.entry, "shell.overlay", new Error("boom"))
  }
})

test("inspection refreshes stale snapshots and never labels the previous revision current", async () => {
  const { item, snap, service, mod } = slotHarness()
  const next = { ...item, revision: "v2" }
  let refreshes = 0
  service.refresh = async () => { if (++refreshes === 2) snap.workbenchUiSlots = [next] }
  const live = await mod.PluginSlotsService.inspectSlots("p", [next])
  assert.equal(live.slots[0].revision, "v2")
  assert.equal(live.slots[0].status, "not_loaded")
  const stale = await mod.PluginSlotsService.inspectSlots("p", [item])
  assert.equal(stale.ok, false)
  assert.equal(stale.error, "slot_revision_mismatch")
})
