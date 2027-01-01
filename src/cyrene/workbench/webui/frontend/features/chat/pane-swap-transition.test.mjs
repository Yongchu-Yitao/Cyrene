import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import test from "node:test"
import vm from "node:vm"
import { transformSync } from "esbuild"

const source = readFileSync(new URL("./pane-swap-transition.jsx", import.meta.url), "utf8")
const { code } = transformSync(source, { loader: "jsx", format: "cjs" })

function loadSwapModule(env = {}) {
  const exports = {}
  const module = { exports }
  vm.runInNewContext(code, {
    module,
    exports,
    Map,
    Set,
    Math,
    Number,
    performance: env.performance || { now: () => 100 },
    CustomEvent: env.CustomEvent,
    getComputedStyle: env.getComputedStyle || (() => ({ visibility: "visible", opacity: "1", paddingLeft: "8px", paddingRight: "12px" })),
    window: env.window,
  })
  return module.exports
}

function makeCard(id, side, box, visible = true) {
  const attrs = id ? { "data-pane-card-id": id } : {}
  const classes = new Set(id ? ["wbc-pane-card"] : ["wbc-side-card"])
  return {
    style: {},
    ownerDocument: {
      createElement: () => {
        const w = makeCard("", "right", box)
        w.appendChild = () => {}
        return w
      },
    },
    classList: { add: c => classes.add(c), has: c => classes.has(c), contains: c => classes.has(c) },
    parentNode: null,
    getAttribute: k => (k in attrs ? attrs[k] : null),
    setAttribute: (k, v) => { attrs[k] = String(v) },
    removeAttribute: k => { delete attrs[k] },
    getBoundingClientRect: () => ({
      left: 64 + box.left,
      right: 64 + box.left + box.width,
      top: box.top,
      width: visible ? box.width : 0,
      height: box.height,
    }),
    closest: sel => (sel === ".wbc-pane-column.left" ? (side === "left" ? {} : null) : {}),
    querySelector: () => null,
    querySelectorAll: () => [],
    cloneNode() { return makeCard(id, side, box, visible) },
    _setSide(nextSide, nextBox) { side = nextSide; box = nextBox },
  }
}

test("isPaneSwapRestore only matches drill-down restores where a left card returns right", () => {
  const { isPaneSwapRestore } = loadSwapModule()
  const main = { id: "chat:main", kind: "chat" }
  const boost = { id: "boost:1", kind: "boost" }
  const subtask = { id: "chat:sub1", kind: "chat" }
  const subtask2 = { id: "chat:sub2", kind: "chat" }

  assert.equal(
    isPaneSwapRestore({ left: [boost], right: [subtask] }, { left: [main], right: [boost] }),
    true
  )
  assert.equal(
    isPaneSwapRestore({ left: [main], right: [boost] }, { left: [main], right: [] }),
    false
  )
  assert.equal(
    isPaneSwapRestore({ left: [boost], right: [subtask2] }, { left: [boost], right: [subtask] }),
    false
  )
})

test("runPaneSwapTransition slides outgoing, travelling, incoming cards and divider on one clock", () => {
  const frames = []
  let now = 100
  const { runPaneSwapTransition } = loadSwapModule({
    performance: { now: () => now },
    CustomEvent: class CustomEvent { constructor(type, init) { this.type = type; this.detail = init?.detail } },
    window: {
      requestAnimationFrame(cb) { frames.push(cb); return frames.length },
      cancelAnimationFrame() {},
      matchMedia: () => ({ matches: false }),
      ReactDOM: { flushSync: fn => fn() },
    },
  })

  const main = makeCard("chat:main", "left", { left: 8, top: 58, width: 984, height: 930 })
  const boost = makeCard("boost:1", "right", { left: 1004, top: 58, width: 520, height: 930 })
  const subtask = makeCard("chat:sub1", "right", { left: 1004, top: 58, width: 520, height: 930 })
  const resizer = { style: {} }
  let liveCards = [main, boost]
  const ghosts = []
  const layoutAttrs = { "data-resize-collapsed": "column-minimum" }
  const rootAttrs = {}
  const layout = {
    clientLeft: 0,
    clientTop: 0,
    classList: { contains: c => c === "split" },
    getBoundingClientRect: () => ({ left: 64, right: 1600, top: 0, width: 1536, height: 1000 }),
    setAttribute: (k, v) => { layoutAttrs[k] = String(v) },
    removeAttribute: k => { delete layoutAttrs[k] },
    appendChild(node) { node.parentNode = layout; ghosts.push(node) },
    removeChild(node) { const idx = ghosts.indexOf(node); if (idx >= 0) ghosts.splice(idx, 1); node.parentNode = null },
    querySelector: sel => (sel.includes("resizer") ? resizer : null),
    querySelectorAll(sel) {
      if (sel.includes("wbc-pane-swap-ghost")) return ghosts.slice()
      if (sel.includes("wbc-pane-card")) return liveCards.slice()
      return []
    },
  }
  const root = {
    classList: { contains: () => false },
    getBoundingClientRect: () => ({ left: 0, right: 1600, top: 0, width: 1600, height: 1000 }),
    setAttribute: (k, v) => { rootAttrs[k] = String(v) },
    removeAttribute: k => { delete rootAttrs[k] },
    querySelector: sel => (sel === ".wbc-pane-layout" ? layout : null),
  }

  runPaneSwapTransition(root, () => {
    boost._setSide("left", { left: 8, top: 58, width: 984, height: 930 })
    liveCards = [boost, subtask]
  })

  assert.equal(rootAttrs["data-pane-swapping"], "")
  assert.equal(layoutAttrs["data-resize-collapsed"], undefined)
  assert.equal(boost.style.transform, "translate3d(996px, 0px, 0)")
  assert.equal(boost.style.width, "520px")
  assert.equal(subtask.style.transform, "translate3d(532px, 0px, 0)")
  assert.equal(resizer.style.transform, "translate3d(532px, 0px, 0)")
  assert.equal(ghosts.length, 1)
  assert.equal(ghosts[0].getAttribute("data-pane-card-id"), null)

  now = 220
  frames.shift()(now)
  assert.notEqual(boost.style.width, "520px")
  assert.notEqual(ghosts[0].style.transform, "translate3d(0px, 0px, 0)")

  now = 600
  frames.shift()(now)
  assert.equal(rootAttrs["data-pane-swapping"], undefined)
  assert.equal(boost.style.transform, "")
  assert.equal(boost.style.width, "")
  assert.equal(subtask.style.transform, "")
  assert.equal(resizer.style.transform, "")
  assert.equal(ghosts.length, 0)
})

test("closing Boost slides the conversation panel in from offscreen right instead of popping in", () => {
  const frames = []
  let now = 100
  const { runPaneSwapTransition } = loadSwapModule({
    performance: { now: () => now },
    CustomEvent: class CustomEvent { constructor(type, init) { this.type = type; this.detail = init?.detail } },
    window: {
      requestAnimationFrame(cb) { frames.push(cb); return frames.length },
      cancelAnimationFrame() {},
      matchMedia: () => ({ matches: false }),
      ReactDOM: { flushSync: fn => fn() },
    },
  })

  const main = makeCard("chat:main", "left", { left: 8, top: 58, width: 984, height: 930 })
  const boost = makeCard("boost:1", "right", { left: 1004, top: 58, width: 520, height: 930 })
  const sideCard = makeCard("", "right", { left: 1198, top: 58, width: 326, height: 140 })
  let isSplit = true
  let liveCards = [main, boost]
  let sideMounted = false
  const ghosts = []

  const layout = {
    clientLeft: 0,
    clientTop: 0,
    classList: { contains: c => (c === "split" ? isSplit : !isSplit) },
    getBoundingClientRect: () => ({ left: 64, right: isSplit ? 1600 : 1250, top: 0, width: isSplit ? 1536 : 1186, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    appendChild(node) { node.parentNode = layout; ghosts.push(node) },
    removeChild(node) { const idx = ghosts.indexOf(node); if (idx >= 0) ghosts.splice(idx, 1); node.parentNode = null },
    querySelector: () => null,
    querySelectorAll(sel) {
      if (sel.includes("wbc-pane-swap-ghost")) return ghosts.slice()
      if (sel.includes("wbc-pane-card")) return liveCards.slice()
      return []
    },
  }
  const sideContainer = { querySelector: sel => (sel === ".wbc-side-card" ? sideCard : null) }
  const root = {
    classList: { contains: () => false },
    getBoundingClientRect: () => ({ left: 0, right: 1600, top: 0, width: 1600, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    querySelector(sel) {
      if (sel === ".wbc-pane-layout") return layout
      if (sel === ":scope > .wbc-side") return sideMounted ? sideContainer : null
      return null
    },
  }

  runPaneSwapTransition(root, () => {
    isSplit = false
    sideMounted = true
    main._setSide("left", { left: 8, top: 58, width: 1178, height: 930 })
    liveCards = [main]
  })

  // At frame 0, the docked conversation panel is parked offscreen right (+338px) while Boost starts sliding out.
  assert.equal(sideCard.style.transform, "translate3d(338px, 0px, 0)")
  assert.equal(main.style.width, "984px")
  assert.equal(ghosts.length, 1)
  assert.equal(ghosts[0].style.transform, "translate3d(0px, 0px, 0)")

  // Early in the animation (before Boost clears the right edge), the panel stays offscreen right.
  now = 180
  frames.shift()(now)
  assert.equal(sideCard.style.transform, "translate3d(338px, 0px, 0)")

  // Once Boost clears the edge, the conversation panel glides inward toward 0.
  now = 340
  frames.shift()(now)
  assert.notEqual(sideCard.style.transform, "translate3d(338px, 0px, 0)")
  assert.notEqual(sideCard.style.transform, "translate3d(0px, 0px, 0)")

  // Settled: all temporary transforms and ghosts are cleared.
  now = 600
  frames.shift()(now)
  assert.equal(sideCard.style.transform, "")
  assert.equal(main.style.width, "")
  assert.equal(ghosts.length, 0)
})

test("swap marks moving cards, strips ghost browser session ids, and dispatches forced browser layout sync", () => {
  const frames = []
  const events = []
  let now = 100
  const movingAttrs = {}
  const ghostRemoved = []
  const { runPaneSwapTransition } = loadSwapModule({
    performance: { now: () => now },
    CustomEvent: class CustomEvent { constructor(type, init) { this.type = type; this.detail = init?.detail } },
    window: {
      requestAnimationFrame(cb) { frames.push(cb); return frames.length },
      cancelAnimationFrame() {},
      matchMedia: () => ({ matches: false }),
      ReactDOM: { flushSync: fn => fn() },
      dispatchEvent: ev => { events.push(ev) },
    },
  })

  function makeBrowserCard(id, side, box, sessionId) {
    const base = makeCard(id, side, box)
    const innerBrowser = {
      attrs: { "data-browser-session-id": sessionId },
      removeAttribute(k) { delete this.attrs[k]; ghostRemoved.push(k) },
      getAttribute(k) { return this.attrs[k] || null },
    }
    const baseSet = base.setAttribute
    const baseRem = base.removeAttribute
    base.setAttribute = (k, v) => { if (k === "data-pane-swap-moving") movingAttrs[id] = v; baseSet(k, v) }
    base.removeAttribute = k => { if (k === "data-pane-swap-moving") delete movingAttrs[id]; baseRem(k) }
    base.querySelectorAll = sel => (sel.includes("data-browser-session-id") ? [innerBrowser] : [])
    base.cloneNode = () => makeBrowserCard(id, side, box, sessionId)
    base._innerBrowser = innerBrowser
    return base
  }

  const main = makeCard("chat:main", "left", { left: 8, top: 58, width: 984, height: 930 })
  const oldBrowser = makeBrowserCard("browser:1", "right", { left: 1004, top: 58, width: 520, height: 930 }, "chat_1")
  const incomingBrowser = makeBrowserCard("browser:2", "right", { left: 1004, top: 58, width: 520, height: 930 }, "chat_1")
  let liveCards = [main, oldBrowser]
  const ghosts = []
  const layout = {
    clientLeft: 0,
    clientTop: 0,
    classList: { contains: c => c === "split" },
    getBoundingClientRect: () => ({ left: 64, right: 1600, top: 0, width: 1536, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    appendChild(node) { node.parentNode = layout; ghosts.push(node) },
    removeChild(node) { const idx = ghosts.indexOf(node); if (idx >= 0) ghosts.splice(idx, 1); node.parentNode = null },
    querySelector: () => null,
    querySelectorAll(sel) {
      if (sel.includes("wbc-pane-swap-ghost")) return ghosts.slice()
      if (sel.includes("wbc-pane-card")) return liveCards.slice()
      return []
    },
  }
  const root = {
    classList: { contains: () => false },
    getBoundingClientRect: () => ({ left: 0, right: 1600, top: 0, width: 1600, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    querySelector: sel => (sel === ".wbc-pane-layout" ? layout : null),
  }

  runPaneSwapTransition(root, () => {
    liveCards = [main, incomingBrowser]
  })

  assert.equal(movingAttrs["browser:2"], "")
  assert.ok(ghostRemoved.includes("data-browser-session-id"))
  assert.equal(events.length, 0)

  now = 200
  frames.shift()(now)
  assert.equal(movingAttrs["browser:2"], "")
  assert.equal(events.length, 0)

  now = 650
  frames.shift()(now)
  assert.equal(movingAttrs["browser:2"], undefined)
  assert.equal(events.length, 1)
  assert.equal(events[0].type, "workbench:browser-layout")
  assert.equal(events[0].detail.force, true)
})

test("opening a viewer beside a bottom-stuck chat keeps .wbc-thread pinned every frame and notifies swap end", () => {
  const frames = []
  const rootEvents = []
  let now = 100
  const { runPaneSwapTransition } = loadSwapModule({
    performance: { now: () => now },
    CustomEvent: class CustomEvent { constructor(type, init) { this.type = type; this.detail = init?.detail } },
    window: {
      requestAnimationFrame(cb) { frames.push(cb); return frames.length },
      cancelAnimationFrame() {},
      matchMedia: () => ({ matches: false }),
      ReactDOM: { flushSync: fn => fn() },
      dispatchEvent() {},
    },
  })

  const makeThread = (scrollTop, scrollHeight, clientHeight) => ({
    classList: { contains: c => c === "wbc-thread" },
    scrollTop,
    scrollHeight,
    clientHeight,
    getBoundingClientRect: () => ({ top: 60, bottom: 60 + clientHeight }),
    querySelectorAll: () => [],
  })

  let thread = makeThread(3200, 4000, 800)
  const chat = makeCard("chat:main", "left", { left: 8, top: 58, width: 984, height: 930 })
  chat.querySelector = sel => (sel.includes(".wbc-thread") ? thread : null)
  const viewer = makeCard("viewer:1", "right", { left: 616, top: 58, width: 520, height: 930 })
  let isSplit = false
  let liveCards = [chat]
  const layout = {
    clientLeft: 0,
    clientTop: 0,
    classList: { contains: c => (c === "split" ? isSplit : !isSplit) },
    getBoundingClientRect: () => ({ left: 64, right: 1200, top: 0, width: 1136, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    appendChild() {},
    removeChild() {},
    querySelector: () => null,
    querySelectorAll(sel) {
      if (sel.includes("wbc-pane-card")) return liveCards.slice()
      return []
    },
  }
  const root = {
    classList: { contains: () => false },
    getBoundingClientRect: () => ({ left: 0, right: 1200, top: 0, width: 1200, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    dispatchEvent(ev) { rootEvents.push(ev) },
    querySelector: sel => (sel === ".wbc-pane-layout" ? layout : null),
  }

  runPaneSwapTransition(root, () => {
    isSplit = true
    // Simulate WbcMain -> WbcChatSplit remount with a fresh .wbc-thread node.
    thread = makeThread(3200, 4000, 800)
    chat._setSide("left", { left: 8, top: 58, width: 596, height: 930 })
    liveCards = [chat, viewer]
  })

  // Frame 0 pins immediately; mid-animation wrapping increases scrollHeight.
  assert.equal(thread.scrollTop, 4000)
  assert.equal(rootEvents.length, 0)

  thread.scrollHeight = 4600
  now = 240
  frames.shift()(now)
  assert.equal(thread.scrollTop, 4600)
  assert.equal(rootEvents.length, 0)

  thread.scrollHeight = 5100
  now = 650
  frames.shift()(now)
  assert.equal(thread.scrollTop, 5100)
  assert.equal(rootEvents.length, 1)
  assert.equal(rootEvents[0].type, "workbench:pane-swap-end")
})

test("opening a viewer beside a scrolled-up chat anchors the visible reading block across the shrink", () => {
  const frames = []
  let now = 100
  const { runPaneSwapTransition } = loadSwapModule({
    performance: { now: () => now },
    CustomEvent: class CustomEvent { constructor(type, init) { this.type = type; this.detail = init?.detail } },
    window: {
      requestAnimationFrame(cb) { frames.push(cb); return frames.length },
      cancelAnimationFrame() {},
      matchMedia: () => ({ matches: false }),
      ReactDOM: { flushSync: fn => fn() },
      dispatchEvent() {},
    },
  })

  let rowTop = 100
  const makeRow = (topFn) => ({
    isConnected: true,
    hasAttribute: () => false,
    getBoundingClientRect: () => ({ top: topFn(), bottom: topFn() + 120 }),
    querySelectorAll: () => [],
  })
  const makeThread = (scrollTop, rows) => ({
    classList: { contains: c => c === "wbc-thread" },
    scrollTop,
    scrollHeight: 5000,
    clientHeight: 800,
    getBoundingClientRect: () => ({ top: 60, bottom: 860 }),
    querySelectorAll: () => rows,
  })

  const beforeRows = [makeRow(() => -400), makeRow(() => 100)]
  let thread = makeThread(1500, beforeRows)
  const chat = makeCard("chat:main", "left", { left: 8, top: 58, width: 984, height: 930 })
  chat.querySelector = sel => (sel.includes(".wbc-thread") ? thread : null)
  const viewer = makeCard("viewer:1", "right", { left: 616, top: 58, width: 520, height: 930 })
  let isSplit = false
  let liveCards = [chat]
  const layout = {
    clientLeft: 0,
    clientTop: 0,
    classList: { contains: c => (c === "split" ? isSplit : !isSplit) },
    getBoundingClientRect: () => ({ left: 64, right: 1200, top: 0, width: 1136, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    appendChild() {},
    removeChild() {},
    querySelector: () => null,
    querySelectorAll(sel) {
      if (sel.includes("wbc-pane-card")) return liveCards.slice()
      return []
    },
  }
  const root = {
    classList: { contains: () => false },
    getBoundingClientRect: () => ({ left: 0, right: 1200, top: 0, width: 1200, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    dispatchEvent() {},
    querySelector: sel => (sel === ".wbc-pane-layout" ? layout : null),
  }

  runPaneSwapTransition(root, () => {
    isSplit = true
    rowTop = 100
    thread = makeThread(1500, [makeRow(() => -400), makeRow(() => rowTop)])
    chat._setSide("left", { left: 8, top: 58, width: 596, height: 930 })
    liveCards = [chat, viewer]
  })

  // Anchor offset was 100 - 60 = 40px. When text wraps and pushes rowTop to 240, scrollTop compensates by +140.
  rowTop = 240
  now = 240
  frames.shift()(now)
  assert.equal(thread.scrollTop, 1640)
})

test("mutual side-to-side swap animates both cards, keeps column divider steady, and marks the moved card as lead", () => {
  const frames = []
  let now = 100
  const { runPaneSwapTransition } = loadSwapModule({
    performance: { now: () => now },
    CustomEvent: class CustomEvent { constructor(type, init) { this.type = type; this.detail = init?.detail } },
    window: {
      requestAnimationFrame(cb) { frames.push(cb); return frames.length },
      cancelAnimationFrame() {},
      matchMedia: () => ({ matches: false }),
      ReactDOM: { flushSync: fn => fn() },
      dispatchEvent() {},
    },
  })

  const left = makeCard("chat:main", "left", { left: 8, top: 58, width: 984, height: 930 })
  const right = makeCard("viewer:1", "right", { left: 1004, top: 58, width: 520, height: 930 })
  const resizer = { style: {} }
  let liveCards = [left, right]
  const ghosts = []
  const layout = {
    clientLeft: 0,
    clientTop: 0,
    classList: { contains: c => c === "split" },
    getBoundingClientRect: () => ({ left: 64, right: 1600, top: 0, width: 1536, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    appendChild(node) { node.parentNode = layout; ghosts.push(node) },
    removeChild(node) { const idx = ghosts.indexOf(node); if (idx >= 0) ghosts.splice(idx, 1); node.parentNode = null },
    querySelector: sel => (sel.includes("resizer") ? resizer : null),
    querySelectorAll(sel) {
      if (sel.includes("wbc-pane-swap-ghost")) return ghosts.slice()
      if (sel.includes("wbc-pane-card")) return liveCards.slice()
      return []
    },
  }
  const root = {
    classList: { contains: () => false },
    getBoundingClientRect: () => ({ left: 0, right: 1600, top: 0, width: 1600, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    querySelector: sel => (sel === ".wbc-pane-layout" ? layout : null),
  }

  runPaneSwapTransition(root, () => {
    right._setSide("left", { left: 8, top: 58, width: 984, height: 930 })
    left._setSide("right", { left: 1004, top: 58, width: 520, height: 930 })
    liveCards = [right, left]
  }, { cloneOnlyIds: [], allowSingleColumn: true, leadCardId: "viewer:1" })

  assert.equal(ghosts.length, 0)
  assert.equal(right.style.transform, "translate3d(996px, 0px, 0)")
  assert.equal(right.style.width, "520px")
  assert.equal(left.style.transform, "translate3d(-996px, 0px, 0)")
  assert.equal(left.style.width, "984px")
  assert.equal(resizer.style.transform, undefined)
  assert.equal(right.getAttribute("data-pane-swap-lead"), "")
  assert.equal(left.getAttribute("data-pane-swap-lead"), null)

  now = 240
  frames.shift()(now)
  assert.notEqual(right.style.transform, "translate3d(996px, 0px, 0)")
  assert.notEqual(left.style.transform, "translate3d(-996px, 0px, 0)")

  now = 650
  frames.shift()(now)
  assert.equal(right.style.transform, "")
  assert.equal(right.style.width, "")
  assert.equal(left.style.transform, "")
  assert.equal(left.style.width, "")
  assert.equal(right.getAttribute("data-pane-swap-lead"), null)
  assert.equal(right.getAttribute("data-pane-swap-moving"), null)
})

test("single-column vertical flip animates when allowSingleColumn is set", () => {
  const frames = []
  let now = 100
  const { runPaneSwapTransition } = loadSwapModule({
    performance: { now: () => now },
    CustomEvent: class CustomEvent { constructor(type, init) { this.type = type; this.detail = init?.detail } },
    window: {
      requestAnimationFrame(cb) { frames.push(cb); return frames.length },
      cancelAnimationFrame() {},
      matchMedia: () => ({ matches: false }),
      ReactDOM: { flushSync: fn => fn() },
      dispatchEvent() {},
    },
  })

  const top = makeCard("chat:main", "left", { left: 8, top: 58, width: 1178, height: 300 })
  const bottom = makeCard("viewer:1", "left", { left: 8, top: 370, width: 1178, height: 618 })
  let liveCards = [top, bottom]
  const layout = {
    clientLeft: 0,
    clientTop: 0,
    classList: { contains: c => c === "single" },
    getBoundingClientRect: () => ({ left: 64, right: 1250, top: 0, width: 1186, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    appendChild() {},
    removeChild() {},
    querySelector: () => null,
    querySelectorAll(sel) {
      if (sel.includes("wbc-pane-card")) return liveCards.slice()
      return []
    },
  }
  const root = {
    classList: { contains: () => false },
    getBoundingClientRect: () => ({ left: 0, right: 1250, top: 0, width: 1250, height: 1000 }),
    setAttribute() {},
    removeAttribute() {},
    querySelector: sel => (sel === ".wbc-pane-layout" ? layout : null),
  }

  runPaneSwapTransition(root, () => {
    bottom._setSide("left", { left: 8, top: 58, width: 1178, height: 300 })
    top._setSide("left", { left: 8, top: 370, width: 1178, height: 618 })
    liveCards = [bottom, top]
  }, { cloneOnlyIds: [], allowSingleColumn: true, leadCardId: "viewer:1" })

  assert.equal(bottom.style.transform, "translate3d(0px, 312px, 0)")
  assert.equal(bottom.style.height, "618px")
  assert.equal(top.style.transform, "translate3d(0px, -312px, 0)")
  assert.equal(top.style.height, "300px")
  assert.equal(bottom.getAttribute("data-pane-swap-lead"), "")

  now = 240
  frames.shift()(now)
  assert.notEqual(bottom.style.transform, "translate3d(0px, 312px, 0)")
  assert.notEqual(top.style.transform, "translate3d(0px, -312px, 0)")

  now = 650
  frames.shift()(now)
  assert.equal(bottom.style.transform, "")
  assert.equal(bottom.style.height, "")
  assert.equal(top.style.transform, "")
  assert.equal(top.style.height, "")
})

test("runPaneSwapTransition clears data-pane-swapping if commit throws", () => {
  const { runPaneSwapTransition } = loadSwapModule({
    window: {
      requestAnimationFrame() { return 1 },
      cancelAnimationFrame() {},
      matchMedia: () => ({ matches: false }),
      ReactDOM: { flushSync: fn => fn() },
    },
  })

  const rootAttrs = {}
  const layout = {
    clientLeft: 0,
    clientTop: 0,
    classList: { contains: c => c === "split" },
    getBoundingClientRect: () => ({ left: 64, right: 1600, top: 0, width: 1536, height: 1000 }),
    querySelectorAll: () => [],
  }
  const root = {
    classList: { contains: () => false },
    setAttribute: (k, v) => { rootAttrs[k] = String(v) },
    removeAttribute: k => { delete rootAttrs[k] },
    querySelector: sel => (sel === ".wbc-pane-layout" ? layout : null),
  }

  assert.throws(() => runPaneSwapTransition(root, () => { throw new Error("boom") }), /boom/)
  assert.equal(rootAttrs["data-pane-swapping"], undefined)
})

test("data-pane-swapping keeps the composer box opaque while backdrop-filter is suspended", () => {
  const chatCss = readFileSync(new URL("./chat.css", import.meta.url), "utf8")
  const composerSwapRule = chatCss.match(/\.wbc-page\[data-pane-swapping\]\s+:is\(\.wbc-composer-box\)\s*\{([^}]*)\}/)
  assert.ok(composerSwapRule, "expected an explicit opaque background rule for .wbc-page[data-pane-swapping] :is(.wbc-composer-box)")
  const body = composerSwapRule[1]
  assert.match(body, /background\s*:/, "expected background declaration on swapping composer box")
  assert.match(body, /--wbc-composer-glass-background/, "expected composer glass fill to be composited over an opaque backing")
  assert.match(body, /--wbc-panel-surface/, "expected composer glass fill to composite over the card surface")
  assert.match(body, /--wb-main-bg/, "expected an opaque bottom fallback canvas")
})
