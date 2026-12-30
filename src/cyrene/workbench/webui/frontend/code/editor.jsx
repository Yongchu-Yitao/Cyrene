import { Compartment, EditorState } from "@codemirror/state";
import TurndownService from "turndown";
import { gfm } from "turndown-plugin-gfm";
import { workbenchServices } from "../shared/runtime/services.jsx";

var cachedCodeMirrorRuntime = null;
var codeMirrorRuntimePromise = null;
function loadCodeMirrorRuntime() {
  if (cachedCodeMirrorRuntime) return Promise.resolve(cachedCodeMirrorRuntime);
  if (!codeMirrorRuntimePromise) {
    codeMirrorRuntimePromise = import("./codemirror-runtime.mjs").then(function (mod) {
      cachedCodeMirrorRuntime = mod;
      return mod;
    });
  }
  return codeMirrorRuntimePromise;
}

function computeEditorAnchorRect(view, main, hostRef) {
  var startCoords = view.coordsAtPos(main.from);
  var endCoords = view.coordsAtPos(main.to);
  if (!startCoords || !endCoords) {
    return hostRef.current ? hostRef.current.getBoundingClientRect() : null;
  }
  return {
    left: Math.min(startCoords.left, endCoords.left),
    top: Math.min(startCoords.top, endCoords.top),
    right: Math.max(startCoords.right, endCoords.right),
    bottom: Math.max(startCoords.bottom, endCoords.bottom),
    width: Math.max(20, Math.abs(endCoords.right - startCoords.left)),
    height: Math.max(18, Math.abs(endCoords.bottom - startCoords.top)),
  };
}

function readEditorClientRects(fallbackRect) {
  var domSel = typeof window !== "undefined" && window.getSelection ? window.getSelection() : null;
  if (domSel && !domSel.isCollapsed && domSel.rangeCount) {
    return Array.prototype.slice.call(domSel.getRangeAt(0).getClientRects());
  }
  return fallbackRect ? [fallbackRect] : [];
}

function createEditorSelectionApi(viewRef, hostRef) {
  return {
    getSelectionSnapshot: function () {
      var currentView = viewRef.current;
      var main = currentView && currentView.state.selection.main;
      if (!currentView || !main || main.empty) return null;
      var doc = currentView.state.doc;
      var text = doc.sliceString(main.from, main.to);
      if (!text.trim()) return null;
      var fromLine = doc.lineAt(main.from);
      var toLine = doc.lineAt(main.to);
      var rect = computeEditorAnchorRect(currentView, main, hostRef);
      return {
        selectedText: text,
        startLine: fromLine.number,
        endLine: toLine.number,
        startCol: (main.from - fromLine.from) + 1,
        endCol: (main.to - toLine.from) + 1,
        beforeContext: doc.sliceString(Math.max(0, main.from - 260), main.from).trim(),
        afterContext: doc.sliceString(main.to, Math.min(doc.length, main.to + 260)).trim(),
        anchorRect: rect,
        clientRects: readEditorClientRects(rect),
      };
    },
    jumpToLine: function (lineNumber) {
      var currentView = viewRef.current;
      if (!currentView) return;
      var doc = currentView.state.doc;
      var safeLine = Math.max(1, Math.min(doc.lines, Number(lineNumber) || 1));
      var info = doc.line(safeLine);
      currentView.dispatch({ selection: { anchor: info.from, head: info.to }, scrollIntoView: true });
      currentView.focus();
    },
  };
}

(function (root) {
  "use strict";

  var useEffect = React.useEffect;
  var useRef = React.useRef;
  var useState = React.useState;
  function languageName(file) {
    var name = String(file && (file.name || file.path) || "").toLowerCase();
    var ext = name.indexOf(".") >= 0 ? name.split(".").pop() : "";
    if (ext === "py") return "python";
    if (["js", "jsx"].indexOf(ext) >= 0) return "javascript";
    if (["ts", "tsx"].indexOf(ext) >= 0) return "typescript";
    if (["html", "htm", "vue", "svelte"].indexOf(ext) >= 0) return "html";
    if (["css", "scss"].indexOf(ext) >= 0) return "css";
    if (ext === "json") return "json";
    if (["md", "mdx", "markdown"].indexOf(ext) >= 0) return "markdown";
    return ext || "text";
  }

  function isDark() {
    return document.documentElement.dataset.theme === "dark";
  }

  function Editor(props) {
    var dataStore = workbenchServices.data();
    dataStore.useVersion("shell");
    var pluginModules = Array.isArray(dataStore.state.pluginModules)
      ? dataStore.state.pluginModules : [];
    var codeAvailable = pluginModules.indexOf("code") >= 0;
    var [runtime, setRuntime] = useState(cachedCodeMirrorRuntime);
    var hostRef = useRef(null);
    var viewRef = useRef(null);
    var valueRef = useRef(String(props.value == null ? "" : props.value));
    var onChangeRef = useRef(props.onChange);
    var onSaveRef = useRef(props.onSave);
    var onSelectionCollapseRef = useRef(props.onSelectionCollapse);
    var themeCompartmentRef = useRef(null);
    var languageCompartmentRef = useRef(null);
    var applyingExternalRef = useRef(false);

    onChangeRef.current = props.onChange;
    onSaveRef.current = props.onSave;
    onSelectionCollapseRef.current = props.onSelectionCollapse;

    useEffect(function () {
      if (!codeAvailable || runtime) return undefined;
      var cancelled = false;
      loadCodeMirrorRuntime().then(function (mod) {
        if (!cancelled) setRuntime(mod);
      });
      return function () { cancelled = true; };
    }, [codeAvailable, runtime]);

    useEffect(function () {
      if (!codeAvailable || !hostRef.current) return undefined;
      if (!runtime) return undefined;
      var themeCompartment = new Compartment();
      var languageCompartment = new Compartment();
      themeCompartmentRef.current = themeCompartment;
      languageCompartmentRef.current = languageCompartment;
      var saveBinding = {
        key: "Mod-s",
        preventDefault: true,
        run: function () {
          if (onSaveRef.current) onSaveRef.current();
          return true;
        },
      };
      var view = runtime.createCodeMirrorView({
        EditorState: EditorState,
        doc: valueRef.current,
        dark: isDark(),
        lang: languageName(props.file),
        parent: hostRef.current,
        saveBinding: saveBinding,
        themeCompartment: themeCompartment,
        languageCompartment: languageCompartment,
        onUpdate: function (update) {
          if (update.selectionSet && update.state.selection.main.empty && onSelectionCollapseRef.current) {
            onSelectionCollapseRef.current();
          }
          if (!update.docChanged || applyingExternalRef.current) return;
          valueRef.current = update.state.doc.toString();
          if (onChangeRef.current) onChangeRef.current(valueRef.current);
        },
      });
      viewRef.current = view;
      if (props.editorApiRef) props.editorApiRef.current = createEditorSelectionApi(viewRef, hostRef);

      function updateTheme() {
        if (!viewRef.current || !themeCompartmentRef.current) return;
        viewRef.current.dispatch({
          effects: themeCompartmentRef.current.reconfigure(runtime.editorThemeExtensions(isDark())),
        });
      }
      window.addEventListener("cyrene-tweak-theme-change", updateTheme);
      return function () {
        window.removeEventListener("cyrene-tweak-theme-change", updateTheme);
        if (props.editorApiRef) props.editorApiRef.current = null;
        view.destroy();
        if (viewRef.current === view) viewRef.current = null;
      };
    }, [codeAvailable, runtime]);

    useEffect(function () {
      var view = viewRef.current;
      var next = String(props.value == null ? "" : props.value);
      valueRef.current = next;
      if (!view) return;
      var current = view.state.doc.toString();
      if (current === next) return;
      applyingExternalRef.current = true;
      view.dispatch({ changes: { from: 0, to: current.length, insert: next } });
      applyingExternalRef.current = false;
    }, [props.value]);

    useEffect(function () {
      var view = viewRef.current;
      var compartment = languageCompartmentRef.current;
      if (!view || !compartment || !runtime) return;
      view.dispatch({ effects: compartment.reconfigure(runtime.languageExtension(languageName(props.file))) });
    }, [runtime, props.file && (props.file.path || props.file.name)]);

    if (!codeAvailable) return null;
    return <div ref={hostRef} className="wbc-codemirror-host" aria-label={props.ariaLabel || workbenchServices.i18n().t("code.editor.textEditor", null, "Text editor")} />;
  }

  var turndown = new TurndownService({
    headingStyle: "atx",
    bulletListMarker: "-",
    codeBlockStyle: "fenced",
    emDelimiter: "*",
    strongDelimiter: "**",
  });
  turndown.use(gfm);
  turndown.addRule("cyreneInteractiveBlock", {
    filter: function (node) {
      return node.nodeType === 1 && node.hasAttribute("data-wbc-source");
    },
    replacement: function (_content, node) {
      var source = String(node.getAttribute("data-wbc-source") || "");
      try { source = decodeURIComponent(source); } catch (e) {}
      return "\n\n" + source.replace(/^\n+|\n+$/g, "") + "\n\n";
    },
  });

  function markdownFromElement(element) {
    if (!element) return "";
    return turndown.turndown(element.innerHTML)
      .replace(/\u00a0/g, " ")
      .replace(/\n{3,}/g, "\n\n");
  }

  root.CyreneCodeMirror = Object.freeze({
    Editor: Editor,
    languageName: languageName,
    markdownFromElement: markdownFromElement,
  });
})(window);
