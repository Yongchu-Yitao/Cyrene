import { useWbcLayoutEffect, useWbcState } from "../../workbench-chat.jsx"
import {
  WBC_DEFAULT_RECENT_OVERVIEW_LIMIT,
  wbcComputeRecentViewportPlan,
  wbcMeasureRecentListMetrics,
} from "./rail-recent-layout.mjs"

function sameViewportPlan(left, right) {
  return left.renderLimit === right.renderLimit
    && left.hasOverflow === right.hasOverflow
    && left.clipped === right.clipped;
}

function emptyViewportPlan() {
  return {
    renderLimit: WBC_DEFAULT_RECENT_OVERVIEW_LIMIT,
    visibleFitCount: 0,
    hasOverflow: false,
    clipped: false,
  };
}

function measureViewportPlan(primary, recentCount) {
  var metrics = wbcMeasureRecentListMetrics(primary);
  if (!metrics) return null;
  return wbcComputeRecentViewportPlan({
    viewportHeight: metrics.viewportHeight,
    pinnedHeight: metrics.pinnedHeight,
    recentChromeHeight: metrics.recentChromeHeight,
    cardHeight: metrics.cardHeight,
    cardStride: metrics.cardStride,
    showAllHeight: metrics.showAllHeight,
    totalRecent: recentCount,
  });
}

// Tracks the rail viewport height so the recent-conversation section stays
// continuously filled with an offscreen buffer and CSS-clipped bottom fade
// while remaining compatible with pinned items, chat groups, and divider drags.
function useWbcRailViewport({
  listRef,
  projectId,
  query,
  loading,
  collapsed,
  paused,
  showAllRecent,
  pinnedCount,
  recentCount,
  groupCount,
  groupLayoutKey,
}) {
  var [revision, setRevision] = useWbcState(0);
  var [plan, setPlan] = useWbcState(emptyViewportPlan);

  useWbcLayoutEffect(function () {
    var list = listRef.current;
    if (!list) return undefined;
    var primary = list.querySelector(".wbc-chat-list-primary") || list;
    var pinned = primary.querySelector(".wbc-rail-section-pinned");
    var firstRecentCard = primary.querySelector(".wbc-rail-section-recent .wbc-chat-card");
    var frame = 0;

    function syncViewportPlan() {
      if (loading || collapsed || paused || showAllRecent) return;
      if (!recentCount) {
        setPlan(function (current) {
          return !current.hasOverflow && !current.clipped ? current : emptyViewportPlan();
        });
        return;
      }
      var next = measureViewportPlan(primary, recentCount);
      if (!next) return;
      if (next.clipped && primary.scrollTop) primary.scrollTop = 0;
      setPlan(function (current) { return sameViewportPlan(current, next) ? current : next; });
    }

    function scheduleRefresh() {
      if (frame) return;
      frame = window.requestAnimationFrame(function () {
        frame = 0;
        syncViewportPlan();
        setRevision(function (value) { return value + 1; });
      });
    }

    syncViewportPlan();
    setRevision(function (value) { return value === 0 ? 1 : value; });

    list.addEventListener("scroll", scheduleRefresh, { passive: true, capture: true });
    window.addEventListener("resize", scheduleRefresh);
    var observer = typeof ResizeObserver === "function" ? new ResizeObserver(scheduleRefresh) : null;
    if (observer) {
      observer.observe(list);
      if (primary !== list) observer.observe(primary);
      if (pinned) observer.observe(pinned);
      if (firstRecentCard) observer.observe(firstRecentCard);
    }
    return function () {
      if (frame) window.cancelAnimationFrame(frame);
      list.removeEventListener("scroll", scheduleRefresh, true);
      window.removeEventListener("resize", scheduleRefresh);
      if (observer) observer.disconnect();
    };
  }, [listRef, projectId, query, loading, collapsed, paused, showAllRecent, pinnedCount, recentCount, groupCount, groupLayoutKey]);

  var hasOverflow = !loading && !showAllRecent && plan.hasOverflow && recentCount > 0;
  var clipped = hasOverflow && plan.clipped;
  var overflowCount = hasOverflow ? Math.max(1, recentCount - plan.visibleFitCount) : 0;

  return {
    revision: revision,
    setRevision: setRevision,
    recentOverviewLimit: plan.renderLimit,
    recentOverflowCount: overflowCount,
    isRecentClipped: clipped,
    recentClippedAttr: clipped ? "true" : undefined,
  };
}

export { useWbcRailViewport }
