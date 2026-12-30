import { useWbcEffect, useWbcMemo, useWbcRef, useWbcState } from "../../workbench-chat.jsx"
import { protectMarkdownResize } from "./transcript-resize.mjs"
import { wbcSelectionTextRect } from "../side-chat/side-chat-selection.jsx"
import { wbcAnalyzeMarqueeCode, wbcAnalyzeMarqueeDocx, wbcAnalyzeMarqueeImage, wbcAnalyzeMarqueeMarkdown, wbcAnalyzeMarqueePdf, wbcAnalyzeMarqueePptx, wbcExtractClientRectsHighlights, wbcExtractDomRangeContext, wbcExtractRangeHighlightRects } from "./viewer-component-analyzer.mjs"
import { wbcBuildSelectionContextFromText, wbcBuildViewerSelectionFile } from "./viewer-selection-model.mjs"
import { useViewerSelectionController } from "./viewer-selection-controller.jsx"

function isElementVisible(el) {
  if (!el) return false;
  if (typeof el.getBoundingClientRect !== "function") return true;
  var rect = el.getBoundingClientRect();
  return rect.width > 0 && rect.height > 0;
}

function findEnclosingViewerPage(stageRef) {
  var node = stageRef && stageRef.current;
  if (node && typeof node.closest === "function") {
    var ownPage = node.closest(".wbc-page");
    if (ownPage) return ownPage;
  }
  if (typeof document === "undefined") return null;
  var pages = Array.prototype.slice.call(document.querySelectorAll(".wbc-page[data-active-chat-id]"));
  return pages.find(isElementVisible) || pages[0] || null;
}

function collectVisibleComposers(page) {
  var scope = page || (typeof document !== "undefined" ? document : null);
  if (!scope || typeof scope.querySelectorAll !== "function") return [];
  var nodes = Array.prototype.slice.call(scope.querySelectorAll(".wbc-composer[data-composer-chat-id]"));
  var primary = [];
  var secondary = [];
  nodes.forEach(function (el) {
    if (el.classList && el.classList.contains("wbc-viewer-inline-edit")) return;
    if (!isElementVisible(el)) return;
    var entry = {
      chatId: String(el.getAttribute("data-composer-chat-id") || ""),
      draftNs: String(el.getAttribute("data-composer-draft-ns") || ""),
      el: el,
    };
    if (typeof el.closest === "function" && el.closest(".wbc-side-chat-pane")) secondary.push(entry);
    else primary.push(entry);
  });
  return primary.length ? primary : secondary;
}

function sanitizeOwnerChatId(ownerChatId) {
  var raw = String(ownerChatId || "").trim();
  return raw && raw.indexOf("project:") !== 0 ? raw : "";
}

function wbcResolveViewerTargetComposer(ownerChatId, stageRef) {
  var cleanOwner = sanitizeOwnerChatId(ownerChatId);
  var page = findEnclosingViewerPage(stageRef);
  var pageActiveId = String((page && page.getAttribute("data-active-chat-id")) || "");
  var visible = collectVisibleComposers(page);
  if (visible.length) {
    var byOwner = cleanOwner ? visible.find(function (c) { return c.chatId === cleanOwner; }) : null;
    if (byOwner) return byOwner;
    var byActive = visible.find(function (c) { return c.chatId === pageActiveId; });
    if (byActive) return byActive;
    return visible[0];
  }
  return { chatId: cleanOwner || pageActiveId || "", draftNs: "", el: null };
}

function wbcResolveViewerChatId(ownerChatId, stageRef) {
  return wbcResolveViewerTargetComposer(ownerChatId, stageRef).chatId;
}

function wbcWithRevisionQuery(url, revision) {
  if (!url || !revision) return url;
  if (String(url).indexOf("blob:") === 0 || String(url).indexOf("data:") === 0) return url;
  var sep = String(url).indexOf("?") >= 0 ? "&" : "?";
  return String(url) + sep + "_vrev=" + encodeURIComponent(String(revision));
}

function matchesFileEvent(file, detail) {
  if (!file || !detail) return false;
  var detailPath = String(detail.path || "").replace(/\\/g, "/").replace(/^\/+/, "");
  var filePath = String(file.path || "").replace(/\\/g, "/").replace(/^\/+/, "");
  if (detailPath && filePath) {
    if (detail.projectId && file.projectId && String(detail.projectId) !== String(file.projectId)) return false;
    return detailPath === filePath;
  }
  if (detail.url && file.url && String(detail.url) === String(file.url)) return true;
  if (detail.attachmentId && file.id && String(detail.attachmentId) === String(file.id)) return true;
  return false;
}

function useViewerFileRevision(file, enabled) {
  var [revision, setRevision] = useWbcState(0);
  useWbcEffect(function () {
    setRevision(0);
  }, [file && (file.url || file.path || file.name)]);
  useWbcEffect(function () {
    if (enabled === false || !file) return undefined;
    function onChanged(event) {
      if (matchesFileEvent(file, event && event.detail)) {
        setRevision(function (prev) { return prev + 1; });
      }
    }
    window.addEventListener("cyrene:workspace-file-changed", onChanged);
    return function () { window.removeEventListener("cyrene:workspace-file-changed", onChanged); };
  }, [enabled, file && file.projectId, file && file.path, file && file.url, file && file.id]);
  return revision;
}

function selectionMatchesFile(selection, file) {
  var target = selection && selection.file;
  if (!target || !file) return false;
  if (target.path && file.path && String(target.path) === String(file.path)) return true;
  if (target.attachmentId && file.id && String(target.attachmentId) === String(file.id)) return true;
  if (target.url && file.url && String(target.url) === String(file.url)) return true;
  return Boolean(target.name && file.name && String(target.name) === String(file.name));
}

function useViewerJumpListener(file, onJump) {
  var onJumpRef = useWbcRef(onJump);
  onJumpRef.current = onJump;
  useWbcEffect(function () {
    if (!file) return undefined;
    function handleJump(event) {
      var sel = event && event.detail && event.detail.selection;
      if (!sel || !selectionMatchesFile(sel, file)) return;
      if (onJumpRef.current) onJumpRef.current(sel);
    }
    window.addEventListener("cyrene:viewer-jump-to", handleJump);
    return function () { window.removeEventListener("cyrene:viewer-jump-to", handleJump); };
  }, [file && file.path, file && file.id, file && file.url, file && file.name]);
}

function wbcReadPdfTextSelection(pdf, container, file, fallbackPage) {
  if (!pdf || !container || typeof pdf.getSelectionContext !== "function") return null;
  var ctx = pdf.getSelectionContext(container, fallbackPage);
  if (!ctx || !ctx.selectedText) return null;
  var rect = wbcSelectionTextRect(ctx.range);
  if (!rect) return null;
  var highlightRects = wbcExtractRangeHighlightRects(ctx.range, container, "pdf");
  return {
    selection: {
      kind: "text",
      file: wbcBuildViewerSelectionFile(file, "pdf"),
      locator: { page: ctx.page, pages: ctx.pages, highlightRects: highlightRects.length ? highlightRects : undefined },
      selectedText: ctx.selectedText,
      beforeContext: ctx.beforeContext,
      afterContext: ctx.afterContext,
    },
    anchorRect: rect,
  };
}

function officeDomLocator(range, root, kind) {
  var node = range && range.commonAncestorContainer;
  var el = node && node.nodeType === 3 ? node.parentElement : node;
  if (kind === "pptx" && el && el.closest) {
    var slide = el.closest("[data-slide-index]");
    if (slide && root.contains(slide)) {
      return { slide: (Number(slide.getAttribute("data-slide-index") || 0) || 0) + 1 };
    }
  }
  if (kind === "docx" && el && el.closest) {
    var page = el.closest("section.cyrene-docx");
    if (page && root.contains(page)) {
      var sections = Array.prototype.slice.call(root.querySelectorAll("section.cyrene-docx"));
      var idx = sections.indexOf(page);
      return { page: idx >= 0 ? idx + 1 : 1 };
    }
  }
  return {};
}

function attachCodeLineContext(locator, format, fullText, selectedText, extracted) {
  var result = { beforeContext: extracted.beforeContext, afterContext: extracted.afterContext };
  if (format !== "code" || !fullText) return result;
  var offset = fullText.indexOf(selectedText);
  if (offset < 0) return result;
  locator.startLine = fullText.slice(0, offset).split("\n").length;
  locator.endLine = locator.startLine + Math.max(0, selectedText.split("\n").length - 1);
  return wbcBuildSelectionContextFromText(fullText, offset, offset + selectedText.length, 260);
}

function selectionRangeInRoot(root) {
  if (!root || typeof window.getSelection !== "function") return null;
  var sel = window.getSelection();
  if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
  var range = sel.getRangeAt(0);
  return (root.contains(range.startContainer) || root.contains(range.endContainer)) ? range : null;
}

function wbcReadDomTextSelection(root, file, format, fullText) {
  var range = selectionRangeInRoot(root);
  if (!range) return null;
  var extracted = wbcExtractDomRangeContext(range, root);
  var rect = extracted ? wbcSelectionTextRect(range) : null;
  if (!extracted || !rect) return null;
  var locator = officeDomLocator(range, root, format);
  if (extracted.heading) locator.heading = extracted.heading;
  if (extracted.cssSelector) locator.cssSelector = extracted.cssSelector;
  var highlightRects = wbcExtractRangeHighlightRects(range, root, format);
  if (highlightRects.length) locator.highlightRects = highlightRects;
  var ctx = attachCodeLineContext(locator, format, fullText, extracted.selectedText, extracted);
  return {
    selection: {
      kind: "text",
      file: wbcBuildViewerSelectionFile(file, format),
      locator: locator,
      selectedText: extracted.selectedText,
      beforeContext: ctx.beforeContext,
      afterContext: ctx.afterContext,
      components: extracted.components,
    },
    anchorRect: rect,
  };
}

function buildHtmlSelectionFromBridge(iframe, data, file) {
  var iframeRect = iframe.getBoundingClientRect();
  var r = data.payload.rect;
  var anchorRect = {
    left: iframeRect.left + r.left, top: iframeRect.top + r.top,
    right: iframeRect.left + r.right, bottom: iframeRect.top + r.bottom,
    width: r.width, height: r.height,
  };
  return {
    anchorRect: anchorRect,
    selection: {
      kind: "text",
      file: wbcBuildViewerSelectionFile(file, "html"),
      locator: {
        heading: data.payload.heading || undefined,
        cssSelector: data.payload.cssSelector || undefined,
        highlightRects: Array.isArray(data.payload.highlightRects) && data.payload.highlightRects.length ? data.payload.highlightRects : undefined,
        viewMode: "rendered",
      },
      selectedText: data.payload.selectedText || "",
      beforeContext: data.payload.beforeContext || "",
      afterContext: data.payload.afterContext || "",
      components: data.payload.components || [],
    },
  };
}

function dispatchHtmlBridgeMessage(event, iframeRef, bridgeToken, callbacksRef, pendingRef) {
  var iframe = iframeRef && iframeRef.current;
  var data = event && event.data;
  if (!iframe || event.source !== iframe.contentWindow || !data || data.token !== bridgeToken) return;
  if (data.type === "cyrene-html-selection-clear") {
    if (callbacksRef.current.onClear) callbacksRef.current.onClear();
    return;
  }
  if (data.type === "cyrene-html-selection" && data.payload && data.payload.rect) {
    var built = buildHtmlSelectionFromBridge(iframe, data, callbacksRef.current.file);
    if (callbacksRef.current.onSelection) callbacksRef.current.onSelection(built.selection, built.anchorRect);
    return;
  }
  if (data.type === "cyrene-html-marquee-result" && data.requestId) {
    var resolver = pendingRef.current.get(data.requestId);
    if (resolver) { pendingRef.current.delete(data.requestId); resolver(data.payload || {}); }
  }
}

function requestHtmlIframeMarquee(iframe, bridgeToken, clientRect, pendingRef) {
  if (!iframe || !iframe.contentWindow || !bridgeToken) {
    return Promise.resolve({ kind: "region", locator: { viewMode: "rendered" }, selectedText: "", components: [] });
  }
  var iframeRect = iframe.getBoundingClientRect();
  var localRect = {
    left: clientRect.left - iframeRect.left, top: clientRect.top - iframeRect.top,
    right: clientRect.right - iframeRect.left, bottom: clientRect.bottom - iframeRect.top,
  };
  var requestId = "htmlm_" + Date.now() + "_" + Math.random().toString(36).slice(2, 7);
  return new Promise(function (resolve) {
    var timer = window.setTimeout(function () {
      pendingRef.current.delete(requestId);
      resolve({ kind: "region", locator: { viewMode: "rendered" }, selectedText: "", components: [] });
    }, 600);
    pendingRef.current.set(requestId, function (payload) {
      window.clearTimeout(timer);
      resolve({
        kind: "region",
        locator: { heading: payload.heading || undefined, cssSelector: payload.cssSelector || undefined, bbox: payload.bbox || undefined, viewMode: "rendered" },
        selectedText: payload.selectedText || "", components: payload.components || [], cropSource: null,
      });
    });
    iframe.contentWindow.postMessage({ type: "cyrene-html-marquee-analyze", token: bridgeToken, requestId: requestId, rect: localRect }, "*");
  });
}

function useHtmlIframeSelectionBridge({ enabled, iframeRef, bridgeToken, file, onSelection, onClear }) {
  var pendingRef = useWbcRef(new Map());
  var callbacksRef = useWbcRef({ onSelection: onSelection, onClear: onClear, file: file });
  callbacksRef.current = { onSelection: onSelection, onClear: onClear, file: file };

  useWbcEffect(function () {
    if (!enabled || !bridgeToken) return undefined;
    function onMessage(event) { dispatchHtmlBridgeMessage(event, iframeRef, bridgeToken, callbacksRef, pendingRef); }
    window.addEventListener("message", onMessage);
    return function () { window.removeEventListener("message", onMessage); };
  }, [enabled, bridgeToken]);

  return {
    analyzeMarquee: function (clientRect) { return requestHtmlIframeMarquee(iframeRef && iframeRef.current, bridgeToken, clientRect, pendingRef); },
    jumpToSelector: function (selector) {
      var iframe = iframeRef && iframeRef.current;
      if (iframe && iframe.contentWindow && bridgeToken && selector) {
        iframe.contentWindow.postMessage({ type: "cyrene-html-jump", token: bridgeToken, selector: selector }, "*");
      }
    },
  };
}

function usePdfViewerSelection({ file, url, ownerChatId, pageNum, loading, failed, pdf, gestureRef, containerRef, viewerRef }) {
  var revision = useViewerFileRevision(file, true);
  var effectiveUrl = wbcWithRevisionQuery(url, revision);
  var restoreRef = useWbcRef(null);
  var controller = useViewerSelectionController({
    file: file,
    format: "pdf",
    resolveTarget: function () { return wbcResolveViewerTargetComposer(ownerChatId, gestureRef); },
    analyzeMarquee: function (clientRect) {
      return wbcAnalyzeMarqueePdf(containerRef.current, clientRect, pageNum);
    },
  });

  useWbcEffect(function () {
    if (!revision || !viewerRef.current) return;
    restoreRef.current = {
      page: viewerRef.current.currentPageNumber || pageNum || 1,
      scale: viewerRef.current.currentScale || 0,
      scrollTop: containerRef.current ? containerRef.current.scrollTop : 0,
    };
  }, [revision]);

  useViewerJumpListener(file, function (sel) {
    var page = sel && sel.locator && sel.locator.page;
    if (viewerRef.current && page >= 1) viewerRef.current.currentPageNumber = page;
  });

  function checkSelection() {
    if (loading || failed || controller.marqueeMode || controller.inlineEdit) return;
    window.setTimeout(function () {
      var read = wbcReadPdfTextSelection(pdf, containerRef.current, file, pageNum);
      if (read) controller.presentSelection(read.selection, read.anchorRect);
    }, 30);
  }

  function restoreAfterLoad(viewer, container) {
    var snap = restoreRef.current;
    if (!snap || !viewer) return;
    restoreRef.current = null;
    window.setTimeout(function () {
      try {
        if (snap.scale > 0) viewer.currentScale = snap.scale;
        if (snap.page >= 1 && snap.page <= viewer.pagesCount) viewer.currentPageNumber = snap.page;
        if (container && snap.scrollTop > 0) container.scrollTop = snap.scrollTop;
      } catch (e) {}
    }, 60);
  }

  return {
    controller: controller,
    effectiveUrl: effectiveUrl,
    onPointerSelect: checkSelection,
    restoreAfterLoad: restoreAfterLoad,
  };
}

function useOfficeViewerSelection({ file, url, kind, ownerChatId, loading, failureCode, stageRef, containerRef }) {
  var revision = useViewerFileRevision(file, true);
  var effectiveUrl = wbcWithRevisionQuery(url, revision);
  var controller = useViewerSelectionController({
    file: file,
    format: kind,
    resolveTarget: function () { return wbcResolveViewerTargetComposer(ownerChatId, stageRef); },
    analyzeMarquee: function (clientRect) {
      return kind === "pptx"
        ? wbcAnalyzeMarqueePptx(containerRef.current, clientRect)
        : wbcAnalyzeMarqueeDocx(containerRef.current, clientRect);
    },
  });

  useViewerJumpListener(file, function (sel) {
    var root = containerRef.current;
    var loc = sel && sel.locator;
    if (!root || !loc) return;
    var target = null;
    if (kind === "pptx" && loc.slide >= 1) {
      target = root.querySelector('[data-slide-index="' + (loc.slide - 1) + '"]');
    } else if (kind === "docx" && loc.page >= 1) {
      var pages = root.querySelectorAll("section.cyrene-docx");
      target = pages[loc.page - 1] || null;
    }
    if (target && target.scrollIntoView) target.scrollIntoView({ behavior: "smooth", block: "start" });
  });

  function checkSelection() {
    if (loading || failureCode || controller.marqueeMode || controller.inlineEdit) return;
    window.setTimeout(function () {
      var read = wbcReadDomTextSelection(containerRef.current, file, kind);
      if (read) controller.presentSelection(read.selection, read.anchorRect);
    }, 30);
  }

  return { controller: controller, effectiveUrl: effectiveUrl, onPointerSelect: checkSelection };
}

function readCodeMirrorSelection(editorApiRef, stageRef, file, kind) {
  var snap = editorApiRef.current && editorApiRef.current.getSelectionSnapshot
    ? editorApiRef.current.getSelectionSnapshot()
    : null;
  if (!snap || !snap.anchorRect) return null;
  var highlightRects = wbcExtractClientRectsHighlights(snap.clientRects, stageRef && stageRef.current, "code");
  return {
    selection: {
      kind: "text",
      file: wbcBuildViewerSelectionFile(file, kind),
      locator: {
        startLine: snap.startLine, endLine: snap.endLine, startCol: snap.startCol, endCol: snap.endCol,
        highlightRects: highlightRects.length ? highlightRects : undefined,
      },
      selectedText: snap.selectedText,
      beforeContext: snap.beforeContext,
      afterContext: snap.afterContext,
    },
    anchorRect: snap.anchorRect,
  };
}

function jumpInViewerTab(sel, ctx) {
  var loc = sel && sel.locator;
  if (!loc) return;
  if (ctx.editorApiRef.current && loc.startLine) {
    ctx.editorApiRef.current.jumpToLine(loc.startLine);
    return;
  }
  if (ctx.isHtmlRendered && loc.cssSelector) {
    ctx.htmlBridge.jumpToSelector(loc.cssSelector);
    return;
  }
  if (ctx.kind === "markdown" && ctx.markdownRef && ctx.markdownRef.current && loc.heading) {
    var headings = ctx.markdownRef.current.querySelectorAll("h1,h2,h3,h4,h5,h6");
    var hit = Array.prototype.find.call(headings, function (h) {
      return String(h.textContent || "").trim().indexOf(loc.heading) >= 0;
    });
    if (hit && hit.scrollIntoView) hit.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

function analyzeViewerTabMarquee(clientRect, ctx) {
  if (ctx.kind === "image") {
    var img = ctx.imageSurfaceRef && ctx.imageSurfaceRef.current
      ? ctx.imageSurfaceRef.current.querySelector("img.wbc-viewer-img")
      : null;
    return wbcAnalyzeMarqueeImage(img, clientRect);
  }
  if (ctx.isHtmlRendered) return ctx.htmlBridge.analyzeMarquee(clientRect);
  if (ctx.kind === "markdown" && ctx.markdownMode === "rendered") {
    return wbcAnalyzeMarqueeMarkdown(ctx.markdownRef && ctx.markdownRef.current, clientRect);
  }
  return wbcAnalyzeMarqueeCode(ctx.stageRef.current, clientRect, ctx.text);
}

function useViewerTabSelection(opts) {
  var file = opts.file, kind = opts.kind, url = opts.url, text = opts.text;
  var htmlMode = opts.htmlMode, markdownMode = opts.markdownMode, editUrl = opts.editUrl;
  var stageRef = useWbcRef(null);
  var iframeRef = useWbcRef(null);
  var editorApiRef = useWbcRef(null);
  var markdownRef = useWbcRef(null);
  useWbcEffect(function () {
    var container = markdownRef.current;
    if (kind !== "markdown" || editUrl || opts.textLoading || opts.failed || !container) return;
    var page = container.closest(".wbc-page");
    if (page) return protectMarkdownResize(container, page);
  }, [kind, editUrl, text, opts.textLoading, opts.failed, url]);
  var revision = useViewerFileRevision(file, !editUrl && kind !== "pdf" && kind !== "docx" && kind !== "pptx");
  var effectiveUrl = wbcWithRevisionQuery(url, revision);
  var bridgeToken = useWbcMemo(function () {
    return "vsel_" + Math.random().toString(36).slice(2) + "_" + Date.now().toString(36);
  }, [url, revision]);
  var isHtmlRendered = kind === "html" && htmlMode === "rendered";
  var supportsSelection = kind === "code" || kind === "markdown" || kind === "html" || kind === "image";

  var htmlBridge = useHtmlIframeSelectionBridge({
    enabled: isHtmlRendered,
    iframeRef: iframeRef,
    bridgeToken: bridgeToken,
    file: file,
    onSelection: function (sel, rect) { controller.presentSelection(sel, rect); },
    onClear: function () { if (controller.activeMenu) controller.closeAll(); },
  });

  var controller = useViewerSelectionController({
    file: file,
    format: kind,
    resolveTarget: function () { return wbcResolveViewerTargetComposer(opts.ownerChatId, stageRef); },
    onBeforeDispatch: function () {
      return opts.editorDirtyRef && opts.editorDirtyRef.current && opts.saveEditor
        ? opts.saveEditor(false)
        : Promise.resolve(true);
    },
    analyzeMarquee: function (clientRect) {
      return analyzeViewerTabMarquee(clientRect, {
        kind: kind, isHtmlRendered: isHtmlRendered, markdownMode: markdownMode, text: text,
        imageSurfaceRef: opts.imageSurfaceRef, markdownRef: markdownRef, stageRef: stageRef, htmlBridge: htmlBridge,
      });
    },
  });

  useViewerJumpListener(file, function (sel) {
    jumpInViewerTab(sel, {
      kind: kind, isHtmlRendered: isHtmlRendered, editorApiRef: editorApiRef,
      markdownRef: markdownRef, htmlBridge: htmlBridge,
    });
  });

  function checkSelection() {
    if (!supportsSelection || controller.marqueeMode || controller.inlineEdit || kind === "image" || isHtmlRendered) return;
    window.setTimeout(function () {
      var usesCodeMirror = editorApiRef.current && (kind === "code" || markdownMode === "source" || htmlMode === "source");
      var read = usesCodeMirror
        ? readCodeMirrorSelection(editorApiRef, stageRef, file, kind)
        : wbcReadDomTextSelection((kind === "markdown" && markdownRef.current) || stageRef.current, file, kind, text);
      if (read) controller.presentSelection(read.selection, read.anchorRect);
    }, 30);
  }

  return {
    stageRef: stageRef,
    markdownRef: markdownRef,
    iframeRef: iframeRef,
    editorApiRef: editorApiRef,
    bridgeToken: bridgeToken,
    effectiveUrl: effectiveUrl,
    revision: revision,
    supportsSelection: supportsSelection,
    controller: controller,
    onPointerSelect: checkSelection,
    onCodeSelectionCollapse: function () { if (controller.activeMenu) controller.closeAll(); },
  };
}

export {
  useHtmlIframeSelectionBridge,
  useOfficeViewerSelection,
  usePdfViewerSelection,
  useViewerFileRevision,
  useViewerJumpListener,
  useViewerTabSelection,
  wbcReadDomTextSelection,
  wbcReadPdfTextSelection,
  wbcResolveViewerChatId,
  wbcResolveViewerTargetComposer,
  wbcWithRevisionQuery,
}
