// Pure data model, formatting, clamping, and storage helpers for viewer selections.

var VIEWER_SELECTIONS_STORAGE_PREFIX = "cyrene_wbc_viewer_selections_v1:";
var MAX_QUEUED_SELECTIONS = 20;

function clipText(value, limit) {
  var text = String(value == null ? "" : value).trim();
  if (text.length <= limit) return text;
  return text.slice(0, limit).trimEnd() + "…";
}

function fileExtension(name) {
  var clean = String(name || "").split(/[?#]/)[0].toLowerCase();
  var idx = clean.lastIndexOf(".");
  return idx >= 0 ? clean.slice(idx + 1) : "";
}

var EXT_FORMAT_MAP = {
  pdf: "pdf", docx: "docx", pptx: "pptx", html: "html", htm: "html",
  md: "markdown", markdown: "markdown", mdx: "markdown",
  png: "image", jpg: "image", jpeg: "image", webp: "image", gif: "image", svg: "image", bmp: "image", avif: "image",
};

function formatFromContentType(ct) {
  if (ct === "application/pdf") return "pdf";
  if (ct.indexOf("image/") === 0) return "image";
  if (ct.indexOf("wordprocessingml") >= 0) return "docx";
  if (ct.indexOf("presentationml") >= 0) return "pptx";
  if (ct === "text/html") return "html";
  if (ct === "text/markdown") return "markdown";
  return "";
}

export function wbcViewerFileFormat(file) {
  if (!file || typeof file !== "object") return "text";
  var explicit = String(file.format || "").trim().toLowerCase();
  if (explicit) return explicit;
  var ct = String(file.content_type || file.contentType || "").toLowerCase();
  var byCt = formatFromContentType(ct);
  if (byCt) return byCt;
  var ext = fileExtension(file.name || file.path || file.url || "");
  return EXT_FORMAT_MAP[ext] || "code";
}

function safeRelativePath(rawPath) {
  var value = String(rawPath || "").trim();
  if (!value || value.charAt(0) === "/" || /^[A-Za-z]:[\\/]/.test(value)) return "";
  return value;
}

function defaultFileName(src, relPath) {
  if (src.name) return String(src.name);
  return relPath ? String(relPath.split("/").pop() || "file") : "file";
}

function defaultSourceKind(src, relPath) {
  if (src.sourceKind) return String(src.sourceKind);
  return (src.projectId && relPath) ? "workspace" : "";
}

export function wbcBuildViewerSelectionFile(file, formatOverride) {
  var src = (file && typeof file === "object") ? file : {};
  var relPath = safeRelativePath(src.path);
  var result = {
    name: defaultFileName(src, relPath),
    format: String(formatOverride || wbcViewerFileFormat(src)),
  };
  return assignNonEmptyFields(result, [
    ["path", relPath],
    ["url", src.url ? String(src.url) : ""],
    ["attachmentId", String(src.id || src.attachmentId || "")],
    ["sourceKind", defaultSourceKind(src, relPath)],
    ["contentType", String(src.content_type || src.contentType || "")],
  ]);
}

function normalizeBbox(raw) {
  if (!raw || typeof raw !== "object") return null;
  var x = Number(raw.x), y = Number(raw.y), w = Number(raw.w), h = Number(raw.h);
  if (!isFinite(x) || !isFinite(y) || !isFinite(w) || !isFinite(h)) return null;
  return {
    x: Math.round(Math.max(0, Math.min(1, x)) * 1000000) / 1000000,
    y: Math.round(Math.max(0, Math.min(1, y)) * 1000000) / 1000000,
    w: Math.round(Math.max(0, Math.min(1, w)) * 1000000) / 1000000,
    h: Math.round(Math.max(0, Math.min(1, h)) * 1000000) / 1000000,
  };
}

function normalizeComponent(comp) {
  if (!comp || typeof comp !== "object") return null;
  var out = { kind: clipText(comp.kind || "element", 48) || "element" };
  if (comp.tag) out.tag = clipText(comp.tag, 40);
  if (comp.role) out.role = clipText(comp.role, 48);
  if (comp.label) out.label = clipText(comp.label, 240);
  if (comp.text) out.text = clipText(comp.text, 600);
  if (comp.cssSelector) out.cssSelector = clipText(comp.cssSelector, 300);
  if (comp.outerHtmlSnippet) out.outerHtmlSnippet = clipText(comp.outerHtmlSnippet, 600);
  if (Number.isInteger(comp.startLine) && comp.startLine >= 1) out.startLine = comp.startLine;
  if (Number.isInteger(comp.endLine) && comp.endLine >= 1) out.endLine = comp.endLine;
  if (Number.isInteger(comp.page) && comp.page >= 1) out.page = comp.page;
  if (Number.isInteger(comp.slide) && comp.slide >= 1) out.slide = comp.slide;
  var bbox = normalizeBbox(comp.bbox);
  if (bbox) out.bbox = bbox;
  return out;
}

function normalizeHighlightRect(raw) {
  var box = normalizeBbox(raw);
  if (!box) return null;
  var page = Number(raw.page);
  var slide = Number(raw.slide);
  if (Number.isInteger(page) && page >= 1) box.page = page;
  if (Number.isInteger(slide) && slide >= 1) box.slide = slide;
  return box;
}

function normalizeLocator(raw) {
  if (!raw || typeof raw !== "object") return {};
  var out = {};
  ["label", "heading", "cssSelector", "domPath", "viewMode"].forEach(function (key) {
    if (raw[key]) out[key] = clipText(raw[key], 240);
  });
  ["page", "slide", "startLine", "endLine", "startCol", "endCol"].forEach(function (key) {
    var num = Number(raw[key]);
    if (Number.isInteger(num) && num >= 1) out[key] = num;
  });
  if (Array.isArray(raw.pages)) {
    var pages = raw.pages.map(Number).filter(function (n) { return Number.isInteger(n) && n >= 1; });
    if (pages.length) out.pages = pages;
  }
  var bbox = normalizeBbox(raw.bbox);
  if (bbox) out.bbox = bbox;
  if (Array.isArray(raw.highlightRects)) {
    var rects = raw.highlightRects.slice(0, 64).map(normalizeHighlightRect).filter(Boolean);
    if (rects.length) out.highlightRects = rects;
  }
  if (raw.pixelRect && typeof raw.pixelRect === "object") {
    var pr = raw.pixelRect;
    if (isFinite(Number(pr.x)) && isFinite(Number(pr.y)) && isFinite(Number(pr.w)) && isFinite(Number(pr.h))) {
      out.pixelRect = {
        x: Math.max(0, Math.round(Number(pr.x))),
        y: Math.max(0, Math.round(Number(pr.y))),
        w: Math.max(0, Math.round(Number(pr.w))),
        h: Math.max(0, Math.round(Number(pr.h))),
      };
    }
  }
  return out;
}

function assignNonEmptyFields(target, entries) {
  entries.forEach(function (pair) {
    if (pair[1]) target[pair[0]] = pair[1];
  });
  return target;
}

function hasNormalizedPayload(parts) {
  return Boolean(parts.selectedText || parts.components.length || parts.visual || parts.note || Object.keys(parts.locator).length);
}

function extractSelectionParts(raw) {
  return {
    locator: normalizeLocator(raw.locator),
    selectedText: clipText(raw.selectedText, 6000),
    components: Array.isArray(raw.components) ? raw.components.slice(0, 12).map(normalizeComponent).filter(Boolean) : [],
    note: clipText(raw.note, 4000),
    visual: raw.visualAttachment && typeof raw.visualAttachment === "object" ? raw.visualAttachment : null,
  };
}

export function wbcNormalizeViewerSelection(raw) {
  if (!raw || typeof raw !== "object") return null;
  var parts = extractSelectionParts(raw);
  if (!hasNormalizedPayload(parts)) return null;
  var result = {
    id: String(raw.id || ("vsel_" + Date.now() + "_" + Math.random().toString(36).slice(2, 7))),
    kind: raw.kind === "region" ? "region" : "text",
    file: wbcBuildViewerSelectionFile(raw.file),
    locator: parts.locator,
  };
  return assignNonEmptyFields(result, [
    ["selectedText", parts.selectedText],
    ["beforeContext", clipText(raw.beforeContext, 400)],
    ["afterContext", clipText(raw.afterContext, 400)],
    ["components", parts.components.length ? parts.components : null],
    ["visualAttachment", parts.visual],
    ["note", parts.note],
  ]);
}

export function wbcViewerSelectionDedupKey(sel) {
  if (!sel || typeof sel !== "object") return "";
  var file = sel.file || {};
  var loc = sel.locator || {};
  var bboxKey = loc.bbox ? [loc.bbox.x, loc.bbox.y, loc.bbox.w, loc.bbox.h].join(",") : "";
  return [
    file.path || file.attachmentId || file.url || file.name || "",
    sel.kind || "text",
    loc.page || "",
    loc.slide || "",
    loc.startLine || "",
    loc.endLine || "",
    bboxKey,
    String(sel.selectedText || "").slice(0, 160),
  ].join("::");
}

export function wbcFormatViewerLocator(sel, translate) {
  var t = typeof translate === "function" ? translate : function (_k, fb, vars) {
    var out = String(fb || "");
    if (!vars) return out;
    return out.replace(/\{(\w+)\}/g, function (_m, key) { return vars[key] != null ? String(vars[key]) : ""; });
  };
  var loc = sel && sel.locator ? sel.locator : {};
  var parts = [];
  if (loc.slide) {
    parts.push(t("workbenchChat.viewerSelect.slideLocator", "Slide {slide}", { slide: loc.slide }));
  } else if (Array.isArray(loc.pages) && loc.pages.length > 1) {
    parts.push(t("workbenchChat.viewerSelect.pagesLocator", "Pages {start}–{end}", {
      start: loc.pages[0],
      end: loc.pages[loc.pages.length - 1],
    }));
  } else if (loc.page) {
    parts.push(t("workbenchChat.viewerSelect.pageLocator", "Page {page}", { page: loc.page }));
  } else if (loc.startLine) {
    parts.push(loc.endLine && loc.endLine !== loc.startLine
      ? ("L" + loc.startLine + "–L" + loc.endLine)
      : ("L" + loc.startLine));
  }
  if (loc.heading) parts.push(clipText(loc.heading, 42));
  if (!parts.length && loc.label) parts.push(clipText(loc.label, 48));
  return parts.join(" · ");
}

export function wbcViewerSelectionSummaryText(sel, translate) {
  var t = typeof translate === "function" ? translate : function (_k, fb) { return String(fb || ""); };
  if (!sel || typeof sel !== "object") return "";
  var selected = String(sel.selectedText || "").replace(/\s+/g, " ").trim();
  if (selected) return clipText(selected, 120);
  var components = Array.isArray(sel.components) ? sel.components : [];
  for (var i = 0; i < components.length; i += 1) {
    var text = String(components[i].text || components[i].label || "").replace(/\s+/g, " ").trim();
    if (text) return clipText(text, 120);
  }
  return sel.kind === "region"
    ? t("workbenchChat.viewerSelect.regionFallback", "Selected region")
    : t("workbenchChat.viewerSelect.selectionFallback", "Selected content");
}

export function wbcViewerSelectionVisualImages(selections) {
  var images = [];
  var list = Array.isArray(selections) ? selections : [];
  for (var i = 0; i < list.length; i += 1) {
    var visual = list[i] && list[i].visualAttachment;
    if (visual && typeof visual === "object" && (visual.id || visual.url || visual.path)) {
      images.push(visual);
    }
  }
  return images;
}

export function wbcRectsIntersect(a, b) {
  if (!a || !b) return false;
  return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
}

export function wbcClampPopoverPosition(anchorRect, boundsRect, cardWidth, cardHeight, margin) {
  var gap = typeof margin === "number" ? margin : 10;
  var pad = 12;
  var minLeft = boundsRect.left + pad;
  var maxLeft = Math.max(minLeft, boundsRect.right - cardWidth - pad);
  var desiredLeft = anchorRect.left + anchorRect.width / 2 - cardWidth / 2;
  var left = Math.round(Math.max(minLeft, Math.min(maxLeft, desiredLeft)));

  var minTop = boundsRect.top + pad;
  var maxTop = Math.max(minTop, boundsRect.bottom - cardHeight - pad);
  var belowTop = anchorRect.bottom + gap;
  var aboveTop = anchorRect.top - gap - cardHeight;
  var placement = "below";
  var top = belowTop;
  if (belowTop + cardHeight <= boundsRect.bottom - pad) {
    placement = "below";
    top = belowTop;
  } else if (aboveTop >= minTop) {
    placement = "above";
    top = aboveTop;
  } else {
    placement = belowTop <= boundsRect.bottom ? "below" : "above";
    top = Math.max(minTop, Math.min(maxTop, belowTop));
  }
  return { left: left, top: Math.round(top), placement: placement };
}

export function wbcBuildSelectionContextFromText(fullText, startOffset, endOffset, maxChars) {
  var source = String(fullText || "");
  var limit = maxChars || 260;
  var start = Math.max(0, Math.min(source.length, Number(startOffset) || 0));
  var end = Math.max(start, Math.min(source.length, Number(endOffset) || start));
  return {
    beforeContext: source.slice(Math.max(0, start - limit), start).trim(),
    afterContext: source.slice(end, Math.min(source.length, end + limit)).trim(),
  };
}

function storageKey(chatId, draftNs) {
  var ns = String(draftNs || "").trim();
  var id = String(chatId || "__draft__").trim();
  return VIEWER_SELECTIONS_STORAGE_PREFIX + (ns ? ns + ":" : "") + id;
}

export function wbcLoadViewerSelections(chatId, draftNs) {
  try {
    if (typeof localStorage === "undefined") return [];
    var raw = localStorage.getItem(storageKey(chatId, draftNs));
    if (!raw) return [];
    var parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.slice(0, MAX_QUEUED_SELECTIONS).map(wbcNormalizeViewerSelection).filter(Boolean);
  } catch (error) {
    return [];
  }
}

export function wbcSaveViewerSelections(chatId, items, draftNs) {
  try {
    if (typeof localStorage === "undefined") return;
    var key = storageKey(chatId, draftNs);
    var normalized = (Array.isArray(items) ? items : [])
      .slice(0, MAX_QUEUED_SELECTIONS)
      .map(wbcNormalizeViewerSelection)
      .filter(Boolean);
    if (!normalized.length) {
      localStorage.removeItem(key);
      return;
    }
    localStorage.setItem(key, JSON.stringify(normalized));
  } catch (error) {}
}

export { MAX_QUEUED_SELECTIONS }
