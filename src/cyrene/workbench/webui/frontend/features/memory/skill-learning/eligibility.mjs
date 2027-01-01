// Pure zero-LLM-cost local pre-filter for the chat "Save as skill" reminder.
// Passing this gate triggers a lightweight primary-model semantic check so
// one-off coding/debugging turns do not spam the UI.

var TRIVIAL_TOOLS = new Set([
  "ask_user", "send_message", "send_message_to_user", "query_round",
  "RecallMemory", "recall_memory", "ListMemories", "search_project_memory",
  "SearchSkills", "ListSkills", "SaveSkill", "InstallSkill", "UninstallSkill",
  "LoadSkill", "ReadSkillResource",
]);

var SKILL_EXECUTION_TOOLS = new Set([
  "LoadSkill", "ReadSkillResource", "SaveSkill", "InstallSkill",
]);

var FAILED_STATUSES = new Set(["error", "failed", "failure"]);

var AUTOMATED_USER_PREFIXES = [
  "this is a scheduler-initiated proactive",
  "[goal controller]",
  "[boost task",
  "[agent 消息",
];

function isFailedEntry(item) {
  return Boolean(item.failed || item.error)
    || (Number.isInteger(item.exitCode) && item.exitCode !== 0)
    || FAILED_STATUSES.has(String(item.status || "").toLowerCase());
}

function extractToolName(item) {
  var explicit = String(item.tool || item.toolName || item.name || "").trim();
  if (explicit) return explicit;
  return item.kind === "tool" ? String(item.text || "").trim() : "";
}

function collectEntryLists(msg) {
  var progress = msg.runtimeActivity && msg.runtimeActivity.progress;
  return [msg.trace, msg.toolTrace, msg.toolCalls, msg.activities, msg.items, progress].filter(Array.isArray);
}

function hasNestedToolLists(item) {
  return Array.isArray(item.trace) || Array.isArray(item.items)
    || Boolean(item.runtimeActivity && Array.isArray(item.runtimeActivity.progress));
}

function extractToolEntries(msg) {
  if (!msg || typeof msg !== "object") return [];
  var entries = [];
  var lists = collectEntryLists(msg);
  for (var i = 0; i < lists.length; i++) {
    for (var j = 0; j < lists[i].length; j++) {
      var item = lists[i][j];
      if (!item || typeof item !== "object") continue;
      var name = extractToolName(item);
      if (name) entries.push({ name: name, failed: isFailedEntry(item) });
      if (hasNestedToolLists(item)) entries = entries.concat(extractToolEntries(item));
    }
  }
  return entries;
}

export function collectTurnToolEntries(targetMsg, displayMessages) {
  if (!targetMsg || typeof targetMsg !== "object") return [];
  var direct = extractToolEntries(targetMsg);
  if (!Array.isArray(displayMessages) || !displayMessages.length) return direct;

  var idx = displayMessages.findIndex(function (m) {
    return m && String(m.id || "") === String(targetMsg.id || "");
  });
  if (idx <= 0) return direct;

  var preceding = [];
  for (var i = idx - 1; i >= 0; i--) {
    var item = displayMessages[i];
    if (!item || typeof item !== "object") continue;
    if (item.role === "user") break;
    if (item.activityGroup || item.activityCard || item.runtimeActivity) {
      preceding = extractToolEntries(item).concat(preceding);
    }
  }
  return preceding.concat(direct);
}

function isNormalCompletedAssistant(msg) {
  if (!msg || typeof msg !== "object" || msg.role !== "assistant") return false;
  var blocked = msg.status === "running" || msg.streaming || msg.error || msg.failed
    || msg.systemInitiated || msg.proactive || msg.activityGroup || msg.activityCard
    || msg.runtimeActivity || msg.notificationCard || msg.modelStatusCard;
  return !blocked;
}

function isAutomatedUserText(text) {
  var lower = String(text || "").trim().toLowerCase();
  return AUTOMATED_USER_PREFIXES.some(function (prefix) { return lower.indexOf(prefix) === 0; });
}

function collectRecentUserMessages(targetMsg, displayMessages) {
  if (!Array.isArray(displayMessages) || !displayMessages.length) return [];
  var idx = displayMessages.findIndex(function (m) {
    return m && String(m.id || "") === String(targetMsg.id || "");
  });
  var end = idx >= 0 ? idx : displayMessages.length;
  var users = [];
  for (var i = 0; i < end; i++) {
    var item = displayMessages[i];
    if (item && item.role === "user" && String(item.content || "").trim()) {
      users.push(String(item.content).trim());
    }
  }
  return users;
}

function isLatestTurnAssistant(targetMsg, displayMessages) {
  if (!Array.isArray(displayMessages) || !displayMessages.length) return true;
  for (var i = displayMessages.length - 1; i >= 0; i--) {
    var item = displayMessages[i];
    if (!item || typeof item !== "object") continue;
    if (item.role === "user") return false;
    if (isNormalCompletedAssistant(item)) {
      return String(item.id || "") === String(targetMsg.id || "");
    }
  }
  return false;
}

function summarizeQualifyingTools(entries) {
  var counts = {};
  var succeeded = 0;
  var failed = 0;
  var lastNonTrivialFailed = false;
  for (var i = 0; i < entries.length; i++) {
    var entry = entries[i];
    if (SKILL_EXECUTION_TOOLS.has(entry.name)) {
      return { blocked: true, succeeded: 0, failed: 0, distinct: 0, lastFailed: false, counts: counts };
    }
    if (TRIVIAL_TOOLS.has(entry.name)) continue;
    if (entry.failed) {
      failed += 1;
      lastNonTrivialFailed = true;
      continue;
    }
    succeeded += 1;
    lastNonTrivialFailed = false;
    counts[entry.name] = (counts[entry.name] || 0) + 1;
  }
  return {
    blocked: false,
    succeeded: succeeded,
    failed: failed,
    distinct: Object.keys(counts).length,
    lastFailed: lastNonTrivialFailed,
    counts: counts,
  };
}

function hasSubstantialReply(msg, minChars) {
  var textLen = String((msg && msg.content) || "").trim().length;
  var hasAtts = Array.isArray(msg && msg.attachments) && msg.attachments.length > 0;
  return textLen >= minChars || hasAtts;
}

function isBlockedByOpts(msg, displayMessages, opts) {
  if (!isNormalCompletedAssistant(msg)) return true;
  if (opts && (opts.running || opts.cooledDown)) return true;
  if (opts && opts.dismissedSet && opts.dismissedSet.has(String(msg.id || ""))) return true;
  return !(opts && opts.allowHistorical) && !isLatestTurnAssistant(msg, displayMessages);
}

function meetsSubstanceGate(msg, users, stats) {
  if (stats.blocked || stats.lastFailed || stats.succeeded === 0) return false;
  var total = stats.succeeded + stats.failed;
  if (total > 0 && (stats.failed / total) >= 0.5) return false;
  var multiStep = stats.succeeded >= 3 && (stats.distinct >= 2 || stats.succeeded >= 4);
  var multiTurnGuided = users.length >= 3 && stats.succeeded >= 1 && hasSubstantialReply(msg, 80);
  if (!multiStep && !multiTurnGuided) return false;
  return hasSubstantialReply(msg, 24) || stats.succeeded >= 4;
}

function passesPreFilter(msg, displayMessages, opts) {
  if (isBlockedByOpts(msg, displayMessages, opts)) return null;
  var users = collectRecentUserMessages(msg, displayMessages);
  if (users.length && isAutomatedUserText(users[users.length - 1])) return null;
  var entries = collectTurnToolEntries(msg, displayMessages);
  if (!entries.length) return null;
  var stats = summarizeQualifyingTools(entries);
  return meetsSubstanceGate(msg, users, stats) ? { users: users, stats: stats } : null;
}

export function isEligibleForSkillReminder(msg, displayMessages, opts) {
  return Boolean(passesPreFilter(msg, displayMessages, opts));
}

export function buildReminderEvalPayload(msg, displayMessages, precomputed) {
  var users = (precomputed && precomputed.users) || collectRecentUserMessages(msg, displayMessages);
  var stats = (precomputed && precomputed.stats) || summarizeQualifyingTools(collectTurnToolEntries(msg, displayMessages));
  return {
    message_id: String((msg && msg.id) || ""),
    user_messages: users.slice(-3).map(function (u) { return u.slice(0, 260); }),
    tool_counts: stats.counts,
    failed_count: stats.failed,
    assistant_preview: String((msg && msg.content) || "").trim().slice(0, 500),
  };
}

export function findLatestSkillReminderCandidate(displayMessages, opts) {
  if (!Array.isArray(displayMessages) || !displayMessages.length) return null;
  for (var i = displayMessages.length - 1; i >= 0; i--) {
    var item = displayMessages[i];
    if (!item || typeof item !== "object") continue;
    if (item.role === "user") return null;
    if (!isNormalCompletedAssistant(item)) continue;
    var match = passesPreFilter(item, displayMessages, opts);
    if (!match) return null;
    return { msg: item, payload: buildReminderEvalPayload(item, displayMessages, match) };
  }
  return null;
}
