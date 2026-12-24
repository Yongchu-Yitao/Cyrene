// Right Gooey Cluster mechanics: budget measurement, candidate selection,
// TTL expiration clock, animated split/merge slot lifecycle, and 2-layer SVG stage.

import {
  PLUGIN_ISLAND_GAP,
  computeRightIslandBudget,
  allocatePluginIslands,
} from "./topbar-plugin-island-budget.mjs"

var useGooEffect = React.useEffect;
var useGooLayoutEffect = React.useLayoutEffect || React.useEffect;
var useGooRef = React.useRef;
var useGooState = React.useState;

var MERGE_ANIMATION_MS = 420;
var MERGED_BLOB_WIDTH = 36;

function isReducedMotion() {
  return typeof window !== "undefined"
    && window.matchMedia
    && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function isIslandStateActive(state, projectId, nowMs) {
  if (!state || typeof state !== "object" || state.active === false) return false;
  if (typeof state.expires_at === "number" && state.expires_at <= nowMs) return false;
  var statePid = String(state.project_id || "").trim();
  if (statePid && projectId && statePid !== projectId) return false;
  return true;
}

function buildPluginIslandCandidates(topbarIslands, topbarIslandStates, projectId, hiddenIslands, measuredWidths, nowMs) {
  var decls = Array.isArray(topbarIslands) ? topbarIslands : [];
  var states = topbarIslandStates && typeof topbarIslandStates === "object" ? topbarIslandStates : {};
  var hidden = hiddenIslands && typeof hiddenIslands === "object" ? hiddenIslands : {};
  var widths = measuredWidths && typeof measuredWidths === "object" ? measuredWidths : {};
  var eligible = [];
  var allLive = [];

  decls.forEach(function (decl) {
    if (!decl || typeof decl !== "object") return;
    var key = String(decl.key || (decl.pack_id + "/" + decl.id));
    var rawState = states[key] || null;
    var active = isIslandStateActive(rawState, projectId, nowMs);
    var liveState = active ? rawState : null;
    var mode = String(decl.mode || "ephemeral");
    var persistent = mode === "persistent" || mode === "ambient";
    var item = {
      key: key,
      decl: decl,
      state: liveState,
      active: active,
      persistent: persistent,
      hidden: !!hidden[key],
      measuredFullWidth: widths[key] || 0,
    };
    if (active || persistent) allLive.push(item);
    if ((active || persistent) && !hidden[key]) eligible.push(item);
  });

  return { eligible: eligible, allLive: allLive };
}

function useIslandExpirationClock(states) {
  var [nowMs, setNowMs] = useGooState(function () { return Date.now(); });

  useGooEffect(function () {
    var map = states && typeof states === "object" ? states : {};
    var now = Date.now();
    var nextExpiry = Infinity;
    Object.keys(map).forEach(function (key) {
      var exp = map[key] && map[key].expires_at;
      if (typeof exp === "number" && exp > now && exp < nextExpiry) nextExpiry = exp;
    });
    if (!Number.isFinite(nextExpiry)) return undefined;
    var delay = Math.max(50, Math.min(60000, nextExpiry - now + 30));
    var timer = window.setTimeout(function () { setNowMs(Date.now()); }, delay);
    return function () { window.clearTimeout(timer); };
  }, [states, nowMs]);

  return nowMs;
}

function readTopbarBudgetMetrics(clusterEl, motherEl) {
  var topbarEl = clusterEl && clusterEl.closest ? clusterEl.closest(".workbench-topbar") : null;
  if (!topbarEl) return { budgetPx: 0, motherWidth: 0 };
  var topbarW = Math.floor(topbarEl.getBoundingClientRect().width);
  var centerEl = topbarEl.querySelector(".workbench-island-cluster") || topbarEl.querySelector(".workbench-session-tabs");
  var centerW = centerEl ? Math.ceil(centerEl.getBoundingClientRect().width) : 340;
  var motherW = motherEl ? Math.ceil(motherEl.getBoundingClientRect().width) : 0;
  var actionsEl = topbarEl.querySelector(".workbench-top-actions");
  var extrasW = 48;
  if (actionsEl) {
    var totalChildren = 0;
    Array.prototype.forEach.call(actionsEl.children, function (child) {
      if (child !== clusterEl) totalChildren += Math.ceil(child.getBoundingClientRect().width) + 6;
    });
    extrasW = totalChildren;
  }
  var budgetPx = computeRightIslandBudget({
    topbarWidth: topbarW,
    centerWidth: centerW,
    rightBaseWidth: motherW,
    rightExtrasWidth: extrasW,
  });
  return { budgetPx: budgetPx, motherWidth: motherW };
}

function useRightClusterMeasurements(clusterRef, motherRef, depsKey) {
  var [metrics, setMetrics] = useGooState({ budgetPx: 0, motherWidth: 0 });

  useGooLayoutEffect(function () {
    var clusterEl = clusterRef.current;
    var motherEl = motherRef.current;
    if (!clusterEl) return undefined;
    function measure() {
      var next = readTopbarBudgetMetrics(clusterEl, motherRef.current);
      setMetrics(function (cur) {
        return cur.budgetPx === next.budgetPx && cur.motherWidth === next.motherWidth ? cur : next;
      });
    }
    measure();
    var ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro) {
      var topbarEl = clusterEl.closest ? clusterEl.closest(".workbench-topbar") : null;
      if (topbarEl) ro.observe(topbarEl);
      var centerEl = topbarEl && topbarEl.querySelector(".workbench-island-cluster");
      if (centerEl) ro.observe(centerEl);
      if (motherEl) ro.observe(motherEl);
    }
    window.addEventListener("resize", measure);
    return function () {
      if (ro) ro.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [depsKey]);

  return metrics;
}

function reconcileAnimatedSlots(prevSlots, visualDocked, reduced) {
  var nextByKey = {};
  visualDocked.forEach(function (item) { nextByKey[item.key] = item; });
  var seen = {};
  var merged = [];

  prevSlots.forEach(function (slot) {
    var incoming = nextByKey[slot.key];
    if (incoming) {
      seen[slot.key] = true;
      merged.push(Object.assign({}, incoming, {
        phase: slot.phase === "merging" ? (reduced ? "split" : "entering") : slot.phase,
      }));
    } else if (!reduced) {
      merged.push(Object.assign({}, slot, { phase: "merging" }));
    }
  });

  visualDocked.forEach(function (item) {
    if (!seen[item.key]) {
      merged.push(Object.assign({}, item, { phase: reduced ? "split" : "entering" }));
    }
  });

  return merged;
}

function useAnimatedPluginIslandSlots(docked) {
  var visualDocked = docked.slice().reverse();
  var [slots, setSlots] = useGooState(function () {
    return visualDocked.map(function (item) {
      return Object.assign({}, item, { phase: "split" });
    });
  });
  var signature = visualDocked.map(function (item) {
    return item.key + ":" + item.resolvedWidth + ":" + item.slotWidthPx + ":" + String(item.state && item.state.updated_at || 0);
  }).join("|");

  useGooEffect(function () {
    var reduced = isReducedMotion();
    setSlots(function (prev) { return reconcileAnimatedSlots(prev, visualDocked, reduced); });
  }, [signature]);

  var hasEntering = slots.some(function (s) { return s.phase === "entering"; });
  useGooEffect(function () {
    if (!hasEntering) return undefined;
    var raf1 = 0;
    var raf2 = 0;
    raf1 = window.requestAnimationFrame(function () {
      raf2 = window.requestAnimationFrame(function () {
        setSlots(function (prev) {
          return prev.map(function (s) { return s.phase === "entering" ? Object.assign({}, s, { phase: "split" }) : s; });
        });
      });
    });
    return function () {
      if (raf1) window.cancelAnimationFrame(raf1);
      if (raf2) window.cancelAnimationFrame(raf2);
    };
  }, [hasEntering]);

  var hasMerging = slots.some(function (s) { return s.phase === "merging"; });
  useGooEffect(function () {
    if (!hasMerging) return undefined;
    var timer = window.setTimeout(function () {
      setSlots(function (prev) { return prev.filter(function (s) { return s.phase !== "merging"; }); });
    }, MERGE_ANIMATION_MS);
    return function () { window.clearTimeout(timer); };
  }, [hasMerging]);

  return slots;
}

function computeGooSlotGeometry(slot, isFill) {
  var isSplit = slot.phase === "split";
  var w = isSplit ? slot.slotWidthPx : MERGED_BLOB_WIDTH;
  var gap = isSplit ? PLUGIN_ISLAND_GAP : -MERGED_BLOB_WIDTH;
  return {
    width: Math.max(0, isFill ? w - 2 : w) + "px",
    marginRight: (isFill ? gap + 2 : gap) + "px",
  };
}

function WorkbenchRightGooStage({ ready, slots, hasMother, motherWidth }) {
  if (!ready || (!hasMother && !slots.length)) return null;
  var fillMotherW = Math.max(0, motherWidth - 2);
  return (
    <div className="workbench-island-goo-stage workbench-right-goo-stage" aria-hidden="true">
      <svg className="workbench-island-goo-defs" width="0" height="0">
        <defs>
          <filter id="wb-right-goo-filter" x="-25%" y="-70%" width="150%" height="240%">
            <feGaussianBlur in="SourceGraphic" stdDeviation="5.5" result="blur" />
            <feColorMatrix in="blur" mode="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 19 -9" />
          </filter>
        </defs>
      </svg>
      <div className="workbench-island-goo-layer workbench-right-goo-layer is-border">
        {slots.map(function (slot) {
          return (
            <span
              key={slot.key}
              className={"workbench-island-goo-blob is-right-plugin" + (slot.phase === "split" ? " is-split" : " is-merged")}
              style={computeGooSlotGeometry(slot, false)}
            />
          );
        })}
        {hasMother ? <span className="workbench-island-goo-blob is-right-mother" style={{ width: motherWidth + "px" }} /> : null}
      </div>
      <div className="workbench-island-goo-layer workbench-right-goo-layer is-fill">
        {slots.map(function (slot) {
          return (
            <span
              key={slot.key}
              className={"workbench-island-goo-blob is-right-plugin" + (slot.phase === "split" ? " is-split" : " is-merged")}
              style={computeGooSlotGeometry(slot, true)}
            />
          );
        })}
        {hasMother ? <span className="workbench-island-goo-blob is-right-mother" style={{ width: fillMotherW + "px" }} /> : null}
      </div>
    </div>
  );
}

export {
  buildPluginIslandCandidates,
  useIslandExpirationClock,
  useRightClusterMeasurements,
  useAnimatedPluginIslandSlots,
  WorkbenchRightGooStage,
  allocatePluginIslands,
};
