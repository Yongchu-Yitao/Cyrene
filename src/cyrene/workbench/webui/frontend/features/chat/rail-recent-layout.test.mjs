import assert from "node:assert/strict"
import test from "node:test"
import vm from "node:vm"
import { readFileSync } from "node:fs"
import { transformSync } from "esbuild"
import {
  WBC_DEFAULT_RECENT_OVERVIEW_LIMIT,
  wbcComputeRecentViewportPlan,
  wbcFitRecentCardCount,
  wbcMeasureRecentListMetrics,
} from "./rail-recent-layout.mjs"

function makeElement({
  clientHeight = 0,
  offsetHeight = 0,
  offsetTop = 0,
  rect = null,
  style = {},
  queries = {},
  queryAll = {},
  defaultView = null,
} = {}) {
  const listeners = new Map()
  return {
    clientHeight,
    offsetHeight,
    offsetTop,
    scrollTop: 0,
    _style: style,
    ownerDocument: { defaultView },
    getBoundingClientRect() {
      return rect || { top: offsetTop, height: offsetHeight || clientHeight }
    },
    querySelector(selector) {
      return Object.prototype.hasOwnProperty.call(queries, selector) ? queries[selector] : null
    },
    querySelectorAll(selector) {
      return Object.prototype.hasOwnProperty.call(queryAll, selector) ? queryAll[selector] : []
    },
    addEventListener(name, fn) {
      listeners.set(name, fn)
    },
    removeEventListener(name, fn) {
      if (listeners.get(name) === fn) listeners.delete(name)
    },
    _listeners: listeners,
  }
}

function makePrimaryFixture({
  primaryHeight = 760,
  pinnedHeight = 0,
  cardCount = 2,
  cardHeight = 44,
  cardMargin = 1,
  cardGap = 2,
  dockHeight = 38,
  includeShowAll = true,
  hoverScaleFirstCard = false,
} = {}) {
  const defaultView = {
    getComputedStyle(element) {
      return element && element._style ? element._style : {}
    },
  }
  const stride = cardHeight + cardMargin * 2 + cardGap
  const cards = Array.from({ length: cardCount }, (_, index) => {
    const scaledRectHeight = hoverScaleFirstCard && index === 0 ? cardHeight * 1.01 : cardHeight
    return makeElement({
      offsetHeight: cardHeight,
      offsetTop: index * stride,
      rect: { top: 40 + index * stride, height: scaledRectHeight },
      style: { marginTop: `${cardMargin}px`, marginBottom: `${cardMargin}px` },
      defaultView,
    })
  })
  const itemsEl = makeElement({ style: { rowGap: `${cardGap}px` }, defaultView })
  const labelEl = makeElement({ offsetHeight: 30, defaultView })
  const recentSection = makeElement({
    style: { paddingTop: pinnedHeight > 0 ? "4px" : "0px", paddingBottom: "6px", rowGap: "2px" },
    queries: {
      ".wbc-rail-section-label": labelEl,
      ".wbc-rail-section-items": itemsEl,
    },
    queryAll: {
      ".wbc-rail-section-items > .wbc-chat-card": cards,
    },
    defaultView,
  })
  const pinnedSection = pinnedHeight > 0 ? makeElement({ offsetHeight: pinnedHeight, defaultView }) : null
  const showAllDock = includeShowAll
    ? makeElement({
        offsetHeight: dockHeight,
        style: { marginTop: "0px", marginBottom: "0px" },
        defaultView,
      })
    : null
  const primary = makeElement({
    clientHeight: primaryHeight,
    style: { paddingTop: "0px", paddingBottom: "0px" },
    queries: {
      ".wbc-rail-section-pinned": pinnedSection,
      ".wbc-rail-section-recent": recentSection,
      ".wbc-rail-show-all-dock": showAllDock,
      ".wbc-rail-show-all": showAllDock,
      ".wbc-rail-section-recent .wbc-chat-card": cards[0] || null,
    },
    defaultView,
  })
  const list = makeElement({
    clientHeight: primaryHeight,
    queries: { ".wbc-chat-list-primary": primary },
    defaultView,
  })
  return { list, primary, pinnedSection, firstCard: cards[0] || null }
}

function runViewportHook(initialProps) {
  const slots = []
  const pending = []
  const observed = new Set()
  let resizeCallback = null
  let nextFrame = 0
  const frames = new Map()
  const windowListeners = new Map()
  let index = 0
  let dirty = false
  let props = initialProps
  let result = null

  const dependencies = {
    useWbcState(initial) {
      const slotIndex = index++
      if (!slots[slotIndex]) {
        slots[slotIndex] = { value: typeof initial === "function" ? initial() : initial }
      }
      slots[slotIndex].setter ||= (update) => {
        const next = typeof update === "function" ? update(slots[slotIndex].value) : update
        if (!Object.is(next, slots[slotIndex].value)) {
          slots[slotIndex].value = next
          dirty = true
        }
      }
      return [slots[slotIndex].value, slots[slotIndex].setter]
    },
    useWbcLayoutEffect(effect, deps) {
      const slotIndex = index++
      const previous = slots[slotIndex]
      if (!previous || !deps || deps.some((value, depIndex) => !Object.is(value, previous.deps?.[depIndex]))) {
        pending.push(() => {
          previous?.cleanup?.()
          slots[slotIndex] = { deps, cleanup: effect() }
        })
      }
    },
    WBC_DEFAULT_RECENT_OVERVIEW_LIMIT,
    wbcComputeRecentViewportPlan,
    wbcMeasureRecentListMetrics,
  }

  class MockResizeObserver {
    constructor(callback) {
      resizeCallback = callback
    }
    observe(target) {
      observed.add(target)
    }
    disconnect() {
      observed.clear()
    }
  }

  const windowObj = {
    addEventListener(name, fn) {
      windowListeners.set(name, fn)
    },
    removeEventListener(name, fn) {
      if (windowListeners.get(name) === fn) windowListeners.delete(name)
    },
    requestAnimationFrame(fn) {
      const id = ++nextFrame
      frames.set(id, fn)
      return id
    },
    cancelAnimationFrame(id) {
      frames.delete(id)
    },
  }

  const context = {
    module: { exports: {} },
    require: () => dependencies,
    window: windowObj,
    ResizeObserver: MockResizeObserver,
  }
  const src = readFileSync(new URL("./rail-viewport.jsx", import.meta.url), "utf8")
  vm.runInNewContext(transformSync(src, { loader: "jsx", format: "cjs" }).code, context)
  const { useWbcRailViewport } = context.module.exports

  function flush() {
    for (let turn = 0; turn < 20; turn++) {
      dirty = false
      index = 0
      result = useWbcRailViewport(props)
      for (const run of pending.splice(0)) run()
      if (!dirty) return result
    }
    throw new Error("Viewport hook did not settle")
  }

  function flushFrames() {
    const queued = [...frames.entries()]
    frames.clear()
    for (const [, fn] of queued) fn()
    return flush()
  }

  flush()

  return {
    get current() {
      return result
    },
    observed,
    windowListeners,
    rerender(nextProps) {
      props = nextProps
      return flush()
    },
    triggerResize() {
      if (resizeCallback) resizeCallback()
      return flushFrames()
    },
    unmount() {
      for (const slot of slots) slot?.cleanup?.()
    },
  }
}

test("buffered viewport plan keeps rows stable across normal resizes and enables clipping only on overflow", () => {
  assert.equal(wbcFitRecentCardCount(45, 46, 48), 0)
  assert.equal(wbcFitRecentCardCount(46, 46, 48), 1)
  assert.equal(wbcFitRecentCardCount(93, 46, 48), 1)
  assert.equal(wbcFitRecentCardCount(94, 46, 48), 2)

  // Resizing between 420px and 960px with 233 chats keeps the same buffered renderLimit (36)
  // so rows glide out from the CSS fade mask instead of popping in one by one.
  const shortPlan = wbcComputeRecentViewportPlan({
    viewportHeight: 420,
    pinnedHeight: 0,
    recentChromeHeight: 38,
    cardHeight: 46,
    cardStride: 48,
    showAllHeight: 38,
    totalRecent: 233,
  })
  const mediumPlan = wbcComputeRecentViewportPlan({
    viewportHeight: 960,
    pinnedHeight: 0,
    recentChromeHeight: 38,
    cardHeight: 46,
    cardStride: 48,
    showAllHeight: 38,
    totalRecent: 233,
  })
  assert.equal(shortPlan.clipped, true)
  assert.equal(shortPlan.hasOverflow, true)
  assert.equal(shortPlan.renderLimit, 36)
  assert.equal(mediumPlan.renderLimit, 36)
  assert.ok(mediumPlan.visibleFitCount > shortPlan.visibleFitCount)

  // Very tall vertical 4K monitors expand the offscreen buffer in chunks while keeping >= 10 offscreen rows.
  const tallPlan = wbcComputeRecentViewportPlan({
    viewportHeight: 1400,
    pinnedHeight: 0,
    recentChromeHeight: 38,
    cardHeight: 46,
    cardStride: 48,
    showAllHeight: 38,
    totalRecent: 233,
  })
  assert.equal(tallPlan.clipped, true)
  assert.equal(tallPlan.renderLimit, 48)

  // When pinned chats squeeze recent below 1 card + pill, clipping disables so scrolling stays accessible.
  const squeezedPlan = wbcComputeRecentViewportPlan({
    viewportHeight: 120,
    pinnedHeight: 60,
    recentChromeHeight: 38,
    cardHeight: 46,
    cardStride: 48,
    showAllHeight: 38,
    totalRecent: 48,
  })
  assert.equal(squeezedPlan.hasOverflow, true)
  assert.equal(squeezedPlan.clipped, false)
  assert.equal(squeezedPlan.renderLimit, 1)
})

test("viewport plan hides the pill and clip mask when all recent chats fit", () => {
  // 760 - 38 = 722px fits 15 cards completely (46 + 14*48 = 718 <= 722).
  const fits = wbcComputeRecentViewportPlan({
    viewportHeight: 760,
    pinnedHeight: 0,
    recentChromeHeight: 38,
    cardHeight: 46,
    cardStride: 48,
    showAllHeight: 38,
    totalRecent: 15,
  })
  assert.equal(fits.hasOverflow, false)
  assert.equal(fits.clipped, false)

  // Adding a 16th chat overflows 722px, activating smooth bottom clipping & the show-all pill.
  const overflows = wbcComputeRecentViewportPlan({
    viewportHeight: 760,
    pinnedHeight: 0,
    recentChromeHeight: 38,
    cardHeight: 46,
    cardStride: 48,
    showAllHeight: 38,
    totalRecent: 16,
  })
  assert.equal(overflows.hasOverflow, true)
  assert.equal(overflows.clipped, true)
})

test("DOM measurement ignores hover transform scale and reads dock footprint", () => {
  const scaled = makePrimaryFixture({ primaryHeight: 760, pinnedHeight: 140, cardCount: 2, hoverScaleFirstCard: true })
  const metrics = wbcMeasureRecentListMetrics(scaled.primary)
  assert.deepEqual(metrics, {
    viewportHeight: 760,
    pinnedHeight: 140,
    recentChromeHeight: 42,
    cardHeight: 46,
    cardStride: 48,
    showAllHeight: 38,
  })

  const hidden = makePrimaryFixture({ primaryHeight: 0 })
  assert.equal(wbcMeasureRecentListMetrics(hidden.primary), null)
})

test("useWbcRailViewport stays smoothly clipped during chat-group resizes and toggles overflow cleanly", () => {
  const fixture = makePrimaryFixture({ primaryHeight: 460, pinnedHeight: 0 })
  const listRef = { current: fixture.list }
  const baseProps = {
    listRef,
    projectId: "proj-1",
    query: "",
    loading: false,
    collapsed: false,
    paused: false,
    showAllRecent: false,
    pinnedCount: 0,
    recentCount: 12,
    groupCount: 2,
    groupLayoutKey: "g1:closed,g2:closed",
  }

  const hook = runViewportHook(baseProps)
  // 12 chats need ~614px; at 460px (with chat groups below) they clip smoothly without popping.
  assert.equal(hook.current.isRecentClipped, true)
  assert.equal(hook.current.recentClippedAttr, "true")
  assert.equal(hook.current.recentOverviewLimit, 36)
  assert.ok(hook.current.recentOverflowCount > 0)
  assert.ok(hook.observed.has(fixture.primary))

  // Dragging the group divider down to 540px still overflows, keeping the exact same renderLimit (no pop).
  fixture.primary.clientHeight = 540
  hook.triggerResize()
  assert.equal(hook.current.isRecentClipped, true)
  assert.equal(hook.current.recentOverviewLimit, 36)

  // Expanding the window to 700px lets all 12 chats fit completely, removing clip and show-all pill.
  fixture.primary.clientHeight = 700
  hook.triggerResize()
  assert.equal(hook.current.isRecentClipped, false)
  assert.equal(hook.current.recentClippedAttr, undefined)
  assert.equal(hook.current.recentOverflowCount, 0)

  // While paused (e.g., dragging a card or expanding project tool), layout state freezes even at height 0.
  hook.rerender({ ...baseProps, paused: true })
  fixture.primary.clientHeight = 0
  hook.triggerResize()
  assert.equal(hook.current.isRecentClipped, false)

  hook.unmount()
  assert.equal(hook.observed.size, 0)
  assert.equal(hook.windowListeners.size, 0)
})

test("WbcHoverMarquee defers measurement to delegated hover when not auto and avoids per-row ResizeObservers", () => {
  const src = readFileSync(new URL("./rail-model.jsx", import.meta.url), "utf8")
  const css = readFileSync(new URL("./chat.css", import.meta.url), "utf8")

  // Idle marquee tracks must not promote hundreds of permanent GPU compositor layers.
  const idleTrackCss = css.split(".wbc-hover-marquee-track {")[1].split("}")[0]
  assert.equal(idleTrackCss.includes("will-change: transform"), false)
  const activeTrackCss = css.split(".wbc-hover-marquee.overflow:hover .wbc-hover-marquee-track,")[1].split("}")[0]
  assert.equal(activeTrackCss.includes("will-change: transform"), true)

  // Verify non-auto WbcHoverMarquee allocates zero ResizeObservers and measures on pointerenter.
  let observerConstructions = 0
  const docListeners = new Map()
  const winListeners = new Map()
  const classSet = new Set()
  const attrs = new Map()
  const styleVars = new Map()
  const track = {
    scrollWidth: 260,
    textContent: "A very long conversation title",
    style: {
      setProperty(k, v) { styleVars.set(k, v) },
      removeProperty(k) { styleVars.delete(k) },
    },
  }
  const viewport = {
    isConnected: true,
    clientWidth: 120,
    classList: {
      contains: (c) => classSet.has(c),
      toggle: (c, on) => { if (on) classSet.add(c); else classSet.delete(c) },
      remove: (c) => classSet.delete(c),
    },
    setAttribute: (k, v) => attrs.set(k, v),
    removeAttribute: (k) => attrs.delete(k),
    matches: (sel) => sel.includes(".wbc-hover-marquee"),
    querySelector: (sel) => (sel === ".wbc-hover-marquee-track" ? track : null),
  }
  const card = {
    matches: (sel) => sel.includes(".wbc-chat-card"),
    classList: { contains: () => false },
    querySelectorAll: (sel) => (sel === ".wbc-hover-marquee" ? [viewport] : []),
  }
  const effects = []
  const refQueue = [{ current: viewport }, { current: track }]
  let refCursor = 0
  const deps = {
    useWbcRef: () => refQueue[refCursor++] || { current: null },
    useWbcEffect: (fn) => { effects.push(fn) },
    useWbcState: (v) => [v, () => {}],
    useWbcLayoutEffect: () => {},
    useWbcMemo: (fn) => fn(),
    wbcT: (_k, f) => f,
    WBC_ICONS: {},
    workbenchServices: {},
  }
  const context = {
    module: { exports: {} },
    require: () => deps,
    React: { createElement: (type, props, ...children) => ({ type, props, children }) },
    document: {
      addEventListener(name, fn) { docListeners.set(name, fn) },
    },
    window: {
      addEventListener(name, fn) { winListeners.set(name, fn) },
      removeEventListener() {},
    },
    ResizeObserver: class {
      constructor() { observerConstructions += 1 }
      observe() {}
      disconnect() {}
    },
  }
  vm.runInNewContext(transformSync(src, { loader: "jsx", format: "cjs" }).code, context)
  const { WbcHoverMarquee, wbcTrackStateSummary } = context.module.exports

  WbcHoverMarquee({ text: "A very long conversation title", auto: false })
  for (const fn of effects.splice(0)) fn()

  assert.equal(observerConstructions, 0)
  assert.equal(winListeners.size, 0)
  assert.equal(classSet.has("overflow"), false)

  // Hovering the card lazily measures the marquee and applies overflow + CSS vars.
  docListeners.get("pointerenter")({ target: card })
  assert.equal(classSet.has("overflow"), true)
  assert.equal(styleVars.get("--wbc-marquee-distance"), "140px")
  assert.equal(attrs.get("title"), "A very long conversation title")

  // Track state summary cleanly isolates only active chats.
  const summary = wbcTrackStateSummary([
    { chat: { id: "c1" }, state: { kind: "running" } },
    { chat: { id: "c2" }, state: { kind: "attention" } },
  ])
  assert.deepEqual([...summary.idSet], ["c1", "c2"])
  assert.equal(summary.key, "c1:running,c2:attention")
})
