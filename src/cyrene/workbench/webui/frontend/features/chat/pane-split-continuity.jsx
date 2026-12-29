import { useWbcLayoutEffect, useWbcRef } from "../../workbench-chat.jsx"

function wbcPx(value) {
  var number = parseFloat(value);
  return Number.isFinite(number) ? number : 0;
}

// Opening a second pane column moves the workspace from the conversation track
// (grid column 3) onto the conversation + context tracks (2 / 5) and unmounts
// the docked context panel in the same commit. The inner right track would
// then grow from 0px, so the existing left card first jumps into the panel's
// space and only afterwards compresses. Start the right track at the space the
// left card did not occupy, so its width stays continuous and the new pane
// grows out of the former panel area instead.
function wbcContinuePaneSplitFromSingle(page, layout) {
  if (!page || !layout) return;
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  // At this point the page grid transition has just been created, so its
  // computed tracks still report the pre-split geometry.
  var tracks = String(getComputedStyle(page).gridTemplateColumns || "").trim().split(/\s+/);
  if (tracks.length !== 4) return;
  var previousTrack = wbcPx(tracks[2]);
  var style = getComputedStyle(layout);
  var paddingLeft = wbcPx(style.paddingLeft);
  var paddingRight = wbcPx(style.paddingRight);
  var previousPaddingRight = page.classList.contains("wbc-side-hidden") ? paddingRight : 0;
  var previousLeft = previousTrack - paddingLeft - previousPaddingRight;
  var content = layout.clientWidth - paddingLeft - paddingRight;
  var startRight = Math.round(content - 12 - previousLeft);
  if (!(previousLeft > 0) || startRight <= 0) return;
  layout.style.transition = "none";
  layout.style.gridTemplateColumns = "minmax(var(--wbc-pane-column-floor), 1fr) 12px " + startRight + "px";
  void layout.offsetWidth;
  layout.style.transition = "";
  layout.style.gridTemplateColumns = "";
}

// Closing the second column removes its DOM in the same commit, but the inner
// tracks would still interpolate the vanished right column back to 0px. That
// squeezes the remaining card first and only then lets the page grid widen it.
// The page-level track transition already carries the visible resize.
function wbcSettlePaneSingleFromSplit(layout) {
  if (!layout) return;
  layout.style.transition = "none";
  void layout.offsetWidth;
  layout.style.transition = "";
}

export function useWbcPaneSplitContinuity(pageRef, layoutRef, split) {
  var previousSplitRef = useWbcRef(split);
  useWbcLayoutEffect(function () {
    var wasSplit = previousSplitRef.current;
    previousSplitRef.current = split;
    var page = pageRef.current;
    if (page && page.hasAttribute && page.hasAttribute("data-pane-swapping")) return;
    if (split && !wasSplit) wbcContinuePaneSplitFromSingle(page, layoutRef.current);
    if (!split && wasSplit) wbcSettlePaneSingleFromSplit(layoutRef.current);
  }, [split]);
}
