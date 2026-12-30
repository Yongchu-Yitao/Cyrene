// Universal DOM & geometry component analyzer for all 7 Cyrene viewer formats.
import { wbcBuildSelectionContextFromText, wbcRectsIntersect } from "./viewer-selection-model.mjs"

function roundNorm(value) {
  return Math.round(Math.max(0, Math.min(1, value)) * 1000000) / 1000000;
}

function isSelfScrollableElement(el) {
  if (!el || el.nodeType !== 1) return false;
  var style = typeof window !== "undefined" && window.getComputedStyle ? window.getComputedStyle(el) : null;
  var oy = style ? style.overflowY : "";
  var ox = style ? style.overflowX : "";
  return oy === "auto" || oy === "scroll" || ox === "auto" || ox === "scroll";
}

export function wbcAnchorContentRect(el) {
  if (!el || typeof el.getBoundingClientRect !== "function") return null;
  var rect = el.getBoundingClientRect();
  if (!isSelfScrollableElement(el)) return rect;
  var sl = Number(el.scrollLeft) || 0;
  var st = Number(el.scrollTop) || 0;
  var w = Math.max(rect.width, Number(el.scrollWidth) || 0);
  var h = Math.max(rect.height, Number(el.scrollHeight) || 0);
  return { left: rect.left - sl, top: rect.top - st, right: rect.left - sl + w, bottom: rect.top - st + h, width: w, height: h };
}

function relativeBbox(innerRect, outerRect) {
  if (!innerRect || !outerRect || outerRect.width <= 0 || outerRect.height <= 0) return null;
  var left = Math.max(outerRect.left, innerRect.left);
  var top = Math.max(outerRect.top, innerRect.top);
  var right = Math.min(outerRect.right, innerRect.right);
  var bottom = Math.min(outerRect.bottom, innerRect.bottom);
  if (right <= left || bottom <= top) return null;
  return {
    x: roundNorm((left - outerRect.left) / outerRect.width),
    y: roundNorm((top - outerRect.top) / outerRect.height),
    w: roundNorm((right - left) / outerRect.width),
    h: roundNorm((bottom - top) / outerRect.height),
  };
}

function elementSegment(el) {
  var tag = String(el.tagName || "").toLowerCase();
  if (!tag) return "";
  if (el.id && /^[A-Za-z_][\w-]*$/.test(el.id)) return "#" + el.id;
  var cls = Array.prototype.slice.call(el.classList || [])
    .filter(function (c) { return c && c.indexOf("wbc-") !== 0 && c.length < 36; })
    .slice(0, 2);
  var seg = tag + (cls.length ? "." + cls.join(".") : "");
  var parent = el.parentElement;
  if (parent) {
    var same = Array.prototype.filter.call(parent.children || [], function (child) {
      return child.tagName === el.tagName;
    });
    if (same.length > 1) seg += ":nth-of-type(" + (same.indexOf(el) + 1) + ")";
  }
  return seg;
}

export function wbcCssSelectorForElement(el, root) {
  var parts = [];
  var node = el && el.nodeType === 3 ? el.parentElement : el;
  while (node && node.nodeType === 1 && node !== root && parts.length < 4) {
    var seg = elementSegment(node);
    if (seg) parts.unshift(seg);
    if (seg.charAt(0) === "#") break;
    node = node.parentElement;
  }
  return parts.join(" > ");
}

export function wbcFindNearestHeading(node, root) {
  var target = node && node.nodeType === 3 ? node.parentElement : node;
  if (!target || !root) return "";
  var headings = root.querySelectorAll("h1, h2, h3, h4, h5, h6");
  var latest = "";
  for (var i = 0; i < headings.length; i += 1) {
    var h = headings[i];
    if (h === target || h.contains(target)) return String(h.textContent || "").trim().slice(0, 120);
    if (h.compareDocumentPosition(target) & 4) {
      latest = String(h.textContent || "").trim().slice(0, 120);
    }
  }
  return latest;
}

function classifyElementKind(el) {
  var tag = String(el.tagName || "").toLowerCase();
  if (/^h[1-6]$/.test(tag)) return "heading";
  if (tag === "table" || tag === "tr" || tag === "td" || tag === "th") return "table";
  if (tag === "pre" || tag === "code") return "code_block";
  if (tag === "li") return "list_item";
  if (tag === "blockquote") return "blockquote";
  if (tag === "img" || tag === "svg" || tag === "canvas" || tag === "figure") return "figure";
  if (tag === "button" || tag === "a" || tag === "input" || tag === "select") return "control";
  if (tag === "p") return "paragraph";
  return "element";
}

function extractContextAroundRange(range, root) {
  try {
    var beforeRange = document.createRange();
    beforeRange.selectNodeContents(root);
    beforeRange.setEnd(range.startContainer, range.startOffset);
    var beforeText = String(beforeRange.toString() || "");
    var afterRange = document.createRange();
    afterRange.selectNodeContents(root);
    afterRange.setStart(range.endContainer, range.endOffset);
    var afterText = String(afterRange.toString() || "");
    return {
      beforeContext: beforeText.slice(-260).trim(),
      afterContext: afterText.slice(0, 260).trim(),
    };
  } catch (error) {
    return { beforeContext: "", afterContext: "" };
  }
}

function resolveAnchorBlock(range, root) {
  var anchor = range.commonAncestorContainer;
  var anchorEl = anchor && anchor.nodeType === 3 ? anchor.parentElement : anchor;
  if (!anchorEl) return { anchorEl: null, blockEl: null };
  var blockEl = anchorEl.closest
    ? (anchorEl.closest("h1,h2,h3,h4,h5,h6,p,li,blockquote,pre,table,tr,section,article,div") || anchorEl)
    : anchorEl;
  return { anchorEl: anchorEl, blockEl: blockEl && root.contains(blockEl) ? blockEl : null };
}

export function wbcExtractDomRangeContext(range, root) {
  if (!range || !root) return null;
  var selectedText = String(range.toString() || "").trim();
  if (!selectedText) return null;
  var ctx = extractContextAroundRange(range, root);
  var found = resolveAnchorBlock(range, root);
  var selector = found.blockEl ? wbcCssSelectorForElement(found.blockEl, root) : "";
  var components = found.blockEl ? [{
    kind: classifyElementKind(found.blockEl),
    tag: String(found.blockEl.tagName || "").toLowerCase(),
    cssSelector: selector,
    text: selectedText.slice(0, 320),
  }] : [];
  return {
    selectedText: selectedText,
    beforeContext: ctx.beforeContext,
    afterContext: ctx.afterContext,
    heading: wbcFindNearestHeading(found.anchorEl, root),
    cssSelector: selector,
    components: components,
  };
}

function groupPdfSpansIntoLines(spans, boxRect) {
  var items = [];
  for (var i = 0; i < spans.length; i += 1) {
    var span = spans[i];
    var text = String(span.textContent || "").trim();
    if (!text) continue;
    var rect = span.getBoundingClientRect();
    if (!rect.width || !rect.height || !wbcRectsIntersect(rect, boxRect)) continue;
    items.push({ text: text, rect: rect });
  }
  items.sort(function (a, b) {
    return Math.abs(a.rect.top - b.rect.top) > 5 ? (a.rect.top - b.rect.top) : (a.rect.left - b.rect.left);
  });
  var lines = [];
  items.forEach(function (item) {
    var last = lines[lines.length - 1];
    if (last && Math.abs(last.top - item.rect.top) <= Math.max(6, last.height * 0.6)) {
      last.parts.push(item.text);
      last.right = Math.max(last.right, item.rect.right);
      last.bottom = Math.max(last.bottom, item.rect.bottom);
    } else {
      lines.push({
        top: item.rect.top,
        left: item.rect.left,
        right: item.rect.right,
        bottom: item.rect.bottom,
        height: item.rect.height,
        parts: [item.text],
      });
    }
  });
  return lines;
}

export function wbcAnalyzeMarqueePdf(container, boxRect, fallbackPage) {
  var pageEls = container ? Array.prototype.slice.call(container.querySelectorAll(".page[data-page-number]")) : [];
  var hitPages = [];
  var components = [];
  var textLines = [];
  var primaryCanvas = null;
  var primaryPageRect = null;

  pageEls.forEach(function (pageEl) {
    var pageRect = pageEl.getBoundingClientRect();
    if (!wbcRectsIntersect(pageRect, boxRect)) return;
    var pageNum = Number(pageEl.getAttribute("data-page-number") || 0) || fallbackPage || 1;
    hitPages.push(pageNum);
    if (!primaryPageRect) {
      primaryPageRect = pageRect;
      primaryCanvas = pageEl.querySelector(".canvasWrapper canvas, canvas");
    }
    var spans = pageEl.querySelectorAll(".textLayer span, .textLayer div");
    var lines = groupPdfSpansIntoLines(spans, boxRect);
    lines.forEach(function (line) {
      var lineText = line.parts.join(" ").replace(/\s{2,}/g, " ").trim();
      if (!lineText) return;
      textLines.push(lineText);
      if (components.length < 10) {
        components.push({
          kind: "text_line",
          page: pageNum,
          text: lineText,
          bbox: relativeBbox(line, pageRect),
        });
      }
    });
    if (lines.length <= 2) {
      components.unshift({
        kind: "figure",
        page: pageNum,
        label: "Visual region",
        bbox: relativeBbox(boxRect, pageRect),
      });
    }
  });

  if (!hitPages.length && fallbackPage) hitPages.push(Number(fallbackPage));
  hitPages.sort(function (a, b) { return a - b; });
  var locator = {
    page: hitPages[0] || fallbackPage || 1,
    pages: hitPages,
  };
  if (primaryPageRect) locator.bbox = relativeBbox(boxRect, primaryPageRect);
  return {
    kind: "region",
    locator: locator,
    selectedText: textLines.join("\n"),
    components: components.slice(0, 12),
    cropSource: primaryCanvas,
  };
}

function findEnclosingCodeHeader(lines, startLine) {
  var pattern = /^\s*(?:export\s+)?(?:async\s+)?(?:def|class|function|const|let|var|struct|enum|impl|fn|func|interface|type)\s+([A-Za-z_][\w$]*)/;
  for (var i = Math.min(lines.length - 1, startLine - 1); i >= Math.max(0, startLine - 40); i -= 1) {
    var match = String(lines[i] || "").match(pattern);
    if (match) return String(lines[i]).trim().slice(0, 80);
  }
  return "";
}

function collectCodeMarqueeLines(container, boxRect, allLines) {
  var lineNodes = container ? Array.prototype.slice.call(container.querySelectorAll(".cm-line")) : [];
  var hitLines = [];
  if (lineNodes.length) {
    lineNodes.forEach(function (node) {
      var rect = node.getBoundingClientRect();
      if (rect.height && wbcRectsIntersect(rect, boxRect)) hitLines.push(String(node.textContent || ""));
    });
    return hitLines;
  }
  if (!container) return hitLines;
  var preRect = container.getBoundingClientRect();
  var style = window.getComputedStyle ? window.getComputedStyle(container) : null;
  var lineHeight = parseFloat(style && style.lineHeight) || 18.4;
  var scrollTop = container.scrollTop || 0;
  var startIdx = Math.max(0, Math.floor((boxRect.top - preRect.top + scrollTop) / lineHeight));
  var endIdx = Math.min(allLines.length - 1, Math.floor((boxRect.bottom - preRect.top + scrollTop) / lineHeight));
  for (var i = startIdx; i <= endIdx; i += 1) hitLines.push(allLines[i]);
  return hitLines;
}

function codeContentBbox(container, boxRect) {
  if (!container) return undefined;
  var contentEl = container.querySelector(".cm-content, .wbc-viewer-pre") || container;
  return relativeBbox(boxRect, wbcAnchorContentRect(contentEl)) || undefined;
}

export function wbcAnalyzeMarqueeCode(container, boxRect, fullText) {
  var allLines = String(fullText || "").split("\n");
  var hitLines = collectCodeMarqueeLines(container, boxRect, allLines);
  var selectedText = hitLines.join("\n").trim();
  var offset = selectedText && fullText ? fullText.indexOf(hitLines[0] || selectedText) : -1;
  var startLine = offset >= 0 ? fullText.slice(0, offset).split("\n").length : 1;
  var endLine = startLine + Math.max(0, hitLines.length - 1);
  var heading = findEnclosingCodeHeader(allLines, startLine);
  var startOffset = allLines.slice(0, Math.max(0, startLine - 1)).join("\n").length;
  var ctx = wbcBuildSelectionContextFromText(fullText, startOffset, startOffset + selectedText.length, 240);
  var label = heading || ("L" + startLine + (endLine > startLine ? "–L" + endLine : ""));
  return {
    kind: "region",
    locator: { startLine: startLine, endLine: endLine, heading: heading || undefined, bbox: codeContentBbox(container, boxRect) },
    selectedText: selectedText,
    beforeContext: ctx.beforeContext,
    afterContext: ctx.afterContext,
    components: hitLines.length ? [{ kind: "code_block", startLine: startLine, endLine: endLine, label: label, text: selectedText.slice(0, 600) }] : [],
    cropSource: null,
  };
}

function collectIntersectingBlocks(root, selector, boxRect, extraMeta) {
  var nodes = root ? Array.prototype.slice.call(root.querySelectorAll(selector)) : [];
  var hits = [];
  var rootRect = root ? root.getBoundingClientRect() : null;
  nodes.forEach(function (node) {
    var rect = node.getBoundingClientRect();
    if (!rect.width || !rect.height || !wbcRectsIntersect(rect, boxRect)) return;
    if (hits.some(function (prev) { return prev.node.contains(node); })) return;
    var text = String(node.textContent || "").trim();
    var tag = String(node.tagName || "").toLowerCase();
    if (!text && tag !== "img" && tag !== "svg" && tag !== "canvas") return;
    var comp = {
      kind: classifyElementKind(node),
      tag: tag,
      cssSelector: wbcCssSelectorForElement(node, root),
      text: text.slice(0, 500),
      bbox: relativeBbox(rect, rootRect),
    };
    if (extraMeta) Object.assign(comp, extraMeta);
    hits.push({ node: node, comp: comp, text: text });
  });
  return hits;
}

export function wbcAnalyzeMarqueeMarkdown(container, boxRect) {
  var selector = "h1,h2,h3,h4,h5,h6,p,li,blockquote,pre,table,img,[data-wbc-source]";
  var hits = collectIntersectingBlocks(container, selector, boxRect, null);
  var firstNode = hits.length ? hits[0].node : null;
  var heading = firstNode ? wbcFindNearestHeading(firstNode, container) : "";
  var selectedText = hits.map(function (h) { return h.text; }).filter(Boolean).join("\n");
  var containerRect = container ? wbcAnchorContentRect(container) : null;
  return {
    kind: "region",
    locator: {
      heading: heading || undefined,
      cssSelector: hits.length ? hits[0].comp.cssSelector : undefined,
      bbox: relativeBbox(boxRect, containerRect),
    },
    selectedText: selectedText,
    components: hits.slice(0, 12).map(function (h) { return h.comp; }),
    cropSource: firstNode && firstNode.tagName === "IMG" ? firstNode : null,
  };
}

export function wbcAnalyzeMarqueePptx(container, boxRect) {
  var slides = container ? Array.prototype.slice.call(container.querySelectorAll("[data-slide-index]")) : [];
  var hitSlide = 0;
  var slideRect = null;
  var components = [];
  var texts = [];
  var imgCandidate = null;
  slides.forEach(function (slideEl) {
    var rect = slideEl.getBoundingClientRect();
    if (!wbcRectsIntersect(rect, boxRect)) return;
    var slideNum = Number(slideEl.getAttribute("data-slide-index") || 0) + 1;
    if (!hitSlide) { hitSlide = slideNum; slideRect = rect; }
    var blocks = collectIntersectingBlocks(slideEl, "h1,h2,h3,p,li,table,tr,img,svg,span,div[style*='position']", boxRect, {
      kind: "slide_shape",
      slide: slideNum,
    });
    blocks.forEach(function (b) {
      if (!imgCandidate && (b.node.tagName === "IMG" || b.node.tagName === "CANVAS")) imgCandidate = b.node;
      if (b.text && texts.indexOf(b.text) < 0) texts.push(b.text);
      if (components.length < 12) components.push(b.comp);
    });
  });
  return {
    kind: "region",
    locator: { slide: hitSlide || 1, bbox: relativeBbox(boxRect, slideRect) },
    selectedText: texts.join("\n"),
    components: components,
    cropSource: imgCandidate,
  };
}

export function wbcAnalyzeMarqueeDocx(container, boxRect) {
  var sections = container ? Array.prototype.slice.call(container.querySelectorAll("section.cyrene-docx")) : [];
  var hitPage = 0;
  var pageRect = null;
  var components = [];
  var texts = [];
  var imgCandidate = null;
  sections.forEach(function (section, index) {
    var rect = section.getBoundingClientRect();
    if (!wbcRectsIntersect(rect, boxRect)) return;
    var pageNum = index + 1;
    if (!hitPage) { hitPage = pageNum; pageRect = rect; }
    var blocks = collectIntersectingBlocks(section, "h1,h2,h3,h4,h5,h6,p,li,table,img", boxRect, { page: pageNum });
    blocks.forEach(function (b) {
      if (!imgCandidate && b.node.tagName === "IMG") imgCandidate = b.node;
      if (b.text) texts.push(b.text);
      if (components.length < 12) components.push(b.comp);
    });
  });
  return {
    kind: "region",
    locator: { page: hitPage || 1, bbox: relativeBbox(boxRect, pageRect) },
    selectedText: texts.join("\n"),
    components: components,
    cropSource: imgCandidate,
  };
}

export function wbcAnalyzeMarqueeImage(imgEl, boxRect) {
  if (!imgEl) return { kind: "region", locator: {}, selectedText: "", components: [], cropSource: null };
  var imgRect = imgEl.getBoundingClientRect();
  var bbox = relativeBbox(boxRect, imgRect);
  var natW = Number(imgEl.naturalWidth || imgRect.width || 0);
  var natH = Number(imgEl.naturalHeight || imgRect.height || 0);
  var pixelRect = bbox && natW > 0 && natH > 0 ? {
    x: Math.round(bbox.x * natW),
    y: Math.round(bbox.y * natH),
    w: Math.max(1, Math.round(bbox.w * natW)),
    h: Math.max(1, Math.round(bbox.h * natH)),
  } : null;
  return {
    kind: "region",
    locator: { bbox: bbox || undefined, pixelRect: pixelRect || undefined },
    selectedText: "",
    components: bbox ? [{ kind: "image_region", label: "Image crop", bbox: bbox }] : [],
    cropSource: imgEl,
  };
}

function sourceDimensions(sourceEl) {
  if (!sourceEl || typeof document === "undefined") return null;
  var isImg = sourceEl.tagName === "IMG";
  if (!isImg && sourceEl.tagName !== "CANVAS") return null;
  var srcRect = sourceEl.getBoundingClientRect();
  var natW = isImg ? sourceEl.naturalWidth : sourceEl.width;
  var natH = isImg ? sourceEl.naturalHeight : sourceEl.height;
  return (srcRect.width && srcRect.height && natW && natH) ? { srcRect: srcRect, natW: natW, natH: natH } : null;
}

function computeCropMetrics(sourceEl, boxRect) {
  var dims = boxRect ? sourceDimensions(sourceEl) : null;
  if (!dims) return null;
  var r = dims.srcRect;
  var left = Math.max(r.left, boxRect.left), top = Math.max(r.top, boxRect.top);
  var right = Math.min(r.right, boxRect.right), bottom = Math.min(r.bottom, boxRect.bottom);
  if (right - left < 4 || bottom - top < 4) return null;
  var sx = Math.max(0, Math.floor(((left - r.left) / r.width) * dims.natW));
  var sy = Math.max(0, Math.floor(((top - r.top) / r.height) * dims.natH));
  var sw = Math.max(1, Math.min(dims.natW - sx, Math.ceil(((right - left) / r.width) * dims.natW)));
  var sh = Math.max(1, Math.min(dims.natH - sy, Math.ceil(((bottom - top) / r.height) * dims.natH)));
  var scale = Math.min(1, 1600 / Math.max(sw, sh));
  return { sx: sx, sy: sy, sw: sw, sh: sh, outW: Math.max(1, Math.round(sw * scale)), outH: Math.max(1, Math.round(sh * scale)) };
}

function mergeLineClientRects(rawRects) {
  var list = Array.prototype.slice.call(rawRects || [])
    .filter(function (r) { return r && r.width >= 1 && r.height >= 1; })
    .map(function (r) { return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, height: r.height }; });
  list.sort(function (a, b) {
    return Math.abs(a.top - b.top) > 4 ? (a.top - b.top) : (a.left - b.left);
  });
  var merged = [];
  list.forEach(function (r) {
    var last = merged[merged.length - 1];
    var sameLine = last && Math.abs(last.top - r.top) <= Math.max(4, Math.min(last.height, r.height) * 0.45);
    if (sameLine && r.left <= last.right + 10) {
      last.left = Math.min(last.left, r.left);
      last.top = Math.min(last.top, r.top);
      last.right = Math.max(last.right, r.right);
      last.bottom = Math.max(last.bottom, r.bottom);
      last.height = last.bottom - last.top;
    } else {
      merged.push(r);
    }
  });
  return merged;
}

function collectAnchorsForFormat(root, format) {
  if (!root) return [];
  if (format === "pdf") {
    return Array.prototype.slice.call(root.querySelectorAll(".page[data-page-number]")).map(function (el) {
      return { rect: el.getBoundingClientRect(), page: Number(el.getAttribute("data-page-number") || 0) || 1 };
    });
  }
  if (format === "docx") {
    return Array.prototype.slice.call(root.querySelectorAll("section.cyrene-docx")).map(function (el, idx) {
      return { rect: el.getBoundingClientRect(), page: idx + 1 };
    });
  }
  if (format === "pptx") {
    return Array.prototype.slice.call(root.querySelectorAll("[data-slide-index]")).map(function (el) {
      return { rect: el.getBoundingClientRect(), slide: Number(el.getAttribute("data-slide-index") || 0) + 1 };
    });
  }
  var anchorEl = format === "code" ? (root.querySelector(".cm-content, .wbc-viewer-pre") || root) : root;
  var contentRect = wbcAnchorContentRect(anchorEl);
  return contentRect ? [{ rect: contentRect }] : [];
}

export function wbcExtractClientRectsHighlights(rawRects, root, format) {
  var merged = mergeLineClientRects(rawRects);
  var anchors = collectAnchorsForFormat(root, format);
  if (!merged.length || !anchors.length) return [];
  var out = [];
  merged.forEach(function (lineRect) {
    for (var i = 0; i < anchors.length; i += 1) {
      var a = anchors[i];
      if (!wbcRectsIntersect(lineRect, a.rect)) continue;
      var box = relativeBbox(lineRect, a.rect);
      if (!box) continue;
      if (a.page) box.page = a.page;
      if (a.slide) box.slide = a.slide;
      out.push(box);
      break;
    }
  });
  return out.slice(0, 64);
}

export function wbcExtractRangeHighlightRects(range, root, format) {
  if (!range || typeof range.getClientRects !== "function" || !root) return [];
  return wbcExtractClientRectsHighlights(range.getClientRects(), root, format);
}

export function wbcCaptureRegionPngFile(sourceEl, boxRect, filename) {
  var m = computeCropMetrics(sourceEl, boxRect);
  if (!m) return Promise.resolve(null);
  var canvas = document.createElement("canvas");
  canvas.width = m.outW;
  canvas.height = m.outH;
  var ctx = canvas.getContext("2d");
  if (!ctx) return Promise.resolve(null);
  try {
    ctx.drawImage(sourceEl, m.sx, m.sy, m.sw, m.sh, 0, 0, m.outW, m.outH);
  } catch (error) {
    return Promise.resolve(null);
  }
  return new Promise(function (resolve) {
    try {
      canvas.toBlob(function (blob) {
        if (!blob) { resolve(null); return; }
        var safeName = String(filename || "selection-region.png").replace(/[^a-zA-Z0-9._-]/g, "_");
        if (!/\.png$/i.test(safeName)) safeName += ".png";
        resolve(new File([blob], safeName, { type: "image/png" }));
      }, "image/png");
    } catch (error) {
      resolve(null);
    }
  });
}
