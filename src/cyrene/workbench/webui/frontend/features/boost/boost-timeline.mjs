/** Pure turn-anchoring helper: places each Boost task-group card at the bottom of its own turn. */

function parseTimeMs(value) {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (!value) return NaN;
  var ms = Date.parse(String(value));
  return Number.isFinite(ms) ? ms : NaN;
}

function isHumanTurnStart(item) {
  return Boolean(item && item.role === "user" && !item.agentOriginated && !item.boostGroup && !item.homeSurface);
}

function collectRunIds(item, targetSet) {
  if (!item || typeof item !== "object") return;
  if (item.runId) targetSet.add(String(item.runId));
  if (item.activityGroup && Array.isArray(item.activities)) {
    item.activities.forEach(function (act) {
      if (act && act.runId) targetSet.add(String(act.runId));
    });
  }
}

function itemHasRunId(item, runId) {
  if (!item || !runId) return false;
  if (String(item.runId || "") === runId) return true;
  if (item.activityGroup && Array.isArray(item.activities)) {
    return item.activities.some(function (act) { return act && String(act.runId || "") === runId; });
  }
  return false;
}

function itemTimeMs(item) {
  if (!item || typeof item !== "object") return NaN;
  var direct = parseTimeMs(item.serverCreatedAt || item.createdAt);
  if (Number.isFinite(direct)) return direct;
  if (item.activityGroup && Array.isArray(item.activities) && item.activities.length) {
    return parseTimeMs(item.activities[0].serverCreatedAt || item.activities[0].createdAt);
  }
  return NaN;
}

function findTurnAnchorIndex(items, startIdx, endIdx) {
  var idx = endIdx;
  while (idx > startIdx && items[idx] && items[idx].runtimeContinuation) {
    idx -= 1;
  }
  return idx;
}

function buildHumanTurns(items) {
  var starts = [];
  for (var i = 0; i < items.length; i += 1) {
    if (isHumanTurnStart(items[i])) starts.push(i);
  }
  return starts.map(function (startIdx, turnIdx) {
    var endIdx = turnIdx + 1 < starts.length ? starts[turnIdx + 1] - 1 : items.length - 1;
    var runIds = new Set();
    for (var j = startIdx; j <= endIdx; j += 1) {
      collectRunIds(items[j], runIds);
    }
    return {
      turnIdx: turnIdx,
      startIdx: startIdx,
      endIdx: endIdx,
      anchorIdx: findTurnAnchorIndex(items, startIdx, endIdx),
      isLatestTurn: turnIdx === starts.length - 1,
      startedAtMs: itemTimeMs(items[startIdx]),
      runIds: runIds,
    };
  });
}

function findFirstVisibleMs(items) {
  for (var i = 0; i < items.length; i += 1) {
    var ms = itemTimeMs(items[i]);
    if (Number.isFinite(ms)) return ms;
  }
  return NaN;
}

function matchByRunIdInItems(items, turns, runId) {
  var lastMatchIdx = -1;
  for (var i = 0; i < items.length; i += 1) {
    if (itemHasRunId(items[i], runId)) lastMatchIdx = i;
  }
  if (lastMatchIdx < 0) return null;
  var nextTurn = turns.find(function (t) { return t.startIdx > lastMatchIdx; });
  var endIdx = nextTurn ? nextTurn.startIdx - 1 : items.length - 1;
  return {
    anchorIdx: findTurnAnchorIndex(items, 0, endIdx),
    isLatestTurn: !nextTurn,
  };
}

function isActiveGroup(group) {
  var st = String((group && group.status) || "");
  return st === "running" || st === "blocked";
}

function placePreWindowActiveGroup(items, turns) {
  if (!items.length) return { anchorIdx: -1, isLatestTurn: true };
  if (!turns.length) {
    return { anchorIdx: findTurnAnchorIndex(items, 0, items.length - 1), isLatestTurn: true };
  }
  if (turns[0].startIdx > 0) {
    return { anchorIdx: findTurnAnchorIndex(items, 0, turns[0].startIdx - 1), isLatestTurn: false };
  }
  return { anchorIdx: -1, isLatestTurn: false };
}

function matchByTimestamp(group, items, turns, firstVisibleMs) {
  var createdMs = parseTimeMs(group && group.created_at);
  if (!Number.isFinite(createdMs)) return null;
  var matched = null;
  for (var j = 0; j < turns.length; j += 1) {
    var startMs = turns[j].startedAtMs;
    if (Number.isFinite(startMs) && startMs <= createdMs + 2000) matched = turns[j];
  }
  if (matched) return matched;
  if (Number.isFinite(firstVisibleMs) && createdMs + 2000 < firstVisibleMs) {
    return isActiveGroup(group) ? placePreWindowActiveGroup(items, turns) : { omit: true };
  }
  return null;
}

function matchGroupToTurn(group, items, turns, firstVisibleMs) {
  var runId = String((group && group.trigger_run_id) || "").trim();
  if (runId) {
    var turnMatch = turns.find(function (t) { return t.runIds.has(runId); });
    if (turnMatch) return turnMatch;
    var itemMatch = matchByRunIdInItems(items, turns, runId);
    if (itemMatch) return itemMatch;
  }
  var timeMatch = matchByTimestamp(group, items, turns, firstVisibleMs);
  if (timeMatch) return timeMatch;
  if (turns.length) return turns[turns.length - 1];
  if (items.length) return { anchorIdx: findTurnAnchorIndex(items, 0, items.length - 1), isLatestTurn: true };
  return isActiveGroup(group) ? { anchorIdx: -1, isLatestTurn: true } : { omit: true };
}

function sortGroupsChronologically(groups) {
  return groups.slice().sort(function (a, b) {
    var ta = parseTimeMs(a && a.created_at);
    var tb = parseTimeMs(b && b.created_at);
    if (Number.isFinite(ta) && Number.isFinite(tb) && ta !== tb) return ta - tb;
    return String((a && a.group_id) || "").localeCompare(String((b && b.group_id) || ""));
  });
}

/**
 * Interleave Boost group cards at the bottom of each group's originating human turn.
 * Cards belonging to older turns outside the currently loaded history window are omitted
 * until those older turns are scrolled into view.
 */
export function insertBoostCardsIntoTimeline(items, groups) {
  var list = Array.isArray(items) ? items : [];
  var validGroups = Array.isArray(groups) ? groups.filter(Boolean) : [];
  if (!validGroups.length) return list;

  var turns = buildHumanTurns(list);
  var firstVisibleMs = findFirstVisibleMs(list);
  var ordered = sortGroupsChronologically(validGroups);
  var beforeStart = [];
  var afterByIndex = new Map();

  ordered.forEach(function (group) {
    var placement = matchGroupToTurn(group, list, turns, firstVisibleMs);
    if (!placement || placement.omit) return;
    var cardItem = {
      id: "boost-group:" + String(group.group_id || ""),
      boostGroup: group,
      isHistorical: !placement.isLatestTurn,
    };
    if (placement.anchorIdx < 0) {
      beforeStart.push(cardItem);
      return;
    }
    var slot = afterByIndex.get(placement.anchorIdx) || [];
    slot.push(cardItem);
    afterByIndex.set(placement.anchorIdx, slot);
  });

  var out = beforeStart.slice();
  for (var idx = 0; idx < list.length; idx += 1) {
    out.push(list[idx]);
    var attached = afterByIndex.get(idx);
    if (attached) {
      for (var k = 0; k < attached.length; k += 1) out.push(attached[k]);
    }
  }
  return out;
}
