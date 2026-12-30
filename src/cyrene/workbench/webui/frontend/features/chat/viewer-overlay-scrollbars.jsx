import { useWbcEffect, useWbcRef } from "../../workbench-chat.jsx"

function measureAxis(scrollSize, clientSize, scrollPos, trackLength) {
  var maxScroll = Math.max(0, scrollSize - clientSize);
  if (maxScroll <= 2 || trackLength <= 0) return { visible: false, size: 0, offset: 0 };
  var size = Math.max(28, Math.round(trackLength * (clientSize / scrollSize)));
  var maxOffset = Math.max(0, trackLength - size);
  var offset = Math.round(maxOffset * (scrollPos / maxScroll));
  return { visible: true, size: size, offset: offset };
}

function syncBars(scroller, vTrack, vThumb, hTrack, hThumb) {
  if (!scroller) return;
  if (vTrack && vThumb) {
    var vm = measureAxis(scroller.scrollHeight, scroller.clientHeight, scroller.scrollTop, vTrack.clientHeight || (scroller.clientHeight - 16));
    vTrack.dataset.overflow = vm.visible ? "1" : "0";
    if (vm.visible) {
      vThumb.style.height = vm.size + "px";
      vThumb.style.transform = "translateY(" + vm.offset + "px)";
    }
  }
  if (hTrack && hThumb) {
    var hm = measureAxis(scroller.scrollWidth, scroller.clientWidth, scroller.scrollLeft, hTrack.clientWidth || (scroller.clientWidth - 16));
    hTrack.dataset.overflow = hm.visible ? "1" : "0";
    if (hm.visible) {
      hThumb.style.width = hm.size + "px";
      hThumb.style.transform = "translateX(" + hm.offset + "px)";
    }
  }
}

function bindAxisDrag(axis, thumb, track, getScroller, setDragging, bumpActive) {
  var dragging = false;
  var startCoord = 0;
  var startScroll = 0;

  function onDown(event) {
    var scroller = getScroller();
    if (!scroller || event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    dragging = true;
    startCoord = axis === "y" ? event.clientY : event.clientX;
    startScroll = axis === "y" ? scroller.scrollTop : scroller.scrollLeft;
    setDragging(true);
    if (thumb.setPointerCapture) { try { thumb.setPointerCapture(event.pointerId); } catch (e) {} }
  }

  function onMove(event) {
    if (!dragging) return;
    var scroller = getScroller();
    if (!scroller) return;
    var isY = axis === "y";
    var maxScroll = Math.max(1, (isY ? scroller.scrollHeight - scroller.clientHeight : scroller.scrollWidth - scroller.clientWidth));
    var trackLen = Math.max(1, (isY ? track.clientHeight - thumb.offsetHeight : track.clientWidth - thumb.offsetWidth));
    var delta = (isY ? event.clientY : event.clientX) - startCoord;
    if (isY) scroller.scrollTop = startScroll + (delta / trackLen) * maxScroll;
    else scroller.scrollLeft = startScroll + (delta / trackLen) * maxScroll;
  }

  function onUp() {
    if (!dragging) return;
    dragging = false;
    setDragging(false);
    bumpActive();
  }

  thumb.addEventListener("pointerdown", onDown);
  thumb.addEventListener("pointermove", onMove);
  thumb.addEventListener("pointerup", onUp);
  thumb.addEventListener("pointercancel", onUp);
  return function () {
    thumb.removeEventListener("pointerdown", onDown);
    thumb.removeEventListener("pointermove", onMove);
    thumb.removeEventListener("pointerup", onUp);
    thumb.removeEventListener("pointercancel", onUp);
  };
}

function attachOverlayScrollbars(scroller, vTrack, vThumb, hTrack, hThumb) {
  var hideTimer = 0;
  var dragging = false;
  var rafId = 0;

  function setActive(active) {
    vTrack.classList.toggle("is-active", active);
    hTrack.classList.toggle("is-active", active);
  }

  function showBars() {
    setActive(true);
    window.clearTimeout(hideTimer);
    if (!dragging) {
      hideTimer = window.setTimeout(function () { setActive(false); }, 850);
    }
  }

  function scheduleSync(activate) {
    if (activate) showBars();
    if (rafId) return;
    rafId = window.requestAnimationFrame(function () {
      rafId = 0;
      syncBars(scroller, vTrack, vThumb, hTrack, hThumb);
    });
  }

  function setDragging(next) {
    dragging = next;
    vTrack.classList.toggle("is-dragging", next);
    hTrack.classList.toggle("is-dragging", next);
    if (next) {
      window.clearTimeout(hideTimer);
      setActive(true);
    }
  }

  function onScroll() { scheduleSync(true); }
  function onResize() { scheduleSync(false); }
  scroller.addEventListener("scroll", onScroll, { passive: true });
  var ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(onResize) : null;
  if (ro) {
    ro.observe(scroller);
    if (scroller.firstElementChild) ro.observe(scroller.firstElementChild);
  }
  var mo = typeof MutationObserver !== "undefined" ? new MutationObserver(onResize) : null;
  if (mo) mo.observe(scroller, { childList: true, subtree: true, attributes: true, attributeFilter: ["style"] });
  var getScroller = function () { return scroller; };
  var unbindV = bindAxisDrag("y", vThumb, vTrack, getScroller, setDragging, showBars);
  var unbindH = bindAxisDrag("x", hThumb, hTrack, getScroller, setDragging, showBars);
  scheduleSync(false);

  return function () {
    window.clearTimeout(hideTimer);
    if (rafId) window.cancelAnimationFrame(rafId);
    scroller.removeEventListener("scroll", onScroll);
    if (ro) ro.disconnect();
    if (mo) mo.disconnect();
    unbindV();
    unbindH();
  };
}

function WbcViewerOverlayScrollbars({ targetRef, targetSelector, rebindKey }) {
  var vTrackRef = useWbcRef(null);
  var vThumbRef = useWbcRef(null);
  var hTrackRef = useWbcRef(null);
  var hThumbRef = useWbcRef(null);

  useWbcEffect(function () {
    var root = targetRef && targetRef.current;
    var scroller = targetSelector && root ? root.querySelector(targetSelector) : root;
    if (!scroller || !vTrackRef.current || !vThumbRef.current || !hTrackRef.current || !hThumbRef.current) {
      return undefined;
    }
    return attachOverlayScrollbars(scroller, vTrackRef.current, vThumbRef.current, hTrackRef.current, hThumbRef.current);
  }, [targetRef, targetSelector, rebindKey]);

  return (
    <>
      <div ref={vTrackRef} className="wbc-viewer-scrollbar is-vertical" aria-hidden="true">
        <div ref={vThumbRef} className="wbc-viewer-scrollbar-thumb" />
      </div>
      <div ref={hTrackRef} className="wbc-viewer-scrollbar is-horizontal" aria-hidden="true">
        <div ref={hThumbRef} className="wbc-viewer-scrollbar-thumb" />
      </div>
    </>
  );
}

export { WbcViewerOverlayScrollbars }
