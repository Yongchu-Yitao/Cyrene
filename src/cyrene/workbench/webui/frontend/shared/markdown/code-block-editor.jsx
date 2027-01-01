// Floating hover pill and animated inline editor for Workbench Markdown code blocks.

var SVG_NS = "http://www.w3.org/2000/svg";

var ICON_SPECS = {
  copy: [
    ["rect", { x: "9", y: "9", width: "13", height: "13", rx: "2" }],
    ["path", { d: "M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" }],
  ],
  check: [
    ["polyline", { points: "20 6 9 17 4 12" }],
  ],
  edit: [
    ["path", { d: "M12 20h9" }],
    ["path", { d: "M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" }],
  ],
  reset: [
    ["path", { d: "M3 12a9 9 0 1 0 3-6.7L3 8" }],
    ["path", { d: "M3 3v5h5" }],
  ],
  external: [
    ["path", { d: "M15 3h6v6" }],
    ["path", { d: "M10 14 21 3" }],
    ["path", { d: "M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" }],
  ],
  play: [
    ["polygon", { points: "6 4 20 12 6 20 6 4" }],
  ],
};

var COMMAND_LANGUAGES = {
  bash: true,
  sh: true,
  shell: true,
  zsh: true,
  fish: true,
  console: true,
  terminal: true,
  powershell: true,
  ps1: true,
  pwsh: true,
  cmd: true,
  bat: true,
  dos: true,
};

function isCommandLanguage(lang) {
  return !!COMMAND_LANGUAGES[String(lang || "").trim().toLowerCase()];
}

function createIcon(name, strokeWidth) {
  var svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", String(strokeWidth || 1.8));
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "code-action-icon");

  var shapes = ICON_SPECS[name] || [];
  for (var i = 0; i < shapes.length; i++) {
    var node = document.createElementNS(SVG_NS, shapes[i][0]);
    var attrs = shapes[i][1];
    var keys = Object.keys(attrs);
    for (var j = 0; j < keys.length; j++) {
      node.setAttribute(keys[j], attrs[keys[j]]);
    }
    svg.appendChild(node);
  }
  return svg;
}

function createActionButton(action, iconName, className, onClick) {
  var btn = document.createElement("button");
  btn.className = className || "code-action-btn";
  btn.dataset.codeAction = action;
  btn.type = "button";
  if (iconName) {
    var iconWrap = document.createElement("span");
    iconWrap.className = "code-action-icon-wrap";
    iconWrap.appendChild(createIcon(iconName, action === "done" ? 2.2 : 1.8));
    btn.appendChild(iconWrap);
  }
  if (action !== "open-editor" && action !== "run") {
    var label = document.createElement("span");
    label.className = "code-action-label";
    btn.appendChild(label);
  }
  btn.addEventListener("click", onClick);
  return btn;
}

function localizeCopyButton(btn, labelEl, iconWrap, translate) {
  var state = btn.dataset.state;
  var text = state === "success"
    ? translate("workbenchChat.codeBlock.copied", "Copied!")
    : state === "error"
      ? translate("workbenchChat.codeBlock.copyFailed", "Failed")
      : translate("workbenchChat.codeBlock.copy", "Copy");
  if (labelEl) labelEl.textContent = text;
  btn.title = translate("workbenchChat.codeBlock.copyTitle", "Copy code");
  if (iconWrap) {
    iconWrap.replaceChildren(createIcon(state === "success" ? "check" : "copy", state === "success" ? 2.2 : 1.8));
  }
}

function localizeRunButton(btn, labelEl, iconWrap, translate) {
  var state = btn.dataset.state;
  var title = state === "busy"
    ? translate("workbenchChat.codeBlock.running", "Running…")
    : state === "success"
      ? translate("workbenchChat.codeBlock.ran", "Sent")
      : state === "error"
        ? translate("workbenchChat.codeBlock.runFailed", "Failed")
        : translate("workbenchChat.codeBlock.runTitle", "Run in terminal");
  btn.title = title;
  btn.setAttribute("aria-label", title);
  if (iconWrap) {
    iconWrap.replaceChildren(createIcon(state === "success" ? "check" : "play", state === "success" ? 2.2 : 1.8));
  }
}

function localizeButtonElement(btn, translate) {
  var action = btn.dataset.codeAction;
  var labelEl = btn.querySelector(".code-action-label");
  var iconWrap = btn.querySelector(".code-action-icon-wrap");

  if (action === "copy") {
    localizeCopyButton(btn, labelEl, iconWrap, translate);
    return;
  }
  if (action === "run") {
    localizeRunButton(btn, labelEl, iconWrap, translate);
    return;
  }

  var map = {
    edit: ["workbenchChat.codeBlock.edit", "Edit", "workbenchChat.codeBlock.editTitle", "Edit inline"],
    done: ["workbenchChat.codeBlock.done", "Done", "workbenchChat.codeBlock.done", "Done"],
    cancel: ["workbenchChat.codeBlock.cancel", "Cancel", "workbenchChat.codeBlock.cancel", "Cancel"],
    reset: ["workbenchChat.codeBlock.reset", "Reset", "workbenchChat.codeBlock.resetTitle", "Restore original content"],
    "open-editor": ["", "", "workbenchChat.codeBlock.openInEditorTitle", "Open in editor"],
  };
  var spec = map[action];
  if (!spec) return;
  if (labelEl && spec[0]) labelEl.textContent = translate(spec[0], spec[1]);
  btn.title = translate(spec[2], spec[3]);
}

function localizeCodeBlockTree(root, translate) {
  var buttons = root.querySelectorAll(".code-action-btn[data-code-action], .code-edit-btn[data-code-action]");
  for (var i = 0; i < buttons.length; i++) localizeButtonElement(buttons[i], translate);

  var badges = root.querySelectorAll("[data-code-i18n]");
  for (var j = 0; j < badges.length; j++) {
    var el = badges[j];
    var key = el.dataset.codeI18n;
    var fallback = el.dataset.codeFallback || "";
    el.textContent = translate(key, fallback);
  }
}

function buildFloatingPill(displayLang, showLang, canRun, handlers, translate) {
  var bar = document.createElement("div");
  bar.className = "code-block-actions";

  if (showLang) {
    var langLabel = document.createElement("span");
    langLabel.className = "code-lang-label";
    langLabel.textContent = displayLang;
    bar.appendChild(langLabel);
  }

  var editedBadge = document.createElement("span");
  editedBadge.className = "code-edited-badge";
  editedBadge.dataset.codeI18n = "workbenchChat.codeBlock.edited";
  editedBadge.dataset.codeFallback = "Edited";
  bar.appendChild(editedBadge);

  var sep = document.createElement("span");
  sep.className = showLang ? "code-action-sep" : "code-action-sep code-action-sep-modified";
  sep.setAttribute("aria-hidden", "true");
  bar.appendChild(sep);

  var copyBtn = createActionButton("copy", "copy", "code-action-btn", handlers.onCopy);
  var editBtn = createActionButton("edit", "edit", "code-action-btn", handlers.onEdit);
  bar.appendChild(copyBtn);
  bar.appendChild(editBtn);

  var runBtn = null;
  if (canRun) {
    runBtn = createActionButton("run", "play", "code-action-btn code-action-icon-only", handlers.onRun);
    bar.appendChild(runBtn);
  }

  localizeCodeBlockTree(bar, translate);
  return { bar: bar, copyBtn: copyBtn, runBtn: runBtn };
}

function buildShortcutHint(translate) {
  var isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent || "");
  var wrap = document.createElement("span");
  wrap.className = "code-edit-shortcuts";

  var saveKbd = document.createElement("span");
  saveKbd.className = "code-edit-kbd";
  saveKbd.textContent = isMac ? "⌘↵" : "Ctrl↵";

  var saveTxt = document.createElement("span");
  saveTxt.dataset.codeI18n = "workbenchChat.codeBlock.saveHint";
  saveTxt.dataset.codeFallback = "Save";

  var dot = document.createElement("span");
  dot.textContent = " · ";

  var escKbd = document.createElement("span");
  escKbd.className = "code-edit-kbd";
  escKbd.textContent = "Esc";

  var cancelTxt = document.createElement("span");
  cancelTxt.dataset.codeI18n = "workbenchChat.codeBlock.cancelHint";
  cancelTxt.dataset.codeFallback = "Cancel";

  wrap.append(saveKbd, " ", saveTxt, dot, escKbd, " ", cancelTxt);
  localizeCodeBlockTree(wrap, translate);
  return wrap;
}

function buildEditDock(displayLang, showLang, handlers, translate) {
  var collapse = document.createElement("div");
  collapse.className = "code-block-edit-collapse";

  var inner = document.createElement("div");
  inner.className = "code-block-edit-collapse-inner";

  var pad = document.createElement("div");
  pad.className = "code-block-edit-dock-pad";

  var dock = document.createElement("div");
  dock.className = "code-block-edit-dock";

  var meta = document.createElement("div");
  meta.className = "code-block-edit-meta";
  var statusLabel = document.createElement("span");
  statusLabel.className = showLang ? "code-edit-lang-tag" : "code-edit-lang-tag code-edit-status-tag";
  if (showLang) {
    statusLabel.textContent = displayLang;
  } else {
    statusLabel.dataset.codeI18n = "workbenchChat.codeBlock.editing";
    statusLabel.dataset.codeFallback = "Editing";
  }
  meta.appendChild(statusLabel);
  meta.appendChild(buildShortcutHint(translate));

  var controls = document.createElement("div");
  controls.className = "code-block-edit-controls";

  var resetWrap = document.createElement("span");
  resetWrap.className = "code-edit-reset-wrap";
  resetWrap.appendChild(createActionButton("reset", "reset", "code-edit-btn", handlers.onReset));

  var openSideBtn = createActionButton("open-editor", "external", "code-edit-btn code-edit-icon-only", handlers.onOpenSide);
  var sep = document.createElement("span");
  sep.className = "code-action-sep";
  sep.setAttribute("aria-hidden", "true");
  var cancelBtn = createActionButton("cancel", "", "code-edit-btn", handlers.onCancel);
  var doneBtn = createActionButton("done", "check", "code-edit-btn code-edit-btn-primary", handlers.onDone);

  controls.append(resetWrap, openSideBtn, sep, cancelBtn, doneBtn);
  dock.append(meta, controls);
  pad.appendChild(dock);
  inner.appendChild(pad);
  collapse.appendChild(inner);

  localizeCodeBlockTree(collapse, translate);
  return { collapse: collapse, resetWrap: resetWrap };
}

function renderCodeContent(codeElement, text, lang, originalCode, originalHtml) {
  if (text === originalCode) {
    codeElement.innerHTML = originalHtml;
    return;
  }
  var normalized = String(lang || "").toLowerCase();
  if (normalized && normalized !== "text" && typeof window !== "undefined" && window.hljs && typeof window.hljs.getLanguage === "function") {
    try {
      if (window.hljs.getLanguage(normalized)) {
        codeElement.innerHTML = window.hljs.highlight(text, { language: normalized, ignoreIllegals: true }).value;
        return;
      }
    } catch (error) {}
  }
  codeElement.textContent = text;
}

function autoResizeEditor(textarea, syncFn) {
  textarea.style.height = "auto";
  var computed = window.getComputedStyle ? window.getComputedStyle(textarea) : null;
  var lineHeight = computed ? parseFloat(computed.lineHeight) || 21.5 : 21.5;
  var padY = computed ? (parseFloat(computed.paddingTop) || 14) + (parseFloat(computed.paddingBottom) || 14) : 28;
  var lines = Math.max(1, textarea.value.split("\n").length);
  var minHeight = Math.round(lines * lineHeight + padY);
  textarea.style.height = Math.max(minHeight, textarea.scrollHeight) + "px";
  if (syncFn) syncFn();
}

function bindEditorKeys(textarea, handlers) {
  textarea.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      event.preventDefault();
      handlers.onCancel();
      return;
    }
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      handlers.onDone();
      return;
    }
    if (event.key === "Tab") {
      event.preventDefault();
      var start = textarea.selectionStart;
      var end = textarea.selectionEnd;
      textarea.value = textarea.value.slice(0, start) + "  " + textarea.value.slice(end);
      textarea.selectionStart = textarea.selectionEnd = start + 2;
      handlers.onInput();
    }
  });
}

function mountCodeViewport(codeElement) {
  var viewport = document.createElement("div");
  viewport.className = "code-block-viewport";

  codeElement.parentNode.insertBefore(viewport, codeElement);
  viewport.appendChild(codeElement);
  return { viewport: viewport, textarea: null };
}

function createCodeEditorTextarea() {
  var textarea = document.createElement("textarea");
  textarea.className = "code-block-editor";
  textarea.setAttribute("spellcheck", "false");
  textarea.setAttribute("autocomplete", "off");
  textarea.setAttribute("autocorrect", "off");
  textarea.setAttribute("autocapitalize", "off");
  textarea.rows = 1;
  return textarea;
}

function syncActionFeedback(pre) {
  var active = !!pre.querySelector(".code-action-btn[data-state]");
  pre.classList.toggle("has-copy-feedback", active);
}

function createCopyHandler(pre, getCode, copyBtnRef, deps) {
  var copyTimer = 0;

  function setCopyState(state) {
    var btn = copyBtnRef();
    if (!btn) return;
    if (state) btn.dataset.state = state;
    else delete btn.dataset.state;
    syncActionFeedback(pre);
    localizeButtonElement(btn, deps.translate);
  }

  return function handleCopy() {
    if (copyTimer) window.clearTimeout(copyTimer);
    deps.writeClipboardText(getCode()).then(
      function () {
        setCopyState("success");
        copyTimer = window.setTimeout(function () { setCopyState(""); }, 1500);
      },
      function () {
        setCopyState("error");
        copyTimer = window.setTimeout(function () { setCopyState(""); }, 1800);
      }
    );
  };
}

function createRunHandler(pre, getCode, lang, runBtnRef, deps) {
  var runTimer = 0;

  function setRunState(state) {
    var btn = runBtnRef();
    if (!btn) return;
    if (state) btn.dataset.state = state;
    else delete btn.dataset.state;
    btn.disabled = state === "busy";
    syncActionFeedback(pre);
    localizeButtonElement(btn, deps.translate);
  }

  return function handleRun() {
    var code = String(getCode() || "");
    if (!code.trim()) return;
    if (runTimer) window.clearTimeout(runTimer);
    setRunState("busy");
    var detail = {
      code: code,
      language: lang,
      handled: false,
      onSuccess: function () {
        setRunState("success");
        runTimer = window.setTimeout(function () { setRunState(""); }, 1500);
      },
      onError: function () {
        setRunState("error");
        runTimer = window.setTimeout(function () { setRunState(""); }, 1800);
      },
    };
    window.dispatchEvent(new CustomEvent("cyrene:run-code-block", { detail: detail, bubbles: true }));
    if (!detail.handled) detail.onError();
  };
}

function createLazyEditorController(pre, codeElement, dom, config, deps) {
  var originalCode = null;
  var originalHtml = null;
  var modifiedCode = null;
  var dockParts = null;

  function readCurrentCode() {
    return modifiedCode !== null ? modifiedCode : (codeElement.textContent || "");
  }
  function syncScroll() { deps.scrollbars.sync(dom.viewport); }
  function updateResetVisibility() {
    if (dockParts && dom.textarea) dockParts.resetWrap.classList.toggle("is-visible", dom.textarea.value !== originalCode);
  }
  function onEditorInput() {
    if (!dom.textarea) return;
    autoResizeEditor(dom.textarea, syncScroll);
    updateResetVisibility();
  }
  function commitEdit() {
    if (!dom.textarea) return;
    var nextCode = dom.textarea.value;
    var isModified = nextCode !== originalCode;
    modifiedCode = isModified ? nextCode : null;
    pre.classList.toggle("is-modified", isModified);
    renderCodeContent(codeElement, nextCode, config.lang, originalCode, originalHtml);
    pre.classList.remove("is-editing");
    window.setTimeout(syncScroll, 280);
  }
  function cancelEdit() {
    pre.classList.remove("is-editing");
    window.setTimeout(syncScroll, 280);
  }
  function resetEdit() {
    if (!dom.textarea) return;
    dom.textarea.value = originalCode;
    onEditorInput();
    dom.textarea.focus();
  }
  function openInSideEditor() {
    var payload = pre.classList.contains("is-editing") && dom.textarea ? dom.textarea.value : readCurrentCode();
    window.dispatchEvent(new CustomEvent("cyrene:open-editor", { detail: { code: payload, language: config.lang }, bubbles: true }));
  }
  function ensureMounted() {
    if (dom.textarea && dockParts) return;
    originalCode = codeElement.textContent || "";
    originalHtml = codeElement.innerHTML;
    var textarea = createCodeEditorTextarea();
    dom.viewport.appendChild(textarea);
    dom.textarea = textarea;
    dockParts = buildEditDock(config.displayLang, config.showLang, {
      onReset: resetEdit, onOpenSide: openInSideEditor, onCancel: cancelEdit, onDone: commitEdit,
    }, deps.translate);
    textarea.addEventListener("input", onEditorInput);
    bindEditorKeys(textarea, { onCancel: cancelEdit, onDone: commitEdit, onInput: onEditorInput });
    pre.appendChild(dockParts.collapse);
    if (typeof deps.scrollbars.bindEditor === "function") deps.scrollbars.bindEditor(dom.viewport, textarea);
  }
  function enterEdit() {
    ensureMounted();
    dom.textarea.value = readCurrentCode();
    pre.classList.add("is-editing");
    onEditorInput();
    window.requestAnimationFrame(function () {
      dom.textarea.focus();
      dom.textarea.selectionStart = dom.textarea.selectionEnd = dom.textarea.value.length;
    });
  }
  return { readCurrentCode: readCurrentCode, enterEdit: enterEdit };
}

function enhanceCodeBlock(pre, codeElement, deps) {
  var lang = deps.lang;
  var showLang = !!lang && String(lang).toLowerCase() !== "text";
  var displayLang = showLang ? deps.getDisplayLang(lang) : "";
  var dom = mountCodeViewport(codeElement);
  var controller = createLazyEditorController(pre, codeElement, dom, { lang: lang, showLang: showLang, displayLang: displayLang }, deps);
  var pillParts = null;
  var canRun = isCommandLanguage(lang);
  var handleCopy = createCopyHandler(pre, controller.readCurrentCode, function () { return pillParts && pillParts.copyBtn; }, deps);
  var handleRun = canRun
    ? createRunHandler(pre, controller.readCurrentCode, lang, function () { return pillParts && pillParts.runBtn; }, deps)
    : null;
  pillParts = buildFloatingPill(displayLang, showLang, canRun, {
    onRun: handleRun, onCopy: handleCopy, onEdit: controller.enterEdit,
  }, deps.translate);
  deps.scrollbars.attach(dom.viewport, codeElement, null);
  return pillParts.bar;
}

export { enhanceCodeBlock, localizeCodeBlockTree }
