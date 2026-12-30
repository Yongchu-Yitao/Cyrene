import assert from "node:assert/strict"
import fs from "node:fs"
import test from "node:test"
import vm from "node:vm"
import { transformSync } from "esbuild"
import {
  hasLiveBrowserReplacement,
  isBrowserSurfaceMoving,
  isBrowserSurfaceOffscreen,
  isLaunchScreenActive,
  shouldHideBrowserSurface,
  subscribeBrowserContainerMotion,
} from "../shared/browser/surface-geometry.mjs"

test("isBrowserSurfaceMoving detects data-pane-swap-moving ancestors", () => {
  assert.equal(isBrowserSurfaceMoving(null), false)
  assert.equal(isBrowserSurfaceMoving({ closest: () => null }), false)
  assert.equal(isBrowserSurfaceMoving({ closest: sel => (sel === "[data-pane-swap-moving]" ? {} : null) }), true)
})

test("isBrowserSurfaceOffscreen rejects empty and offscreen rects", () => {
  assert.equal(isBrowserSurfaceOffscreen(null, 1280, 800), true)
  assert.equal(isBrowserSurfaceOffscreen({ left: 100, top: 100, right: 105, bottom: 300, width: 5, height: 200 }, 1280, 800), true)
  assert.equal(isBrowserSurfaceOffscreen({ left: 1280, top: 100, right: 1800, bottom: 700, width: 520, height: 600 }, 1280, 800), true)
  assert.equal(isBrowserSurfaceOffscreen({ left: -520, top: 100, right: 0, bottom: 700, width: 520, height: 600 }, 1280, 800), true)
  assert.equal(isBrowserSurfaceOffscreen({ left: 700, top: 80, right: 1220, bottom: 760, width: 520, height: 680 }, 1280, 800), false)
})

test("shouldHideBrowserSurface hides moving, obscured, interacting, or offscreen surfaces", () => {
  const onScreenRect = { left: 700, top: 80, right: 1220, bottom: 760, width: 520, height: 680 }
  const offScreenRect = { left: 1290, top: 80, right: 1810, bottom: 760, width: 520, height: 680 }
  const idleNode = { closest: () => null }
  const movingNode = { closest: sel => (sel === "[data-pane-swap-moving]" ? {} : null) }
  const win = { innerWidth: 1280, innerHeight: 800 }

  assert.equal(shouldHideBrowserSurface(true, false, false, idleNode, onScreenRect, win), false)
  assert.equal(shouldHideBrowserSurface(false, false, false, idleNode, onScreenRect, win), true)
  assert.equal(shouldHideBrowserSurface(true, true, false, idleNode, onScreenRect, win), true)
  assert.equal(shouldHideBrowserSurface(true, false, true, idleNode, onScreenRect, win), true)
  assert.equal(shouldHideBrowserSurface(true, false, false, movingNode, onScreenRect, win), true)
  assert.equal(shouldHideBrowserSurface(true, false, false, idleNode, offScreenRect, win), true)
})

test("hasLiveBrowserReplacement ignores the leaving node and swap ghosts", () => {
  const leaving = { getAttribute: () => "chat_1", closest: () => null }
  const ghost = { getAttribute: () => "chat_1", closest: sel => (sel === ".wbc-pane-swap-ghost" ? {} : null) }
  const otherSession = { getAttribute: () => "chat_2", closest: () => null }
  const liveReplacement = { getAttribute: () => "chat_1", closest: () => null }

  assert.equal(hasLiveBrowserReplacement({ querySelectorAll: () => [leaving, ghost, otherSession] }, leaving, "chat_1"), false)
  assert.equal(hasLiveBrowserReplacement({ querySelectorAll: () => [leaving, ghost, liveReplacement] }, leaving, "chat_1"), true)
})

test("subscribeBrowserContainerMotion listens for card animationend and track transitionend and cleans up", () => {
  function makeTarget() {
    const listeners = new Map()
    return {
      addEventListener(type, fn) { listeners.set(type, fn) },
      removeEventListener(type, fn) { if (listeners.get(type) === fn) listeners.delete(type) },
      emit(type, event) { const fn = listeners.get(type); if (fn) fn(event) },
      size: () => listeners.size,
    }
  }
  const card = makeTarget()
  const column = makeTarget()
  const layout = makeTarget()
  const node = {
    closest(sel) {
      if (sel === ".wbc-pane-card") return card
      if (sel === ".wbc-pane-column") return column
      if (sel === ".wbc-pane-layout") return layout
      return null
    },
  }
  let settled = 0
  const unsubscribe = subscribeBrowserContainerMotion(node, () => { settled += 1 })
  card.emit("animationend", { target: {} })
  assert.equal(settled, 0)
  card.emit("animationend", { target: card })
  assert.equal(settled, 1)
  layout.emit("transitionend", { target: layout, propertyName: "opacity" })
  assert.equal(settled, 1)
  layout.emit("transitionend", { target: layout, propertyName: "grid-template-columns" })
  assert.equal(settled, 2)
  column.emit("transitionend", { target: column, propertyName: "grid-template-rows" })
  assert.equal(settled, 3)

  unsubscribe()
  assert.equal(card.size(), 0)
  assert.equal(column.size(), 0)
  assert.equal(layout.size(), 0)
})

test("isLaunchScreenActive and shouldHideBrowserSurface keep native views hidden during launch screen", () => {
  const onScreenRect = { left: 700, top: 80, right: 1220, bottom: 760, width: 520, height: 680 }
  const activeDatasetDoc = { documentElement: { dataset: { launchScreen: "active" } }, getElementById: () => null }
  const activeElementDoc = { documentElement: { dataset: {} }, getElementById: id => (id === "cyrene-launch-screen" ? {} : null) }
  const readyDoc = { documentElement: { dataset: {} }, getElementById: () => null }
  const idleNode = doc => ({ closest: () => null, ownerDocument: doc })

  assert.equal(isLaunchScreenActive(null), false)
  assert.equal(isLaunchScreenActive(activeDatasetDoc), true)
  assert.equal(isLaunchScreenActive(activeElementDoc), true)
  assert.equal(isLaunchScreenActive(readyDoc), false)

  assert.equal(shouldHideBrowserSurface(true, false, false, idleNode(activeDatasetDoc), onScreenRect, { innerWidth: 1280, innerHeight: 800 }), true)
  assert.equal(shouldHideBrowserSurface(true, false, false, idleNode(activeElementDoc), onScreenRect, { innerWidth: 1280, innerHeight: 800 }), true)
  assert.equal(shouldHideBrowserSurface(true, false, false, idleNode(readyDoc), onScreenRect, { innerWidth: 1280, innerHeight: 800 }), false)
})

test("browser overlay coordinator holds native obscurity until launch screen hides", async () => {
  const source = fs.readFileSync(new URL("../shared/browser/overlays.jsx", import.meta.url), "utf8")
  const listeners = new Map()
  const nativeCalls = []
  const dispatched = []
  const doc = {
    documentElement: { dataset: { launchScreen: "active" } },
    getElementById: id => (id === "cyrene-launch-screen" ? {} : null),
  }
  const win = {
    cyrene: {
      browser: {
        setObscured: value => {
          nativeCalls.push(value)
          return Promise.resolve(null)
        },
      },
    },
    CyreneUI: { register: (_name, svc) => svc },
    addEventListener: (type, fn) => listeners.set(type, fn),
    dispatchEvent: event => dispatched.push(event),
  }
  const context = {
    module: { exports: {} },
    require: () => ({ isLaunchScreenActive }),
    window: win,
    document: doc,
    CustomEvent: function CustomEvent(type, init) { this.type = type; this.detail = init && init.detail },
    console,
  }
  vm.runInNewContext(transformSync(source, { loader: "jsx", format: "cjs" }).code, context)
  const { wbResetBrowserOverlayObscured, wbSetBrowserOverlayObscured } = context.module.exports

  // Mounting workbench resets overlay count, but must NOT unobscure while launch screen is active.
  wbResetBrowserOverlayObscured()
  assert.deepEqual(nativeCalls, [true])
  assert.equal(dispatched.at(-1).detail.obscured, true)
  assert.equal(dispatched.at(-1).detail.preview, false)

  // If a modal opens before launch finishes, dismissing launch screen must still keep obscured=true.
  wbSetBrowserOverlayObscured(1)
  delete doc.documentElement.dataset.launchScreen
  doc.getElementById = () => null
  listeners.get("cyrene:launch-screen-hidden")()
  assert.equal(nativeCalls.at(-1), true)

  // Closing the modal now releases obscurity.
  wbSetBrowserOverlayObscured(-1)
  await new Promise(resolve => setTimeout(resolve, 0))
  assert.equal(nativeCalls.at(-1), false)
  assert.equal(dispatched.at(-1).detail.obscured, false)

  // Fresh launch without any modal releases immediately when launch screen hides.
  doc.documentElement.dataset.launchScreen = "active"
  wbResetBrowserOverlayObscured()
  assert.equal(nativeCalls.at(-1), true)
  delete doc.documentElement.dataset.launchScreen
  listeners.get("cyrene:launch-screen-hidden")()
  await new Promise(resolve => setTimeout(resolve, 0))
  assert.equal(nativeCalls.at(-1), false)
  assert.equal(dispatched.at(-1).detail.obscured, false)

  // Cleanup and a late launch callback must not reveal an invalidated page.
  win.CyrenePageLifecycle = { isInvalidated: () => true }
  wbSetBrowserOverlayObscured(1)
  wbSetBrowserOverlayObscured(-1)
  listeners.get("cyrene:launch-screen-hidden")()
  assert.equal(nativeCalls.at(-1), true)
})
