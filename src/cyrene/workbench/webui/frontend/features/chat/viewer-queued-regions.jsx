import { WBC_ICONS, useWbcEffect, useWbcRef, useWbcState } from "../../workbench-chat.jsx"
import { wbcAnchorContentRect } from "./viewer-component-analyzer.mjs"

var STAGE_SCROLLER_SELECTOR = ".wbc-viewer-pdf-scroller, .wbc-office-render-surface, .wbc-viewer-scroll.is-image, .wbc-viewer-md, .wbc-viewer-pre, .cm-scroller";

function findAnchorElement(format, page, slide, stageEl) {
  if (!stageEl) return null;
  if (format === "pdf" && page >= 1) {
    return stageEl.querySelector('.page[data-page-number="' + page + '"]');
  }
  if (format === "docx" && page >= 1) {
    return stageEl.querySelectorAll("section.cyrene-docx")[page - 1] || null;
  }
  if (format === "pptx" && slide >= 1) {
    return stageEl.querySelector('[data-slide-index="' + (slide - 1) + '"]');
  }
  if (format === "image") return stageEl.querySelector("img.wbc-viewer-img");
  if (format === "markdown") return stageEl.querySelector(".wbc-viewer-md, .cm-content");
  if (format === "html") return stageEl.querySelector(".wbc-viewer-iframe, .cm-content, .wbc-viewer-pre");
  return stageEl.querySelector(".cm-content, .wbc-viewer-pre") || stageEl;
}

function projectNormalizedRect(box, anchorEl, stageRect) {
  if (!box || !anchorEl) return null;
  var anchorRect = wbcAnchorContentRect(anchorEl);
  if (!anchorRect || anchorRect.width <= 0 || anchorRect.height <= 0) return null;
  var left = anchorRect.left - stageRect.left + box.x * anchorRect.width;
  var top = anchorRect.top - stageRect.top + box.y * anchorRect.height;
  var width = box.w * anchorRect.width;
  var height = box.h * anchorRect.height;
  if (width < 2 || height < 2) return null;
  if (left + width < -4 || top + height < -4 || left > stageRect.width + 4 || top > stageRect.height + 4) return null;
  return { left: left, top: top, width: width, height: height };
}

function measureSelectionItem(sel, stageEl, stageRect, isPinned) {
  if (!sel || !sel.locator) return null;
  var format = String((sel.file && sel.file.format) || "").toLowerCase();
  var loc = sel.locator;
  var rects = [];
  if (sel.kind === "region" && loc.bbox) {
    var rAnchor = findAnchorElement(format, loc.page, loc.slide, stageEl);
    var projected = projectNormalizedRect(loc.bbox, rAnchor, stageRect);
    if (projected) rects.push(projected);
  } else if (Array.isArray(loc.highlightRects) && loc.highlightRects.length) {
    loc.highlightRects.forEach(function (hr) {
      var hAnchor = findAnchorElement(format, hr.page || loc.page, hr.slide || loc.slide, stageEl);
      var proj = projectNormalizedRect(hr, hAnchor, stageRect);
      if (proj) rects.push(proj);
    });
  }
  if (!rects.length) return null;
  var first = rects[0];
  return {
    id: sel.id,
    kind: sel.kind === "region" ? "region" : "text",
    pinned: Boolean(isPinned),
    rects: rects,
    note: isPinned ? "" : String(sel.note || "").trim(),
    tipBelow: first.top < 44,
    alignRight: first.left + 220 > stageRect.width,
  };
}

function measureAllHighlights(selections, activeSelection, stageEl) {
  if (!stageEl) return [];
  var stageRect = stageEl.getBoundingClientRect();
  if (!stageRect.width || !stageRect.height) return [];
  var out = [];
  (Array.isArray(selections) ? selections : []).forEach(function (sel) {
    var measured = measureSelectionItem(sel, stageEl, stageRect, false);
    if (measured) out.push(measured);
  });
  if (activeSelection && activeSelection.kind === "text") {
    var activeMeasured = measureSelectionItem(activeSelection, stageEl, stageRect, true);
    if (activeMeasured) out.push(activeMeasured);
  }
  return out;
}

function hitTestHighlightItem(items, sx, sy) {
  var bestId = "";
  var bestArea = Infinity;
  for (var i = 0; i < items.length; i += 1) {
    var item = items[i];
    if (item.pinned) continue;
    for (var j = 0; j < item.rects.length; j += 1) {
      var r = item.rects[j];
      if (sx >= r.left && sx <= r.left + r.width && sy >= r.top && sy <= r.top + r.height) {
        var area = r.width * r.height;
        if (area < bestArea) { bestId = item.id; bestArea = area; }
      }
    }
  }
  return bestId;
}

function observeHighlightLayout(stageEl, onUpdate) {
  var rafId = 0;
  function schedule() {
    if (rafId) return;
    rafId = window.requestAnimationFrame(function () {
      rafId = 0;
      onUpdate();
    });
  }
  var scroller = stageEl.querySelector(STAGE_SCROLLER_SELECTOR);
  stageEl.addEventListener("scroll", schedule, { passive: true, capture: true });
  var ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(schedule) : null;
  if (ro) {
    ro.observe(stageEl);
    if (scroller) ro.observe(scroller);
    if (scroller && scroller.firstElementChild) ro.observe(scroller.firstElementChild);
  }
  var mo = typeof MutationObserver !== "undefined" ? new MutationObserver(schedule) : null;
  if (mo) mo.observe(stageEl, { childList: true, subtree: true, attributes: true, attributeFilter: ["style"] });
  onUpdate();
  return function () {
    if (rafId) window.cancelAnimationFrame(rafId);
    stageEl.removeEventListener("scroll", schedule, true);
    if (ro) ro.disconnect();
    if (mo) mo.disconnect();
  };
}

function renderHighlightItem(item, isHovered) {
  var baseClass = item.kind === "region" ? "wbc-marquee-rect" : "wbc-text-highlight-line";
  var stateClass = item.pinned ? " is-pinned" : " is-queued";
  var hoverClass = isHovered ? " is-hovered" : "";
  var tipClass = "wbc-marquee-queued-tip" + (item.tipBelow ? " is-below" : "") + (item.alignRight ? " is-align-right" : "");
  return item.rects.map(function (r, idx) {
    var showTip = idx === 0 && Boolean(item.note);
    return (
      <div
        key={item.id + ":" + (item.pinned ? "p:" : "q:") + idx}
        className={baseClass + stateClass + hoverClass + (item.note ? " has-note" : "")}
        aria-hidden="true"
        style={{
          left: Math.round(r.left) + "px",
          top: Math.round(r.top) + "px",
          width: Math.round(r.width) + "px",
          height: Math.round(r.height) + "px",
        }}
      >
        {showTip ? (
          <div className={tipClass}>
            <span className="wbc-marquee-queued-tip-icon">{WBC_ICONS.edit}</span>
            <span className="wbc-marquee-queued-tip-text">{item.note}</span>
          </div>
        ) : null}
      </div>
    );
  });
}

function WbcViewerQueuedRegions({ selections, activeSelection, stageRef }) {
  var [items, setItems] = useWbcState([]);
  var [hoveredId, setHoveredId] = useWbcState("");
  var itemsRef = useWbcRef([]);
  itemsRef.current = items;
  var latestRef = useWbcRef({ selections: selections, activeSelection: activeSelection });
  latestRef.current = { selections: selections, activeSelection: activeSelection };
  var hasAny = Boolean((Array.isArray(selections) && selections.length) || (activeSelection && activeSelection.kind === "text"));

  useWbcEffect(function () {
    var stageEl = stageRef && stageRef.current;
    if (!hasAny || !stageEl) { setItems([]); setHoveredId(""); return undefined; }
    return observeHighlightLayout(stageEl, function () {
      setItems(measureAllHighlights(latestRef.current.selections, latestRef.current.activeSelection, stageEl));
    });
  }, [selections, activeSelection, stageRef, hasAny]);

  useWbcEffect(function () {
    var stageEl = stageRef && stageRef.current;
    if (!hasAny || !stageEl) return undefined;
    function onPointerMove(event) {
      if (event.buttons) {
        setHoveredId(function (prev) { return prev ? "" : prev; });
        return;
      }
      var rect = stageEl.getBoundingClientRect();
      var hit = hitTestHighlightItem(itemsRef.current, event.clientX - rect.left, event.clientY - rect.top);
      setHoveredId(function (prev) { return prev === hit ? prev : hit; });
    }
    function onPointerLeave() {
      setHoveredId(function (prev) { return prev ? "" : prev; });
    }
    stageEl.addEventListener("pointermove", onPointerMove, { passive: true });
    stageEl.addEventListener("pointerleave", onPointerLeave);
    return function () {
      stageEl.removeEventListener("pointermove", onPointerMove);
      stageEl.removeEventListener("pointerleave", onPointerLeave);
    };
  }, [stageRef, hasAny]);

  if (!items.length) return null;
  return (
    <>
      {items.map(function (item) {
        return renderHighlightItem(item, hoveredId === item.id);
      })}
    </>
  );
}

export { WbcViewerQueuedRegions }
