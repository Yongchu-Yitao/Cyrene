import { WBC_ICONS, useWbcEffect, useWbcRef, useWbcState, wbcT } from "../../workbench-chat.jsx"

function WbcViewerMarqueeToggle({ active, onToggle, className }) {
  var title = active
    ? wbcT("workbenchChat.viewerSelect.exitMarquee", "Exit area selection (Esc)")
    : wbcT("workbenchChat.viewerSelect.marqueeMode", "Select area");
  return (
    <button
      type="button"
      className={"wbc-viewer-tool-btn" + (active ? " active" : "") + (className ? " " + className : "")}
      onClick={onToggle}
      aria-pressed={active}
      title={title}
      aria-label={title}
    >
      {WBC_ICONS.marqueeSelect}
    </button>
  );
}

function computeStageBox(startX, startY, curX, curY, stageRect) {
  var left = Math.max(stageRect.left, Math.min(startX, curX));
  var top = Math.max(stageRect.top, Math.min(startY, curY));
  var right = Math.min(stageRect.right, Math.max(startX, curX));
  var bottom = Math.min(stageRect.bottom, Math.max(startY, curY));
  var width = Math.max(0, right - left);
  var height = Math.max(0, bottom - top);
  return {
    left: left - stageRect.left,
    top: top - stageRect.top,
    width: width,
    height: height,
    clientRect: { left: left, top: top, right: right, bottom: bottom, width: width, height: height },
  };
}

function normalizeWheelDelta(event, scroller) {
  var scale = event.deltaMode === 1 ? 16 : (event.deltaMode === 2 ? (scroller.clientHeight || 400) : 1);
  return { dx: (Number(event.deltaX) || 0) * scale, dy: (Number(event.deltaY) || 0) * scale };
}

function forwardMarqueeWheel(event, stageRef) {
  if (event.ctrlKey || event.metaKey) return;
  var stage = stageRef && stageRef.current;
  var scroller = stage ? stage.querySelector(STAGE_SCROLLER_SELECTOR) : null;
  if (!scroller) return;
  var delta = normalizeWheelDelta(event, scroller);
  if (!delta.dx && !delta.dy) return;
  scroller.scrollTop += delta.dy;
  scroller.scrollLeft += delta.dx;
  event.preventDefault();
}

function WbcViewerMarqueeLayer({ active, allowEscapeExit, stageRef, onDragStart, onComplete, onCancel }) {
  var [box, setBox] = useWbcState(null);
  var dragRef = useWbcRef(null);
  var layerRef = useWbcRef(null);

  useWbcEffect(function () {
    if (!active) { dragRef.current = null; setBox(null); return undefined; }
    var layer = layerRef.current;
    function onWheel(event) { forwardMarqueeWheel(event, stageRef); }
    function onKeyDown(event) {
      if (event.key !== "Escape") return;
      if (dragRef.current) {
        event.preventDefault();
        dragRef.current = null;
        setBox(null);
        return;
      }
      if (allowEscapeExit === false) return;
      event.preventDefault();
      if (onCancel) onCancel();
    }
    if (layer) layer.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("keydown", onKeyDown);
    return function () {
      if (layer) layer.removeEventListener("wheel", onWheel);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [active, allowEscapeExit, onCancel, stageRef]);

  if (!active) return null;

  function handlePointerDown(event) {
    if (event.button !== 0 || !stageRef || !stageRef.current) return;
    event.preventDefault();
    event.stopPropagation();
    if (onDragStart) onDragStart();
    if (event.currentTarget.setPointerCapture) {
      try { event.currentTarget.setPointerCapture(event.pointerId); } catch (e) {}
    }
    var stageRect = stageRef.current.getBoundingClientRect();
    dragRef.current = { startX: event.clientX, startY: event.clientY, stageRect: stageRect };
    setBox(computeStageBox(event.clientX, event.clientY, event.clientX, event.clientY, stageRect));
  }

  function handlePointerMove(event) {
    var drag = dragRef.current;
    if (!drag) return;
    event.preventDefault();
    setBox(computeStageBox(drag.startX, drag.startY, event.clientX, event.clientY, drag.stageRect));
  }

  function handlePointerUp(event) {
    var drag = dragRef.current;
    if (!drag) return;
    dragRef.current = null;
    var finalBox = computeStageBox(drag.startX, drag.startY, event.clientX, event.clientY, drag.stageRect);
    setBox(null);
    if (finalBox.width >= 10 && finalBox.height >= 10 && onComplete) onComplete(finalBox.clientRect, drag.stageRect);
  }

  return (
    <div
      ref={layerRef}
      className="wbc-viewer-marquee-layer"
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={function () { dragRef.current = null; setBox(null); }}
      role="application"
      aria-label={wbcT("workbenchChat.viewerSelect.marqueeLayerLabel", "Drag to select an area")}
    >
      {box && box.width > 2 && box.height > 2 ? (
        <div className="wbc-marquee-rect" style={{ left: box.left + "px", top: box.top + "px", width: box.width + "px", height: box.height + "px" }} />
      ) : null}
    </div>
  );
}

var STAGE_SCROLLER_SELECTOR = ".wbc-viewer-pdf-scroller, .wbc-office-render-surface, .wbc-viewer-scroll.is-image, .wbc-viewer-md, .wbc-viewer-pre, .cm-scroller";

function WbcViewerPinnedMarqueeBox({ box, stageRef }) {
  var [offset, setOffset] = useWbcState({ dx: 0, dy: 0 });

  useWbcEffect(function () {
    setOffset({ dx: 0, dy: 0 });
    if (!box || !stageRef || !stageRef.current) return undefined;
    var scroller = stageRef.current.querySelector(STAGE_SCROLLER_SELECTOR);
    if (!scroller) return undefined;
    var baseX = scroller.scrollLeft;
    var baseY = scroller.scrollTop;
    function onScroll() {
      setOffset({ dx: baseX - scroller.scrollLeft, dy: baseY - scroller.scrollTop });
    }
    scroller.addEventListener("scroll", onScroll, { passive: true });
    return function () { scroller.removeEventListener("scroll", onScroll); };
  }, [box, stageRef]);

  if (!box || box.width < 2 || box.height < 2) return null;
  return (
    <div
      className="wbc-marquee-rect is-pinned"
      aria-hidden="true"
      style={{
        left: Math.round(box.left + offset.dx) + "px",
        top: Math.round(box.top + offset.dy) + "px",
        width: Math.round(box.width) + "px",
        height: Math.round(box.height) + "px",
      }}
    />
  );
}

export { WbcViewerMarqueeLayer, WbcViewerMarqueeToggle, WbcViewerPinnedMarqueeBox }
