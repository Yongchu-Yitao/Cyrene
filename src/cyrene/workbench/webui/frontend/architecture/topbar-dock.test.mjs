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
    "../../shared/browser/overlays.jsx": { wbSetBrowserOverlayObscured: () => {} },
    "../../platform/plugins.jsx": { pluginLocalizedField: () => "" },
    "../../workbench-chat.jsx": { wbcSetPluginViewDrag: () => {}, wbcSetResourceDrag: () => {} },
    "./topbar-presentation.jsx": { readTopbarMenuTop: () => 52, readTopbarPortalTheme: () => ({}) },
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
