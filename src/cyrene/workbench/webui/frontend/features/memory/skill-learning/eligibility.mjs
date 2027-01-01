// Pure zero-LLM-cost heuristic for showing a subtle "Save as skill" pill on
// completed multi-step assistant turns in the chat view.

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

function isFailedEntry(item) {
  return Boolean(item.error) || FAILED_STATUSES.has(String(item.status || "").toLowerCase());
}

function extractToolEntries(msg) {
  if (!msg || typeof msg !== "object") return [];
  var entries = [];
  var lists = [msg.trace, msg.toolTrace, msg.toolCalls, msg.activities, msg.items];
  for (var i = 0; i < lists.length; i++) {
    var list = lists[i];
    if (!Array.isArray(list)) continue;
    for (var j = 0; j < list.length; j++) {
      var item = list[j];
      if (!item || typeof item !== "object") continue;
      var name = String(item.tool || item.toolName || item.name || "").trim();
      if (name) entries.push({ name: name, failed: isFailedEntry(item) });
      if (Array.isArray(item.trace) || Array.isArray(item.items)) {
        entries = entries.concat(extractToolEntries(item));
      }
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

function isFinalNormalAssistant(msg, opts) {
  if (!msg || typeof msg !== "object" || msg.role !== "assistant") return false;
  if (opts && opts.running) return false;
  var blocked = msg.status === "running" || msg.streaming || msg.error || msg.failed
    || msg.systemInitiated || msg.proactive || msg.activityGroup || msg.activityCard || msg.runtimeActivity;
  if (blocked) return false;
  return !(opts && opts.dismissedSet && opts.dismissedSet.has(String(msg.id || "")));
}

function summarizeQualifyingTools(entries) {
  var nonTrivial = 0;
  var distinct = new Set();
  for (var i = 0; i < entries.length; i++) {
    var entry = entries[i];
    if (SKILL_EXECUTION_TOOLS.has(entry.name)) return { blocked: true, count: 0, distinct: 0 };
    if (entry.failed || TRIVIAL_TOOLS.has(entry.name)) continue;
    nonTrivial += 1;
    distinct.add(entry.name);
  }
  return { blocked: false, count: nonTrivial, distinct: distinct.size };
}

export function isEligibleForSkillReminder(msg, displayMessages, opts) {
  if (!isFinalNormalAssistant(msg, opts)) return false;
  var entries = collectTurnToolEntries(msg, displayMessages);
  if (!entries.length) return false;
  var stats = summarizeQualifyingTools(entries);
  return !stats.blocked && stats.count >= 3 && (stats.distinct >= 2 || stats.count >= 4);
}
