import { WorkbenchChatModel, useWbcEffect, useWbcRef, useWbcState } from "../../workbench-chat.jsx"
import { WorkbenchChatRuntimes } from "./file-resources.jsx"
import { wbcCaptureRegionPngFile } from "./viewer-component-analyzer.mjs"
import { wbcBuildViewerSelectionFile, wbcNormalizeViewerSelection } from "./viewer-selection-model.mjs"
import { ViewerSelectionStore, wbcDispatchViewerAnalyzeSelection, wbcDispatchViewerRequestEdit } from "./viewer-selection-store.jsx"
import { WbcViewerMarqueeLayer, WbcViewerPinnedMarqueeBox } from "./viewer-region-selector.jsx"
import { WbcViewerQueuedRegions } from "./viewer-queued-regions.jsx"
import { WbcViewerInlineEditPopover, WbcViewerSelectionMenu } from "./viewer-selection-overlay.jsx"

function clearWindowSelection() {
  try {
    var sel = window.getSelection && window.getSelection();
    if (sel && typeof sel.removeAllRanges === "function") sel.removeAllRanges();
  } catch (error) {}
}

function uploadCropFile(cropSource, clientRect, fileName) {
  if (!cropSource || !clientRect) return Promise.resolve(null);
  var base = String(fileName || "region").replace(/\.[^.]+$/, "");
  return wbcCaptureRegionPngFile(cropSource, clientRect, base + "_region.png").then(function (pngFile) {
    if (!pngFile) return null;
    return WorkbenchChatModel.uploadFiles([pngFile]).then(function (uploaded) {
      return Array.isArray(uploaded) && uploaded[0] ? uploaded[0] : null;
    });
  }).catch(function () { return null; });
}

function resolveChatRunning(chatId) {
  if (!chatId || !WorkbenchChatRuntimes || typeof WorkbenchChatRuntimes.get !== "function") return false;
  var rt = WorkbenchChatRuntimes.get(chatId);
  return Boolean(rt && rt.running);
}

function patchVisualInState(setter, targetId, visualAttachment) {
  setter(function (prev) {
    if (!prev || prev.selection.id !== targetId) return prev;
    return { ...prev, selection: { ...prev.selection, visualAttachment: visualAttachment } };
  });
}

function finalizeViewerSelection(selection, noteOverride, pendingUploadRef, onBeforeDispatch) {
  var next = noteOverride !== undefined
    ? Object.assign({}, selection, { note: String(noteOverride || "").trim() })
    : Object.assign({}, selection);
  var pending = pendingUploadRef.current;
  var waitCrop = (pending && pending.id === next.id && pending.promise && !next.visualAttachment)
    ? pending.promise
    : Promise.resolve(next.visualAttachment || null);
  var waitSave = typeof onBeforeDispatch === "function"
    ? Promise.resolve(onBeforeDispatch()).catch(function () {})
    : Promise.resolve();
  return Promise.all([waitCrop, waitSave]).then(function (results) {
    if (results[0] && !next.visualAttachment) next.visualAttachment = results[0];
    return wbcNormalizeViewerSelection(next) || next;
  });
}

function focusTargetComposer(target) {
  window.requestAnimationFrame(function () {
    var root = target && target.el ? target.el : document;
    var ta = root && root.querySelector ? root.querySelector(".wbc-composer-textarea:not(:disabled)") : null;
    if (ta && typeof ta.focus === "function") ta.focus();
  });
}

function resolveControllerTarget(options) {
  if (typeof options.resolveTarget === "function") {
    var res = options.resolveTarget();
    if (res && typeof res === "object") return { chatId: String(res.chatId || ""), draftNs: String(res.draftNs || ""), el: res.el || null };
  }
  if (typeof options.resolveChatId === "function") {
    return { chatId: String(options.resolveChatId() || ""), draftNs: "", el: null };
  }
  return { chatId: String(options.ownerChatId || ""), draftNs: "", el: null };
}

function computePinnedStageBox(clientRect, stageRect) {
  if (!clientRect || !stageRect) return null;
  return {
    left: clientRect.left - stageRect.left,
    top: clientRect.top - stageRect.top,
    width: clientRect.width,
    height: clientRect.height,
  };
}

function selectionMatchesViewerFile(sel, file) {
  var target = sel && sel.file;
  if (!target || !file) return false;
  if (target.path && file.path && String(target.path) === String(file.path)) return true;
  if (target.attachmentId && file.id && String(target.attachmentId) === String(file.id)) return true;
  if (target.url && file.url && String(target.url) === String(file.url)) return true;
  return Boolean(target.name && file.name && String(target.name) === String(file.name));
}

function hasVisualHighlight(item) {
  if (!item || !item.locator) return false;
  if (item.kind === "region") return Boolean(item.locator.bbox);
  return Array.isArray(item.locator.highlightRects) && item.locator.highlightRects.length > 0;
}

function useQueuedRegionsForFile(file, optionsRef) {
  var [regions, setRegions] = useWbcState([]);
  var fileKey = file ? String(file.url || file.path || file.id || file.name || "") : "";
  useWbcEffect(function () {
    function sync() {
      var target = resolveControllerTarget(optionsRef.current);
      var all = ViewerSelectionStore.get(target.chatId, target.draftNs);
      setRegions(all.filter(function (item) {
        return hasVisualHighlight(item) && selectionMatchesViewerFile(item, file);
      }));
    }
    sync();
    var timer = window.setTimeout(sync, 120);
    var unsub = ViewerSelectionStore.subscribeAny ? ViewerSelectionStore.subscribeAny(sync) : function () {};
    return function () { window.clearTimeout(timer); unsub(); };
  }, [fileKey]);
  return regions;
}

function useViewerSelectionController(options) {
  var file = options.file, format = options.format;
  var optionsRef = useWbcRef(options);
  optionsRef.current = options;
  var [marqueeMode, setMarqueeMode] = useWbcState(false);
  var [pinnedBox, setPinnedBox] = useWbcState(null);
  var [activeMenu, setActiveMenu] = useWbcState(null);
  var [inlineEdit, setInlineEdit] = useWbcState(null);
  var pendingUploadRef = useWbcRef({ id: "", promise: null });
  var mountedRef = useWbcRef(true);
  var queuedRegions = useQueuedRegionsForFile(file, optionsRef);

  useWbcEffect(function () {
    mountedRef.current = true;
    return function () { mountedRef.current = false; };
  }, []);
  useWbcEffect(function () {
    setMarqueeMode(false); setPinnedBox(null); setActiveMenu(null); setInlineEdit(null);
  }, [file && (file.url || file.path || file.name)]);

  function closeAll() { setActiveMenu(null); setInlineEdit(null); setPinnedBox(null); }

  function presentSelection(rawSelection, anchorRect, cropTask) {
    var base = Object.assign({}, rawSelection, { file: rawSelection.file || wbcBuildViewerSelectionFile(file, format) });
    var normalized = wbcNormalizeViewerSelection(base);
    if (!normalized || !anchorRect) { setPinnedBox(null); return; }
    if (normalized.kind !== "region") setPinnedBox(null);
    setInlineEdit(null);
    setActiveMenu({ selection: normalized, anchorRect: anchorRect });
    if (!cropTask) { pendingUploadRef.current = { id: "", promise: null }; return; }
    var targetId = normalized.id;
    pendingUploadRef.current = {
      id: targetId,
      promise: Promise.resolve(cropTask).then(function (visual) {
        if (visual && mountedRef.current) {
          patchVisualInState(setActiveMenu, targetId, visual);
          patchVisualInState(setInlineEdit, targetId, visual);
        }
        return visual;
      }),
    };
  }

  function handleMarqueeComplete(clientRect, stageRect) {
    // Stay in marquee mode until the user explicitly toggles it off.
    setPinnedBox(computePinnedStageBox(clientRect, stageRect));
    if (typeof options.analyzeMarquee !== "function") { setPinnedBox(null); return; }
    Promise.resolve(options.analyzeMarquee(clientRect, stageRect)).then(function (analyzed) {
      if (!analyzed || !mountedRef.current) { if (mountedRef.current) setPinnedBox(null); return; }
      var cropTask = analyzed.cropSource ? uploadCropFile(analyzed.cropSource, clientRect, file && file.name) : null;
      presentSelection({
        kind: "region", file: wbcBuildViewerSelectionFile(file, format),
        locator: analyzed.locator || {}, selectedText: analyzed.selectedText || "",
        beforeContext: analyzed.beforeContext || "", afterContext: analyzed.afterContext || "",
        components: analyzed.components || [],
      }, clientRect, cropTask);
    });
  }

  function dispatchFrom(source, noteOverride, onReady) {
    if (!source) return;
    var target = resolveControllerTarget(options);
    setActiveMenu(null);
    setInlineEdit(null);
    clearWindowSelection();
    finalizeViewerSelection(source.selection, noteOverride, pendingUploadRef, options.onBeforeDispatch).then(function (ready) {
      onReady(ready, target);
      if (mountedRef.current) setPinnedBox(null);
    });
  }

  return {
    marqueeMode: marqueeMode,
    pinnedBox: pinnedBox,
    queuedRegions: queuedRegions,
    toggleMarquee: function () { setMarqueeMode(function (p) { return !p; }); closeAll(); },
    exitMarquee: function () { setMarqueeMode(false); closeAll(); },
    activeMenu: activeMenu, inlineEdit: inlineEdit,
    isRunning: resolveChatRunning(resolveControllerTarget(options).chatId),
    presentSelection: presentSelection, closeAll: closeAll, handleMarqueeComplete: handleMarqueeComplete,
    openInlineEdit: function () { if (activeMenu) { setInlineEdit(activeMenu); setActiveMenu(null); } },
    queueCurrent: function () { dispatchFrom(activeMenu, undefined, function (r, t) { ViewerSelectionStore.add(t.chatId, r, t.draftNs); focusTargetComposer(t); }); },
    queueInlineWithNote: function (n) { dispatchFrom(inlineEdit, n, function (r, t) { ViewerSelectionStore.add(t.chatId, r, t.draftNs); focusTargetComposer(t); }); },
    sendEditNow: function (n) { dispatchFrom(inlineEdit, n, function (r, t) { wbcDispatchViewerRequestEdit({ chatId: t.chatId, selection: r, message: "" }); }); },
    analyzeCurrentSelection: function () { dispatchFrom(activeMenu, undefined, function (r, t) { wbcDispatchViewerAnalyzeSelection({ chatId: t.chatId, selection: r }); }); },
  };
}

function WbcViewerSelectionOverlays({ controller, stageRef }) {
  if (!controller) return null;
  var marqueeLayerActive = Boolean(controller.marqueeMode && !controller.inlineEdit);
  var activeTextSel = (controller.inlineEdit && controller.inlineEdit.selection) || null;
  return (
    <>
      <WbcViewerQueuedRegions
        selections={controller.queuedRegions}
        activeSelection={activeTextSel}
        stageRef={stageRef}
      />
      <WbcViewerPinnedMarqueeBox box={controller.pinnedBox} stageRef={stageRef} />
      <WbcViewerMarqueeLayer
        active={marqueeLayerActive}
        allowEscapeExit={!controller.activeMenu && !controller.inlineEdit}
        stageRef={stageRef}
        onDragStart={controller.closeAll}
        onComplete={controller.handleMarqueeComplete}
        onCancel={controller.exitMarquee}
      />
      <WbcViewerSelectionMenu
        selection={controller.activeMenu && controller.activeMenu.selection}
        anchorRect={controller.activeMenu && controller.activeMenu.anchorRect}
        stageRef={stageRef}
        onRequestEdit={controller.openInlineEdit}
        onQueueSelection={controller.queueCurrent}
        onAnalyze={controller.analyzeCurrentSelection}
        onClose={controller.closeAll}
      />
      <WbcViewerInlineEditPopover
        selection={controller.inlineEdit && controller.inlineEdit.selection}
        anchorRect={controller.inlineEdit && controller.inlineEdit.anchorRect}
        stageRef={stageRef}
        isRunning={controller.isRunning}
        onSendNow={controller.sendEditNow}
        onQueueWithNote={controller.queueInlineWithNote}
        onClose={controller.closeAll}
      />
    </>
  );
}

export { WbcViewerSelectionOverlays, useViewerSelectionController }
