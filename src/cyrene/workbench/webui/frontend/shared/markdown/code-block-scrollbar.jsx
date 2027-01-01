// Auto-hide overlay horizontal scrollbar and edge-fade controller for Markdown code blocks.

function getActiveScroller(viewport) {
  var pre = viewport.closest ? viewport.closest("pre") : null;
  if (pre && pre.classList.contains("is-editing")) {
    return viewport.querySelector(".code-block-editor");
  }
  return viewport.querySelector("code");
}

function measureViewport(viewport) {
  var scroller = getActiveScroller(viewport);
  var track = viewport.querySelector(".code-block-scrollbar-track");
  var thumb = viewport.querySelector(".code-block-scrollbar-thumb");
  if (!scroller || !track || !thumb) return null;

  var scrollW = scroller.scrollWidth;
  var clientW = scroller.clientWidth;
  var maxScroll = Math.max(0, scrollW - clientW);
  var hasOverflow = maxScroll > 2;
  var scrollLeft = hasOverflow ? scroller.scrollLeft : 0;
  var trackW = hasOverflow ? (track.clientWidth || Math.max(40, clientW - 24)) : 0;

  return {
    viewport: viewport,
    thumb: thumb,
    hasOverflow: hasOverflow,
    canLeft: hasOverflow && scrollLeft > 2,
    canRight: hasOverflow && scrollLeft < maxScroll - 2,
    scrollW: scrollW,
    clientW: clientW,
    maxScroll: maxScroll,
    scrollLeft: scrollLeft,
    trackW: trackW,
  };
}

function applyViewportMeasurement(m) {
  if (!m) return;
  var viewport = m.viewport;
  var overflowVal = m.hasOverflow ? "1" : "0";
  var leftVal = m.canLeft ? "1" : "0";
  var rightVal = m.canRight ? "1" : "0";
  if (viewport.dataset.overflow !== overflowVal) viewport.dataset.overflow = overflowVal;
  if (viewport.dataset.canLeft !== leftVal) viewport.dataset.canLeft = leftVal;
  if (viewport.dataset.canRight !== rightVal) viewport.dataset.canRight = rightVal;

  if (!m.hasOverflow) return;
  var thumbW = Math.max(28, Math.round(m.trackW * (m.clientW / m.scrollW)));
  var maxThumbX = Math.max(0, m.trackW - thumbW);
  var thumbX = Math.round(maxThumbX * (m.scrollLeft / m.maxScroll));
  m.thumb.style.width = thumbW + "px";
  m.thumb.style.transform = "translateX(" + thumbX + "px)";
}

function syncViewportGeometry(viewport) {
  applyViewportMeasurement(measureViewport(viewport));
}

function isLayoutAnimating() {
  if (typeof document === "undefined") return false;
  if (document.body && document.body.classList.contains("wbc-resizing-pane-column")) return true;
  return !!document.querySelector(".wbc-page[data-pane-swapping]");
}

function bindThumbDrag(viewport, thumb, onActivity) {
  var dragging = false;
  var startX = 0;
  var startScrollLeft = 0;

  thumb.addEventListener("pointerdown", function (event) {
    var scroller = getActiveScroller(viewport);
    if (!scroller) return;
    event.preventDefault();
    dragging = true;
    startX = event.clientX;
    startScrollLeft = scroller.scrollLeft;
    viewport.classList.add("is-dragging");
    if (typeof thumb.setPointerCapture === "function") {
      try { thumb.setPointerCapture(event.pointerId); } catch (e) {}
    }
  });

  thumb.addEventListener("pointermove", function (event) {
    if (!dragging) return;
    var scroller = getActiveScroller(viewport);
    var track = viewport.querySelector(".code-block-scrollbar-track");
    if (!scroller || !track) return;
    var maxScroll = Math.max(1, scroller.scrollWidth - scroller.clientWidth);
    var trackW = track.clientWidth || Math.max(40, scroller.clientWidth - 24);
    var maxThumbX = Math.max(1, trackW - (thumb.offsetWidth || 32));
    scroller.scrollLeft = startScrollLeft + ((event.clientX - startX) / maxThumbX) * maxScroll;
    syncViewportGeometry(viewport);
  });

  function finishDrag() {
    if (!dragging) return;
    dragging = false;
    viewport.classList.remove("is-dragging");
    onActivity();
  }

  thumb.addEventListener("pointerup", finishDrag);
  thumb.addEventListener("pointercancel", finishDrag);
}

function createOverlayNodes() {
  var fadeLeft = document.createElement("div");
  fadeLeft.className = "code-block-fade code-block-fade-left";
  fadeLeft.setAttribute("aria-hidden", "true");

  var fadeRight = document.createElement("div");
  fadeRight.className = "code-block-fade code-block-fade-right";
  fadeRight.setAttribute("aria-hidden", "true");

  var track = document.createElement("div");
  track.className = "code-block-scrollbar-track";
  track.setAttribute("aria-hidden", "true");

  var thumb = document.createElement("div");
  thumb.className = "code-block-scrollbar-thumb";
  track.appendChild(thumb);

  return { fadeLeft: fadeLeft, fadeRight: fadeRight, track: track, thumb: thumb };
}

function bindViewportScrollEvents(viewport, codeElement, editorElement, thumb, activeTimers) {
  var hideTimer = 0;
  function markScrolling() {
    viewport.classList.add("is-scrolling");
    if (hideTimer) {
      window.clearTimeout(hideTimer);
      activeTimers.delete(hideTimer);
    }
    hideTimer = window.setTimeout(function () {
      activeTimers.delete(hideTimer);
      hideTimer = 0;
      viewport.classList.remove("is-scrolling");
    }, 800);
    activeTimers.add(hideTimer);
  }

  function onScroll() {
    syncViewportGeometry(viewport);
    markScrolling();
  }

  codeElement.addEventListener("scroll", onScroll, { passive: true });
  if (editorElement) editorElement.addEventListener("scroll", onScroll, { passive: true });
  bindThumbDrag(viewport, thumb, markScrolling);
  return onScroll;
}

function unobserveDetachedViewport(vp, observed, dirty, deferred, resizeObserver) {
  observed.delete(vp);
  if (dirty) dirty.delete(vp);
  if (deferred) deferred.delete(vp);
  if (resizeObserver) {
    try { resizeObserver.unobserve(vp); } catch (e) {}
  }
}

function pruneDisconnectedViewports(observed, dirty, deferred, resizeObserver) {
  observed.forEach(function (vp) {
    if (!vp.isConnected) unobserveDetachedViewport(vp, observed, dirty, deferred, resizeObserver);
  });
}

function createScrollbarManager() {
  var dirty = new Set();
  var deferred = new Set();
  var observed = new Set();
  var scrollHandlers = typeof WeakMap === "function" ? new WeakMap() : null;
  var activeTimers = new Set();
  var flushRaf = 0;

  function flushDirty() {
    flushRaf = 0;
    if (!dirty.size) return;
    if (isLayoutAnimating()) {
      dirty.forEach(function (vp) { if (vp.isConnected) deferred.add(vp); });
      dirty.clear();
      return;
    }
    var measurements = [];
    dirty.forEach(function (vp) {
      if (vp.isConnected) {
        var measured = measureViewport(vp);
        if (measured) measurements.push(measured);
      } else if (observed.has(vp)) {
        unobserveDetachedViewport(vp, observed, null, deferred, resizeObserver);
      }
    });
    dirty.clear();
    for (var i = 0; i < measurements.length; i++) applyViewportMeasurement(measurements[i]);
  }

  function scheduleSync(viewport) {
    if (!viewport || !viewport.isConnected) return;
    if (isLayoutAnimating()) { deferred.add(viewport); return; }
    dirty.add(viewport);
    if (!flushRaf) flushRaf = window.requestAnimationFrame(flushDirty);
  }

  function flushDeferred() {
    if (!deferred.size) return;
    deferred.forEach(function (vp) { if (vp.isConnected) dirty.add(vp); });
    deferred.clear();
    if (dirty.size && !flushRaf) flushRaf = window.requestAnimationFrame(flushDirty);
  }

  var resizeObserver = typeof ResizeObserver === "function"
    ? new ResizeObserver(function (entries) {
      for (var i = 0; i < entries.length; i++) {
        var target = entries[i].target;
        if (!target || !target.isConnected) {
          if (target) unobserveDetachedViewport(target, observed, dirty, deferred, resizeObserver);
          continue;
        }
        scheduleSync(target);
      }
    })
    : null;

  window.addEventListener("workbench:browser-layout", flushDeferred);
  window.addEventListener("workbench:split-resize-end", flushDeferred);

  function attach(viewport, codeElement, editorElement) {
    pruneDisconnectedViewports(observed, dirty, deferred, resizeObserver);
    var nodes = createOverlayNodes();
    viewport.prepend(nodes.fadeRight);
    viewport.prepend(nodes.fadeLeft);
    viewport.appendChild(nodes.track);
    var onScroll = bindViewportScrollEvents(viewport, codeElement, editorElement, nodes.thumb, activeTimers);
    if (scrollHandlers) scrollHandlers.set(viewport, onScroll);
    if (resizeObserver) { resizeObserver.observe(viewport); observed.add(viewport); }
    scheduleSync(viewport);
  }

  function bindEditor(viewport, editorElement) {
    var onScroll = viewport && editorElement && scrollHandlers ? scrollHandlers.get(viewport) : null;
    if (typeof onScroll === "function") editorElement.addEventListener("scroll", onScroll, { passive: true });
  }

  function dispose() {
    if (flushRaf) { window.cancelAnimationFrame(flushRaf); flushRaf = 0; }
    if (resizeObserver) { resizeObserver.disconnect(); resizeObserver = null; }
    observed.clear();
    window.removeEventListener("workbench:browser-layout", flushDeferred);
    window.removeEventListener("workbench:split-resize-end", flushDeferred);
    dirty.clear();
    deferred.clear();
    activeTimers.forEach(function (id) { window.clearTimeout(id); });
    activeTimers.clear();
  }

  return { attach: attach, bindEditor: bindEditor, sync: scheduleSync, dispose: dispose };
}

export { createScrollbarManager }
