// File identity, citation and presentation helpers for the Tab Center.

var TC_RECENT_WINDOW_MS = 7 * 24 * 60 * 60 * 1000;

function tcTimestamp(value) {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  return Date.parse(String(value || "")) || 0;
}

function tcIsRecentUrgent(item, now) {
  if (item && item.activity && item.activity.isLive) return true;
  var ts = tcTimestamp(item && item.updatedAt);
  if (!ts) return false;
  var current = typeof now === "number" && Number.isFinite(now) ? now : Date.now();
  return current - ts <= TC_RECENT_WINDOW_MS;
}

function tcNormalizePath(value) {
  return String(value || "").trim().replace(/\\/g, "/");
}

function tcFileBasename(file) {
  if (!file || typeof file !== "object") return "";
  var explicit = String(file.name || file.filename || "").trim();
  if (explicit) return explicit;
  var path = tcNormalizePath(file.path || "");
  if (path) return path.split("/").pop() || path;
  var url = String(file.url || "").trim();
  if (url) {
    var clean = url.split("?")[0].split("#")[0];
    var part = clean.split("/").pop() || "";
    try { return decodeURIComponent(part); } catch (e) { return part; }
  }
  return "";
}

export function tabCenterFileExtension(file) {
  var name = tcFileBasename(file);
  var dot = name.lastIndexOf(".");
  if (dot > 0 && dot < name.length - 1) {
    var ext = name.slice(dot + 1).replace(/[^a-zA-Z0-9]/g, "").toUpperCase();
    if (ext) return ext.slice(0, 4);
  }
  var mime = String(file && (file.mimeType || file.mime || file.type) || "").toLowerCase();
  if (mime.indexOf("pdf") >= 0) return "PDF";
  if (mime.indexOf("image/") === 0) return "IMG";
  if (mime.indexOf("json") >= 0) return "JSON";
  if (mime.indexOf("html") >= 0) return "HTML";
  if (mime.indexOf("markdown") >= 0) return "MD";
  return "FILE";
}

export function tabCenterFileTone(ext) {
  var code = String(ext || "").toUpperCase();
  if (["MD", "TXT", "RTF", "CSV", "TSV"].indexOf(code) >= 0) return "cyan";
  if (["PDF", "PPT", "PPTX"].indexOf(code) >= 0) return "red";
  if (["PNG", "JPG", "JPEG", "WEBP", "GIF", "SVG", "IMG"].indexOf(code) >= 0) return "green";
  if (["JSON", "YAML", "YML", "TOML", "HTML", "XML", "XLS", "XLSX"].indexOf(code) >= 0) return "amber";
  if (["CSS", "SCSS", "LESS", "SH", "ZSH", "SQL"].indexOf(code) >= 0) return "purple";
  if (["JS", "JSX", "TS", "TSX", "MJS", "PY", "GO", "RS", "JAVA", "C", "CPP", "H"].indexOf(code) >= 0) return "accent";
  return "neutral";
}

function tcUrgentRank(item) {
  var phase = String(item && item.activity && item.activity.phase || "idle");
  if (phase === "attention") return 0;
  if (phase === "running") return 1;
  return 2;
}

export function tabCenterSessionBuckets(items, now) {
  var urgent = [];
  var failed = [];
  var regular = [];
  var current = typeof now === "number" && Number.isFinite(now) ? now : Date.now();
  var list = Array.isArray(items) ? items.slice() : [];
  list.sort(function (left, right) {
    var timeDiff = tcTimestamp(right && right.updatedAt) - tcTimestamp(left && left.updatedAt);
    return timeDiff || String(left && left.title || "").localeCompare(String(right && right.title || ""));
  });
  list.forEach(function (item) {
    var phase = String(item && item.activity && item.activity.phase || "idle");
    if ((phase === "attention" || phase === "running" || phase === "planning") && tcIsRecentUrgent(item, current)) {
      urgent.push(item);
    } else if (phase === "failed") {
      failed.push(item);
    } else {
      regular.push(item);
    }
  });
  urgent.sort(function (left, right) {
    var rankDiff = tcUrgentRank(left) - tcUrgentRank(right);
    if (rankDiff) return rankDiff;
    return tcTimestamp(right && right.updatedAt) - tcTimestamp(left && left.updatedAt);
  });
  regular.sort(function (left, right) {
    var pinDiff = (right && right.pinned ? 1 : 0) - (left && left.pinned ? 1 : 0);
    if (pinDiff) return pinDiff;
    return tcTimestamp(right && right.updatedAt) - tcTimestamp(left && left.updatedAt);
  });
  return { urgent: urgent, failed: failed, regular: regular };
}

export function filterTabCenterSessions(items, filter, now) {
  var list = Array.isArray(items) ? items : [];
  var current = typeof now === "number" && Number.isFinite(now) ? now : Date.now();
  if (filter === "active") {
    return list.filter(function (item) {
      var phase = String(item && item.activity && item.activity.phase || "idle");
      return (phase === "running" || phase === "planning" || phase === "attention") && tcIsRecentUrgent(item, current);
    });
  }
  if (filter === "pinned") {
    return list.filter(function (item) { return !!(item && item.pinned); });
  }
  if (filter === "failed") {
    return list.filter(function (item) {
      return String(item && item.activity && item.activity.phase || "idle") === "failed";
    });
  }
  return list;
}

function tcIsCurrentRelated(ownerChatId, ownerProjectId, activeChatId, activeProjectId) {
  var chat = String(activeChatId || "");
  var project = String(activeProjectId || "");
  if (chat && String(ownerChatId || "") === chat) return true;
  if (project && String(ownerProjectId || "") === project) return true;
  return false;
}

function tcChatFileUrl(chatId, path) {
  var encoded = tcNormalizePath(path).split("/").filter(Boolean).map(encodeURIComponent).join("/");
  return "/api/workbench/chats/" + encodeURIComponent(String(chatId || "")) + "/files/" + encoded;
}

function tcRawFileUrl(rawFile, chatId, path) {
  var url = String(rawFile.url || "").trim();
  if (url) return url;
  return path && chatId ? tcChatFileUrl(chatId, path) : "";
}

function tcWorkspace(meta) {
  var owner = meta.ownerSession || {};
  var source = owner.source || {};
  var workspace = meta.workspaceOverride;
  if (workspace === undefined) workspace = owner.workspaceOverride || source.workspaceOverride;
  return tcNormalizePath(workspace).replace(/(.)\/+$/, "$1");
}

function tcRelativePath(path) {
  return Boolean(path && !/^(?:[a-z]:\/|\/)/i.test(path));
}

function tcDedupeKey(rawFile, meta, path, url, name) {
  var scope = String(meta.projectId || meta.ownerChatId || "global");
  var core = path || url || String(rawFile.id || "") || name.toLowerCase();
  return JSON.stringify([scope, tcRelativePath(path) ? tcWorkspace(meta) : "", core]);
}

// The composer treats a path as an already uploaded local file. Resolve
// workspace references against their source before writing a target draft.
export function tabCenterAttachmentSource(entry) {
  if (!tcRelativePath(tcNormalizePath(entry.file.path))) return entry.file;
  var source = { ...entry.file };
  delete source.path;
  return source;
}

export async function tabCenterCitationFile(entry, fetchFile, uploadFiles) {
  var file = tabCenterAttachmentSource(entry);
  if (file.path) return file;
  if (!file.url) throw new Error("Missing source file URL");
  var response = await fetchFile(file.url);
  if (!response.ok) throw new Error("HTTP " + response.status);
  var blob = await response.blob();
  var uploaded = await uploadFiles([new File([blob], entry.name, { type: file.content_type || blob.type })]);
  if (!uploaded || !uploaded[0] || !uploaded[0].path) throw new Error("Missing uploaded file");
  return uploaded[0];
}

function tcNormalizedFileObject(rawFile, name, url, path) {
  var file = Object.assign({}, rawFile, { name: name });
  if (url && !file.url) file.url = url;
  if (path && !file.path) file.path = path;
  return file;
}

function tcEntryUpdatedAt(rawFile, meta) {
  return String(rawFile.updatedAt || rawFile.createdAt || meta.updatedAt || "");
}

function tcBuildFileEntry(rawFile, meta) {
  if (!rawFile || typeof rawFile !== "object") return null;
  var name = tcFileBasename(rawFile);
  if (!name) return null;
  var path = tcNormalizePath(rawFile.path);
  var chatId = String(meta.ownerChatId || "");
  var url = tcRawFileUrl(rawFile, chatId, path);
  var file = tcNormalizedFileObject(rawFile, name, url, path);
  var ext = tabCenterFileExtension(file);
  var activeChat = String(meta.activeChatId || "");
  return {
    key: tcDedupeKey(rawFile, meta, path, url, name),
    name: name,
    path: path,
    ext: ext,
    tone: tabCenterFileTone(ext),
    role: meta.role || "output",
    file: file,
    ownerSession: meta.ownerSession || null,
    ownerChatId: chatId,
    ownerProjectId: String(meta.projectId || ""),
    sessionTitle: String(meta.sessionTitle || ""),
    updatedAt: tcEntryUpdatedAt(rawFile, meta),
    isCurrentChat: Boolean(activeChat && chatId === activeChat),
    isCurrentRelated: tcIsCurrentRelated(chatId, meta.projectId, activeChat, meta.activeProjectId),
    sourceKind: meta.sourceKind || "chat",
    sessionTab: meta.sessionTab || null,
    pinnedResource: meta.pinnedResource || null,
  };
}

export function normalizeTabCenterChatFiles(ownerSession, chatPayload, activeChatId, activeProjectId) {
  if (!ownerSession || !chatPayload) return [];
  var entries = [];
  var chatId = String(ownerSession.id || chatPayload.id || "");
  var projectId = String(ownerSession.projectId || "");
  var baseMeta = {
    ownerSession: ownerSession,
    ownerChatId: chatId,
    projectId: projectId,
    workspaceOverride: chatPayload.workspaceOverride,
    sessionTitle: String(ownerSession.title || ""),
    updatedAt: String(ownerSession.updatedAt || ""),
    activeChatId: activeChatId,
    activeProjectId: activeProjectId,
    sourceKind: "chat",
  };
  var messages = Array.isArray(chatPayload.messages) ? chatPayload.messages : [];
  messages.forEach(function (message) {
    var role = message && message.role === "assistant" ? "output" : "attachment";
    var attachments = Array.isArray(message && message.attachments) ? message.attachments : [];
    attachments.forEach(function (att) {
      var entry = tcBuildFileEntry(att, Object.assign({}, baseMeta, { role: role }));
      if (entry) entries.push(entry);
    });
  });
  var generated = Array.isArray(chatPayload.files) ? chatPayload.files : [];
  generated.forEach(function (file) {
    var entry = tcBuildFileEntry(file, Object.assign({}, baseMeta, { role: "output" }));
    if (entry) entries.push(entry);
  });
  return entries;
}

export function selectRecentChatSessionsForFiles(sessions, activeChatId, activeProjectId, limit) {
  var maxCount = Math.max(1, Number(limit) || 6);
  var chats = (Array.isArray(sessions) ? sessions : []).filter(function (item) {
    return item && item.kind === "chat" && item.id;
  });
  var chosen = [];
  var seen = {};
  function pushItem(item) {
    if (!item || seen[item.id] || chosen.length >= maxCount) return;
    seen[item.id] = true;
    chosen.push(item);
  }
  var activeId = String(activeChatId || "");
  if (activeId) {
    pushItem(chats.find(function (item) { return String(item.id) === activeId; }));
  }
  var byRecent = chats.slice().sort(function (left, right) {
    return tcTimestamp(right.updatedAt) - tcTimestamp(left.updatedAt);
  });
  byRecent.filter(function (item) {
    var phase = String(item.activity && item.activity.phase || "");
    return phase === "running" || phase === "attention";
  }).forEach(pushItem);
  var projectId = String(activeProjectId || "");
  if (projectId) {
    byRecent.filter(function (item) { return String(item.projectId || "") === projectId; }).forEach(pushItem);
  }
  byRecent.forEach(pushItem);
  return chosen;
}

function tcRolePriority(role) {
  if (role === "open") return 3;
  if (role === "output") return 2;
  return 1;
}

export function mergeTabCenterFiles(lists) {
  var byKey = new Map();
  (Array.isArray(lists) ? lists : []).forEach(function (list) {
    (Array.isArray(list) ? list : []).forEach(function (entry) {
      if (!entry || !entry.key) return;
      var existing = byKey.get(entry.key);
      if (!existing) {
        byKey.set(entry.key, entry);
        return;
      }
      var preference = Number(entry.isCurrentChat) - Number(existing.isCurrentChat)
        || tcRolePriority(entry.role) - tcRolePriority(existing.role)
        || tcTimestamp(entry.updatedAt) - tcTimestamp(existing.updatedAt);
      if (preference > 0) byKey.set(entry.key, entry);
    });
  });
  return Array.from(byKey.values()).sort(function (left, right) {
    var chatDiff = (right.isCurrentChat ? 1 : 0) - (left.isCurrentChat ? 1 : 0);
    if (chatDiff) return chatDiff;
    var relDiff = (right.isCurrentRelated ? 1 : 0) - (left.isCurrentRelated ? 1 : 0);
    if (relDiff) return relDiff;
    var timeDiff = tcTimestamp(right.updatedAt) - tcTimestamp(left.updatedAt);
    return timeDiff || left.name.localeCompare(right.name);
  });
}

export function collectImmediateTabCenterFiles(sessions, pinnedResources, activeChatId, activeProjectId, peekChatIndex) {
  var openFiles = [];
  var sessionById = {};
  var items = Array.isArray(sessions) ? sessions : [];
  items.forEach(function (item) {
    if (item && item.kind === "chat") sessionById[String(item.id)] = item;
  });
  function workspaceFor(id) {
    var cached = id && peekChatIndex && peekChatIndex(id);
    return cached ? cached.workspaceOverride : undefined;
  }
  items.forEach(function (item) {
    if (!item || item.kind !== "file") return;
    var owner = sessionById[String(item.ownerChatId || "")] || null;
    var payload = item.payload && typeof item.payload === "object" ? item.payload : { name: item.title };
    var entry = tcBuildFileEntry(payload, {
      ownerSession: owner,
      ownerChatId: String(item.ownerChatId || ""),
      workspaceOverride: workspaceFor(item.ownerChatId),
      projectId: String(item.projectId || ""),
      sessionTitle: String(owner && owner.title || item.projectName || ""),
      updatedAt: String(item.updatedAt || ""),
      activeChatId: activeChatId,
      activeProjectId: activeProjectId,
      role: "open",
      sourceKind: "file-tab",
      sessionTab: item,
    });
    if (entry) openFiles.push(entry);
  });
  var pinnedFiles = (Array.isArray(pinnedResources) ? pinnedResources : []).filter(function (res) {
    return res && res.kind === "file";
  }).map(function (res) {
    var owner = sessionById[String(res.ownerSessionId || "")] || null;
    var fileObj = res.file && Object.keys(res.file).length ? res.file : res;
    // Public pins omit private paths but preserve the original chat URL.
    var chatPrefix = tcChatFileUrl(res.ownerSessionId, "");
    if (!fileObj.path && String(fileObj.url || "").startsWith(chatPrefix)) {
      try { fileObj = { ...fileObj, path: decodeURIComponent(fileObj.url.slice(chatPrefix.length)) }; } catch (_error) {}
    }
    return tcBuildFileEntry(fileObj, {
      ownerSession: owner,
      ownerChatId: String(res.ownerSessionId || ""),
      workspaceOverride: workspaceFor(res.ownerSessionId),
      projectId: String(res.ownerProjectId || ""),
      sessionTitle: String(owner && owner.title || res.ownerProjectName || ""),
      updatedAt: String(res.updatedAt || (owner && owner.updatedAt) || ""),
      activeChatId: activeChatId,
      activeProjectId: activeProjectId,
      role: "output",
      sourceKind: "pinned",
      pinnedResource: res,
    });
  }).filter(Boolean);
  var cachedLists = [];
  if (typeof peekChatIndex === "function") {
    selectRecentChatSessionsForFiles(sessions, activeChatId, activeProjectId, 6).forEach(function (session) {
      var cached = peekChatIndex(session.id);
      if (cached) cachedLists.push(normalizeTabCenterChatFiles(session, cached, activeChatId, activeProjectId));
    });
  }
  return mergeTabCenterFiles([openFiles, pinnedFiles].concat(cachedLists));
}

export function formatTabCenterRelativeTime(value, now, t) {
  var ts = tcTimestamp(value);
  if (!ts) return "";
  var diffMin = Math.max(0, Math.floor(((now || Date.now()) - ts) / 60000));
  if (diffMin < 1) return t("workbench.tabCenter.justNow", "Just now");
  if (diffMin < 60) return t("workbench.tabCenter.minutesAgo", { count: diffMin }, "{count}m ago");
  var diffHours = Math.floor(diffMin / 60);
  if (diffHours < 24) return t("workbench.tabCenter.hoursAgo", { count: diffHours }, "{count}h ago");
  var diffDays = Math.floor(diffHours / 24);
  if (diffDays === 1) return t("workbench.tabCenter.yesterday", "Yesterday");
  if (diffDays < 30) return t("workbench.tabCenter.daysAgo", { count: diffDays }, "{count}d ago");
  var date = new Date(ts);
  return String(date.getMonth() + 1) + "/" + String(date.getDate());
}
