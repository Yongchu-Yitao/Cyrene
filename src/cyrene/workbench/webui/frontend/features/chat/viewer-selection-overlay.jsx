import { WBC_ICONS, useWbcEffect, useWbcLayoutEffect, useWbcRef, useWbcState, wbcT } from "../../workbench-chat.jsx"
import { readPortalTheme, useBrowserOverlayGuard } from "../../shared/overlay/anchored-popover.jsx"
import { useWbcAnimatedPresence } from "./conversation-panel-ui.jsx"
import { WbcFileVisual } from "./file-resources.jsx"
import { wbcClampPopoverPosition, wbcFormatViewerLocator, wbcViewerSelectionSummaryText } from "./viewer-selection-model.mjs"

function viewportBounds(stageRef) {
  var winW = Number(window.innerWidth) || 1200;
  var winH = Number(window.innerHeight) || 800;
  var stage = stageRef && stageRef.current;
  if (stage && typeof stage.getBoundingClientRect === "function") {
    var rect = stage.getBoundingClientRect();
    if (rect.width > 120 && rect.height > 120) {
      return {
        left: Math.max(0, rect.left),
        top: Math.max(0, rect.top),
        right: Math.min(winW, rect.right),
        bottom: Math.min(winH, rect.bottom),
      };
    }
  }
  return { left: 0, top: 0, right: winW, bottom: winH };
}

function stopPortalBubble(event) {
  event.stopPropagation();
}

function WbcViewerSelectionMenu({ selection, anchorRect, stageRef, onRequestEdit, onQueueSelection, onAnalyze, onClose }) {
  var menuRef = useWbcRef(null);
  var open = Boolean(selection && anchorRect);
  var presence = useWbcAnimatedPresence(open, 140);
  var snapRef = useWbcRef({ selection: selection, anchorRect: anchorRect });
  if (open) snapRef.current = { selection: selection, anchorRect: anchorRect };
  useBrowserOverlayGuard(Boolean(presence.mounted && snapRef.current.selection));
  var [pos, setPos] = useWbcState(function () {
    return anchorRect
      ? wbcClampPopoverPosition(anchorRect, viewportBounds(stageRef), 176, 132, 8)
      : { left: 0, top: 0, placement: "below" };
  });

  useWbcLayoutEffect(function () {
    if (!selection || !anchorRect) return;
    var node = menuRef.current;
    var w = (node && node.offsetWidth) || 176;
    var h = (node && node.offsetHeight) || 132;
    setPos(wbcClampPopoverPosition(anchorRect, viewportBounds(stageRef), w, h, 8));
  }, [selection, anchorRect]);

  useWbcEffect(function () {
    if (!open) return undefined;
    function onPointerDown(event) {
      if (menuRef.current && menuRef.current.contains(event.target)) return;
      if (onClose) onClose();
    }
    function onKeyDown(event) {
      if (event.key === "Escape" && onClose) onClose();
    }
    document.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("keydown", onKeyDown);
    return function () {
      document.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, onClose]);

  if (!presence.mounted || !snapRef.current.selection || typeof ReactDOM === "undefined" || !document.body) return null;
  var portalTheme = readPortalTheme();
  return ReactDOM.createPortal((
    <div
      className="wb-item-context-layer wbc-selection-menu-layer"
      style={portalTheme}
      data-cyrene-context-menu="true"
      onMouseUp={stopPortalBubble}
      onKeyUp={stopPortalBubble}
    >
      <div
        ref={menuRef}
        className={"wb-item-context-menu wbc-viewer-selection-menu " + pos.placement + (presence.closing ? " is-closing" : "")}
        style={Object.assign({}, portalTheme, { left: pos.left + "px", top: pos.top + "px" })}
        role="menu"
        aria-label={wbcT("workbenchChat.selection.actions", "Selection actions")}
        onContextMenu={function (event) { event.preventDefault(); }}
      >
        <button
          type="button"
          role="menuitem"
          className="is-accent"
          onMouseDown={function (event) { event.preventDefault(); }}
          onClick={onRequestEdit}
        >
          {WBC_ICONS.edit}
          <span>{wbcT("workbenchChat.viewerSelect.requestEdit", "Request edit")}</span>
        </button>
        <button
          type="button"
          role="menuitem"
          onMouseDown={function (event) { event.preventDefault(); }}
          onClick={onQueueSelection}
        >
          {WBC_ICONS.plus}
          <span>{wbcT("workbenchChat.viewerSelect.quoteToComposer", "Quote to input")}</span>
        </button>
        <div className="wb-item-context-separator" role="separator" />
        <button
          type="button"
          role="menuitem"
          onMouseDown={function (event) { event.preventDefault(); }}
          onClick={onAnalyze}
        >
          {WBC_ICONS.chat}
          <span>{wbcT("workbenchChat.viewerSelect.analyze", "Analyze")}</span>
        </button>
      </div>
    </div>
  ), document.body);
}

function WbcViewerInlineEditQuote({ selection, onClose }) {
  var summary = wbcViewerSelectionSummaryText(selection, wbcT);
  var locatorLabel = wbcFormatViewerLocator(selection, wbcT);
  var fileName = (selection.file && selection.file.name) || "file";
  var metaLine = [locatorLabel, fileName].filter(Boolean).join(" · ");
  var thumbUrl = selection.visualAttachment && selection.visualAttachment.url;
  return (
    <div className="wbc-side-chat-quote is-in-composer wbc-viewer-edit-quote">
      <div className="wbc-side-chat-quote-card wbc-attach-card file">
        {thumbUrl
          ? <img className="wbc-viewer-quote-thumb" src={thumbUrl} alt="" />
          : <WbcFileVisual file={selection.file} className="wbc-composer-file-visual" />}
        <span className="wbc-attach-file-meta">
          <b title={summary}>{summary}</b>
          <small title={metaLine}>{metaLine}</small>
        </span>
        <button type="button" className="wbc-attach-x" onClick={onClose} aria-label={wbcT("common.close", "Close")}>
          {WBC_ICONS.x}
        </button>
      </div>
    </div>
  );
}

function useInlineEditFocus(selection, inputRef, setNote) {
  useWbcEffect(function () {
    if (!selection) return undefined;
    setNote(String(selection.note || ""));
    var timer = window.setTimeout(function () {
      if (inputRef.current) inputRef.current.focus();
    }, 20);
    return function () { window.clearTimeout(timer); };
  }, [selection && selection.id]);
}

function resolveInlineEditCopy(isRunning) {
  return {
    sendLabel: isRunning ? wbcT("workbenchChat.sendGuidance", "Send guidance") : wbcT("workbenchChat.send", "Send"),
    hintLabel: isRunning ? wbcT("workbenchChat.viewerSelect.enterSteer", "Enter to steer") : wbcT("workbenchChat.viewerSelect.enterSend", "Enter to send"),
  };
}

function handleInlineEditKeyDown(event, trimmed, onSendNow) {
  if (event.key !== "Enter" || event.shiftKey || (event.nativeEvent && event.nativeEvent.isComposing)) return;
  event.preventDefault();
  if (trimmed && onSendNow) onSendNow(trimmed);
}

function computeInlineEditPos(anchorRect, stageRef, cardRef) {
  if (!anchorRect) return { left: 0, top: 0, placement: "below" };
  var bounds = viewportBounds(stageRef);
  var maxW = Math.min(368, Math.max(260, (bounds.right - bounds.left) - 24));
  var w = Math.min(maxW, (cardRef && cardRef.current && cardRef.current.offsetWidth) || maxW);
  var h = (cardRef && cardRef.current && cardRef.current.offsetHeight) || 210;
  return wbcClampPopoverPosition(anchorRect, bounds, w, h, 10);
}

function WbcViewerInlineEditPopover({ selection, anchorRect, stageRef, isRunning, onSendNow, onQueueWithNote, onClose }) {
  var cardRef = useWbcRef(null);
  var inputRef = useWbcRef(null);
  var open = Boolean(selection && anchorRect);
  var presence = useWbcAnimatedPresence(open, 150);
  var snapRef = useWbcRef({ selection: selection, anchorRect: anchorRect });
  if (open) snapRef.current = { selection: selection, anchorRect: anchorRect };
  var [note, setNote] = useWbcState("");
  var [pos, setPos] = useWbcState(function () { return computeInlineEditPos(anchorRect, stageRef, null); });

  useWbcLayoutEffect(function () {
    if (!selection || !anchorRect) return;
    setPos(computeInlineEditPos(anchorRect, stageRef, cardRef));
  }, [selection, anchorRect, note]);

  useInlineEditFocus(selection, inputRef, setNote);
  var activeSel = open ? selection : snapRef.current.selection;
  useBrowserOverlayGuard(Boolean(presence.mounted && activeSel));
  if (!presence.mounted || !activeSel || typeof ReactDOM === "undefined" || !document.body) return null;

  var portalTheme = readPortalTheme();
  var trimmed = note.trim();
  var copy = resolveInlineEditCopy(isRunning);

  return ReactDOM.createPortal((
    <div
      className="wb-item-context-layer wbc-selection-menu-layer"
      style={portalTheme}
      data-cyrene-context-menu="true"
      onMouseUp={stopPortalBubble}
      onKeyUp={stopPortalBubble}
    >
      <div
        ref={cardRef}
        className={"wbc-viewer-inline-edit wbc-composer compact" + (presence.closing ? " is-closing" : "")}
        style={Object.assign({}, portalTheme, { left: pos.left + "px", top: pos.top + "px" })}
        role="dialog"
        aria-label={wbcT("workbenchChat.viewerSelect.requestEdit", "Request edit")}
      >
        <div className="wbc-composer-box">
          <WbcViewerInlineEditQuote selection={activeSel} onClose={onClose} />
          <textarea
            ref={inputRef}
            rows={2}
            value={note}
            onChange={function (event) { setNote(event.target.value); }}
            onKeyDown={function (event) { handleInlineEditKeyDown(event, trimmed, onSendNow); }}
            placeholder={wbcT("workbenchChat.viewerSelect.editPlaceholder", "Describe the change you want…")}
          />
          <div className="wbc-composer-actions wbc-viewer-edit-actions">
            <span className="wbc-viewer-edit-hint">{copy.hintLabel}</span>
            <button type="button" className="wb-btn ghost wbc-viewer-queue-btn" onClick={function () { if (onQueueWithNote) onQueueWithNote(trimmed); }}>
              {wbcT("workbenchChat.viewerSelect.addToQueue", "Add to queue")}
            </button>
            <button type="button" className="wbc-send" disabled={!trimmed} onClick={function () { if (trimmed && onSendNow) onSendNow(trimmed); }} title={copy.sendLabel} aria-label={copy.sendLabel}>
              {WBC_ICONS.send}
            </button>
          </div>
        </div>
      </div>
    </div>
  ), document.body);
}

export { WbcViewerInlineEditPopover, WbcViewerSelectionMenu }
