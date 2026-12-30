import { WBC_ICONS, wbcT, wbcAttachmentTypeLabel } from "../../workbench-chat.jsx"
import { WbcFileVisual } from "./file-resources.jsx"
import { openFileContextMenu } from "../../shared/file-context-menu/index.jsx"
import { WbcComposerViewerSelectionChips } from "./viewer-selection-chips.jsx"

export function WbcComposerTopOverlay({ children }) { return children ? <div className="wbc-composer-overlay">{children}</div> : null; }

export function WbcComposerAttachmentView({ attachments, failedImagePreviews, setFailedImagePreviews, setAttachments, awaitingAnswer, leadingAttachment, viewerSelections, onUpdateViewerSelectionNote, onRemoveViewerSelection }) {
  var selections = Array.isArray(viewerSelections) ? viewerSelections : [];
  if (!attachments.length && !leadingAttachment && !selections.length) return null;
  return (
          <div className="wbc-attach-row">
            {leadingAttachment}
            <WbcComposerViewerSelectionChips
              items={selections}
              disabled={awaitingAnswer}
              onUpdateNote={onUpdateViewerSelectionNote}
              onRemove={onRemoveViewerSelection}
            />
            {attachments.map(function (file, i) {
              var isImg = file.kind === "image" || String(file.content_type || "").indexOf("image") === 0;
              var attachmentKey = String(file.id || file.url || i);
              var showImagePreview = isImg && file.url && !failedImagePreviews[attachmentKey];
              return (
                <div
                  className={"wbc-attach-card" + (showImagePreview ? " image" : " file")}
                  key={attachmentKey}
                  data-cyrene-context-menu="true"
                  onContextMenu={function (event) {
                    openFileContextMenu(event, file, {
                      trailingItems: awaitingAnswer ? [] : [{
                        id: "remove-attachment",
                        label: wbcT("workbenchChat.removeAttachment", "Remove attachment"),
                        icon: "x",
                        danger: true,
                        onSelect: function () { setAttachments(attachments.filter(function (_f, idx) { return idx !== i; })); },
                      }],
                    });
                  }}
                >
                  {showImagePreview
                    ? <img src={file.url} alt="" onError={function () {
                        setFailedImagePreviews(function (prev) {
                          return Object.assign({}, prev, { [attachmentKey]: true });
                        });
                      }} />
                    : <>
                        <WbcFileVisual file={file} className="wbc-composer-file-visual" />
                        <span className="wbc-attach-file-meta">
                          <b title={file.name}>{file.name || "file"}</b>
                          <small>{wbcAttachmentTypeLabel(file)}</small>
                        </span>
                      </>}
                  <button type="button" className="wbc-attach-x" disabled={awaitingAnswer} onClick={function () {
                    setAttachments(attachments.filter(function (_f, idx) { return idx !== i; }));
                  }} aria-label={wbcT("workbenchChat.removeAttachment", "Remove attachment")}>{WBC_ICONS.x}</button>
                </div>
              );
            })}
          </div>
        );
}
