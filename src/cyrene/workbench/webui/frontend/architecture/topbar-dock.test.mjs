import assert from "node:assert/strict"
import fs from "node:fs"
import path from "node:path"
import test from "node:test"
import vm from "node:vm"
import { fileURLToPath } from "node:url"
import { transformSync } from "esbuild"

const FRONTEND_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")

function loadShellModule(relPath, stubs = {}) {
  const source = fs.readFileSync(path.join(FRONTEND_ROOT, relPath), "utf8")
  const compiled = transformSync(source, { loader: "jsx", format: "cjs", jsx: "transform" }).code
  const moduleObj = { exports: {} }
  const reactStub = {
    useEffect: () => {},
    useLayoutEffect: () => {},
    useRef: (v) => ({ current: v }),
    useState: (v) => [typeof v === "function" ? v() : v, () => {}],
    createElement: () => null,
    Fragment: Symbol("Fragment"),
  }
  const ctx = {
    module: moduleObj,
    exports: moduleObj.exports,
    React: reactStub,
    require: (id) => stubs[id] || {},
    window: { innerWidth: 1024, innerHeight: 210, addEventListener: () => {}, removeEventListener: () => {} },
    document: {},
    setTimeout,
    clearTimeout,
  }
  vm.runInNewContext(compiled, ctx)
  return moduleObj.exports
}

test("left gooey cluster splits on work page and merges rightward on other pages", () => {
  const { computeLeftClusterGeometry } = loadShellModule("features/shell/topbar-left-cluster.jsx")

  const splitGeo = computeLeftClusterGeometry("chat", { available: true, view: "chat" }, 108)
  assert.equal(splitGeo.split, true)
  assert.equal(splitGeo.satWidth, 66)
  assert.equal(splitGeo.satGap, 10)
  assert.equal(splitGeo.satStyle.width, "66px")
  assert.equal(splitGeo.satStyle.marginRight, "10px")
  assert.equal(splitGeo.clusterStyle["--wb-left-project-w"], "108px")
  assert.match(splitGeo.clusterCls, /has-view-split/)

  const mergedPageGeo = computeLeftClusterGeometry("schedule", { available: true, view: "chat" }, 108)
  assert.equal(mergedPageGeo.split, false)
  assert.equal(mergedPageGeo.satWidth, 36)
  assert.equal(mergedPageGeo.satGap, -36)
  assert.equal(mergedPageGeo.satStyle.width, "36px")
  assert.equal(mergedPageGeo.satStyle.marginRight, "-36px")
  assert.match(mergedPageGeo.clusterCls, /is-view-merged/)

  const collapsedGeo = computeLeftClusterGeometry("chat", { available: false, view: "chat" }, 108)
  assert.equal(collapsedGeo.split, false)
  assert.equal(collapsedGeo.satGap, -36)
})

test("runtime dock sorts running terminals first and filters exited one-shot terminals", () => {
  const { sortDockTerminals, isPluginToolActive } = loadShellModule("features/shell/topbar-runtime-dock.jsx", {
    "../../shared/runtime/services.jsx": { workbenchServices: {} },
    "../../shared/overlay/anchored-popover.jsx": { AnchoredPopoverPortal: () => null, useAnchoredPopover: () => ({ menu: null, isOpen: false, open: () => {}, close: () => {}, patch: () => {} }) },
    "../../platform/plugins.jsx": { pluginLocalizedField: () => "" },
    "../../workbench-chat.jsx": { wbcSetPluginViewDrag: () => {}, wbcSetResourceDrag: () => {} },
  })

  const sorted = sortDockTerminals([
    { id: "exited-one-shot", launchMode: "one_shot", status: "exited", orderIndex: 0 },
    { id: "idle-shell", launchMode: "interactive", status: "exited", orderIndex: 1 },
    { id: "running-dev", launchMode: "interactive", status: "running", orderIndex: 2 },
    { id: "starting-test", launchMode: "one_shot", status: "starting", orderIndex: 0 },
  ])
  assert.deepEqual(sorted.map((item) => item.id), ["starting-test", "running-dev", "idle-shell"])

  const tool = { pack_id: "cyrene_remote_desktop", view: "desktop" }
  assert.equal(isPluginToolActive(tool, [{ kind: "plugin-view", payload: { packId: "cyrene_remote_desktop", viewId: "desktop" } }]), true)
  assert.equal(isPluginToolActive(tool, [{ kind: "chat", id: "c1" }]), false)
})

test("topbar places left switcher cluster at far-left and runtime dock with dual tabs on the right", () => {
  const topbar = fs.readFileSync(path.join(FRONTEND_ROOT, "features/shell/topbar.jsx"), "utf8")
  const dock = fs.readFileSync(path.join(FRONTEND_ROOT, "features/shell/topbar-runtime-dock.jsx"), "utf8")

  assert.match(topbar, /<WorkbenchTopbarLeftCluster[\s\S]*?<div className="workbench-island workbench-island-project"/)
  assert.match(topbar, /var runtimeDock = \(\s*<WorkbenchTopbarRuntimeDock/)
  assert.match(topbar, /<div className="workbench-top-actions">\s*\{!compact && runtimeDock\}/)
  assert.match(topbar, /<div className="workbench-brand">[\s\S]*?\{!compact && projectControls\}/)
  assert.match(dock, /aria-selected=\{isTerm\}/)
  assert.doesNotMatch(dock, /setTab\("all"\)/)
})

test("narrow rows reserve space for detached controls without double counting merged ones", () => {
  const { wbIslandGeometry } = loadShellModule("features/shell/topbar-island.jsx")
  const topology = { mergedSlotW: 48, pinSplit: false, browserSplit: false }
  const sizes = { mainCore: 300, notifExpanded: 54, statusExpanded: 36, rowWidth: 374 }
  const merged = wbIslandGeometry(topology, sizes, false, false, false)
  assert.equal(merged.mainWidth, 374)
  assert.equal(merged.mainStyle.width, "374px")
  const split = wbIslandGeometry(topology, sizes, true, true, false)
  assert.equal(split.mainWidth + split.notifWidth + split.notifGap + split.statusWidth + split.statusGap, 374)
  // At extreme widths preserve usable buttons, with scrolling local to the row.
  const crowded = wbIslandGeometry(topology, { ...sizes, rowWidth: 260 }, true, true, true)
  assert.ok(crowded.mainWidth >= topology.mergedSlotW + 120)
  const desktop = wbIslandGeometry(topology, { ...sizes, rowWidth: 0 }, false, false, false)
  assert.equal(desktop.mainWidth, 300 + 6 + 36 + 48)
})

test("phones move project, view and runtime controls into the account menu", () => {
  const topbar = fs.readFileSync(path.join(FRONTEND_ROOT, "features/shell/topbar.jsx"), "utf8")
  const styles = ["workbench.css", "features/layout/mobile-drawers.css"]
    .map(name => fs.readFileSync(path.join(FRONTEND_ROOT, name), "utf8")).join("\n")
  assert.match(topbar, /<WorkbenchTopbarIsland\b/)
  assert.match(topbar, /<WorkbenchAvatarMenu\s+tools=\{controls \? <>\{projectControls\}\{controls\}<\/> : null\}/)
  assert.match(topbar, /<WorkbenchTopbarRuntimeDock\s+key="runtime-dock"\s+renderCompact=\{compact \? renderAvatarMenu : null\}/)
  assert.match(topbar, /\{compact \? runtimeDock : renderAvatarMenu\(null\)\}/)
  assert.match(topbar, /\{compact && projectPanel\}/)
  const account = fs.readFileSync(path.join(FRONTEND_ROOT, "features/shell/topbar-account-menu.jsx"), "utf8")
  assert.match(account, /\{visible \? \(\s*<WorkbenchAvatarPopoverBody/)
  assert.match(account, /workbench-avatar-popover-profile[\s\S]*?workbench-avatar-theme-switch[\s\S]*?workbench-avatar-tools[\s\S]*?workbench-avatar-menu-item/)
  assert.doesNotMatch(topbar, /workbench-mobile-(current|more)|workbench-topbar-extra-controls/)
  assert.doesNotMatch(styles, /\.(?:workbench-session-tabs|workbench-runtime-dock|workbench-left-view-sat)\s*\{[^}]*display:\s*none/)
})

test("avatar menu handles outside presses before drawer gestures can suppress mouse events", () => {
  const account = fs.readFileSync(path.join(FRONTEND_ROOT, "features/shell/topbar-account-menu.jsx"), "utf8")
  assert.match(account, /!rootRef\.current\.contains\(event\.target\)\) closeMenu\(\)/)
  assert.match(account, /document\.addEventListener\("pointerdown", onPointer, true\)/)
  assert.match(account, /document\.removeEventListener\("pointerdown", onPointer, true\)/)
})

test("topbar avatar button matches the 36px topbar island height", () => {
  const css = fs.readFileSync(path.join(FRONTEND_ROOT, "workbench.css"), "utf8")
  assert.match(css, /\.workbench-topbar \.workbench-avatar-btn\s*\{[^}]*width:\s*36px;[^}]*height:\s*36px;/)
  assert.match(css, /\.workbench-topbar \.workbench-avatar-btn \.wbp-avatar,\s*\.workbench-topbar \.workbench-avatar-btn \.workbench-avatar\s*\{[^}]*width:\s*36px;[^}]*height:\s*36px;/)

  const Avatar = function Avatar() {}
  const calls = []
  const source = fs.readFileSync(path.join(FRONTEND_ROOT, "features/shell/topbar-account-menu.jsx"), "utf8")
  const compiled = transformSync(source, { loader: "jsx", format: "cjs", jsx: "transform" }).code
  const moduleObj = { exports: {} }
  vm.runInNewContext(compiled, {
    module: moduleObj,
    exports: moduleObj.exports,
    React: {
      useEffect: () => {},
      useRef: (v) => ({ current: v }),
      useState: (v) => [typeof v === "function" ? v() : v, () => {}],
      createElement: (type, props, ...children) => {
        if (type === Avatar) calls.push(props.size)
        return { type, props: { ...(props || {}), children } }
      },
      Fragment: Symbol("Fragment"),
    },
    require: (id) => ({
      "../../shared/runtime/services.jsx": {
        workbenchServices: {
          model: () => ({ initials: () => "S" }),
          profile: () => ({ Avatar }),
        },
      },
      "../../shared/browser/overlays.jsx": { wbSetBrowserOverlayObscured: () => {} },
    })[id] || {},
    window: { addEventListener: () => {}, removeEventListener: () => {} },
    document: {},
    setTimeout,
    clearTimeout,
  })
  moduleObj.exports.WorkbenchAvatarMenu({
    tools: null,
    user: { name: "SYW" },
    activePage: "chat",
    theme: "dark",
    t: (_k, f) => f || "Profile",
  })
  assert.deepEqual(calls, [36, 32])
})

test("only compact tab centers shrink below the desktop minimum in a short window", () => {
  let menu
  const { useTopbarMenus } = loadShellModule("features/shell/topbar-menus.jsx", {
    "../../workbench-chat.jsx": {
      useWbcEffect() {},
      useWbcLayoutEffect() {},
      useWbcRef: current => ({ current }),
      useWbcState: value => [value, next => { if (next) menu = next }],
    },
  })
  for (const compact of [false, true]) {
    menu = null
    const menus = useTopbarMenus({
      compact,
      closeSessionPreview() {},
      readTopbarMenuTop: () => 58,
      readTopbarPortalTheme: () => ({}),
    })
    menus.openOverflowMenu({
      preventDefault() {},
      stopPropagation() {},
      currentTarget: { getBoundingClientRect: () => ({ left: 260, width: 300 }) },
    })
    assert.equal(menu.height, compact ? 136 : 180)
  }
})

test("topbar voice island only shows when assistant voice mode is ready and uses island styling", () => {
  const source = fs.readFileSync(path.join(FRONTEND_ROOT, "features/shell/topbar.jsx"), "utf8")
  const css = fs.readFileSync(path.join(FRONTEND_ROOT, "workbench.css"), "utf8")
  const compiled = transformSync(source + "\nexport { WorkbenchTopbarVoiceIsland };", { loader: "jsx", format: "cjs", jsx: "transform" }).code

  let voiceState = { ready: false, active: false, busy: false, speaking: false }
  let toggled = 0
  const DuplexWaveIcon = function DuplexWaveIcon() {}
  const moduleObj = { exports: {} }
  const reactStub = {
    useEffect: () => {},
    useLayoutEffect: () => {},
    useRef: (v) => ({ current: v }),
    useState: (v) => [typeof v === "function" ? v() : v, () => {}],
    createElement: (type, props, ...children) => ({ type, props: { ...(props || {}), children } }),
    Fragment: Symbol("Fragment"),
  }
  const stubs = {
    "../../shared/runtime/services.jsx": { workbenchServices: { model: () => ({}), i18n: () => ({ use: () => ({ t: (_k, f) => f }) }) } },
    "../../workbench-chat.jsx": {
      AssistantDuplexVoice: {
        snapshot: () => voiceState,
        subscribe: (fn) => { fn(voiceState); return () => {} },
        toggle: () => { toggled += 1 },
      },
      DuplexWaveIcon,
      wbcSetPluginViewDrag: () => {},
    },
  }
  vm.runInNewContext(compiled, {
    module: moduleObj,
    exports: moduleObj.exports,
    React: reactStub,
    require: (id) => stubs[id] || {},
    window: {},
    document: {},
    setTimeout,
    clearTimeout,
  })
  const { WorkbenchTopbarVoiceIsland } = moduleObj.exports
  const t = (_k, fallback) => fallback

  // Hidden when duplex plugin is disabled or API voice is not ready.
  assert.equal(WorkbenchTopbarVoiceIsland({ duplexAvailable: false, t }), null)
  assert.equal(WorkbenchTopbarVoiceIsland({ duplexAvailable: true, t }), null)

  // Visible as a topbar island with DuplexWaveIcon when assistant voice mode is ready.
  voiceState = { ready: true, active: false, busy: false, speaking: false }
  const idle = WorkbenchTopbarVoiceIsland({ duplexAvailable: true, t })
  assert.match(idle.props.className, /\bworkbench-island\b/)
  assert.match(idle.props.className, /\bworkbench-voice-island\b/)
  const idleBtn = idle.props.children[0]
  assert.match(idleBtn.props.className, /\bworkbench-island-inner\b/)
  assert.match(idleBtn.props.className, /\bworkbench-voice-command-btn\b/)
  assert.equal(idleBtn.props["aria-pressed"], false)
  assert.equal(idleBtn.props.disabled, false)
  assert.equal(idleBtn.props.children[0].type, DuplexWaveIcon)
  idleBtn.props.onClick()
  assert.equal(toggled, 1)

  // Active & speaking state updates island classes while keeping DuplexWaveIcon animated.
  voiceState = { ready: true, active: true, busy: false, speaking: true }
  const active = WorkbenchTopbarVoiceIsland({ duplexAvailable: true, t })
  assert.match(active.props.className, /\bis-active\b/)
  assert.match(active.props.className, /\bis-speaking\b/)
  const activeBtn = active.props.children[0]
  assert.equal(activeBtn.props["aria-pressed"], true)
  assert.equal(activeBtn.props.children[0].type, DuplexWaveIcon)

  // CSS styles the voice island to match the 36px topbar islands.
  assert.match(css, /\.workbench-island\.workbench-voice-island\s*\{[^}]*height:\s*36px/)
  assert.match(source, /<WorkbenchTopbarVoiceIsland duplexAvailable=\{duplexAvailable\} t=\{t\} \/>/)
})

test("runtime dock opens non-collection plugins and island split views in the assistant page without switching to chat", () => {
  const dispatched = []
  const openedPages = []
  const rafQueue = []
  const win = {
    innerWidth: 1024,
    innerHeight: 600,
    addEventListener: () => {},
    removeEventListener: () => {},
    requestAnimationFrame: (fn) => { rafQueue.push(fn); return rafQueue.length },
    dispatchEvent: (evt) => { dispatched.push(evt); return true },
  }
  const source = fs.readFileSync(path.join(FRONTEND_ROOT, "features/shell/topbar-runtime-dock.jsx"), "utf8")
  const compiled = transformSync(source, { loader: "jsx", format: "cjs", jsx: "transform" }).code
  const moduleObj = { exports: {} }
  class FakeCustomEvent {
    constructor(type, init = {}) {
      this.type = type
      this.detail = init.detail
      this.cancelable = Boolean(init.cancelable)
      this.defaultPrevented = false
    }
    preventDefault() { this.defaultPrevented = true }
  }
  const stubs = {
    "../../shared/runtime/services.jsx": { workbenchServices: {} },
    "../../shared/browser/overlays.jsx": { wbSetBrowserOverlayObscured: () => {} },
    "../../platform/plugins.jsx": { pluginLocalizedField: () => "" },
    "../../workbench-chat.jsx": { wbcSetPluginViewDrag: () => {}, wbcSetResourceDrag: () => {} },
    "./topbar-presentation.jsx": { readTopbarMenuTop: () => 52, readTopbarPortalTheme: () => ({}) },
  }
  vm.runInNewContext(compiled, {
    module: moduleObj,
    exports: moduleObj.exports,
    React: {
      useEffect: () => {},
      useLayoutEffect: () => {},
      useRef: (v) => ({ current: v }),
      useState: (v) => [typeof v === "function" ? v() : v, () => {}],
      createElement: () => null,
      Fragment: Symbol("Fragment"),
    },
    require: (id) => stubs[id] || {},
    window: win,
    CustomEvent: FakeCustomEvent,
    document: {},
    setTimeout,
    clearTimeout,
  })
  const { resolveRuntimeActionPage, resolveDockDragPage, createRuntimeDockActions } = moduleObj.exports
  const usageTool = { pack_id: "provider_usage", id: "usage", view: "usage", title: "Provider 用量" }
  const collectionTool = { pack_id: "cyrene_remote_desktop", id: "remote_desktop", view: "main", presentation: "collection" }

  assert.equal(resolveRuntimeActionPage({ type: "open-plugin", tool: usageTool }, "cyrene"), "cyrene")
  assert.equal(resolveRuntimeActionPage({ type: "open-plugin", tool: collectionTool }, "cyrene"), "chat")
  assert.equal(resolveRuntimeActionPage({ type: "open-terminal", terminalId: "t1" }, "cyrene"), "chat")
  assert.equal(resolveRuntimeActionPage({ type: "open-plugin", tool: usageTool }, "schedule"), "chat")
  assert.equal(resolveDockDragPage("plugin", "cyrene"), "cyrene")
  assert.equal(resolveDockDragPage("terminal", "cyrene"), "chat")
  assert.equal(resolveDockDragPage("plugin", "schedule"), "chat")

  const actions = createRuntimeDockActions({
    activePage: "cyrene",
    onOpenPage: (page) => openedPages.push(page),
    pop: { close: () => {} },
    islandPop: { close: () => {}, setDragging: () => {} },
    setDragging: () => {},
    refreshTerminals: () => {},
  })

  actions.openPlugin(usageTool)
  assert.deepEqual(openedPages, [])
  assert.equal(dispatched.at(-1).detail.targetPage, "cyrene")
  assert.deepEqual({ ...dispatched.at(-1).detail.openOptions }, {
    replaceWorkspace: false,
    restore: false,
    side: "right",
    ownerScope: "chat",
  })

  actions.openIslandSplitView(
    { pack_id: "provider_usage", id: "usage_island", title: "Provider 用量", popover: { mode: "view", view: "usage" } },
    { state: { period: "live" } }
  )
  assert.deepEqual(openedPages, [])
  assert.equal(dispatched.at(-1).detail.targetPage, "cyrene")
  assert.equal(dispatched.at(-1).detail.tool.view, "usage")

  actions.startDrag("plugin")
  actions.startIslandDrag()
  assert.deepEqual(openedPages, [])

  actions.openPlugin(collectionTool)
  assert.deepEqual(openedPages, ["chat"])
  assert.equal(dispatched.at(-1).detail.targetPage, "chat")

  actions.startDrag("terminal")
  assert.deepEqual(openedPages, ["chat", "chat"])
})
