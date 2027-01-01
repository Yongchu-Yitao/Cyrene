async function jsonOrThrow(response) {
  var data = await response.json().catch(function () { return {}; });
  if (!response.ok || (data && data.ok === false)) {
    var msg = (data && (data.error || data.detail)) || ("HTTP " + response.status);
    var err = new Error(String(msg));
    err.status = response.status;
    err.code = data && data.code ? String(data.code) : "";
    throw err;
  }
  return data || {};
}

export function listLearnedAndVisibleSkills(projectId, opts) {
  var params = new URLSearchParams();
  if (projectId) params.set("project", String(projectId));
  if (opts && opts.scope) params.set("scope", String(opts.scope));
  if (opts && opts.origin) params.set("origin", String(opts.origin));
  return fetch("/api/skills-learning/skills?" + params.toString()).then(jsonOrThrow);
}

export function fetchSkillBundle(skillId) {
  return fetch("/api/skills-learning/skills/" + encodeURIComponent(skillId)).then(jsonOrThrow);
}

export function updateSkill(skillId, payload) {
  return fetch("/api/skills-learning/skills/" + encodeURIComponent(skillId), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
  }).then(jsonOrThrow);
}

export function deleteSkill(skillId) {
  return fetch("/api/skills-learning/skills/" + encodeURIComponent(skillId), {
    method: "DELETE",
  }).then(jsonOrThrow);
}

export function listProjectChatsForSkills(projectId, limit) {
  var params = new URLSearchParams();
  if (projectId) params.set("project", String(projectId));
  if (limit) params.set("limit", String(limit));
  return fetch("/api/skills-learning/chats?" + params.toString()).then(jsonOrThrow);
}

export function listChatRoundsForSkills(chatId, includeTextOnly) {
  var params = new URLSearchParams();
  if (includeTextOnly) params.set("include_text_only", "1");
  return fetch(
    "/api/skills-learning/chats/" + encodeURIComponent(chatId) + "/rounds?" + params.toString()
  ).then(jsonOrThrow);
}

export function generateSkillDraft(payload, signal) {
  return fetch("/api/skills-learning/draft", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
    signal: signal,
  }).then(jsonOrThrow);
}

export function saveSkillDraft(payload) {
  return fetch("/api/skills-learning/save", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
  }).then(jsonOrThrow);
}

export function evaluateSkillReminder(payload, signal) {
  return fetch("/api/skills-learning/evaluate-reminder", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
    signal: signal,
  }).then(jsonOrThrow);
}
