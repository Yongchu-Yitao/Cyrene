// Modular UI primitives for the redesigned Knowledge Base:
// - 3-tier clipboard copy (Electron native bridge -> Web Clipboard -> execCommand)
// - Copyable mono ID control (wraps completely at 280px, switches to sans-serif on "Copied")
// - T3 unified single-row floating command island
// - Selected-item quiet summary strip, A1 drawer helpers & bottom quick-action dock

var h = React.createElement;
var useState = React.useState;
var useEffect = React.useEffect;
var useRef = React.useRef;

function useLibraryAnimatedPresence(open, closeDuration) {
  var duration = Number(closeDuration) > 0 ? Number(closeDuration) : 160;
  var mountedState = useState(Boolean(open));
  var mounted = mountedState[0];
  var setMounted = mountedState[1];

  useEffect(function () {
    if (open) {
      setMounted(true);
      return undefined;
    }
    if (!mounted) return undefined;
    var timer = window.setTimeout(function () { setMounted(false); }, duration);
    return function () { window.clearTimeout(timer); };
  }, [open, mounted, duration]);

  return { mounted: Boolean(open) || mounted, closing: !open && mounted };
}

function LibraryAnimatedDropdown(props) {
  var presence = useLibraryAnimatedPresence(props.open, 150);
  var snapshotRef = useRef(props.children);
  if (props.open) snapshotRef.current = props.children;
  if (!presence.mounted) return null;
  var cls = "wb-lib-dropdown " + (props.className || "") + (presence.closing ? " is-closing" : "");
  return h(React.Fragment, null,
    props.open && h("button", {
      type: "button",
      className: "wb-lib-scrim",
      onClick: props.onClose,
      tabIndex: -1,
      "aria-label": props.closeLabel || "Close menu",
    }),
    h("div", { className: cls.trim(), "aria-hidden": presence.closing ? "true" : undefined }, snapshotRef.current));
}

function libraryExecCopyFallback(value) {
  if (typeof document === "undefined") return false;
  var input = document.createElement("textarea");
  input.value = value;
  input.setAttribute("readonly", "");
  input.style.position = "fixed";
  input.style.top = "-9999px";
  input.style.opacity = "0";
  document.body.appendChild(input);
  input.focus();
  input.select();
  var ok = false;
  try {
    ok = document.execCommand("copy") !== false;
  } catch (_) {
    ok = false;
  }
  document.body.removeChild(input);
  return ok;
}

async function libraryWriteClipboard(text) {
  var value = String(text || "");
  if (!value) return false;
  var desktopBridge = typeof window !== "undefined" ? window.cyrene : null;
  if (desktopBridge && typeof desktopBridge.writeClipboardText === "function") {
    try {
      var nativeOk = await desktopBridge.writeClipboardText(value);
      if (nativeOk !== false) return true;
    } catch (_) {}
  }
  var webClipboard = typeof navigator !== "undefined" ? navigator.clipboard : null;
  if (webClipboard && typeof webClipboard.writeText === "function") {
    try {
      await webClipboard.writeText(value);
      return true;
    } catch (_) {}
  }
  return libraryExecCopyFallback(value);
}

function libraryCopyMonoDisplay(copied, text, copiedLabel, copyTitle) {
  return {
    cls: copied ? "wb-lib-copy-mono-btn is-copied" : "wb-lib-copy-mono-btn",
    title: copied ? copiedLabel : copyTitle,
    aria: copied ? copiedLabel : copyTitle + ": " + text,
    spanCls: copied ? "wb-lib-copy-status" : "wb-lib-mono-val",
    label: copied ? copiedLabel : text,
    iconName: copied ? "check" : "copy",
  };
}

function LibraryCopyableMono(props) {
  var copiedState = useState(false);
  var copied = copiedState[0];
  var setCopied = copiedState[1];
  var timerRef = useRef(null);
  var text = String(props.value || "").trim();

  useEffect(function () {
    return function () { if (timerRef.current) window.clearTimeout(timerRef.current); };
  }, []);

  if (!text) return h("span", { className: "wb-lib-kv-muted" }, "—");

  function handleCopy(event) {
    if (event && event.stopPropagation) event.stopPropagation();
    libraryWriteClipboard(text).then(function (ok) {
      if (!ok) return;
      setCopied(true);
      if (props.onCopied) props.onCopied();
      if (timerRef.current) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(function () { setCopied(false); }, 1600);
    });
  }

  var view = libraryCopyMonoDisplay(copied, text, props.copiedLabel || "Copied", props.copyTitle || "Copy");
  return h("button", { type: "button", className: view.cls, title: view.title, "aria-label": view.aria, onClick: handleCopy },
    h("span", { className: view.spanCls }, view.label),
    h("span", { className: "wb-lib-copy-mono-ico", "aria-hidden": "true" }, props.icon(view.iconName, 12)));
}

function libraryEmbeddingTone(state) {
  if (state === "complete") return "ok";
  if (state === "partial" || state === "incompatible") return "warn";
  return "none";
}

function LibraryEmbedDot(props) {
  var state = props.state;
  if (!state || state === "none") return null;
  return h("i", {
    className: "wb-lib-embed-dot is-" + libraryEmbeddingTone(state),
    title: props.title || undefined,
    "aria-hidden": "true",
  });
}

function libraryEmbeddingSummary(embedding, L) {
  var state = embedding && embedding.state;
  var labels = {
    complete: L("library.embeddingComplete", "Vectorized"),
    partial: L("library.embeddingPartial", "Partially vectorized"),
    incompatible: L("library.embeddingIncompatible", "Vectors use another model"),
    none: L("library.embeddingNone", "Not vectorized"),
  };
  var label = labels[state] || labels.none;
  var value = state === "partial"
    ? label + " · " + Number(embedding.compatible_chunks || 0) + "/" + Number(embedding.total_chunks || 0)
    : label;
  return { state: state || "", label: label, stripLabel: state ? label : "", value: value };
}

function libraryItemEmbedState(item) {
  return (item && item.embedding_status && item.embedding_status.state) || "";
}

function LibraryRightStarButton(props) {
  if (props.hidden) return null;
  var label = props.starred ? props.removeLabel : props.addLabel;
  return h("button", {
    type: "button",
    className: "wb-detail-card-icon-btn wb-lib-right-star" + (props.starred ? " active" : ""),
    onClick: props.onClick,
    title: label,
    "aria-label": label,
  }, props.icon("star", 15));
}

function libraryItemByteSize(attachment, item) {
  return attachment ? attachment.size : (item ? item.attachment_size : 0);
}

function libraryNextAccordionTab(tabId, expanded, onClearEdit, onTab, onContentViewed) {
  var next = expanded ? "" : tabId;
  if (next !== "detail" && onClearEdit) onClearEdit();
  onTab(next);
  if (next === "content" && onContentViewed) onContentViewed();
}

function libraryCardMetaLine(typeLabel, sizeText) {
  return [typeLabel, sizeText].filter(Boolean).join(" · ");
}

function libraryCardClassName(active, checked) {
  return "wb-lib-card" + (active ? " active" : "") + (checked ? " checked" : "");
}

function libraryCardImageSrc(kind, attached, rawUrl) {
  return kind === "image" && attached && rawUrl ? rawUrl : "";
}

function libraryImageRetrySrc(src, attempt) {
  var base = String(src || "");
  var count = Number(attempt || 0);
  if (!base || count <= 0) return base;
  return base + (base.indexOf("?") >= 0 ? "&" : "?") + "_retry=" + count;
}

function useLibraryImageStatus(src) {
  var statusState = useState("loading");
  var status = statusState[0];
  var setStatus = statusState[1];
  var imgRef = useRef(null);

  useEffect(function () {
    var img = imgRef.current;
    if (img && img.complete && img.naturalWidth > 0) {
      setStatus("loaded");
      return;
    }
    setStatus("loading");
  }, [src]);

  return { status: status, setStatus: setStatus, imgRef: imgRef };
}

function LibraryCardThumb(props) {
  var state = useLibraryImageStatus(props.src);
  if (state.status === "error") {
    return h("div", {
      className: "wb-lib-card-thumb is-broken",
      role: "img",
      "aria-label": props.failedLabel,
      title: props.failedLabel,
    },
      h("span", { className: "wb-lib-card-thumb-broken-ico", "aria-hidden": "true" }, props.icon("imageOff", 16)),
      h("span", { className: "wb-lib-card-thumb-broken-text" }, props.failedLabel));
  }
  return h("div", {
    className: "wb-lib-card-thumb" + (state.status === "loaded" ? " is-loaded" : " is-loading"),
  }, h("img", {
    ref: state.imgRef,
    src: props.src,
    alt: props.alt,
    loading: "lazy",
    draggable: false,
    onLoad: function () { state.setStatus("loaded"); },
    onError: function () { state.setStatus("error"); },
  }));
}

function LibraryImagePreview(props) {
  var attemptState = useState(0);
  var attempt = attemptState[0];
  var setAttempt = attemptState[1];
  var resolvedSrc = libraryImageRetrySrc(props.src, attempt);
  var state = useLibraryImageStatus(resolvedSrc);

  useEffect(function () {
    setAttempt(0);
  }, [props.src]);

  if (state.status === "error") {
    return h("figure", { className: "wb-lib-media-preview image is-broken" },
      h("div", { className: "wb-lib-media-fallback is-image-error", role: "status" },
        h("span", { className: "wb-lib-media-fallback-ico", "aria-hidden": "true" }, props.icon("imageOff", 22)),
        h("p", { className: "wb-lib-media-fallback-title" }, props.L("library.imageLoadFailed", "Image unavailable")),
        h("small", { className: "wb-lib-media-fallback-hint" }, props.L("library.imageLoadFailedHint", "The image file may be missing, corrupted, or in an unsupported format.")),
        h("div", { className: "wb-lib-media-fallback-actions" },
          h("button", {
            type: "button",
            className: "wb-lib-media-fallback-btn",
            onClick: function () { state.setStatus("loading"); setAttempt(function (n) { return n + 1; }); },
          }, props.icon("restore", 13), h("span", null, props.L("common.retry", "Retry"))),
          h("a", {
            className: "wb-lib-media-fallback-link",
            href: props.src,
            target: "_blank",
            rel: "noreferrer",
          }, props.icon("openExt", 13), h("span", null, props.L("library.openFile", "Open file"))))),
      h("figcaption", null, props.filename));
  }

  return h("figure", { className: "wb-lib-media-preview image" },
    h("img", {
      ref: state.imgRef,
      className: state.status === "loaded" ? "is-loaded" : "is-loading",
      src: resolvedSrc,
      alt: props.alt,
      loading: "lazy",
      onLoad: function () {
        state.setStatus("loaded");
        if (props.onViewed) props.onViewed();
      },
      onError: function () { state.setStatus("error"); },
    }),
    h("figcaption", null, props.filename));
}

function libraryTabHasListRows(tabId, item) {
  if (!item) return false;
  if (tabId === "attachments") return Array.isArray(item.attachments) && item.attachments.length > 0;
  if (tabId === "related") return Array.isArray(item.relations) && item.relations.length > 0;
  return false;
}

function libraryRightScrollClass(tabId, item) {
  var listCls = libraryTabHasListRows(tabId, item) ? " has-list-rows" : "";
  var stickyCls = tabId === "content" ? " has-sticky-head" : "";
  return "wb-lib-right-scroll" + listCls + stickyCls;
}

function LibrarySideSection(props) {
  var expanded = !props.collapsed;
  return h("section", { className: "wb-lib-side-section" + (props.className ? " " + props.className : ""), "data-tour": props.tour },
    h("h2", null,
      h("button", { type: "button", className: "wb-lib-side-section-toggle", onClick: props.onToggle, "aria-expanded": expanded },
        h("span", { className: "wb-lib-side-caret" + (expanded ? " open" : "") }, props.icon("chevron", 13)),
        h("span", null, props.label)),
      props.onAction && h("button", {
        type: "button",
        className: "wb-lib-side-section-action",
        onClick: props.onAction,
        title: props.actionLabel,
        "aria-label": props.actionLabel,
      }, props.icon("plus", 15))),
    h("div", { className: "wb-lib-side-collapse" + (expanded ? " open" : ""), "aria-hidden": !expanded },
      h("div", { className: "wb-lib-side-collapse-inner" }, props.children)));
}

function LibraryDetailItemStrip(props) {
  var tone = libraryEmbeddingTone(props.embeddingState);
  var parts = [props.typeLabel, props.sizeText].filter(function (v) { return v && v !== "—"; });
  return h("div", { className: "wb-lib-detail-item-strip" },
    props.fileMark,
    h("div", { className: "wb-lib-detail-item-strip-meta" },
      h("b", { className: "wb-lib-detail-item-strip-name", title: props.title }, props.title),
      h("div", { className: "wb-lib-detail-item-strip-sub" },
        parts.length > 0 && h("span", null, parts.join(" · ")),
        parts.length > 0 && props.embeddingLabel && h("span", { className: "wb-lib-dot-sep", "aria-hidden": "true" }, "·"),
        props.embeddingLabel && h("span", { className: "wb-lib-strip-embed is-" + tone },
          h("i", { className: "wb-lib-embed-dot is-" + tone, "aria-hidden": "true" }),
          h("span", null, props.embeddingLabel)))));
}

function LibraryRightAccordionTab(props) {
  var tab = props.tab;
  var expanded = props.expanded;
  return h("section", { className: "wb-detail-accordion-item" + (expanded ? " expanded" : "") },
    h("button", {
      type: "button",
      className: "wb-detail-accordion-trigger" + (expanded ? " active" : ""),
      "aria-expanded": expanded,
      onClick: props.onToggle,
    },
      h("span", { className: "wb-detail-accordion-icon wb-lib-right-tab-icon is-tone-" + tab.tone }, props.icon(tab.icon, 15)),
      h("span", { className: "wb-detail-accordion-label" }, tab.label),
      h("span", { className: "wb-detail-accordion-meta" + (tab.metaCls ? " " + tab.metaCls : "") }, tab.meta || ""),
      props.icon("chevron", 14)),
    h("div", { className: "wb-detail-accordion-panel wb-lib-right-tab-panel" + (expanded ? " open" : ""), "aria-hidden": !expanded },
      h("div", { className: "wb-detail-accordion-panel-inner" }, props.children)));
}

function LibraryDetailQuickDock(props) {
  var L = props.L;
  var icon = props.icon;
  var copiedState = useState(false);
  var copied = copiedState[0];
  var setCopied = copiedState[1];
  var timerRef = useRef(null);

  useEffect(function () {
    setCopied(false);
    return function () { if (timerRef.current) window.clearTimeout(timerRef.current); };
  }, [props.itemId]);

  function handleCopyCitation() {
    if (!props.citationText) return;
    libraryWriteClipboard(props.citationText).then(function (ok) {
      if (!ok) return;
      setCopied(true);
      if (props.onCopiedCitation) props.onCopiedCitation();
      if (timerRef.current) window.clearTimeout(timerRef.current);
      timerRef.current = window.setTimeout(function () { setCopied(false); }, 1600);
    });
  }

  if (props.isTrash) {
    return h("div", { className: "wb-detail-quick-dock", role: "group", "aria-label": L("library.quickActions", "Quick actions") },
      h("div", { className: "wb-detail-quick-dock-head" },
        h("span", null, L("library.quickActions", "Quick actions"))),
      h("div", { className: "wb-detail-quick-dock-row" },
        h("button", { type: "button", className: "wb-detail-quick-dock-btn", onClick: props.onRestore },
          h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" }, icon("restore", 14)),
          h("span", { className: "wb-detail-quick-dock-label" }, L("library.restore", "Restore"))),
        h("button", { type: "button", className: "wb-detail-quick-dock-btn is-danger", onClick: props.onPermanentDelete },
          h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" }, icon("trash", 14)),
          h("span", { className: "wb-detail-quick-dock-label" }, L("library.permanentDelete", "Delete permanently")))));
  }

  var openIcon = h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" }, icon("eye", 14));
  var openLabel = h("span", { className: "wb-detail-quick-dock-label" }, L("library.openFileShort", "Open file"));
  var openControl = props.hasAttachment
    ? h("a", { className: "wb-detail-quick-dock-btn", href: props.rawUrl, target: "_blank", rel: "noreferrer" }, openIcon, openLabel)
    : h("button", { type: "button", className: "wb-detail-quick-dock-btn", disabled: true }, openIcon, openLabel);

  return h("div", { className: "wb-detail-quick-dock", role: "group", "aria-label": L("library.quickActions", "Quick actions") },
    h("div", { className: "wb-detail-quick-dock-head" },
      h("span", null, L("library.quickActions", "Quick actions")),
      h("span", { className: "wb-lib-dock-head-ico", "aria-hidden": "true" }, icon("openExt", 12))),
    h("div", { className: "wb-detail-quick-dock-row" },
      openControl,
      h("button", { type: "button", className: "wb-detail-quick-dock-btn", onClick: props.onOpenEdit },
        h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" }, icon("note", 14)),
        h("span", { className: "wb-detail-quick-dock-label" }, L("library.editInfoShort", "Edit info"))),
      h("button", {
        type: "button",
        className: "wb-detail-quick-dock-btn" + (copied ? " is-copied" : ""),
        disabled: !props.citationText,
        onClick: handleCopyCitation,
      },
        h("span", { className: "wb-detail-quick-dock-ico", "aria-hidden": "true" }, icon(copied ? "check" : "copy", 14)),
        h("span", { className: "wb-detail-quick-dock-label" }, copied ? L("library.copied", "Copied") : L("library.copyCitation", "Copy citation")))));
}

function LibraryFilterDropdown(props) {
  var L = props.L;
  var filters = props.filters;
  function patch(key, value) {
    var next = Object.assign({}, filters);
    next[key] = value;
    props.onChange(next);
  }
  return h(props.Dropdown, { open: props.open, onClose: props.onClose, className: "filter" },
    h("label", null, L("library.filterFileType", "File type"),
      h("select", { value: filters.file_type, onChange: function (e) { patch("file_type", e.target.value); } },
        h("option", { value: "" }, L("library.allFileTypes", "All file types")),
        h("option", { value: "pdf" }, "PDF"),
        h("option", { value: "document" }, L("library.fileType.document", "Documents and text")),
        h("option", { value: "spreadsheet" }, L("library.fileType.spreadsheet", "Spreadsheets")),
        h("option", { value: "presentation" }, L("library.fileType.presentation", "Presentations")),
        h("option", { value: "image" }, L("library.fileType.image", "Images")),
        h("option", { value: "audio" }, L("library.fileType.audio", "Audio")),
        h("option", { value: "video" }, L("library.fileType.video", "Video")),
        h("option", { value: "link" }, L("library.fileType.link", "Web pages and links")),
        h("option", { value: "other" }, L("library.fileType.other", "Other files")))),
    h("label", null, L("library.bibliographyType", "Bibliography type"),
      h("select", { value: filters.item_type, onChange: function (e) { patch("item_type", e.target.value); } },
        h("option", { value: "" }, L("library.allBibliographyTypes", "All bibliography types")),
        h("option", { value: "document" }, L("library.knowledgeItem", "Knowledge item")),
        h("option", { value: "webpage" }, L("library.webpage", "Web page")),
        h("option", { value: "journalArticle" }, L("library.journalArticle", "Journal article")),
        h("option", { value: "conferencePaper" }, L("library.conferencePaper", "Conference paper")),
        h("option", { value: "book" }, L("library.book", "Book")),
        h("option", { value: "thesis" }, L("library.thesis", "Thesis")),
        h("option", { value: "report" }, L("library.report", "Report")))),
    h("label", null, L("library.readingStatus", "Reading status"),
      h("select", { value: filters.status, onChange: function (e) { patch("status", e.target.value); } },
        h("option", { value: "" }, L("library.allStatuses", "All statuses")),
        h("option", { value: "unread" }, L("library.unread", "Unread")),
        h("option", { value: "reading" }, L("library.reading", "Reading")),
        h("option", { value: "read" }, L("library.read", "Read")))),
    h("label", null, L("library.year", "Year"),
      h("input", { type: "number", value: filters.year, onChange: function (e) { patch("year", e.target.value); }, placeholder: L("library.yearPlaceholder", "e.g. 2025") })),
    props.activeFilters > 0 && h("button", { type: "button", className: "wb-lib-clear-filter", onClick: props.onClear },
      L("library.clearFilters", "Clear filters")));
}

function LibraryIslandSortMenu(props) {
  var L = props.L;
  var icon = props.icon;
  var open = props.menu === "sort";
  return h("div", { className: "wb-lib-menu-wrap" },
    h("button", {
      type: "button",
      className: "wb-workbench-filter-tool wb-lib-tool wb-lib-sort-trigger",
      onClick: function () { props.onMenu(open ? "" : "sort"); },
    }, h("span", null, props.activeSortLabel), icon("chevron", 12)),
    h(props.Dropdown, { open: open, onClose: function () { props.onMenu(""); }, className: "sort" },
      props.sortOptions.map(function (option) {
        return h("button", {
          key: option.id, type: "button", className: props.sort === option.id ? "selected" : "",
          onClick: function () { props.onSort(option.id); props.onMenu(""); },
        }, option.label, props.sort === option.id && icon("check", 14));
      }),
      h("div", { className: "wb-lib-dropdown-sep" }),
      h("button", { type: "button", onClick: function () { props.onToggleOrder(); props.onMenu(""); } },
        props.order === "desc" ? L("library.desc", "Descending") : L("library.asc", "Ascending"))));
}

function libraryVectorizeMenuState(rawEmbedding, vectorizeLabel, L) {
  var embedding = rawEmbedding || {};
  var pending = Number(embedding.pending_vectors || 0);
  var running = Boolean(embedding.reembed && embedding.reembed.running);
  var configured = Boolean(embedding.configured);
  var canRun = configured && pending > 0 && !running;
  var title = L("library.vectorizeUnavailable", "Install and enable an embedding model first");
  if (configured) {
    title = pending
      ? L("library.vectorizeAllHint", "Missing chunks to vectorize: {count}", { count: pending })
      : L("library.vectorizedAll", "All chunks are vectorized");
  }
  var text = vectorizeLabel;
  if (running) text = L("library.vectorizing", "Vectorizing…");
  else if (canRun) text = L("library.vectorizePendingCount", "Vectorize all ({count} pending)", { count: pending });
  return { running: running, canRun: canRun, title: title, text: text };
}

function LibraryIslandMoreMenu(props) {
  var L = props.L;
  var icon = props.icon;
  var Spinner = props.Spinner;
  var vec = libraryVectorizeMenuState(props.embedding, props.vectorizeLabel, L);
  var open = props.menu === "more";
  var busy = vec.running || props.uploading;
  return h("div", { className: "wb-lib-menu-wrap" },
    h("button", {
      type: "button",
      className: "wb-lib-tool compact wb-lib-more-trigger",
      title: L("library.moreActions", "More actions"),
      "aria-label": L("library.moreActions", "More actions"),
      onClick: function () { props.onMenu(open ? "" : "more"); },
    }, busy ? h(Spinner) : icon("menu", 15), vec.canRun && h("i", { className: "wb-lib-pending-dot", "aria-hidden": "true" })),
    h(props.Dropdown, { open: open, onClose: function () { props.onMenu(""); }, className: "more" },
      h("button", { type: "button", title: vec.title, disabled: !vec.canRun, onClick: function () { props.onMenu(""); props.onVectorizeAll(); } },
        vec.running ? h(Spinner) : icon("vector", 15), h("span", null, h("b", null, vec.text))),
      h("div", { className: "wb-lib-dropdown-sep" }),
      h("button", { type: "button", "data-tour": "knowledge_upload", disabled: props.uploading, onClick: function () { props.onMenu(""); props.onUploadClick(); } },
        props.uploading ? h(Spinner) : icon("upload", 15), h("span", null, h("b", null, props.uploading ? L("library.importing", "Importing") : L("library.import", "Import")))),
      h("button", { type: "button", disabled: !props.canExport, onClick: function () { props.onMenu(""); props.onExport(); } },
        icon("download", 15), h("span", null, h("b", null, L("library.export", "Export"))))));
}

function LibraryIslandAddMenu(props) {
  var L = props.L;
  var icon = props.icon;
  var open = props.menu === "add";
  return h("div", { className: "wb-lib-menu-wrap" },
    h("button", {
      type: "button",
      "data-tour": "knowledge_add",
      className: "wb-lib-primary wb-lib-island-add",
      title: L("library.addItem", "Add item"),
      "aria-label": L("library.addItem", "Add item"),
      onClick: function () { props.onMenu(open ? "" : "add"); },
    }, icon("plus", 14), h("span", null, L("library.addShort", "Add"))),
    h(props.Dropdown, { open: open, onClose: function () { props.onMenu(""); } },
      h("button", { type: "button", onClick: function () { props.onMenu(""); props.onManualAdd(); } },
        icon("note", 15), h("span", null, h("b", null, L("library.manualAdd", "Add manually")), h("small", null, L("library.createItem", "Create a knowledge item")))),
      h("button", { type: "button", onClick: function () { props.onMenu(""); props.onUploadClick(); } },
        icon("upload", 15), h("span", null, h("b", null, L("library.uploadFile", "Upload file")), h("small", null, L("library.uploadTypes", "Documents, images, audio and video"))))));
}

function LibraryIslandFilterMenu(props) {
  var L = props.L;
  var open = props.menu === "filter";
  var active = props.activeFilters > 0;
  return h("div", { className: "wb-lib-menu-wrap" },
    h("button", {
      type: "button",
      className: "wb-workbench-filter-tool wb-lib-tool" + (active ? " active" : ""),
      onClick: function () { props.onMenu(open ? "" : "filter"); },
    },
      props.icon("filter", 14),
      h("span", null, active ? L("library.filter", "Filter") : L("library.allFilters", "All types")),
      active ? h("small", null, props.activeFilters) : null),
    h(LibraryFilterDropdown, {
      L: L, Dropdown: props.Dropdown, open: open, onClose: function () { props.onMenu(""); },
      filters: props.filters, activeFilters: props.activeFilters, onChange: props.onFilters, onClear: props.onClearFilters,
    }));
}

function LibraryCommandIsland(props) {
  var L = props.L;
  var icon = props.icon;
  return h("div", { className: "wb-workbench-filterbar wb-lib-commandbar" + (props.view === "grid" ? " is-overlay" : "") },
    h("div", { className: "wb-lib-command-island" },
      h("label", { className: "wb-workbench-searchbox wb-lib-search" },
        icon("search", 15),
        h("input", {
          value: props.query,
          onChange: function (e) { props.onQuery(e.target.value); },
          placeholder: props.searchPlaceholder || L("library.searchPlaceholder", "Search this project's knowledge base…"),
        }),
        props.query && h("button", { type: "button", onClick: function () { props.onQuery(""); }, title: L("library.clearSearch", "Clear search") }, icon("close", 13))),
      h("span", { className: "wb-lib-island-sep", "aria-hidden": "true" }),
      h("div", { className: "wb-workbench-toolbar-controls wb-lib-tools" },
        h(LibraryIslandFilterMenu, props),
        h(LibraryIslandSortMenu, props),
        h("span", { className: "wb-lib-island-sep", "aria-hidden": "true" }),
        h("div", { className: "wb-lib-view-toggle", role: "group", "aria-label": L("library.tableView", "Table view") },
          h("button", { type: "button", className: props.view === "table" ? "active" : "", onClick: function () { props.onView("table"); }, title: L("library.tableView", "Table view") }, icon("list", 15)),
          h("button", { type: "button", className: props.view === "grid" ? "active" : "", onClick: function () { props.onView("grid"); }, title: L("library.cardView", "Card view") }, icon("grid", 15))),
        h(LibraryIslandMoreMenu, props),
        !props.rightOpen && props.hasSelection && h("button", { type: "button", className: "wb-lib-tool compact", onClick: props.onOpenRight, title: L("library.openDetails", "Open details") }, icon("panel", 15)),
        h(LibraryIslandAddMenu, props))));
}

function libraryReadingStatusMeta(status, L) {
  var raw = String(status || "unread");
  if (raw === "read") return { text: L("library.status.read", "Read"), tone: "is-ok" };
  if (raw === "reading") return { text: L("library.status.reading", "Reading"), tone: "is-warn" };
  return { text: L("library.status.unread", "Unread"), tone: "" };
}

function libraryCountMeta(list) {
  return Array.isArray(list) && list.length ? String(list.length) : "";
}

function libraryCitationStyleShort(style) {
  var raw = String(style || "ieee").toLowerCase();
  if (raw.indexOf("gb-t") === 0) return "GB/T";
  if (raw.indexOf("chicago") === 0) return "Chicago";
  return raw.toUpperCase();
}

function libraryRightTabDefs(props) {
  var item = props.item || {};
  var L = props.L;
  var statusMeta = libraryReadingStatusMeta(item.reading_status, L);
  var pageCount = props.attachment && props.attachment.page_count;
  return [
    { id: "detail", label: L("library.info", "Information"), icon: "note", tone: "accent", meta: statusMeta.text, metaCls: statusMeta.tone },
    { id: "content", label: L("library.content", "Content"), icon: "file", tone: "cyan", meta: pageCount ? L("library.pageShort", "{count}p", { count: pageCount }) : props.typeLabel, metaCls: "" },
    { id: "notes", label: L("library.notes", "Notes"), icon: "note", tone: "amber", meta: libraryCountMeta(item.notes), metaCls: "" },
    { id: "tags", label: L("library.tags", "Tags"), icon: "tag", tone: "violet", meta: libraryCountMeta(props.tags), metaCls: "" },
    { id: "related", label: L("library.relations", "Relations"), icon: "link", tone: "blue", meta: libraryCountMeta(item.relations), metaCls: "" },
    { id: "attachments", label: L("library.attachments", "Attachments"), icon: "paperclip", tone: "green", meta: libraryCountMeta(item.attachments), metaCls: "" },
    { id: "citation", label: L("library.citation", "Citation"), icon: "quote", tone: "pink", meta: libraryCitationStyleShort(props.citationStyle), metaCls: "" },
  ];
}

function LibraryInfoAbstractBand(props) {
  var item = props.item;
  var L = props.L;
  return h("section", { className: "wb-lib-detail-band" },
    h("div", { className: "wb-lib-band-head" },
      h("span", { className: "wb-lib-band-label" }, L("library.abstract", "Abstract")),
      h("select", {
        className: "wb-lib-inline-status",
        value: item.reading_status || "unread",
        "aria-label": L("library.readingStatus", "Reading status"),
        onChange: function (event) { props.onUpdate({ reading_status: event.target.value }); },
      },
        h("option", { value: "unread" }, L("library.status.unread", "Unread")),
        h("option", { value: "reading" }, L("library.status.reading", "Reading")),
        h("option", { value: "read" }, L("library.status.read", "Read")))),
    h("p", { className: "wb-lib-right-abstract" + (item.abstract ? "" : " is-empty") }, item.abstract || L("library.noAbstract", "No abstract available")));
}

function libraryMetaSizeText(attachment, formatBytes, L) {
  var bytes = formatBytes(attachment && attachment.size);
  var pages = attachment && attachment.page_count ? L("library.pageShort", "{count}p", { count: attachment.page_count }) : "";
  return [bytes, pages].filter(function (v) { return v && v !== "—"; }).join(" · ");
}

function LibraryInfoMetaBand(props) {
  var item = props.item;
  var L = props.L;
  var embedding = props.embedding || {};
  var embedTone = libraryEmbeddingTone(embedding.state);
  var embedTotal = Number(embedding.total_chunks || 0);
  var embedPct = embedTotal > 0 ? Math.min(100, Math.round((Number(embedding.compatible_chunks || 0) / embedTotal) * 100)) : 0;
  var authors = props.authorText(item, true);
  var venue = item.venue || item.publication_title || (item.provider === "zotero" ? "Zotero" : (item.provider || "Cyrene"));
  var sizeText = libraryMetaSizeText(props.attachment, props.formatBytes, L);
  return h("section", { className: "wb-lib-detail-band" },
    h("span", { className: "wb-lib-band-label" }, L("library.metadataSection", "File & metadata")),
    h("div", { className: "wb-lib-kv-list" },
      authors !== "—" && h("div", { className: "wb-lib-kv" }, h("span", null, L("library.author", "Author")), h("b", { title: authors }, authors)),
      h("div", { className: "wb-lib-kv" }, h("span", null, L("library.sourceField", "Source")), h("b", { title: venue }, venue)),
      sizeText && h("div", { className: "wb-lib-kv" }, h("span", null, L("library.fileSize", "File size")), h("b", null, sizeText)),
      item.doi && h("div", { className: "wb-lib-kv" },
        h("span", null, "DOI"),
        h(LibraryCopyableMono, { value: item.doi, copyTitle: L("library.copyDoi", "Copy DOI"), copiedLabel: L("library.copied", "Copied"), icon: props.icon })),
      embedding.state && h("div", { className: "wb-lib-kv" },
        h("span", null, L("library.embeddingStatus", "Vector status")),
        h("b", { className: "wb-lib-kv-embed is-" + embedTone },
          h("i", { className: "wb-lib-embed-dot is-" + embedTone, "aria-hidden": "true" }),
          h("span", null, props.embeddingValue))),
      embedding.state === "partial" && embedTotal > 0 && h("div", { className: "wb-lib-thin-track" },
        h("span", { className: "wb-lib-thin-fill is-warn", style: { width: embedPct + "%" } })),
      h("div", { className: "wb-lib-kv" }, h("span", null, L("library.createdAt", "Created")), h("b", null, props.formatDate(item.created_at, true))),
      h("div", { className: "wb-lib-kv" }, h("span", null, L("library.updated", "Updated")), h("b", null, props.formatDate(item.updated_at, true)))));
}

function LibraryDetailInfoBands(props) {
  return h("div", { className: "wb-lib-detail-bands" },
    h(LibraryInfoAbstractBand, { item: props.item, L: props.L, onUpdate: props.onUpdate }),
    h(LibraryInfoMetaBand, props),
    props.collectionsSlot);
}

export {
  LibraryAnimatedDropdown,
  LibraryCardThumb,
  LibraryCommandIsland,
  LibraryCopyableMono,
  LibraryDetailInfoBands,
  LibraryDetailItemStrip,
  LibraryDetailQuickDock,
  LibraryEmbedDot,
  LibraryImagePreview,
  LibraryRightAccordionTab,
  LibraryRightStarButton,
  LibrarySideSection,
  libraryCardClassName,
  libraryCardImageSrc,
  libraryCardMetaLine,
  libraryEmbeddingSummary,
  libraryEmbeddingTone,
  libraryImageRetrySrc,
  libraryItemByteSize,
  libraryItemEmbedState,
  libraryNextAccordionTab,
  libraryRightScrollClass,
  libraryRightTabDefs,
  libraryTabHasListRows,
  libraryWriteClipboard,
};
