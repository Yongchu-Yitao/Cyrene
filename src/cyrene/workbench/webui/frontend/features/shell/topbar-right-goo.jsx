// Right Gooey Cluster mechanics: budget measurement, candidate selection,
// TTL expiration clock, animated split/merge slot & mother capsule lifecycle,
// and 2-layer SVG metaball stage.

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
var SOLO_EXIT_ANIMATION_MS = 220;
var MERGED_BLOB_WIDTH = 36;
var MOTHER_SHELL_CHROME_PX = 8;
var MOTHER_SEP_WIDTH_PX = 7;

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

function readPositiveCeil(value) {
  var num = Math.ceil(Number(value) || 0);
  return num > 0 ? num : 0;
}

function computeMotherCapsuleWidth(termWidth, pluginWidth, showTerminal, showPlugins) {
  var hasTerm = Boolean(showTerminal);
  var hasPlug = Boolean(showPlugins);
  if (!hasTerm && !hasPlug) return 0;
  var tw = hasTerm ? readPositiveCeil(termWidth) : 0;
  var pw = hasPlug ? readPositiveCeil(pluginWidth) : 0;
  if (hasTerm && tw === 0) return 0;
  if (hasPlug && pw === 0) return 0;
  return MOTHER_SHELL_CHROME_PX + tw + pw + (hasTerm && hasPlug ? MOTHER_SEP_WIDTH_PX : 0);
}

function readNodeCeilWidth(ref) {
  var node = ref && ref.current;
  return node ? Math.ceil(node.getBoundingClientRect().width) : 0;
}

function useMotherSlotMeasurements(termSizerRef, pluginSizerRef, depsKey) {
  var [widths, setWidths] = useGooState({ termWidth: 0, pluginWidth: 0 });

  useGooLayoutEffect(function () {
    function measure() {
      var tw = readNodeCeilWidth(termSizerRef);
      var pw = readNodeCeilWidth(pluginSizerRef);
      setWidths(function (cur) {
        return cur.termWidth === tw && cur.pluginWidth === pw ? cur : { termWidth: tw, pluginWidth: pw };
      });
    }
    measure();
    var ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro) {
      if (termSizerRef && termSizerRef.current) ro.observe(termSizerRef.current);
      if (pluginSizerRef && pluginSizerRef.current) ro.observe(pluginSizerRef.current);
    }
    window.addEventListener("resize", measure);
    return function () {
      if (ro) ro.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [depsKey]);

  return widths;
}

function readTopbarBudgetPx(clusterEl, motherWidth) {
  var topbarEl = clusterEl && clusterEl.closest ? clusterEl.closest(".workbench-topbar") : null;
  if (!topbarEl) return 0;
  var topbarW = Math.floor(topbarEl.getBoundingClientRect().width);
  var centerEl = topbarEl.querySelector(".workbench-island-cluster") || topbarEl.querySelector(".workbench-session-tabs");
  var centerW = centerEl ? Math.ceil(centerEl.getBoundingClientRect().width) : 340;
  var actionsEl = topbarEl.querySelector(".workbench-top-actions");
  var extrasW = 48;
  if (actionsEl) {
    var totalChildren = 0;
    Array.prototype.forEach.call(actionsEl.children, function (child) {
      if (child !== clusterEl) totalChildren += Math.ceil(child.getBoundingClientRect().width) + 6;
    });
    extrasW = totalChildren;
  }
  return computeRightIslandBudget({
    topbarWidth: topbarW,
    centerWidth: centerW,
    rightBaseWidth: Math.max(0, Number(motherWidth) || 0),
    rightExtrasWidth: extrasW,
  });
}

function useRightClusterBudget(clusterRef, motherWidth, depsKey) {
  var [budgetPx, setBudgetPx] = useGooState(0);

  useGooLayoutEffect(function () {
    var clusterEl = clusterRef.current;
    if (!clusterEl) return undefined;
    function measure() {
      var next = readTopbarBudgetPx(clusterEl, motherWidth);
      setBudgetPx(function (cur) { return cur === next ? cur : next; });
    }
    measure();
    var ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro) {
      var topbarEl = clusterEl.closest ? clusterEl.closest(".workbench-topbar") : null;
      if (topbarEl) ro.observe(topbarEl);
      var centerEl = topbarEl && topbarEl.querySelector(".workbench-island-cluster");
      if (centerEl) ro.observe(centerEl);
    }
    window.addEventListener("resize", measure);
    return function () {
      if (ro) ro.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [motherWidth, depsKey]);

  return budgetPx;
}

function reconcileAnimatedSlots(prevSlots, visualDocked, reduced, hasMother, nowMs) {
  var nextByKey = {};
  visualDocked.forEach(function (item) { nextByKey[item.key] = item; });
  var hasSurvivor = !!hasMother || visualDocked.length > 0;
  var exitMs = hasSurvivor ? MERGE_ANIMATION_MS : SOLO_EXIT_ANIMATION_MS;
  var seen = {};
  var merged = [];

  prevSlots.forEach(function (slot) {
    var incoming = nextByKey[slot.key];
    if (incoming) {
      seen[slot.key] = true;
      var phase = slot.phase === "merging" ? (reduced ? "split" : "entering") : slot.phase;
      merged.push(Object.assign({}, incoming, { phase: phase, removeAt: 0 }));
    } else if (!reduced) {
      var removeAt = slot.phase === "merging" && slot.removeAt ? slot.removeAt : (nowMs + exitMs);
      merged.push(Object.assign({}, slot, { phase: "merging", removeAt: removeAt }));
    }
  });

  visualDocked.forEach(function (item) {
    if (!seen[item.key]) {
      merged.push(Object.assign({}, item, { phase: reduced ? "split" : "entering", removeAt: 0 }));
    }
  });

  return merged;
}

function useAnimatedPluginIslandSlots(docked, hasMother) {
  var visualDocked = docked.slice().reverse();
  var [slots, setSlots] = useGooState(function () {
    return visualDocked.map(function (item) {
      return Object.assign({}, item, { phase: "split", removeAt: 0 });
    });
  });
  var signature = visualDocked.map(function (item) {
    return item.key + ":" + item.resolvedWidth + ":" + item.slotWidthPx + ":" + String(item.state && item.state.updated_at || 0);
  }).join("|");

  useGooEffect(function () {
    var reduced = isReducedMotion();
    var now = Date.now();
    setSlots(function (prev) { return reconcileAnimatedSlots(prev, visualDocked, reduced, hasMother, now); });
  }, [signature, !!hasMother]);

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

  var nextRemoveAt = slots.reduce(function (soonest, s) {
    if (s.phase !== "merging" || !s.removeAt) return soonest;
    return !soonest || s.removeAt < soonest ? s.removeAt : soonest;
  }, 0);
  useGooEffect(function () {
    if (!nextRemoveAt) return undefined;
    var delay = Math.max(16, nextRemoveAt - Date.now());
    var timer = window.setTimeout(function () {
      var cutoff = Date.now() + 8;
      setSlots(function (prev) {
        return prev.filter(function (s) { return s.phase !== "merging" || (s.removeAt && s.removeAt > cutoff); });
      });
    }, delay);
    return function () { window.clearTimeout(timer); };
  }, [nextRemoveAt]);

  return slots;
}

function resolveMotherPresenceOnShow(cur, prevHas, showTerm, showPlug, hasSplitSlot, reduced) {
  if (!prevHas) {
    return {
      phase: reduced ? "visible" : "entering",
      mode: hasSplitSlot ? "merge-left" : "solo",
      showTerminal: showTerm,
      showPlugins: showPlug,
    };
  }
  var nextPhase = cur.phase === "exiting" ? "visible" : cur.phase;
  if (cur.showTerminal === showTerm && cur.showPlugins === showPlug && cur.phase === nextPhase) return cur;
  return Object.assign({}, cur, { phase: nextPhase, showTerminal: showTerm, showPlugins: showPlug });
}

function resolveMotherPresenceOnHide(cur, hasSplitSlot, reduced) {
  if (reduced) return { phase: "hidden", mode: "solo", showTerminal: false, showPlugins: false };
  return {
    phase: "exiting",
    mode: hasSplitSlot ? "merge-left" : "solo",
    showTerminal: cur.showTerminal,
    showPlugins: cur.showPlugins,
  };
}

function useAnimatedMotherPresence(hasMother, showTerminal, showPlugins, hasSplitSlot) {
  var showTerm = Boolean(showTerminal);
  var showPlug = Boolean(showPlugins);
  var active = Boolean(hasMother);
  var [presence, setPresence] = useGooState(function () {
    return { phase: active ? "visible" : "hidden", mode: "solo", showTerminal: showTerm, showPlugins: showPlug };
  });
  var prevHasRef = useGooRef(active);

  useGooLayoutEffect(function () {
    var prevHas = prevHasRef.current;
    prevHasRef.current = active;
    var reduced = isReducedMotion();
    if (active) {
      setPresence(function (cur) { return resolveMotherPresenceOnShow(cur, prevHas, showTerm, showPlug, hasSplitSlot, reduced); });
      return;
    }
    if (prevHas) {
      setPresence(function (cur) { return resolveMotherPresenceOnHide(cur, hasSplitSlot, reduced); });
    }
  }, [active, showTerm, showPlug, Boolean(hasSplitSlot)]);

  useGooEffect(function () {
    if (presence.phase !== "entering") return undefined;
    var raf1 = 0;
    var raf2 = 0;
    raf1 = window.requestAnimationFrame(function () {
      raf2 = window.requestAnimationFrame(function () {
        setPresence(function (cur) {
          return cur.phase === "entering" ? Object.assign({}, cur, { phase: "visible" }) : cur;
        });
      });
    });
    return function () {
      if (raf1) window.cancelAnimationFrame(raf1);
      if (raf2) window.cancelAnimationFrame(raf2);
    };
  }, [presence.phase]);

  useGooEffect(function () {
    if (presence.phase !== "exiting") return undefined;
    var duration = presence.mode === "merge-left" ? MERGE_ANIMATION_MS : SOLO_EXIT_ANIMATION_MS;
    var timer = window.setTimeout(function () {
      setPresence(function (cur) {
        return cur.phase === "exiting"
          ? { phase: "hidden", mode: "solo", showTerminal: false, showPlugins: false }
          : cur;
      });
    }, duration);
    return function () { window.clearTimeout(timer); };
  }, [presence.phase, presence.mode]);

  return {
    phase: presence.phase,
    mode: presence.mode,
    showTerminal: active ? showTerm : presence.showTerminal,
    showPlugins: active ? showPlug : presence.showPlugins,
  };
}

function buildGooBlobStyle(geo, isFill) {
  var w = Math.max(0, Number(geo && geo.width) || 0);
  var ml = Number(geo && geo.marginLeft) || 0;
  var mr = Number(geo && geo.marginRight) || 0;
  if (!isFill) {
    return { width: w + "px", marginLeft: ml + "px", marginRight: mr + "px" };
  }
  var fillW = Math.max(0, w - 2);
  var inset = w - fillW;
  return { width: fillW + "px", marginLeft: ml + "px", marginRight: (mr + inset) + "px" };
}

function computeSlotLayoutItem(slot, hasSplitRight, hasRightAlive, hasLeftAlive) {
  if (slot.phase === "split") {
    return {
      key: slot.key,
      width: slot.slotWidthPx,
      marginLeft: 0,
      marginRight: hasSplitRight ? PLUGIN_ISLAND_GAP : 0,
      visualPhase: "split",
    };
  }
  if (hasRightAlive) {
    return {
      key: slot.key,
      width: MERGED_BLOB_WIDTH,
      marginLeft: 0,
      marginRight: -MERGED_BLOB_WIDTH,
      visualPhase: "merged",
    };
  }
  if (hasLeftAlive) {
    return {
      key: slot.key,
      width: MERGED_BLOB_WIDTH,
      marginLeft: -MERGED_BLOB_WIDTH,
      marginRight: 0,
      visualPhase: "merged",
    };
  }
  return {
    key: slot.key,
    width: slot.slotWidthPx,
    marginLeft: 0,
    marginRight: 0,
    visualPhase: slot.phase === "entering" ? "solo-entering" : "solo-exiting",
  };
}

function computeMotherLayoutItem(motherPresence, motherWidth) {
  if (!motherPresence || motherPresence.phase === "hidden") return null;
  if (motherPresence.phase === "visible") {
    return {
      width: motherWidth,
      marginLeft: 0,
      marginRight: 0,
      visualPhase: "visible",
    };
  }
  if (motherPresence.mode === "merge-left") {
    return {
      width: MERGED_BLOB_WIDTH,
      marginLeft: -MERGED_BLOB_WIDTH,
      marginRight: 0,
      visualPhase: "merged",
    };
  }
  return {
    width: motherWidth,
    marginLeft: 0,
    marginRight: 0,
    visualPhase: motherPresence.phase === "entering" ? "solo-entering" : "solo-exiting",
  };
}

function resolveClusterSoloState(slots, motherPresence, motherActive, anyAliveSlot) {
  if (!motherActive && !anyAliveSlot) {
    var motherExiting = motherPresence && motherPresence.phase === "exiting";
    var slotExiting = slots.some(function (s) { return s.phase === "merging"; });
    if (motherExiting || slotExiting) return "exiting";
  }
  if (motherPresence && motherPresence.phase === "entering" && motherPresence.mode === "solo" && !anyAliveSlot) {
    return "entering";
  }
  var motherRendered = motherPresence && motherPresence.phase !== "hidden";
  if (!motherRendered && slots.length === 1 && slots[0].phase === "entering") {
    return "entering";
  }
  return "idle";
}

function computeRightClusterLayout(slots, motherPresence, motherWidth) {
  var list = Array.isArray(slots) ? slots : [];
  var motherActive = !!(motherPresence && (motherPresence.phase === "visible" || motherPresence.phase === "entering"));
  var motherSplit = !!(motherPresence && motherPresence.phase === "visible");
  var anyAliveSlot = list.some(function (s) { return s.phase !== "merging"; });
  var slotGeos = list.map(function (slot, index) {
    var after = list.slice(index + 1);
    var hasSplitRight = motherSplit || after.some(function (s) { return s.phase === "split"; });
    var hasRightAlive = motherActive || after.some(function (s) { return s.phase !== "merging"; });
    var hasLeftAlive = list.slice(0, index).some(function (s) { return s.phase !== "merging"; });
    return computeSlotLayoutItem(slot, hasSplitRight, hasRightAlive, hasLeftAlive);
  });
  var motherGeo = computeMotherLayoutItem(motherPresence, motherWidth);
  var soloState = resolveClusterSoloState(list, motherPresence, motherActive, anyAliveSlot);
  return {
    slots: slotGeos,
    mother: motherGeo,
    soloState: soloState,
  };
}

function renderGooLayerBlobs(layout, isFill) {
  return (
    <>
      {layout.slots.map(function (geo) {
        return (
          <span
            key={geo.key}
            className={"workbench-island-goo-blob is-right-plugin is-" + geo.visualPhase}
            style={buildGooBlobStyle(geo, isFill)}
          />
        );
      })}
      {layout.mother ? (
        <span
          className={"workbench-island-goo-blob is-right-mother is-" + layout.mother.visualPhase}
          style={buildGooBlobStyle(layout.mother, isFill)}
        />
      ) : null}
    </>
  );
}

function WorkbenchRightGooStage({ ready, layout }) {
  if (!ready || !layout || (!layout.mother && !layout.slots.length)) return null;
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
        {renderGooLayerBlobs(layout, false)}
      </div>
      <div className="workbench-island-goo-layer workbench-right-goo-layer is-fill">
        {renderGooLayerBlobs(layout, true)}
      </div>
    </div>
  );
}

export {
  MOTHER_SHELL_CHROME_PX,
  MOTHER_SEP_WIDTH_PX,
  buildPluginIslandCandidates,
  useIslandExpirationClock,
  computeMotherCapsuleWidth,
  useMotherSlotMeasurements,
  useRightClusterBudget,
  reconcileAnimatedSlots,
  useAnimatedPluginIslandSlots,
  useAnimatedMotherPresence,
  buildGooBlobStyle,
  computeRightClusterLayout,
  WorkbenchRightGooStage,
  allocatePluginIslands,
};
