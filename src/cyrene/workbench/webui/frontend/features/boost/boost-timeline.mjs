/** Pure timeline helper: active Boost cards stay pinned at the bottom until finished,
 *  and completed/cancelled cards remain locked at the turn where they finished. */

function parseTimeMs(value) {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (!value) return NaN;
  var ms = Date.parse(String(value));
  return Number.isFinite(ms) ? ms : NaN;
}

function isHumanTurnStart(item) {
  return Boolean(item && item.role === "user" && !item.agentOriginated && !item.boostGroup && !item.homeSurface);
}

function isActiveGroup(group) {
  var st = String((group && group.status) || "");
  return st === "running" || st === "blocked";
}

function groupFinishedMs(group) {
  if (!group) return NaN;
  return parseTimeMs(group.delivered_at || group.ended_at || group.updated_at || group.created_at);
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
      anchorIdx: endIdx,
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

function matchByRunIdFallback(group, items, turns) {
  var runId = String((group && group.trigger_run_id) || "").trim();
  if (!runId) return null;
  var turnMatch = turns.find(function (t) { return t.runIds.has(runId); });
  if (turnMatch) return turnMatch;
  var lastMatchIdx = -1;
  for (var i = 0; i < items.length; i += 1) {
    if (itemHasRunId(items[i], runId)) lastMatchIdx = i;
  }
  if (lastMatchIdx < 0) return null;
  var nextTurn = turns.find(function (t) { return t.startIdx > lastMatchIdx; });
  return {
    anchorIdx: nextTurn ? nextTurn.startIdx - 1 : items.length - 1,
    isLatestTurn: !nextTurn,
  };
}

function placeCompletedGroup(group, items, turns, firstVisibleMs) {
  if (!items.length) return { omit: true };
  var finishedMs = groupFinishedMs(group);
  if (Number.isFinite(finishedMs)) {
    var matched = null;
    for (var j = 0; j < turns.length; j += 1) {
      var startMs = turns[j].startedAtMs;
      if (Number.isFinite(startMs) && startMs <= finishedMs) matched = turns[j];
    }
    if (matched) return matched;
    if (Number.isFinite(firstVisibleMs) && finishedMs + 2000 < firstVisibleMs) {
      return { omit: true };
    }
    if (!turns.length) {
      return { anchorIdx: items.length - 1, isLatestTurn: true };
    }
    if (turns[0].startIdx > 0) {
      return { anchorIdx: turns[0].startIdx - 1, isLatestTurn: false };
    }
    return { omit: true };
  }
  var byRun = matchByRunIdFallback(group, items, turns);
  if (byRun) return byRun;
  return turns.length ? turns[turns.length - 1] : { anchorIdx: items.length - 1, isLatestTurn: true };
}

function placeGroup(group, items, turns, firstVisibleMs) {
  if (isActiveGroup(group)) {
    return { anchorIdx: items.length ? items.length - 1 : -1, isLatestTurn: true };
  }
  return placeCompletedGroup(group, items, turns, firstVisibleMs);
}

function groupSortTimeMs(group) {
  return isActiveGroup(group) ? parseTimeMs(group && group.created_at) : groupFinishedMs(group);
}

function compareGroupsForTimeline(a, b) {
  var activeA = isActiveGroup(a) ? 1 : 0;
  var activeB = isActiveGroup(b) ? 1 : 0;
  if (activeA !== activeB) return activeA - activeB;
  var ta = groupSortTimeMs(a);
  var tb = groupSortTimeMs(b);
  if (Number.isFinite(ta) && Number.isFinite(tb) && ta !== tb) return ta - tb;
  return String((a && a.group_id) || "").localeCompare(String((b && b.group_id) || ""));
}

function sortGroupsForTimeline(groups) {
  return groups.slice().sort(compareGroupsForTimeline);
}

/**
 * Interleave Boost group cards into the chat timeline:
 * - Active groups (running / blocked) always stay pinned at the very bottom.
 * - Completed / cancelled groups lock at the end of the turn where they finished
 *   (and stay omitted while scrolled outside the currently loaded history window).
 */
export function insertBoostCardsIntoTimeline(items, groups) {
  var list = Array.isArray(items) ? items : [];
  var validGroups = Array.isArray(groups) ? groups.filter(Boolean) : [];
  if (!validGroups.length) return list;

  var turns = buildHumanTurns(list);
  var firstVisibleMs = findFirstVisibleMs(list);
  var ordered = sortGroupsForTimeline(validGroups);
  var beforeStart = [];
  var afterByIndex = new Map();

  ordered.forEach(function (group) {
    var placement = placeGroup(group, list, turns, firstVisibleMs);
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
