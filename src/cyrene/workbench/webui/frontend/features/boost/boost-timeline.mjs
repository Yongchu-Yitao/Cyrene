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
    var userMsg = items[startIdx] || {};
    return {
      turnIdx: turnIdx,
      startIdx: startIdx,
      endIdx: endIdx,
      anchorIdx: findTurnAnchorIndex(items, startIdx, endIdx),
      isLatestTurn: turnIdx === starts.length - 1,
      startedAtMs: parseTimeMs(userMsg.serverCreatedAt || userMsg.createdAt),
      runIds: runIds,
    };
  });
}

function matchGroupToTurn(group, turns) {
  var runId = String((group && group.trigger_run_id) || "").trim();
  if (runId) {
    for (var i = 0; i < turns.length; i += 1) {
      if (turns[i].runIds.has(runId)) return turns[i];
    }
  }
  var createdMs = parseTimeMs(group && group.created_at);
  if (Number.isFinite(createdMs)) {
    var matched = null;
    for (var j = 0; j < turns.length; j += 1) {
      var startMs = turns[j].startedAtMs;
      if (Number.isFinite(startMs) && startMs <= createdMs + 2000) {
        matched = turns[j];
      }
    }
    if (matched) return matched;
    if (turns.length && Number.isFinite(turns[0].startedAtMs) && createdMs + 2000 < turns[0].startedAtMs) {
      return { anchorIdx: -1, isLatestTurn: false };
    }
  }
  return turns.length ? turns[turns.length - 1] : null;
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
 * If a newer human message exists after that turn, the card stays strictly above it
 * and is marked `isHistorical: true`.
 */
export function insertBoostCardsIntoTimeline(items, groups) {
  var list = Array.isArray(items) ? items : [];
  var validGroups = Array.isArray(groups) ? groups.filter(Boolean) : [];
  if (!validGroups.length) return list;

  var turns = buildHumanTurns(list);
  var ordered = sortGroupsChronologically(validGroups);
  var beforeStart = [];
  var afterByIndex = new Map();

  ordered.forEach(function (group) {
    var turn = matchGroupToTurn(group, turns);
    var cardItem = {
      id: "boost-group:" + String(group.group_id || ""),
      boostGroup: group,
      isHistorical: Boolean(turn && !turn.isLatestTurn),
    };
    if (!turn) {
      var fallbackIdx = list.length - 1;
      if (fallbackIdx < 0) beforeStart.push(cardItem);
      else {
        var bucket = afterByIndex.get(fallbackIdx) || [];
        bucket.push(cardItem);
        afterByIndex.set(fallbackIdx, bucket);
      }
      return;
    }
    if (turn.anchorIdx < 0) {
      beforeStart.push(cardItem);
      return;
    }
    var slot = afterByIndex.get(turn.anchorIdx) || [];
    slot.push(cardItem);
    afterByIndex.set(turn.anchorIdx, slot);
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
