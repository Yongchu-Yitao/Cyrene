import assert from "node:assert/strict"
import test from "node:test"
import {
  hasLiveBrowserReplacement,
  isBrowserSurfaceMoving,
  isBrowserSurfaceOffscreen,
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
