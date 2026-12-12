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
    window: { addEventListener: () => {}, removeEventListener: () => {} },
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
  assert.match(topbar, /<div className="workbench-top-actions">\s*<WorkbenchTopbarRuntimeDock/)
  assert.match(dock, /aria-selected=\{isTerm\}/)
  assert.doesNotMatch(dock, /setTab\("all"\)/)
})
