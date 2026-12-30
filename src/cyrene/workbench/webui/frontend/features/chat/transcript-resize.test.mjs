import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';
import { protectTranscriptResize, protectMarkdownResize } from './transcript-resize.mjs';

function surface() {
  const listeners = new Map();
  return {
    addEventListener(type, fn) { if (!listeners.has(type)) listeners.set(type, new Set()); listeners.get(type).add(fn); },
    dispatchEvent(event) { this.emit(event.type); },
    removeEventListener(type, fn) { listeners.get(type)?.delete(fn); },
    emit(type, extra = {}) { for (const fn of listeners.get(type) || []) fn({ type, target: this, ...extra }); },
    get listeners() { return [...listeners.values()].reduce((n, set) => n + set.size, 0); },
  };
}
function fixture(count = 30, conversationId = "", markdown = false) {
  let selected = false, pip = false, sticking = false, restored = 0;
  const timers = new Map(), frames = new Map();
  const doc = surface();
  doc.defaultView = Object.assign(surface(), {
    requestAnimationFrame(fn) { frames.set(1, fn); return 1; },
    cancelAnimationFrame(id) { frames.delete(id); },
    setTimeout(fn) { timers.set(1, fn); return 1; },
    clearTimeout(id) { timers.delete(id); },
    Event: class { constructor(type) { this.type = type; } },
    getSelection() { return { isCollapsed: !selected }; },
  });
  const rows = Array.from({ length: count }, (_, i) => {
    const attrs = new Map(), styles = new Map();
    return {
      isConnected: true,
      querySelectorAll() { return []; },
      getBoundingClientRect() { return { top: (i - 15) * 100, bottom: (i - 14) * 100, height: 100 }; },
      hasAttribute(name) { return attrs.has(name); },
      setAttribute(name, value) { attrs.set(name, value); },
      removeAttribute(name) { attrs.delete(name); },
      style: { getPropertyValue(name) { return styles.get(name) || ""; }, setProperty(name, value) { styles.set(name, value); }, removeProperty(name) { styles.delete(name); } },
      contains(el) { return el === this; },
      classList: { contains() { return false; } },
      attrs, styles,
    };
  });
  const thread = Object.assign(surface(), {
    ownerDocument: doc, children: rows, scrollTop: 1500, scrollHeight: 3000,
    getBoundingClientRect: () => ({ top: 0, bottom: 400, height: 400 }),
    querySelectorAll: () => rows,
  });
  const page = Object.assign(surface(), { querySelector: () => pip });
  const cleanup = markdown ? protectMarkdownResize(thread, page)
    : protectTranscriptResize(thread, page, () => sticking, () => { restored++; }, conversationId);
  return {
    rows, thread, page, doc, timers, cleanup, frames,
    flushFrames() { while(frames.size) {const fn=frames.get(1);frames.delete(1);fn();} },
    get restored() { return restored; },
    start() { page.emit('transitionrun', { propertyName: 'grid-template-columns' }); },
    end(type = 'transitionend') { page.emit(type, { propertyName: 'grid-template-columns' }); this.flushFrames(); },
    frozen() { return rows.filter(row => row.hasAttribute('data-wbc-resize-frozen')); },
    select() { selected = true; }, pip() { pip = true; }, stick() { sticking = true; },
  };
}

test('only distant history is frozen; final layout restores the live tail', () => {
  const f = fixture();
  f.stick(); f.start();
  assert.ok(f.frozen().length > 0);
  assert.ok(!f.rows[15].attrs.size);
  assert.equal(f.rows[0].styles.get('--wbc-resize-row-height'), '100px');
  f.end();
  assert.equal(f.frozen().length, 0);
  assert.equal(f.thread.scrollTop, 3000);
  assert.equal(f.timers.size, 0);
  assert.ok(f.rows.every(row => !row.styles.size));
  f.cleanup();
});

test('reading anchor is compensated after frozen rows regain their natural height', () => {
  const f = fixture();
  f.start();
  const anchor = f.rows[15];
  anchor.getBoundingClientRect = () => ({ top: f.frozen().length ? 0 : 125, bottom: 225, height: 100 });
  f.end();
  assert.equal(f.thread.scrollTop, 1625);
  f.cleanup();
});

test('short history, selected text and focused rows stay live', () => {
  for (const configure of [f => f.select()]) {
    const f = fixture(); configure(f); f.start(); assert.equal(f.frozen().length, 0); f.cleanup();
  }
  const short = fixture(10);
  for (const row of short.rows) row.getBoundingClientRect = () => ({top:0,bottom:100,height:100});
  short.start(); assert.equal(short.frozen().length, 0); short.cleanup();
  const f = fixture(); f.doc.activeElement = f.rows[0]; f.start();
  assert.equal(f.rows[0].attrs.size, 0); f.cleanup();
});

test('interruptions, cancellation, timeout and cleanup cannot strand hidden messages', () => {
  for (const finish of [
    f => f.end('transitioncancel'), f => f.thread.emit('wheel'),
    f => f.doc.emit('keydown'), f => f.doc.emit('pointerdown'),
    f => { f.timers.get(1)(); f.flushFrames(); }, f => f.cleanup(),
  ]) {
    const f = fixture(); f.start(); assert.ok(f.frozen().length); finish(f);
    assert.equal(f.frozen().length, 0); f.cleanup();
    assert.equal(f.doc.listeners + f.thread.listeners + f.page.listeners, 0);
    assert.equal(f.timers.size, 0);
  }
});

test('unrelated transitions are ignored and repeated starts restore before freezing', () => {
  const f = fixture();
  f.page.emit('transitionrun', { propertyName: 'opacity' });
  f.page.emit('transitionrun', { propertyName: 'grid-template-columns', target: f.thread });
  assert.equal(f.frozen().length, 0);
  f.start(); const count = f.frozen().length; f.start();
  assert.equal(f.frozen().length, count);
  f.end(); assert.equal(f.frozen().length, 0); f.cleanup();
});

test('PiP only keeps its avoided rows live and refreshes avoidance after thaw', () => {
  const f = fixture(); f.pip();
  f.rows[0].classList.contains = name => name === 'wbc-browser-avoid-right';
  f.rows[1].classList.contains = name => name === 'wbc-browser-avoid-left';
  f.start();
  assert.ok(f.frozen().length > 0);
  assert.equal(f.rows[0].attrs.size + f.rows[1].attrs.size, 0);
  assert.equal(f.restored, 0);
  f.end(); assert.equal(f.restored, 1);
  f.cleanup(); assert.equal(f.restored, 1);
});

test('few long replies protect offscreen Markdown blocks and retain an inner reading anchor', () => {
  const f = fixture(2);
  const distant = f.rows[1];
  const visible = {...distant, attrs: new Map()};
  visible.hasAttribute = () => false;
  visible.getBoundingClientRect = () => ({top: distant.attrs.size ? -20 : 80, bottom: 180, height:100});
  const reply = f.rows[0];
  reply.getBoundingClientRect = () => ({top:-3000,bottom:4000,height:7000});
  reply.querySelectorAll = () => [distant, visible];
  f.thread.querySelectorAll = () => [reply];
  f.thread.children = [reply];
  f.start();
  assert.equal(reply.attrs.size, 0);
  assert.ok(distant.attrs.size);
  assert.equal(f.thread.wbcResizeActive, true);
  f.end();
  assert.equal(f.thread.scrollTop, 1600);
  assert.equal(f.thread.wbcResizeActive, false);
  f.cleanup();
});

test('sidebar pointerdown prepares old geometry and transitionrun reuses it', () => {
  const f = fixture();
  const control = {}; f.page.contains = node => node === control;
  f.doc.emit('pointerdown', {target:{closest:()=>control}});
  const count = f.frozen().length;
  assert.ok(count > 0);
  assert.equal(f.restored, 0);
  f.start();
  assert.equal(f.frozen().length, count);
  assert.equal(f.restored, 0);
  f.end(); assert.equal(f.restored, 1); f.cleanup();
});

test('large transcripts thaw in bounded batches rather than a single transitionend task', () => {
  const f = fixture(200); f.start();
  const count = f.frozen().length;
  f.page.emit('transitionend', {propertyName:'grid-template-columns'});
  assert.equal(f.frozen().length, count - 32);
  assert.equal(f.restored, 0);
  assert.equal(f.thread.wbcResizeActive, true);
  f.flushFrames();
  assert.equal(f.frozen().length, 0);
  assert.equal(f.restored, 1);
  f.cleanup(); assert.equal(f.frames.size, 0);
});

test('restoring the right panel through its menu prepares before the state update', () => {
  const f = fixture(); f.doc.defaultView.emit('workbench:show-chat-side');
  assert.ok(f.frozen().length); f.start(); assert.equal(f.restored, 0);
  f.end(); f.cleanup(); assert.equal(f.doc.defaultView.listeners, 0);
});


test('continuous right and split drags retain protection beyond the sidebar timeout', () => {
  for (const split of [false, true]) {
    const f = fixture(200), win = f.doc.defaultView;
    win.emit(split ? 'workbench:split-resize-start' : 'workbench:right-resize', {detail: {phase: 'start'}});
    const count = f.frozen().length;
    assert.ok(count > 32);
    assert.equal(f.timers.size, 0);
    f.page.emit('transitionend', {propertyName: 'grid-template-columns'});
    assert.equal(f.frozen().length, count);
    win.emit(split ? 'workbench:split-resize-end' : 'workbench:right-resize', {detail: {phase: 'end'}});
    assert.equal(f.frozen().length, count, 'wait for the final React size commit');
    f.flushFrames();
    assert.equal(f.frozen().length, 0);
    assert.equal(f.restored, 1);
    f.cleanup();
    assert.equal(win.listeners, 0);
  }
});

test('closing a split prepares before mutation and waits for both grid transitions', () => {
  const f = fixture(200), pane = {matches: () => true};
  f.doc.defaultView.emit('workbench:pane-layout-change');
  const count = f.frozen().length;
  f.start();
  f.page.emit('transitionrun', {target: pane, propertyName: 'grid-template-columns'});
  f.page.emit('transitionend', {target: pane, propertyName: 'grid-template-columns'});
  assert.equal(f.frozen().length, count);
  f.end();
  assert.equal(f.frozen().length, 0);
  f.cleanup();
});

test('losing window focus restores a held separator without leaving hidden history', () => {
  const f = fixture(200);
  f.doc.defaultView.emit('workbench:right-resize', {detail: {phase: 'start'}});
  f.doc.defaultView.emit('blur');
  f.flushFrames();
  assert.equal(f.frozen().length, 0);
  f.cleanup();
});

test('replacement transcript adopts old offscreen heights before its first layout', () => {
  const f = fixture(200, 'chat');
  f.doc.defaultView.emit('workbench:pane-layout-change');
  const count = f.frozen().length;
  f.cleanup();
  assert.equal(f.frozen().length, 0);
  const release = protectTranscriptResize(f.thread, f.page, () => false, () => {}, 'chat');
  assert.equal(f.frozen().length, count);
  f.page.emit('transitionend', {propertyName: 'grid-template-columns'});
  f.flushFrames();
  assert.equal(f.frozen().length, 0);
  release();
});


test('nested disclosure animations defer navigation until both finish, without hiding history', () => {
  const f = fixture();
  const outer = {}, inner = {};
  for (const collapse of [outer, inner]) {
    f.thread.emit('workbench:trace-disclosure', {detail: {anchor: {parentElement: {querySelector: () => collapse}}}});
  }
  assert.equal(f.thread.wbcDisclosureActive, true);
  assert.equal(f.frozen().length, 0);
  f.thread.emit('transitionend', {target: outer, propertyName: 'opacity'});
  assert.equal(f.thread.wbcDisclosureActive, true);
  f.thread.emit('transitionend', {target: outer, propertyName: 'grid-template-rows'});
  assert.equal(f.thread.wbcDisclosureActive, true);
  f.thread.emit('transitionend', {target: inner, propertyName: 'grid-template-rows'});
  assert.equal(f.thread.wbcDisclosureActive, false);
  f.cleanup();
});


test('collapsing details at a stationary bottom hides the button without pulling a reader down', () => {
  const f = fixture();
  const {thread, doc} = f;
  const ref = current => ({current});
  const stickRef = ref(true);
  let visible = false, resize;
  const source = readFileSync(new URL('./conversation.jsx', import.meta.url), 'utf8');
  const end = source.indexOf('  }, [scheduleBrowserAvoidance, scheduleStickyViewportRestore, project');
  const start = source.lastIndexOf('  useWbcEffect(function () {', end);
  const cleanup = vm.runInNewContext(source.slice(start, end) + '  });', {
    useWbcEffect: effect => effect(), window: doc.defaultView, document: {body: {classList: {contains: () => false}}},
    requestAnimationFrame: doc.defaultView.requestAnimationFrame, cancelAnimationFrame: doc.defaultView.cancelAnimationFrame,
    ResizeObserver: class { constructor(fn) { resize = fn; } observe() {} disconnect() {} },
    stageRef: ref(f.page), scrollRef: ref(thread), stickRef, lastObservedScrollTopRef: ref(thread.scrollTop),
    avoidanceRafRef: ref(0), avoidanceApplyingRafRef: ref(0), avoidanceApplyingRef: ref(false),
    avoidanceScrollTimerRef: ref(null), avoidanceScrollingRef: ref(false),
    stickyRestoreRafRef: ref(0), traceDisclosureRafRef: ref(0),
    scheduleBrowserAvoidance() {}, scheduleStickyViewportRestore() {},
    setShowScrollToBottom(show) { visible = show; },
  });
  const collapse = {};
  const anchor = {isConnected: true, parentElement: {querySelector: () => collapse}, getBoundingClientRect: () => ({top: 100})};
  function toggle(expanding, height) {
    thread.emit('workbench:trace-disclosure', {detail: {anchor, expanding}});
    thread.scrollHeight = height;
    f.flushFrames();
    resize();
    assert.equal(stickRef.current, false);
    assert.equal(visible, true);
    thread.emit('transitionend', {target: collapse, propertyName: 'grid-template-rows'});
  }
  thread.clientHeight = 1500;
  toggle(true, 3250);
  assert.equal(visible, true);
  toggle(false, 3000);
  assert.equal(visible, false);
  assert.equal(stickRef.current, true);

  toggle(true, 3250);
  thread.scrollTop -= 60;
  toggle(false, 3000);
  assert.equal(visible, true);
  assert.equal(stickRef.current, false);
  assert.equal(thread.scrollTop, 1440);
  thread.clientHeight += 60;
  resize();
  assert.equal(visible, false);
  assert.equal(stickRef.current, true);
  cleanup();
  f.cleanup();
  assert.equal(thread.listeners, 0);
});

test('document drag freezes distant blocks and preserves the reading anchor after resize', () => {
  const f = fixture(80, "", true);
  f.doc.defaultView.emit('workbench:split-resize-start');
  assert.ok(f.frozen().length > 32);
  assert.equal(f.rows[15].attrs.size, 0);
  assert.equal(f.timers.size, 0);
  const anchor = f.rows[15];
  anchor.getBoundingClientRect = () => ({ top: f.frozen().length ? 0 : 125, bottom: 225, height: 100 });
  f.doc.defaultView.emit('workbench:split-resize-end');
  f.flushFrames();
  assert.equal(f.frozen().length, 0);
  assert.equal(f.thread.scrollTop, 1625);
  f.cleanup();
  assert.equal(f.doc.defaultView.listeners, 0);
});

test('document drag interruption and unmount release every hidden block and subscription', () => {
  for (const finish of [f => f.doc.defaultView.emit('blur'), f => f.thread.emit('wheel'), f => f.cleanup()]) {
    const f = fixture(80, "", true);
    f.doc.defaultView.emit('workbench:split-resize-start');
    assert.ok(f.frozen().length);
    finish(f); f.flushFrames();
    assert.equal(f.frozen().length, 0);
    f.cleanup();
    assert.equal(f.doc.listeners + f.thread.listeners + f.page.listeners + f.doc.defaultView.listeners, 0);
    assert.equal(f.frames.size + f.timers.size, 0);
  }
});

test('drag-close reuses frozen history without a second geometry pass and still restores it', () => {
  const f = fixture(200, 'dragged');
  f.doc.defaultView.emit('workbench:split-resize-start');
  const count = f.frozen().length;
  let reads = 0;
  for (const row of f.rows) {
    const measure = row.getBoundingClientRect;
    row.getBoundingClientRect = () => { reads++; return measure(); };
  }
  f.doc.defaultView.emit('workbench:split-resize-end');
  f.doc.defaultView.emit('workbench:pane-layout-change');
  assert.equal(reads, 0, 'handoff must not thaw and remeasure the transcript');
  assert.equal(f.frozen().length, count);
  f.flushFrames();
  assert.equal(f.frozen().length, 0);
  f.cleanup();
});

test('window resize freezes offscreen history and gradually restores after settle', () => {
  const f = fixture(120);
  f.doc.defaultView.emit('resize');
  assert.ok(f.frozen().length > 32);
  f.doc.defaultView.emit('resize');
  assert.ok(f.frozen().length > 32);
  for (const timer of [...f.timers.values()]) timer();
  f.flushFrames();
  assert.equal(f.frozen().length, 0);
  f.cleanup();
  assert.equal(f.doc.listeners + f.thread.listeners + f.page.listeners + f.doc.defaultView.listeners, 0);
  assert.equal(f.frames.size + f.timers.size, 0);
});

test('disclosure animations do not re-lock sticky scroll or run mid-frame avoidance, and transition margin-bottom smoothly', () => {
  const f = fixture();
  const {thread, doc} = f;
  const ref = current => ({current});
  const stickRef = ref(true);
  const lastObservedScrollTopRef = ref(1500);
  let visible = false, stickyRestores = 0, avoidances = 0, resize;
  const source = readFileSync(new URL('./conversation.jsx', import.meta.url), 'utf8');
  const scrollStart = source.indexOf('  function onScroll() {');
  const scrollEnd = source.indexOf('\n  useWbcEffect(function () {', scrollStart);
  const stickFnStart = source.indexOf('export function wbcShouldStickToConversationBottom(');
  const stickFnEnd = source.indexOf('\n}\n', stickFnStart) + 2;
  const effectEnd = source.indexOf('  }, [scheduleBrowserAvoidance, scheduleStickyViewportRestore, project');
  const effectStart = source.lastIndexOf('  useWbcEffect(function () {', effectEnd);
  const ctx = {
    useWbcEffect: effect => effect(), window: doc.defaultView, document: {body: {classList: {contains: () => false}}},
    requestAnimationFrame: doc.defaultView.requestAnimationFrame, cancelAnimationFrame: doc.defaultView.cancelAnimationFrame,
    setTimeout: doc.defaultView.setTimeout, clearTimeout: doc.defaultView.clearTimeout,
    ResizeObserver: class { constructor(fn) { resize = fn; } observe() {} disconnect() {} },
    stageRef: ref(f.page), scrollRef: ref(thread), stickRef, lastObservedScrollTopRef,
    avoidanceRafRef: ref(0), avoidanceApplyingRafRef: ref(0), avoidanceApplyingRef: ref(false),
    avoidanceScrollTimerRef: ref(null), avoidanceScrollingRef: ref(false),
    stickyRestoreRafRef: ref(0), traceDisclosureRafRef: ref(0),
    scheduleBrowserAvoidance() { avoidances++; },
    scheduleStickyViewportRestore() { stickyRestores++; },
    setShowScrollToBottom(show) { visible = show; },
  };
  const { onScroll, cleanup } = vm.runInNewContext(
    source.slice(stickFnStart, stickFnEnd).replace(/^export /, '') + '\n'
    + source.slice(scrollStart, scrollEnd) + '\n'
    + 'const cleanup = ' + source.slice(effectStart, effectEnd) + '  });\n'
    + '({ onScroll, cleanup });',
    ctx,
  );
  const collapse = {};
  const anchor = {isConnected: true, parentElement: {querySelector: () => collapse}, getBoundingClientRect: () => ({top: 100})};
  thread.clientHeight = 1500;
  avoidances = 0;

  // Expanding from bottom: a transient scroll clamp at bottomDistance=0 during
  // the disclosure animation must not flip stickRef back to true or schedule
  // sticky-bottom pulls or PiP avoidance mid-animation.
  thread.emit('workbench:trace-disclosure', {detail: {anchor, expanding: true}});
  assert.equal(thread.wbcDisclosureActive, true);
  assert.equal(stickRef.current, false);
  thread.scrollHeight = 2997;
  thread.scrollTop = 1497;
  onScroll();
  assert.equal(stickRef.current, false);
  assert.equal(visible, true);
  assert.equal(lastObservedScrollTopRef.current, 1497);

  thread.scrollHeight = 3080;
  resize();
  assert.equal(stickyRestores, 0);
  assert.equal(avoidances, 0);
  thread.emit('transitionend', {target: collapse, propertyName: 'grid-template-rows'});
  assert.equal(thread.wbcDisclosureActive, false);
  assert.equal(stickRef.current, false);
  assert.equal(avoidances, 1);

  // Collapsing while already stuck at bottom must not pull every animation frame;
  // it reconciles once on transitionend.
  stickRef.current = true;
  stickyRestores = 0;
  avoidances = 0;
  thread.emit('workbench:trace-disclosure', {detail: {anchor, expanding: false}});
  thread.scrollHeight = 3040;
  resize();
  assert.equal(stickyRestores, 0);
  assert.equal(avoidances, 0);
  thread.emit('transitionend', {target: collapse, propertyName: 'grid-template-rows'});
  assert.equal(stickyRestores, 1);
  assert.equal(avoidances, 1);

  const css = readFileSync(new URL('./conversation.css', import.meta.url), 'utf8');
  assert.match(css, /\.wbc-thread-item:not\(\.retry-clearing\):has\(> :is\(\.wbc-activity-group, \.wbc-trace\)\):has\(\+ \.wbc-thread-item > :is\(\.wbc-msg-row-shell\.assistant, \.wbc-msg\.assistant\)\)\s*\{\s*transition:\s*margin-bottom 200ms cubic-bezier\(\.2, \.8, \.2, 1\);/);
  cleanup();
  f.cleanup();
  assert.equal(thread.listeners, 0);
});

test('replacement transcript thaws immediately on workbench:pane-swap-end instead of waiting for fallback timeout', () => {
  const f = fixture(200, 'chat-swap');
  f.stick();
  f.doc.defaultView.emit('workbench:pane-layout-change');
  const count = f.frozen().length;
  assert.ok(count > 0);
  f.cleanup();

  let sticking = true;
  const release = protectTranscriptResize(f.thread, f.page, () => sticking, () => {}, 'chat-swap', v => { sticking = v; });
  assert.equal(f.frozen().length, count);
  assert.equal(f.timers.size, 1);

  f.thread.scrollHeight = 4200;
  f.page.emit('workbench:pane-swap-end');
  f.flushFrames();
  assert.equal(f.frozen().length, 0);
  assert.equal(f.timers.size, 0);
  assert.equal(f.thread.scrollTop, 4200);
  release();
});

test('non-sticky reading position survives pane layout handoff even without frozen rows', () => {
  const f = fixture(6, 'chat-short');
  for (let i = 0; i < f.rows.length; i++) {
    f.rows[i].getBoundingClientRect = () => ({ top: (i - 2) * 100, bottom: (i - 1) * 100, height: 100 });
  }
  f.thread.scrollTop = 220;
  f.doc.defaultView.emit('workbench:pane-layout-change');
  assert.equal(f.frozen().length, 0);
  f.cleanup();

  // Simulate remounted split transcript whose anchor row shifted down by 80px at the new width.
  for (let i = 0; i < f.rows.length; i++) {
    f.rows[i].getBoundingClientRect = () => ({ top: (i - 2) * 100 + 80, bottom: (i - 1) * 100 + 80, height: 100 });
  }
  let sticking = true;
  const release = protectTranscriptResize(f.thread, f.page, () => sticking, () => {}, 'chat-short', v => { sticking = v; });
  assert.equal(sticking, false);
  assert.equal(f.thread.scrollTop, 300);
  assert.equal(f.timers.size, 0);
  release();
});
