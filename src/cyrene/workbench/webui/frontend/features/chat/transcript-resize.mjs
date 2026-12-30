const pendingLayouts = new WeakMap();

function captureHandoffAnchor(thread, rowSelector) {
  const viewportTop = thread.getBoundingClientRect().top;
  const rows = Array.from(thread.querySelectorAll(rowSelector));
  const rowIndex = rows.findIndex(row => !row.hasAttribute('data-wbc-resize-frozen')
    && row.getBoundingClientRect().bottom > viewportTop);
  if (rowIndex < 0) return { rowIndex: -1, blockIndex: -1, offset: 0, scrollTop: thread.scrollTop };
  const row = rows[rowIndex];
  let anchor = row;
  let blockIndex = -1;
  const blocks = Array.from(row.querySelectorAll('.wbc-msg-body.markdown > *'));
  const foundBlock = blocks.findIndex(node => !node.hasAttribute('data-wbc-resize-frozen')
    && node.getBoundingClientRect().bottom > viewportTop);
  if (foundBlock >= 0) {
    blockIndex = foundBlock;
    anchor = blocks[foundBlock];
  }
  return {
    rowIndex,
    blockIndex,
    offset: anchor.getBoundingClientRect().top - viewportTop,
    scrollTop: thread.scrollTop,
  };
}

function restoreHandoffAnchor(thread, rowSelector, anchor) {
  if (!anchor) return;
  const rows = thread.querySelectorAll(rowSelector);
  const row = anchor.rowIndex >= 0 ? rows[anchor.rowIndex] : null;
  if (!row) {
    if (Number.isFinite(anchor.scrollTop)) thread.scrollTop = anchor.scrollTop;
    return;
  }
  let target = row;
  if (anchor.blockIndex >= 0) {
    const blocks = row.querySelectorAll('.wbc-msg-body.markdown > *');
    if (blocks[anchor.blockIndex]) target = blocks[anchor.blockIndex];
  }
  const viewportTop = thread.getBoundingClientRect().top;
  const delta = (target.getBoundingClientRect().top - viewportTop) - anchor.offset;
  if (Number.isFinite(delta)) thread.scrollTop += delta;
}

// One owner for frozen rows, frame restoration and paired subscriptions.
class TranscriptResizeProtection {
  constructor(thread, page, isSticking, onRestored, conversationId, rowSelector = ":scope > [data-wbc-thread-item]", onHandoffSticking = null) {
    this.thread = thread;
    this.page = page;
    this.isSticking = isSticking;
    this.onRestored = onRestored;
    this.options = { conversationId, rowSelector };

    this.doc = this.thread.ownerDocument;
    this.win = this.doc.defaultView;
    this.frozen = [];
    this.timeout = 0;
    this.windowResizeTimer = 0;
    this.prepared = false;
    this.restoreFrame = 0;
    this.dragging = false;
    this.transitions = new Set();
    this.disclosure = { timer: 0, active: new Set() };

    // Opening or closing a pane may replace WbcMain with WbcChatSplit (or vice
    // versa). Adopt measured offscreen heights and reading anchor before the
    // new owner's first layout effects measure or clamp scrollTop.
    const layouts = pendingLayouts.get(this.page);
    const snapshot = this.options.conversationId && layouts?.get(this.options.conversationId);
    if (snapshot) {
      layouts.delete(this.options.conversationId);
      if (typeof onHandoffSticking === 'function' && typeof snapshot.sticking === 'boolean') {
        onHandoffSticking(snapshot.sticking);
      }
      const rows = this.thread.querySelectorAll(this.options.rowSelector);
      if (rows.length === snapshot.count && Array.isArray(snapshot.heights)) {
        rows.forEach((row, index) => {
          const height = snapshot.heights[index];
          if (!height) return;
          row.style.setProperty('--wbc-resize-row-height', height);
          row.setAttribute('data-wbc-resize-frozen', '');
          this.frozen.push(row);
        });
      }
      if (snapshot.sticking === false && snapshot.anchor) {
        restoreHandoffAnchor(this.thread, this.options.rowSelector, snapshot.anchor);
      }
      if (this.frozen.length > 0) {
        this.thread.wbcResizeActive = true;
        this.timeout = this.win.setTimeout(() => this.restore(true, true), 1000);
      }
    }
    this.prepareDisclosure = this.prepareDisclosure.bind(this);
    this.finishDisclosure = this.finishDisclosure.bind(this);
    this.prepare = this.prepare.bind(this);
    this.prepareHandoff = this.prepareHandoff.bind(this);
    this.resizePhase = this.resizePhase.bind(this);
    this.onWindowResize = this.onWindowResize.bind(this);
    this.cancelDrag = this.cancelDrag.bind(this);
    this.start = this.start.bind(this);
    this.end = this.end.bind(this);
    this.interrupt = this.interrupt.bind(this);
    this.beforeInteraction = this.beforeInteraction.bind(this);
    this.listeners = [
      [this.thread, "workbench:trace-disclosure", this.prepareDisclosure],
      [this.thread, "transitionend", this.finishDisclosure],
      [this.thread, "transitioncancel", this.finishDisclosure],
      [this.win, "workbench:show-chat-side", this.prepare, true],
      [this.win, "workbench:pane-layout-change", this.prepareHandoff],
      [this.win, "workbench:right-resize", this.resizePhase],
      [this.win, "workbench:split-resize-start", this.resizePhase],
      [this.win, "workbench:split-resize-end", this.resizePhase],
      [this.win, "resize", this.onWindowResize],
      [this.win, "blur", this.cancelDrag],
      [this.page, "transitionrun", this.start],
      [this.page, "transitionend", this.end],
      [this.page, "transitioncancel", this.end],
      [this.page, "workbench:pane-swap-end", this.end],
      [this.thread, "wheel", this.interrupt, { passive: true }],
      [this.thread, "touchstart", this.interrupt, { passive: true }],
      [this.doc, "pointerdown", this.beforeInteraction, true],
      [this.doc, "keydown", this.beforeInteraction, true],
      [this.thread, "focusin", this.interrupt],
    ];
    for (const [target, ...args] of this.listeners) target.addEventListener(...args);
  }

  prepareDisclosure(event) {
    const summary = event.detail?.anchor;
    const collapse = summary?.parentElement?.querySelector(':scope > .wbc-trace-collapse, :scope > .wbc-activity-group-collapse');
    if (!collapse) return;
    this.disclosure.active.add(collapse);
    this.thread.wbcDisclosureActive = true;
    this.win.clearTimeout(this.disclosure.timer);
    this.disclosure.timer = this.win.setTimeout(() => this.finishDisclosure(), 500);
  }

  finishDisclosure(event) {
    if (event) {
      if (event.propertyName !== 'grid-template-rows' || !this.disclosure.active.has(event.target)) return;
      this.disclosure.active.delete(event.target);
      if (this.disclosure.active.size) return;
    }
    this.disclosure.active.clear();
    this.win.clearTimeout(this.disclosure.timer);
    this.disclosure.timer = 0;
    if (!this.thread.wbcDisclosureActive) return;
    this.thread.wbcDisclosureActive = false;
    this.thread.dispatchEvent(new this.win.Event("workbench:transcript-resize-end"));
  }

  restore(preserve = true, gradual = false) {
    if (this.restoreFrame) this.win.cancelAnimationFrame(this.restoreFrame);
    this.restoreFrame = 0;
    this.prepared = false;
    this.win.clearTimeout(this.timeout);
    this.timeout = 0;
    this.win.clearTimeout(this.windowResizeTimer);
    this.windowResizeTimer = 0;
    if (!this.frozen.length) return;
    const bottom = (0, this.isSticking)();
    const top = this.thread.getBoundingClientRect().top;
    const { anchor, offset } = this.captureAnchor(preserve, bottom, top);
    const batch = this.frozen.splice(0, gradual ? 32 : this.frozen.length);
    for (const row of batch) {
      row.removeAttribute('data-wbc-resize-frozen');
      row.style.removeProperty('--wbc-resize-row-height');
    }
    this.thread.wbcResizeActive = this.frozen.length > 0;
    if (!preserve) return;
    if (bottom) this.thread.scrollTop = this.thread.scrollHeight;
    else if (anchor?.isConnected) this.thread.scrollTop += anchor.getBoundingClientRect().top - offset;
    if (this.frozen.length) {
      // Restoring a thousand rows together causes a large style/layout task.
      // Release a bounded batch per frame, preserving the viewport each time.
      this.restoreFrame = this.win.requestAnimationFrame(() => this.restore(true, true));
      return;
    }
    this.thread.dispatchEvent(new this.win.Event("workbench:transcript-resize-end"));
    (0, this.onRestored)();
  }

  captureAnchor(preserve, bottom, top) {
    let anchor = preserve && !bottom
      ? Array.from(this.thread.children).find(row => !row.hasAttribute('data-wbc-resize-frozen')
        && row.getBoundingClientRect().bottom > top)
      : null;
    if (anchor) {
      const block = Array.from(anchor.querySelectorAll('.wbc-msg-body.markdown > *'))
        .find(node => !node.hasAttribute('data-wbc-resize-frozen') && node.getBoundingClientRect().bottom > top);
      if (block) anchor = block;
    }
    const offset = anchor ? anchor.getBoundingClientRect().top : 0;
    return { anchor, offset };
  }

  layoutTransition(event) {
    return event.propertyName === 'grid-template-columns'
      && (event.target === this.page || event.target.matches?.('.wbc-pane-layout'));
  }

  start(event) {
    if (!this.layoutTransition(event)) return;
    this.transitions.add(event.target);
    if (this.dragging || this.frozen.length) return;
    if (this.prepared) { this.prepared = false; return; }
    this.freeze();
  }

  freeze() {
    this.restore();
    this.options.handoffAnchor = null;
    // Keep selection, editors and rows currently yielding space to a PiP live.
    const selection = this.win.getSelection();
    if (selection && !selection.isCollapsed) return;
    const rows = this.thread.querySelectorAll(this.options.rowSelector);
    const viewport = this.thread.getBoundingClientRect();
    const buffer = Math.max(viewport.height, 600);
    // Read all geometry before any style writes. Keep a full viewport on each
    // side live so wrapping near the edge cannot expose a frozen row.
    const candidates = [];
    function outside(rect) {
      return rect.bottom < viewport.top - buffer || rect.top > viewport.bottom + buffer;
    }
    for (let rowIndex = 0; rowIndex < rows.length; rowIndex++) {
      const row = rows[rowIndex];
      if (row.contains(this.doc.activeElement) || row.classList.contains('retry-clearing')) continue;
      const rect = row.getBoundingClientRect();
      if (outside(rect) && !row.classList.contains('wbc-browser-avoid-left')
        && !row.classList.contains('wbc-browser-avoid-right')) {
        candidates.push([row, rect.height]);
        continue;
      }
      if (!this.options.handoffAnchor && rect.bottom > viewport.top) {
        this.options.handoffAnchor = {
          rowIndex,
          blockIndex: -1,
          offset: rect.top - viewport.top,
          scrollTop: this.thread.scrollTop,
        };
      }
      // A single reply can span hundreds of screens. Its visible wrapper
      // must stay live, but distant Markdown blocks need not rewrap each frame.
      // Avoid list/blockquote containers whose child margin collapse changes
      // under containment; keep live streaming output entirely untouched.
      for (const block of row.querySelectorAll('.wbc-msg-body.markdown:not(.streaming) > :is(p, pre, table)')) {
        const blockRect = block.getBoundingClientRect();
        if (outside(blockRect)) candidates.push([block, blockRect.height]);
      }
    }
    for (const [row, height] of candidates) {
      row.style.setProperty('--wbc-resize-row-height', height + 'px');
      row.setAttribute('data-wbc-resize-frozen', '');
      this.frozen.push(row);
    }
    this.thread.wbcResizeActive = this.frozen.length > 0;
    // transitionend/cancel normally restores immediately. Bound the lifetime
    // if a host hides the page or replaces the transition mid-flight.
    this.timeout = this.win.setTimeout(() => this.restore(true, true), 1000);
  }

  end(event) {
    if (event?.type !== 'workbench:pane-swap-end') {
      if (!this.layoutTransition(event)) return;
      this.transitions.delete(event.target);
    }
    if (!this.dragging && !this.transitions.size) this.restore(true, true);
  }

  interrupt() { this.dragging = false; this.transitions.clear(); this.restore(); }

  resizePhase(event) {
    const phase = event.detail?.phase;
    if (phase === 'start' || event.type === 'workbench:split-resize-start') {
      this.freeze();
      this.dragging = true;
      // A held separator can remain stationary for any length of time.
      // Its explicit end/cancel/blur owns restoration, not the sidebar timer.
      this.win.clearTimeout(this.timeout);
      this.timeout = 0;
    } else if (phase === 'end' || event.type === 'workbench:split-resize-end') {
      this.dragging = false;
      // React commits the persisted size after the pointer handler returns.
      if (this.restoreFrame) this.win.cancelAnimationFrame(this.restoreFrame);
      this.restoreFrame = this.win.requestAnimationFrame(() => this.restore(true, true));
    }
  }

  cancelDrag() {
    if (this.dragging) this.resizePhase({detail: {phase: 'end'}});
  }

  onWindowResize() {
    if (!this.dragging && !this.frozen.length) this.freeze();
    this.win.clearTimeout(this.windowResizeTimer);
    this.windowResizeTimer = this.win.setTimeout(() => {
      this.windowResizeTimer = 0;
      if (!this.dragging && !this.transitions.size) this.restore(true, true);
    }, 240);
    if (this.timeout) {
      this.win.clearTimeout(this.timeout);
      this.timeout = this.win.setTimeout(() => this.restore(true, true), 1000);
    }
  }

  prepare() { this.freeze(); this.prepared = this.frozen.length > 0; }

  prepareHandoff() {
    // A drag already measured and froze distant history. Thawing all of it
    // just to measure/freeze it again at pointerup forces a full-history
    // layout exactly when the exit animation is handing over to React.
    const wasFrozen = this.frozen.length > 0;
    if (!wasFrozen) this.prepare();
    else this.prepared = true;
    if (!this.options.conversationId) return;
    const sticking = Boolean((0, this.isSticking)());
    if (!this.frozen.length && sticking) return;
    const rows = Array.from(this.thread.querySelectorAll(this.options.rowSelector));
    let layouts = pendingLayouts.get(this.page);
    if (!layouts) pendingLayouts.set(this.page, layouts = new Map());
    const anchor = sticking ? null : (wasFrozen ? this.options.handoffAnchor : captureHandoffAnchor(this.thread, this.options.rowSelector));
    const snapshot = {
      count: rows.length,
      heights: rows.map(row => row.hasAttribute('data-wbc-resize-frozen')
        ? row.style.getPropertyValue('--wbc-resize-row-height') : null),
      sticking,
      anchor,
    };
    layouts.set(this.options.conversationId, snapshot);
    this.win.setTimeout(() => {
      if (layouts.get(this.options.conversationId) === snapshot) layouts.delete(this.options.conversationId);
    }, 1000);
  }

  beforeInteraction(event) {
    const control = event.target?.closest?.('.workbench-sidebar-collapse-control, .wbc-side-hide-btn');
    if (control && this.page.contains(control) && (event.type !== 'keydown' || event.key === 'Enter' || event.key === ' ')) {
      // Run before React changes the grid class, while old geometry is clean.
      // Waiting for transitionrun pays one full-history layout first.
      this.prepare();
    } else this.restore();
  }

  dispose() {
    this.win.clearTimeout(this.disclosure.timer);
    this.thread.wbcDisclosureActive = false;
    this.restore(false);
    for (const [target, type, handler, options] of this.listeners) {
      if (options === true) target.removeEventListener(type, handler, true);
      else target.removeEventListener(type, handler);
    }
  }
}

export function protectTranscriptResize(thread, page, isSticking, onRestored = () => {}, conversationId = "", onHandoffSticking = null) {
  const owner = new TranscriptResizeProtection(thread, page, isSticking, onRestored, conversationId, undefined, onHandoffSticking);
  return () => owner.dispose();
}

// Read-only document viewers share the same scroll anchoring and drag lifetime
// as transcripts. Leave lists/quotes live: containment changes child margin
// collapse. Editors are deliberately excluded by the viewer's caller.
export function protectMarkdownResize(container, page) {
  const owner = new TranscriptResizeProtection(container, page, () => false, () => {}, "",
    ":scope > :is(p, pre, table)");
  return () => owner.dispose();
}
