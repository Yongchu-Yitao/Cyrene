// Pure data normalization and positioning helpers for Cyrene's shared
// File & URL right-click context menu.

export var RESOURCE_CONTEXT_MENU_EVENT = "cyrene:resource-context-menu";

var SIMPLE_FILE_PREFIXES = [
  "/api/workbench/uploads/",
  "/api/workbench/exports/",
  "/api/workbench/files/download",
];

function firstText(values) {
  for (var i = 0; i < values.length; i += 1) {
    var text = String(values[i] == null ? "" : values[i]).trim();
    if (text) return text;
  }
  return "";
}

function basenameOf(raw) {
  var cleaned = String(raw || "").trim().replace(/[\\/]+$/, "");
  if (!cleaned) return "";
  var parts = cleaned.split(/[\\/]/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : cleaned;
}

function pathnameForOrigin(rawUrl, currentOrigin) {
  var text = String(rawUrl || "").trim();
  if (!text) return "";
  if (text.startsWith("/")) return text.split(/[?#]/)[0];
  try {
    var parsed = new URL(text);
    if (currentOrigin && parsed.origin !== currentOrigin) return "";
    return parsed.pathname || "";
  } catch (_) {
    return "";
  }
}

export function isCyreneFileUrl(rawUrl, currentOrigin) {
  var pathname = pathnameForOrigin(rawUrl, currentOrigin);
  if (!pathname) return false;
  if (pathname.startsWith("/api/projects/")) return pathname.indexOf("/files/content/") >= 0;
  if (pathname.startsWith("/api/workbench/chats/")) return pathname.indexOf("/files/") >= 0;
  if (pathname.startsWith("/api/workbench/library/items/")) return pathname.endsWith("/raw");
  return SIMPLE_FILE_PREFIXES.some(function (prefix) { return pathname.startsWith(prefix); });
}

export function isExternalWebUrl(rawUrl, currentOrigin) {
  var text = String(rawUrl || "").trim();
  if (!text || text.startsWith("#") || isCyreneFileUrl(text, currentOrigin)) return false;
  try {
    var parsed = new URL(text);
    if (parsed.protocol === "mailto:") return Boolean(parsed.pathname);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return false;
    var isInternalApi = currentOrigin && parsed.origin === currentOrigin && parsed.pathname.startsWith("/api/");
    return !isInternalApi && Boolean(parsed.host);
  } catch (_) {
    return false;
  }
}

export function inferPlatform(overridePlatform, navigatorLike) {
  var nav = navigatorLike || {};
  var raw = firstText([
    overridePlatform,
    nav.userAgentData && nav.userAgentData.platform,
    nav.platform,
    nav.userAgent,
  ]).toLowerCase();
  if (raw.indexOf("mac") >= 0 || raw === "darwin") return "darwin";
  if (raw.indexOf("win") >= 0) return "win32";
  return "linux";
}

export function revealFolderLabelSpec(platform) {
  if (platform === "darwin") {
    return { key: "fileMenu.revealInFinder", fallback: "Reveal in Finder" };
  }
  return { key: "fileMenu.revealInFolder", fallback: "Open in Folder" };
}

function asObj(value) {
  return value && typeof value === "object" ? value : {};
}

export function normalizeFileDescriptor(file, context) {
  var src = asObj(file);
  var ctx = asObj(context);
  var nested = asObj(src.file);
  var path = firstText([src.path, nested.path, ctx.path]);
  var url = firstText([src.url, nested.url, ctx.url]);
  var isDirectory = Boolean(src.isDirectory || ctx.isDirectory || src.kind === "directory" || src.type === "directory");
  var name = firstText([src.name, nested.name, ctx.name, basenameOf(path), isDirectory ? "folder" : "file"]);
  return {
    kind: "file",
    name: name,
    path: path,
    url: url,
    projectId: firstText([src.projectId, src.project_id, src.ownerProjectId, nested.projectId, nested.ownerProjectId, ctx.projectId]),
    chatId: firstText([src.chatId, src.chat_id, src.ownerSessionId, nested.chatId, nested.ownerSessionId, ctx.chatId]),
    source: firstText([src.source, nested.source, ctx.source]),
    sourceKind: firstText([src.sourceKind, nested.sourceKind, ctx.sourceKind]),
    libraryItemId: firstText([src.libraryItemId, nested.libraryItemId, ctx.libraryItemId]),
    attachmentId: firstText([src.attachmentId, nested.attachmentId, ctx.attachmentId]),
    contentType: firstText([src.content_type, src.contentType, nested.content_type]),
    isDirectory: isDirectory,
    deleted: Boolean(src.deleted || ctx.deleted || src.changeType === "deleted"),
  };
}

export function normalizeUrlDescriptor(target, context) {
  var ctx = asObj(context);
  var isString = typeof target === "string";
  var src = isString ? {} : asObj(target);
  var url = firstText([isString ? target : "", src.url, src.href, ctx.url]);
  var title = firstText([src.title, src.name, ctx.title]);
  var visibleText = firstText([src.text, ctx.text, title]);
  var sameAsUrl = visibleText.replace(/\/$/, "") === url.replace(/\/$/, "");
  return {
    kind: "url",
    url: url,
    title: title || url,
    text: visibleText && !sameAsUrl ? visibleText : "",
    chatId: firstText([src.chatId, src.ownerSessionId, src.sessionId, ctx.chatId]),
    projectId: firstText([src.projectId, src.ownerProjectId, ctx.projectId]),
    tabId: firstText([src.tabId, src.id, ctx.tabId]),
  };
}

function relativeFilePath(rawHref, resolvedHref) {
  if (rawHref.startsWith("/")) return rawHref;
  var parsed = new URL(resolvedHref);
  return parsed.pathname + parsed.search;
}

export function classifyAnchorElement(anchor, currentOrigin) {
  if (!anchor || typeof anchor.getAttribute !== "function") return null;
  if (anchor.getAttribute("data-cyrene-no-url-menu") === "true") return null;
  var rawHref = firstText([anchor.getAttribute("href")]);
  if (!rawHref || rawHref.startsWith("#")) return null;
  var resolvedHref = firstText([anchor.href, rawHref]);
  var text = String(anchor.textContent || "").trim().replace(/\s+/g, " ");
  var title = firstText([anchor.getAttribute("title"), text]);

  if (isCyreneFileUrl(rawHref, currentOrigin) || isCyreneFileUrl(resolvedHref, currentOrigin)) {
    var relUrl = relativeFilePath(rawHref, resolvedHref);
    var dlAttr = firstText([anchor.getAttribute("download")]);
    var fileName = firstText([dlAttr === "true" ? "" : dlAttr, title, basenameOf(relUrl.split("?")[0])]);
    return { kind: "file", descriptor: normalizeFileDescriptor({ url: relUrl, name: fileName }) };
  }
  if (isExternalWebUrl(resolvedHref, currentOrigin)) {
    return { kind: "url", descriptor: normalizeUrlDescriptor({ url: resolvedHref, title: title, text: text }) };
  }
  return null;
}

var DOWNLOAD_QUERY_KEYS = ["chatId", "projectId", "path", "name", "sourceKind", "libraryItemId", "attachmentId"];

export function buildFallbackDownloadUrl(descriptor) {
  if (!descriptor || descriptor.isDirectory) return "";
  var url = firstText([descriptor.url]);
  if (url) {
    if (url.indexOf("download=1") >= 0) return url;
    var sep = url.indexOf("?") >= 0 ? "&" : "?";
    var namePart = descriptor.name && url.startsWith("/api/workbench/")
      ? ("&name=" + encodeURIComponent(descriptor.name))
      : "";
    return url + sep + "download=1" + namePart;
  }
  var params = new URLSearchParams();
  DOWNLOAD_QUERY_KEYS.forEach(function (key) {
    if (descriptor[key]) params.set(key, descriptor[key]);
  });
  var query = params.toString();
  return query ? ("/api/workbench/files/download?" + query) : "";
}

export function fallbackCopyPath(descriptor) {
  if (!descriptor) return "";
  return firstText([descriptor.path, descriptor.url, descriptor.name]);
}

export function clampMenuPosition(clientX, clientY, menuWidth, menuHeight, viewportW, viewportH) {
  var margin = 8;
  var w = Math.max(120, Number(menuWidth) || 224);
  var h = Math.max(80, Number(menuHeight) || 220);
  var vw = Math.max(w + margin * 2, Number(viewportW) || 1024);
  var vh = Math.max(h + margin * 2, Number(viewportH) || 768);
  var left = Math.max(margin, Math.min(Number(clientX) || margin, vw - w - margin));
  var top = Math.max(margin, Math.min(Number(clientY) || margin, vh - h - margin));
  return { left: Math.round(left), top: Math.round(top) };
}

export function placeSubmenuPosition(triggerRect, submenuWidth, submenuHeight, viewportW, viewportH) {
  var margin = 8;
  var gap = 4;
  var w = Math.max(160, Number(submenuWidth) || 236);
  var h = Math.max(60, Number(submenuHeight) || 180);
  var vw = Math.max(w + margin * 2, Number(viewportW) || 1024);
  var vh = Math.max(h + margin * 2, Number(viewportH) || 768);
  var rect = triggerRect || { left: 8, right: 232, top: 8 };
  var rightCandidate = rect.right + gap;
  var leftCandidate = rect.left - w - gap;
  var left = rightCandidate + w + margin <= vw
    ? rightCandidate
    : (leftCandidate >= margin ? leftCandidate : Math.max(margin, vw - w - margin));
  var top = Math.max(margin, Math.min(rect.top - 6, vh - h - margin));
  return { left: Math.round(left), top: Math.round(top) };
}

var PLAIN_URL_PATTERN = /(?:https?:\/\/|www\.)[^\s<>'"`\u3000-\u303f\uff00-\uffef\u4e00-\u9fff]+/gi;
var URL_TRAILING_PUNCT = /[.,;:!?\]}>，。；：！？）》】」』、]+$/;

function trimUrlMatch(raw) {
  var value = String(raw || "").replace(URL_TRAILING_PUNCT, "");
  while (value.endsWith(")")) {
    var opens = (value.match(/\(/g) || []).length;
    var closes = (value.match(/\)/g) || []).length;
    if (closes > opens) value = value.slice(0, -1);
    else break;
  }
  return value.replace(URL_TRAILING_PUNCT, "");
}

export function normalizeDetectedUrl(rawUrl, currentOrigin) {
  var raw = trimUrlMatch(String(rawUrl || "").trim());
  if (!raw) return null;
  var candidate = /^www\./i.test(raw) ? ("https://" + raw) : raw;
  if (!isExternalWebUrl(candidate, currentOrigin)) return null;
  return { url: candidate, raw: raw };
}

export function extractUrlAtTextOffset(text, offset, currentOrigin) {
  var source = String(text || "");
  var pos = Number(offset);
  if (!source || !Number.isFinite(pos) || pos < 0) return null;
  PLAIN_URL_PATTERN.lastIndex = 0;
  var match;
  while ((match = PLAIN_URL_PATTERN.exec(source)) !== null) {
    var cleaned = trimUrlMatch(match[0]);
    if (!cleaned) continue;
    var start = match.index;
    var end = start + cleaned.length;
    if (pos < start || pos > end) continue;
    var normalized = normalizeDetectedUrl(cleaned, currentOrigin);
    if (normalized) return { url: normalized.url, raw: normalized.raw, start: start, end: end };
  }
  return null;
}

function caretTextPoint(event) {
  if (!event || typeof document === "undefined") return null;
  var x = Number(event.clientX);
  var y = Number(event.clientY);
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  if (typeof document.caretPositionFromPoint === "function") {
    var pos = document.caretPositionFromPoint(x, y);
    if (pos && pos.offsetNode && pos.offsetNode.nodeType === 3) return { node: pos.offsetNode, offset: pos.offset, x: x, y: y };
  }
  if (typeof document.caretRangeFromPoint === "function") {
    var range = document.caretRangeFromPoint(x, y);
    if (range && range.startContainer && range.startContainer.nodeType === 3) {
      return { node: range.startContainer, offset: range.startOffset, x: x, y: y };
    }
  }
  return null;
}

function textRangeHitTest(node, start, end, x, y) {
  if (typeof document === "undefined" || typeof document.createRange !== "function") return true;
  try {
    var range = document.createRange();
    range.setStart(node, start);
    range.setEnd(node, end);
    var rects = range.getClientRects();
    for (var i = 0; i < rects.length; i += 1) {
      var r = rects[i];
      if (x >= r.left - 4 && x <= r.right + 4 && y >= r.top - 4 && y <= r.bottom + 4) return true;
    }
    return false;
  } catch (_) {
    return true;
  }
}

function hasNonEmptySelection() {
  if (typeof window === "undefined" || typeof window.getSelection !== "function") return false;
  var sel = window.getSelection();
  return Boolean(sel && !sel.isCollapsed && String(sel.toString() || "").trim());
}

function detectPlainTextUrlTarget(targetEl, event, currentOrigin) {
  if (targetEl && typeof targetEl.closest === "function") {
    if (targetEl.closest("input,textarea,select,[contenteditable='true']")) return null;
    var codeEl = targetEl.closest("code");
    if (codeEl && !codeEl.closest("pre")) {
      var codeText = String(codeEl.textContent || "").trim();
      if (codeText && !/\s/.test(codeText)) {
        var codeUrl = normalizeDetectedUrl(codeText, currentOrigin);
        if (codeUrl) return { kind: "url", descriptor: normalizeUrlDescriptor({ url: codeUrl.url, title: codeUrl.url, text: codeUrl.raw }) };
      }
    }
  }
  if (hasNonEmptySelection()) return null;
  var caret = caretTextPoint(event);
  if (!caret) return null;
  var hit = extractUrlAtTextOffset(caret.node.data, caret.offset, currentOrigin);
  if (!hit || !textRangeHitTest(caret.node, hit.start, hit.end, caret.x, caret.y)) return null;
  return { kind: "url", descriptor: normalizeUrlDescriptor({ url: hit.url, title: hit.url, text: hit.raw }) };
}

export function detectContextMenuResourceTarget(event, currentOrigin) {
  var rawTarget = event && event.target;
  var targetEl = rawTarget && rawTarget.nodeType === 1 ? rawTarget : (rawTarget && rawTarget.parentElement);
  if (!targetEl || typeof targetEl.closest !== "function") return null;
  if (targetEl.closest(".wb-file-context-layer")) return null;
  var anchor = targetEl.closest("a[href]");
  if (anchor) return classifyAnchorElement(anchor, currentOrigin);
  return detectPlainTextUrlTarget(targetEl, event, currentOrigin);
}
