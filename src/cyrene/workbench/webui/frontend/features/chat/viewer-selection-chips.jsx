import { WBC_ICONS, useWbcState, wbcT } from "../../workbench-chat.jsx"
import { WbcFileVisual } from "./file-resources.jsx"
import { wbcFormatViewerLocator, wbcViewerSelectionSummaryText } from "./viewer-selection-model.mjs"
import { wbcDispatchViewerJumpTo } from "./viewer-selection-store.jsx"

function viewerChipDisplay(item) {
  var summary = wbcViewerSelectionSummaryText(item, wbcT);
  var locator = wbcFormatViewerLocator(item, wbcT);
  var fileName = (item.file && item.file.name) || "file";
  return {
    title: item.note || summary,
    meta: [locator, fileName].filter(Boolean).join(" · "),
    thumbUrl: item.visualAttachment && item.visualAttachment.url,
  };
}

function WbcComposerViewerSelectionChip({ item, disabled, onUpdateNote, onRemove, onJump }) {
  var [expanded, setExpanded] = useWbcState(false);
  var view = viewerChipDisplay(item);
  function toggleExpanded() { setExpanded(function (prev) { return !prev; }); }

  return (
    <div className={"wbc-side-chat-quote is-in-composer wbc-viewer-selection-chip" + (expanded ? " is-expanded" : "")}>
      <div className="wbc-side-chat-quote-card wbc-attach-card file">
        <button
          type="button"
          className="wbc-side-chat-quote-trigger"
          onClick={toggleExpanded}
          aria-expanded={expanded}
        >
          {view.thumbUrl
            ? <img className="wbc-viewer-quote-thumb" src={view.thumbUrl} alt="" />
            : <WbcFileVisual file={item.file} className="wbc-composer-file-visual" />}
          <span className="wbc-attach-file-meta">
            <b title={view.title}>{view.title}</b>
            <small title={view.meta}>{view.meta}</small>
          </span>
        </button>
        <button
          type="button"
          className="wbc-attach-x wbc-side-chat-quote-chevron wbc-viewer-chip-chevron"
          onClick={toggleExpanded}
          aria-expanded={expanded}
          aria-label={expanded ? wbcT("common.collapse", "Collapse") : wbcT("common.expand", "Expand")}
        >
          {WBC_ICONS.chevronDown}
        </button>
        <button
          type="button"
          className="wbc-attach-x"
          disabled={disabled}
          onClick={function () { if (onRemove) onRemove(item.id); }}
          aria-label={wbcT("workbenchChat.viewerSelect.removeSelection", "Remove quoted selection")}
        >
          {WBC_ICONS.x}
        </button>
      </div>
      <div className={"wbc-activity-group-collapse" + (expanded ? " open" : "")} aria-hidden={!expanded}>
        <div className="wbc-activity-group-collapse-inner">
          <div className="wbc-side-chat-quote-body wbc-viewer-chip-body">
            {item.selectedText ? <p className="wbc-viewer-chip-excerpt">{item.selectedText}</p> : null}
            {view.thumbUrl ? <img className="wbc-viewer-chip-preview" src={view.thumbUrl} alt="" /> : null}
            <div className="wbc-viewer-chip-note-row">
              <input
                type="text"
                className="wbc-viewer-chip-note-input"
                disabled={disabled}
                value={String(item.note || "")}
                onChange={function (event) { if (onUpdateNote) onUpdateNote(item.id, event.target.value); }}
                placeholder={wbcT("workbenchChat.viewerSelect.chipNotePlaceholder", "Add edit note for this selection…")}
              />
              <button
                type="button"
                className="wb-btn ghost wbc-viewer-chip-jump"
                onClick={function () {
                  if (onJump) onJump(item);
                  else wbcDispatchViewerJumpTo({ selection: item });
                }}
              >
                {wbcT("workbenchChat.viewerSelect.locateInViewer", "Locate")}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function WbcComposerViewerSelectionChips({ items, disabled, onUpdateNote, onRemove, onJump }) {
  if (!Array.isArray(items) || !items.length) return null;
  return (
    <>
      {items.map(function (item) {
        return (
          <WbcComposerViewerSelectionChip
            key={item.id}
            item={item}
            disabled={disabled}
            onUpdateNote={onUpdateNote}
            onRemove={onRemove}
            onJump={onJump}
          />
        );
      })}
    </>
  );
}

function WbcMessageViewerSelections({ selections, onOpenFile }) {
  var list = Array.isArray(selections) ? selections : [];
  if (!list.length) return null;
  return (
    <div className="wbc-msg-viewer-selections">
      {list.map(function (item, index) {
        var summary = wbcViewerSelectionSummaryText(item, wbcT);
        var title = item.note || summary;
        var locator = wbcFormatViewerLocator(item, wbcT);
        var fileName = item.file && item.file.name || "file";
        var meta = [locator, fileName].filter(Boolean).join(" · ");
        var thumbUrl = item.visualAttachment && item.visualAttachment.url;
        return (
          <button
            type="button"
            key={String(item.id || index)}
            className="wbc-msg-viewer-sel-card"
            onClick={function () {
              if (onOpenFile && item.file && (item.file.url || item.file.path)) {
                onOpenFile(item.file);
              }
              wbcDispatchViewerJumpTo({ selection: item });
            }}
            title={wbcT("workbenchChat.viewerSelect.locateInViewer", "Locate")}
          >
            {thumbUrl
              ? <img className="wbc-viewer-quote-thumb" src={thumbUrl} alt="" />
              : <WbcFileVisual file={item.file} className="wbc-composer-file-visual" />}
            <span className="wbc-attach-file-meta">
              <b>{title}</b>
              <small>{meta}</small>
            </span>
          </button>
        );
      })}
    </div>
  );
}

export { WbcComposerViewerSelectionChips, WbcMessageViewerSelections }
