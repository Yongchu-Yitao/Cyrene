import { workbenchServices } from "../runtime/services.jsx"
import { enhanceCodeBlock, localizeCodeBlockTree } from "./code-block-editor.jsx"
import { createScrollbarManager } from "./code-block-scrollbar.jsx"
import { mountPluginMarkdownBlock } from "./plugin-renderers.jsx"

// Inject floating hover actions, inline editing, and auto-hide scrollbars into
// Workbench Markdown code blocks. Uses MutationObserver for dynamic messages.

var _containerSelector = ".wbc-thread, .wbc-side-body";
var _watched = typeof Map === "function" ? new Map() : null;
var _rootObserver = null;
var _scanRaf = 0;
var _disposed = false;
var _scrollbars = null;

function translate(key, fallback) {
  try {
    var i18n = workbenchServices.i18n();
    return i18n.t(key, null, fallback);
  } catch (error) {
    return fallback;
  }
}

function getDisplayLang(lang) {
  try {
    return workbenchServices.codeHighlight().getLanguageName(lang) || lang;
  } catch (error) {
    return lang;
  }
}

function localizeActions() {
  if (typeof document === "undefined") return;
  localizeCodeBlockTree(document, translate);
}

function getCodeText(pre) {
  var code = pre.firstElementChild;
  if (!code || code.tagName !== "CODE") return "";
  // Extract raw text, stripping line-number spans.
  var clone = code.cloneNode(true);
  var nums = clone.querySelectorAll(".hljs-ln-n");
  for (var i = 0; i < nums.length; i++) nums[i].remove();
  return clone.textContent || "";
}

function getLanguage(pre) {
  var code = pre.querySelector("code");
  if (code && code.dataset.language) return code.dataset.language;
  if (pre.dataset.language) return pre.dataset.language;
  var cls = pre.className || "";
  var m = cls.match(/language-(\S+)/);
  return m ? m[1] : "";
}

function writeClipboardText(text) {
  try {
    if (window.cyrene && typeof window.cyrene.writeClipboardText === "function") {
      var result = window.cyrene.writeClipboardText(text);
      return Promise.resolve(result).then(function (ok) {
        if (ok === false) throw new Error("Desktop clipboard write failed");
      });
    }
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      return navigator.clipboard.writeText(text);
    }
  } catch (error) {
    return Promise.reject(error);
  }

  // Browser fallback for localhost/non-secure contexts where the async
  // Clipboard API is unavailable.
  return new Promise(function (resolve, reject) {
    var input = document.createElement("textarea");
    input.value = text;
    input.setAttribute("readonly", "");
    input.style.position = "fixed";
    input.style.opacity = "0";
    document.body.appendChild(input);
    input.select();
    try {
      if (!document.execCommand("copy")) throw new Error("Clipboard copy was rejected");
      resolve();
    } catch (error) {
      reject(error);
    } finally {
      input.remove();
    }
  });
}

function addActions(pre) {
  if (
    pre.dataset.actionsAdded === "1" ||
    pre.classList.contains("wbc-viewer-pre") ||
    (pre.closest && pre.closest(".wbc-question"))
  ) {
    return;
  }
  // Tool traces and other UI surfaces also use <pre> for structured text.
  // Only Markdown code blocks have a direct <code> child and should receive
  // the copy/edit toolbar.
  var codeElement = pre.firstElementChild;
  if (!codeElement || codeElement.tagName !== "CODE") return;
  pre.dataset.actionsAdded = "1";

  var code = getCodeText(pre);
  var lang = getLanguage(pre);
  if (!_scrollbars) _scrollbars = createScrollbarManager();

  var bar = enhanceCodeBlock(pre, codeElement, {
    code: code,
    lang: lang,
    getDisplayLang: getDisplayLang,
    translate: translate,
    writeClipboardText: writeClipboardText,
    scrollbars: _scrollbars,
  });

  pre.prepend(bar);
  if (lang) mountPluginMarkdownBlock(pre, lang, code);
}

function scanMessages(root) {
  var pres = root.querySelectorAll ? root.querySelectorAll("pre") : [];
  for (var i = 0; i < pres.length; i++) addActions(pres[i]);
  if (root.tagName === "PRE") addActions(root);
}

function watchContainer(container) {
  if (!_watched || _watched.has(container)) return;
  scanMessages(container);
  var observer = new MutationObserver(function (mutations) {
    for (var i = 0; i < mutations.length; i++) {
      var added = mutations[i].addedNodes;
      for (var j = 0; j < added.length; j++) {
        if (added[j].nodeType === 1) scanMessages(added[j]);
      }
    }
  });
  observer.observe(container, { childList: true, subtree: true });
  _watched.set(container, observer);
}

function pruneDisconnectedContainers() {
  if (!_watched) return;
  _watched.forEach(function (observer, container) {
    if (!container || !container.isConnected) {
      observer.disconnect();
      _watched.delete(container);
    }
  });
}

function start() {
  if (_disposed || !_watched) return;
  pruneDisconnectedContainers();
  var containers = document.querySelectorAll(_containerSelector);
  for (var i = 0; i < containers.length; i++) {
    watchContainer(containers[i]);
  }
}

function scheduleStart() {
  if (_disposed || _scanRaf) return;
  _scanRaf = window.requestAnimationFrame(function () {
    _scanRaf = 0;
    start();
  });
}

function mutationHasContainer(mutations) {
  for (var i = 0; i < mutations.length; i++) {
    var added = mutations[i].addedNodes;
    for (var j = 0; j < added.length; j++) {
      var node = added[j];
      if (node.nodeType !== 1) continue;
      if ((node.matches && node.matches(_containerSelector)) || (node.querySelector && node.querySelector(_containerSelector))) {
        return true;
      }
    }
  }
  return false;
}

function hasDisconnectedWatched() {
  if (!_watched) return false;
  var detached = false;
  _watched.forEach(function (_observer, container) {
    if (!container || !container.isConnected) detached = true;
  });
  return detached;
}

function init() {
  if (_disposed || _rootObserver) return;
  start();
  var target = document.getElementById("root") || document.body;
  if (target && typeof MutationObserver === "function") {
    _rootObserver = new MutationObserver(function (mutations) {
      if (mutationHasContainer(mutations) || hasDisconnectedWatched()) {
        scheduleStart();
      }
    });
    _rootObserver.observe(target, { childList: true, subtree: true });
  }
}

function dispose() {
  _disposed = true;
  document.removeEventListener("DOMContentLoaded", init);
  if (_scanRaf) {
    window.cancelAnimationFrame(_scanRaf);
    _scanRaf = 0;
  }
  if (_rootObserver) {
    _rootObserver.disconnect();
    _rootObserver = null;
  }
  if (_scrollbars) {
    _scrollbars.dispose();
    _scrollbars = null;
  }
  if (_watched) {
    _watched.forEach(function (observer) { observer.disconnect(); });
    _watched.clear();
  }
  window.removeEventListener("cyrene:page-invalidated", dispose);
  window.removeEventListener("cyrene:i18n-changed", localizeActions);
}

if (typeof document !== "undefined") {
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
  window.addEventListener("cyrene:i18n-changed", localizeActions);
  window.addEventListener("beforeunload", dispose, { once: true });
  window.addEventListener("cyrene:page-invalidated", dispose, { once: true });
}
