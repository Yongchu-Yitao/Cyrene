// Whole-card horizontal transitions for the pane workspace:
//   1. Opening/closing a split beside the conversation (including smoothly
//      sliding the docked conversation panel out/in at the right edge instead
//      of unmounting or popping it in abruptly, and continuing seamlessly from
//      a drag-to-close collapse preview).
//   2. Drill-down swaps between two-column splits, e.g.
//      [main | boost]  <->  [boost | sub-task].
// All participating cards and the column divider run on one shared
// requestAnimationFrame clock without bitmap snapshots or backdrop blur.

var SWAP_DURATION_MS = 380;
var SEAM_GAP = 12;
var DOCKED_SIDE_ID = "__wbc_docked_side_panel__";

// Monotonic quintic-like ease matching .wbc-pane-layout: cubic-bezier(.22, 1, .36, 1)
function wbcSwapEase(t) {
  if (t <= 0) return 0;
  if (t >= 1) return 1;
  var x1 = 0.22, y1 = 1.0, x2 = 0.36, y2 = 1.0;
  var cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
  var cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
  var u = t;
  for (var i = 0; i < 7; i += 1) {
    var x = ((ax * u + bx) * u + cx) * u - t;
    if (Math.abs(x) < 1e-6) break;
    var dx = (3 * ax * u + 2 * bx) * u + cx;
    if (Math.abs(dx) < 1e-6) break;
    u -= x / dx;
  }
  u = Math.max(0, Math.min(1, u));
  return ((ay * u + by) * u + cy) * u;
}

function wbcPaneSwapSupported() {
  return !!(typeof window !== "undefined"
    && typeof window.requestAnimationFrame === "function"
    && window.ReactDOM
    && typeof window.ReactDOM.flushSync === "function"
    && !(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches));
}

// Collapsed (drag-closed) or faded surfaces are already gone visually; leaving
// them out of the before-map prevents them from reappearing during close.
function wbcSurfaceVisible(element, container) {
  if (!element) return false;
  var rect = element.getBoundingClientRect();
  if (rect.width < 2 || rect.height < 2) return false;
  var style = getComputedStyle(container || element);
  return style.visibility !== "hidden" && Number(style.opacity) > 0.05;
}

function wbcRelativeBox(element, stageRect, stage) {
  var rect = element.getBoundingClientRect();
  return {
    left: rect.left - stageRect.left - (stage.clientLeft || 0),
    top: rect.top - stageRect.top - (stage.clientTop || 0),
    width: rect.width,
    height: rect.height,
  };
}

function wbcStripSwapIdentities(root) {
  var attrs = ["id", "data-pane-card-id", "data-pane-semantic-node-id", "data-pane-drop-key", "data-browser-session-id"];
  attrs.forEach(function (attr) { root.removeAttribute(attr); });
  root.querySelectorAll("[id],[data-pane-card-id],[data-pane-semantic-node-id],[data-pane-drop-key],[data-browser-session-id]").forEach(function (el) {
    attrs.forEach(function (attr) { el.removeAttribute(attr); });
  });
}

var SCROLLABLE_CLONE_SELECTOR = ".wbc-thread, .wbc-boost-stream, .wbc-side-body, .wbc-resource-split-body, .wbc-viewer-pdf-scroller, .wbc-office-render-surface, .wbc-viewer-scroll, .wbc-viewer-md, .wbc-viewer-pre, .cm-scroller, .xterm-viewport, .wbc-terminal-host, pre, code";
var STREAM_SCROLL_SELECTOR = ".wbc-boost-stream, .wbc-thread";

function wbcFindCardStream(card) {
  return card && card.querySelector ? card.querySelector(STREAM_SCROLL_SELECTOR) : null;
}

function wbcCaptureStreamAnchor(stream) {
  if (!stream || !stream.classList || !stream.classList.contains("wbc-thread")) return null;
  if (typeof stream.querySelectorAll !== "function" || typeof stream.getBoundingClientRect !== "function") return null;
  var streamRect = stream.getBoundingClientRect();
  var rows = Array.prototype.slice.call(stream.querySelectorAll(":scope > [data-wbc-thread-item]"));
  var rowIndex = -1;
  var row = null;
  for (var i = 0; i < rows.length; i += 1) {
    if (rows[i].hasAttribute && rows[i].hasAttribute("data-wbc-resize-frozen")) continue;
    if (rows[i].getBoundingClientRect().bottom > streamRect.top) {
      rowIndex = i;
      row = rows[i];
      break;
    }
  }
  if (!row) return null;
  var anchor = row;
  var blockIndex = -1;
  if (typeof row.querySelectorAll === "function") {
    var blocks = Array.prototype.slice.call(row.querySelectorAll(".wbc-msg-body.markdown > *"));
    for (var b = 0; b < blocks.length; b += 1) {
      if (blocks[b].hasAttribute && blocks[b].hasAttribute("data-wbc-resize-frozen")) continue;
      if (blocks[b].getBoundingClientRect().bottom > streamRect.top) {
        blockIndex = b;
        anchor = blocks[b];
        break;
      }
    }
  }
  return {
    rowIndex: rowIndex,
    blockIndex: blockIndex,
    offset: anchor.getBoundingClientRect().top - streamRect.top,
  };
}

function wbcCaptureStreamScroll(card) {
  var stream = wbcFindCardStream(card);
  if (!stream) return { nearBottom: false, scrollAnchor: null };
  var nearBottom = stream.scrollHeight - stream.scrollTop - stream.clientHeight < 24;
  return {
    nearBottom: nearBottom,
    scrollAnchor: nearBottom ? null : wbcCaptureStreamAnchor(stream),
  };
}

function wbcResolveAnchoredStream(card, anchor) {
  var stream = wbcFindCardStream(card);
  if (!stream || !anchor || typeof stream.querySelectorAll !== "function") return null;
  var rows = stream.querySelectorAll(":scope > [data-wbc-thread-item]");
  var row = rows && rows[anchor.rowIndex];
  if (!row) return null;
  var node = row;
  if (anchor.blockIndex >= 0 && typeof row.querySelectorAll === "function") {
    var blocks = row.querySelectorAll(".wbc-msg-body.markdown > *");
    if (blocks && blocks[anchor.blockIndex]) node = blocks[anchor.blockIndex];
  }
  return { stream: stream, node: node, offset: anchor.offset };
}

function wbcSyncSwapStreams(plan) {
  for (var j = 0; j < plan.pinnedStreams.length; j += 1) {
    plan.pinnedStreams[j].scrollTop = plan.pinnedStreams[j].scrollHeight;
  }
  for (var k = 0; k < plan.anchoredStreams.length; k += 1) {
    var item = plan.anchoredStreams[k];
    if (!item.node || item.node.isConnected === false) continue;
    var delta = (item.node.getBoundingClientRect().top - item.stream.getBoundingClientRect().top) - item.offset;
    if (Math.abs(delta) > 0.5) item.stream.scrollTop += delta;
  }
}

function wbcCanvasVisibleInHost(src, hostRect) {
  if (!src || !src.width || !src.height || !hostRect) return false;
  var rect = src.getBoundingClientRect();
  if (rect.width < 2 || rect.height < 2) return false;
  return rect.bottom >= hostRect.top - 40 && rect.top <= hostRect.bottom + 40
    && rect.right >= hostRect.left - 40 && rect.left <= hostRect.right + 40;
}

function wbcCopyVisibleCanvases(element, clone) {
  var origCanvases = element.querySelectorAll("canvas");
  if (!origCanvases.length) return;
  var hostRect = element.getBoundingClientRect();
  var cloneCanvases = clone.querySelectorAll("canvas");
  origCanvases.forEach(function (src, index) {
    if (!wbcCanvasVisibleInHost(src, hostRect)) return;
    var dst = cloneCanvases[index];
    if (!dst || !dst.getContext) return;
    var scale = Math.min(1, 1024 / Math.max(src.width, src.height));
    dst.width = Math.max(1, Math.round(src.width * scale));
    dst.height = Math.max(1, Math.round(src.height * scale));
    var ctx = dst.getContext("2d");
    if (ctx) { try { ctx.drawImage(src, 0, 0, dst.width, dst.height); } catch (e) {} }
  });
}

function wbcPruneHeavyGhostLayers(clone) {
  clone.querySelectorAll(".pdfViewer .textLayer, .pdfViewer .annotationLayer, .wbc-viewer-scrollbar").forEach(function (node) {
    if (node.parentNode) node.parentNode.removeChild(node);
  });
}

function wbcCloneOutgoingSurface(element, wrapWithSideClass) {
  var scrolls = [];
  var values = [];
  var origScrollables = element.querySelectorAll(SCROLLABLE_CLONE_SELECTOR);
  origScrollables.forEach(function (el, index) {
    if (el.scrollTop || el.scrollLeft) scrolls.push([index, el.scrollTop, el.scrollLeft]);
  });
  var origInputs = element.querySelectorAll("textarea, input");
  origInputs.forEach(function (el, index) {
    if (el.value) values.push([index, el.value]);
  });
  var clone = element.cloneNode(true);
  wbcStripSwapIdentities(clone);
  var cloneScrollables = scrolls.length ? clone.querySelectorAll(SCROLLABLE_CLONE_SELECTOR) : [];
  if (values.length) {
    var cloneInputs = clone.querySelectorAll("textarea, input");
    values.forEach(function (item) {
      if (cloneInputs[item[0]]) cloneInputs[item[0]].value = item[1];
    });
  }
  wbcCopyVisibleCanvases(element, clone);
  wbcPruneHeavyGhostLayers(clone);
  var ghost = clone;
  if (wrapWithSideClass && element.ownerDocument) {
    var wrapper = element.ownerDocument.createElement("div");
    wrapper.className = "wbc-side";
    wrapper.appendChild(clone);
    ghost = wrapper;
  }
  return {
    ghost: ghost,
    restoreScroll: function () {
      scrolls.forEach(function (item) {
        var target = cloneScrollables[item[0]];
        if (target) { target.scrollTop = item[1]; target.scrollLeft = item[2]; }
      });
    },
  };
}

function wbcDockedSideCard(root) {
  if (!root || (root.classList && root.classList.contains("wbc-side-hidden"))) return null;
  var side = root.querySelector(":scope > .wbc-side");
  var card = side && side.querySelector(".wbc-side-card");
  return card && wbcSurfaceVisible(card, side) ? card : null;
}

function wbcShouldClonePaneCard(id, side, wasSplit, options) {
  if (!options) return true;
  if (options.skipSingleColumnCardClones && !wasSplit) return false;
  if (options.skipSide && side === options.skipSide) return false;
  if (Array.isArray(options.cloneOnlyIds)) {
    return options.cloneOnlyIds.indexOf(String(id)) >= 0;
  }
  return true;
}

function wbcCaptureBeforeCards(root, layout, wasSplit, options) {
  var stageRect = layout.getBoundingClientRect();
  var before = new Map();
  layout.querySelectorAll(".wbc-pane-swap-ghost[data-pane-swap-ghost]").forEach(function (ghost) {
    var id = ghost.getAttribute("data-pane-swap-ghost");
    var box = wbcRelativeBox(ghost, stageRect, layout);
    if (!id || box.width < 2 || box.height < 2) return;
    before.set(id, {
      box: box,
      side: ghost.getAttribute("data-pane-swap-side") || "left",
      ghostOnly: true,
    });
  });
  layout.querySelectorAll(".wbc-pane-card[data-pane-card-id]").forEach(function (card) {
    var id = card.getAttribute("data-pane-card-id");
    var column = card.closest(".wbc-pane-column") || card;
    if (!id || !wbcSurfaceVisible(card, column)) return;
    var side = card.closest(".wbc-pane-column.left") ? "left" : "right";
    var scrollState = wbcCaptureStreamScroll(card);
    before.set(id, {
      box: wbcRelativeBox(card, stageRect, layout),
      side: side,
      nearBottom: scrollState.nearBottom,
      scrollAnchor: scrollState.scrollAnchor,
      cloned: wbcShouldClonePaneCard(id, side, wasSplit, options) ? wbcCloneOutgoingSurface(card, false) : null,
    });
  });
  var sideCard = wbcDockedSideCard(root);
  if (sideCard) {
    before.set(DOCKED_SIDE_ID, {
      box: wbcRelativeBox(sideCard, stageRect, layout),
      side: "right",
      nearBottom: false,
      cloned: wbcCloneOutgoingSurface(sideCard, true),
    });
  }
  return before;
}

function wbcPrepareOutgoingGhost(layout, id, entry, contentLeft, workspaceRight) {
  var box = entry.box;
  var ghost = entry.cloned.ghost;
  ghost.classList.add("wbc-pane-swap-ghost");
  ghost.setAttribute("data-pane-swap-ghost", id);
  ghost.setAttribute("data-pane-swap-side", entry.side);
  ghost.setAttribute("aria-hidden", "true");
  ghost.style.left = box.left + "px";
  ghost.style.top = box.top + "px";
  ghost.style.width = box.width + "px";
  ghost.style.height = box.height + "px";
  layout.appendChild(ghost);
  entry.cloned.restoreScroll();
  var targetLeft = entry.side === "left"
    ? contentLeft - SEAM_GAP - box.width
    : workspaceRight;
  return { ghost: ghost, endDx: targetLeft - box.left };
}

function wbcTrackStreamResize(ctx, card, prev) {
  if (prev.nearBottom) {
    var stream = wbcFindCardStream(card);
    if (stream) ctx.pinnedStreams.push(stream);
  } else if (prev.scrollAnchor) {
    var anchored = wbcResolveAnchoredStream(card, prev.scrollAnchor);
    if (anchored) ctx.anchoredStreams.push(anchored);
  }
}

function wbcAddAfterSurface(ctx, card, id, side, settleAttr) {
  ctx.afterIds.add(id);
  if (settleAttr) card.setAttribute("data-pane-card-settled", "");
  var afterBox = wbcRelativeBox(card, ctx.stageRect, ctx.nextLayout);
  var prev = ctx.before.get(id);
  if (prev) {
    var dx0 = prev.box.left - afterBox.left;
    var dy0 = prev.box.top - afterBox.top;
    var resize = Math.abs(prev.box.width - afterBox.width) > 0.5 || Math.abs(prev.box.height - afterBox.height) > 0.5;
    if (Math.abs(dx0) > 0.5 || Math.abs(dy0) > 0.5 || resize) {
      ctx.tracks.push({
        el: card, dx0: dx0, dy0: dy0,
        w0: prev.box.width, w1: afterBox.width,
        h0: prev.box.height, h1: afterBox.height,
        resize: resize, t0: 0, t1: 1,
        lead: String(id) === ctx.leadCardId,
      });
    }
    if (!prev.ghostOnly && prev.side !== side) {
      ctx.crossedDirections.add(prev.side + "->" + side);
      ctx.resizerDx = side === "left"
        ? (prev.box.left + prev.box.width) - (afterBox.left + afterBox.width)
        : prev.box.left - afterBox.left;
    }
    if (resize) wbcTrackStreamResize(ctx, card, prev);
    return;
  }
  var startLeft = side === "left"
    ? ctx.contentLeft - SEAM_GAP - afterBox.width
    : ctx.workspaceRight;
  ctx.incomingSides.add(side);
  ctx.tracks.push({ el: card, dx0: startLeft - afterBox.left, dy0: 0, resize: false, incomingSide: side, t0: 0, t1: 1 });
}

function wbcBuildSwapPlan(root, nextLayout, before, options) {
  var stageRect = nextLayout.getBoundingClientRect();
  var rootRect = root.getBoundingClientRect();
  var stageStyle = getComputedStyle(nextLayout);
  var ctx = {
    nextLayout: nextLayout,
    stageRect: stageRect,
    before: before,
    leadCardId: options && options.leadCardId ? String(options.leadCardId) : "",
    contentLeft: parseFloat(stageStyle.paddingLeft) || 0,
    workspaceRight: Math.max(
      stageRect.width - (parseFloat(stageStyle.paddingRight) || 0) + SEAM_GAP,
      rootRect.right - stageRect.left - (nextLayout.clientLeft || 0)
    ),
    afterIds: new Set(),
    incomingSides: new Set(),
    outgoingSides: new Set(),
    crossedDirections: new Set(),
    tracks: [],
    ghosts: [],
    pinnedStreams: [],
    anchoredStreams: [],
    resizerDx: 0,
  };

  nextLayout.querySelectorAll(".wbc-pane-card[data-pane-card-id]").forEach(function (card) {
    var id = card.getAttribute("data-pane-card-id");
    if (!id) return;
    wbcAddAfterSurface(ctx, card, id, card.closest(".wbc-pane-column.left") ? "left" : "right", true);
  });
  var nextSideCard = wbcDockedSideCard(root);
  if (nextSideCard) wbcAddAfterSurface(ctx, nextSideCard, DOCKED_SIDE_ID, "right", false);

  before.forEach(function (entry, id) {
    if (ctx.afterIds.has(id) || entry.ghostOnly || !entry.cloned) return;
    var prepared = wbcPrepareOutgoingGhost(nextLayout, id, entry, ctx.contentLeft, ctx.workspaceRight);
    ctx.outgoingSides.add(entry.side);
    ctx.ghosts.push(prepared.ghost);
    ctx.tracks.push({ el: prepared.ghost, dx0: 0, dx1: prepared.endDx, dy0: 0, outgoing: true, outgoingSide: entry.side, t0: 0, t1: 1 });
  });

  // When one card exits across the same edge another card enters (e.g. Boost
  // sliding out right while the conversation panel slides in from right), let
  // the exiting card clear the edge before the incoming card glides into place.
  ctx.tracks.forEach(function (tr) {
    if (tr.outgoingSide && ctx.incomingSides.has(tr.outgoingSide)) tr.t1 = 0.56;
    if (tr.incomingSide && ctx.outgoingSides.has(tr.incomingSide)) tr.t0 = 0.34;
  });

  var resizer = ctx.crossedDirections.size === 1 && ctx.resizerDx
    ? nextLayout.querySelector(":scope > .wbc-pane-column-resizer")
    : null;
  if (resizer) ctx.tracks.push({ el: resizer, dx0: ctx.resizerDx, dy0: 0, resize: false, t0: 0, t1: 1 });

  return {
    tracks: ctx.tracks,
    ghosts: ctx.ghosts,
    pinnedStreams: ctx.pinnedStreams,
    anchoredStreams: ctx.anchoredStreams,
  };
}

function wbcApplySwapTime(plan, rawT) {
  for (var i = 0; i < plan.tracks.length; i += 1) {
    var tr = plan.tracks[i];
    var local = rawT <= tr.t0 ? 0 : rawT >= tr.t1 ? 1 : (rawT - tr.t0) / (tr.t1 - tr.t0);
    var p = wbcSwapEase(local);
    var inv = 1 - p;
    var dx = tr.outgoing ? tr.dx1 * p : tr.dx0 * inv;
    var dy = tr.dy0 * inv;
    tr.el.style.transform = "translate3d(" + dx + "px, " + dy + "px, 0)";
    if (tr.resize) {
      tr.el.style.width = (tr.w0 + (tr.w1 - tr.w0) * p) + "px";
      if (Math.abs(tr.h1 - tr.h0) > 0.5) tr.el.style.height = (tr.h0 + (tr.h1 - tr.h0) * p) + "px";
    }
  }
  wbcSyncSwapStreams(plan);
}

function wbcNotifyPaneSwapEnded(root) {
  if (root && typeof root.dispatchEvent === "function" && typeof CustomEvent === "function") {
    root.dispatchEvent(new CustomEvent("workbench:pane-swap-end"));
  }
}

function wbcNotifyBrowserSwapSettled() {
  if (typeof window !== "undefined" && typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
    window.dispatchEvent(new CustomEvent("workbench:browser-layout", { detail: { force: true } }));
  }
}

function wbcDriveSwapPlan(root, nextLayout, plan) {
  var frameId = 0;
  var startTime = 0;
  var cleaned = false;
  function cleanup() {
    if (cleaned) return;
    cleaned = true;
    if (frameId) window.cancelAnimationFrame(frameId);
    for (var i = 0; i < plan.tracks.length; i += 1) {
      var tr = plan.tracks[i];
      if (tr.outgoing) continue;
      if (tr.el && tr.el.removeAttribute) {
        tr.el.removeAttribute("data-pane-swap-moving");
        tr.el.removeAttribute("data-pane-swap-lead");
      }
      tr.el.style.transform = "";
      if (tr.resize) {
        tr.el.style.width = "";
        tr.el.style.height = "";
      }
    }
    for (var g = 0; g < plan.ghosts.length; g += 1) {
      if (plan.ghosts[g].parentNode) plan.ghosts[g].parentNode.removeChild(plan.ghosts[g]);
    }
    root.removeAttribute("data-pane-swapping");
    nextLayout.removeAttribute("data-pane-swapping");
    if (root.__wbcPaneSwapAbort === cleanup) delete root.__wbcPaneSwapAbort;
    wbcSyncSwapStreams(plan);
    wbcNotifyPaneSwapEnded(root);
    wbcNotifyBrowserSwapSettled();
  }
  root.__wbcPaneSwapAbort = cleanup;
  if (!plan.tracks.length) {
    cleanup();
    return;
  }
  for (var m = 0; m < plan.tracks.length; m += 1) {
    var moving = plan.tracks[m];
    if (!moving.outgoing && moving.el && moving.el.setAttribute) {
      moving.el.setAttribute("data-pane-swap-moving", "");
      if (moving.lead) moving.el.setAttribute("data-pane-swap-lead", "");
    }
  }
  wbcApplySwapTime(plan, 0);
  var commitTime = performance.now();
  function step(now) {
    if (cleaned) return;
    if (!startTime) startTime = now - Math.min(16, Math.max(0, now - commitTime));
    var t = (now - startTime) / SWAP_DURATION_MS;
    if (t >= 1) {
      cleanup();
      return;
    }
    wbcApplySwapTime(plan, t);
    frameId = window.requestAnimationFrame(step);
  }
  frameId = window.requestAnimationFrame(step);
}

export function isPaneSwapRestore(current, restore) {
  if (!current || !restore) return false;
  var curLeft = current.left || [];
  var curRight = current.right || [];
  var nextLeft = restore.left || [];
  var nextRight = restore.right || [];
  if (!curLeft.length || !curRight.length || !nextLeft.length || !nextRight.length) return false;
  return nextRight.some(function (card) {
    return curLeft.some(function (leftCard) { return leftCard.id === card.id; });
  });
}

function wbcLayoutIsSplit(layout) {
  return !!(layout && layout.classList && layout.classList.contains("split"));
}

function wbcFlushSwapCommit(root, commit) {
  root.setAttribute("data-pane-swapping", "");
  root.__wbcPaneSwapInCommit = true;
  var result = undefined;
  try {
    window.ReactDOM.flushSync(function () { result = commit(); });
  } catch (error) {
    root.removeAttribute("data-pane-swapping");
    throw error;
  } finally {
    delete root.__wbcPaneSwapInCommit;
  }
  return result;
}

export function runPaneSwapTransition(root, commit, options) {
  var layout = root && root.querySelector(".wbc-pane-layout");
  if (!layout || root.__wbcPaneSwapInCommit || !wbcPaneSwapSupported()) return commit();
  var wasSplit = wbcLayoutIsSplit(layout);
  var before = wbcCaptureBeforeCards(root, layout, wasSplit, options);
  if (root.__wbcPaneSwapAbort) root.__wbcPaneSwapAbort();
  var result = wbcFlushSwapCommit(root, commit);
  var nextLayout = root.querySelector(".wbc-pane-layout");
  var allowSingle = Boolean(options && options.allowSingleColumn);
  if (!nextLayout || (!wasSplit && !wbcLayoutIsSplit(nextLayout) && !allowSingle)) {
    root.removeAttribute("data-pane-swapping");
    wbcNotifyPaneSwapEnded(root);
    wbcNotifyBrowserSwapSettled();
    return result;
  }
  nextLayout.setAttribute("data-pane-swapping", "");
  nextLayout.removeAttribute("data-resize-collapsed");
  wbcDriveSwapPlan(root, nextLayout, wbcBuildSwapPlan(root, nextLayout, before, options));
  return result;
}
