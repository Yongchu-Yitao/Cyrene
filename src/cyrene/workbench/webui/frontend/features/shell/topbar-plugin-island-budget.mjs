// Pure viewport-width budget governor for Plugin Topbar Islands.
// Allocates right-track space across declared plugin islands without ever
// crowding the centered Command Island or erasing window drag safety zones.

var PLUGIN_ISLAND_DOT_WIDTH = 36;
var PLUGIN_ISLAND_FULL_MIN_WIDTH = 36;
var PLUGIN_ISLAND_FULL_MAX_WIDTH = 148;
var PLUGIN_ISLAND_DEFAULT_FULL_WIDTH = 104;
var PLUGIN_ISLAND_GAP = 10;
var TOPBAR_DRAG_GUARD_PX = 96;

function clampNumber(value, min, max, fallback) {
  var num = Number(value);
  if (!Number.isFinite(num)) return fallback;
  return Math.max(min, Math.min(max, num));
}

function computeRightIslandBudget(metrics) {
  var m = metrics && typeof metrics === "object" ? metrics : {};
  var topbarWidth = Math.max(0, Number(m.topbarWidth) || 0);
  var centerWidth = Math.max(0, Number(m.centerWidth) || 0);
  var rightBaseWidth = Math.max(0, Number(m.rightBaseWidth) || 0);
  var rightExtrasWidth = Math.max(0, Number(m.rightExtrasWidth) || 0);
  var dragGuardPx = m.dragGuardPx == null ? TOPBAR_DRAG_GUARD_PX : Math.max(0, Number(m.dragGuardPx) || 0);
  if (topbarWidth <= 0) return 0;
  var sideTrackWidth = Math.floor((topbarWidth - centerWidth) / 2);
  return Math.max(0, Math.floor(sideTrackWidth - rightBaseWidth - rightExtrasWidth - dragGuardPx));
}

function normalizeWidthMode(value) {
  var v = String(value || "").trim().toLowerCase();
  return v === "dot" || v === "full" ? v : "";
}

function resolveIslandPreferredWidth(item, widthOverrides) {
  var overrides = widthOverrides && typeof widthOverrides === "object" ? widthOverrides : {};
  var key = String(item && item.key || "");
  var fromPref = normalizeWidthMode(overrides[key]);
  if (fromPref) return fromPref;
  var fromState = normalizeWidthMode(item && item.state && item.state.width);
  if (fromState) return fromState;
  var fromDecl = normalizeWidthMode(item && item.decl && item.decl.width);
  return fromDecl || "full";
}

function resolveIslandSlotWidth(item, resolvedWidth) {
  if (resolvedWidth === "dot") return PLUGIN_ISLAND_DOT_WIDTH;
  var raw = Number(item && item.measuredFullWidth);
  if (!Number.isFinite(raw) || raw <= 0) return PLUGIN_ISLAND_DEFAULT_FULL_WIDTH;
  return Math.ceil(clampNumber(raw, PLUGIN_ISLAND_FULL_MIN_WIDTH, PLUGIN_ISLAND_FULL_MAX_WIDTH, PLUGIN_ISLAND_DEFAULT_FULL_WIDTH));
}

function compareIslandCandidates(a, b) {
  var pa = clampNumber(a && a.decl && a.decl.priority, 0, 100, 50);
  var pb = clampNumber(b && b.decl && b.decl.priority, 0, 100, 50);
  if (pa !== pb) return pb - pa;
  var ua = Number(a && a.state && a.state.updated_at || 0);
  var ub = Number(b && b.state && b.state.updated_at || 0);
  if (ua !== ub) return ub - ua;
  return String(a && a.key || "").localeCompare(String(b && b.key || ""));
}

function tryPlaceIsland(item, remaining, widthOverrides) {
  var preferred = resolveIslandPreferredWidth(item, widthOverrides);
  var fallback = String(item && item.decl && item.decl.compact_fallback || "dot").trim().toLowerCase();
  var dotCost = PLUGIN_ISLAND_DOT_WIDTH + PLUGIN_ISLAND_GAP;
  if (preferred === "dot") {
    if (dotCost > remaining) return null;
    return { resolvedWidth: "dot", widthPx: PLUGIN_ISLAND_DOT_WIDTH, costPx: dotCost };
  }
  var fullWidth = resolveIslandSlotWidth(item, "full");
  var fullCost = fullWidth + PLUGIN_ISLAND_GAP;
  if (fullCost <= remaining) {
    return { resolvedWidth: "full", widthPx: fullWidth, costPx: fullCost };
  }
  if (fallback === "dot" && dotCost <= remaining) {
    return { resolvedWidth: "dot", widthPx: PLUGIN_ISLAND_DOT_WIDTH, costPx: dotCost };
  }
  return null;
}

function allocatePluginIslands(candidates, budgetPx, widthOverrides) {
  var list = Array.isArray(candidates) ? candidates.slice().sort(compareIslandCandidates) : [];
  var remaining = Math.max(0, Math.floor(Number(budgetPx) || 0));
  var docked = [];
  var overflow = [];
  var usedWidth = 0;

  for (var i = 0; i < list.length; i += 1) {
    var item = list[i];
    var placed = tryPlaceIsland(item, remaining, widthOverrides);
    if (placed) {
      docked.push(Object.assign({}, item, {
        resolvedWidth: placed.resolvedWidth,
        slotWidthPx: placed.widthPx,
      }));
      remaining -= placed.costPx;
      usedWidth += placed.costPx;
    } else {
      overflow.push(item);
    }
  }

  return {
    docked: docked,
    overflow: overflow,
    usedWidth: usedWidth,
    remainingBudget: remaining,
  };
}

export {
  PLUGIN_ISLAND_DOT_WIDTH,
  PLUGIN_ISLAND_FULL_MIN_WIDTH,
  PLUGIN_ISLAND_FULL_MAX_WIDTH,
  PLUGIN_ISLAND_GAP,
  TOPBAR_DRAG_GUARD_PX,
  computeRightIslandBudget,
  resolveIslandPreferredWidth,
  resolveIslandSlotWidth,
  allocatePluginIslands,
};
