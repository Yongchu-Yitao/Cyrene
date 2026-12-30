import { WBC_ICONS, useWbcState, wbcAttachmentTypeLabel, wbcFileViewKind, wbcT } from "../../workbench-chat.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"
import { WbcFileVisual, wbcCanOpenExternally, wbcDownloadLink } from "./file-resources.jsx"
import { openFileContextMenu } from "../../shared/file-context-menu/index.jsx"
import { fileSurfaceContextProps } from "../../shared/file-context-menu/surface-helpers.jsx"
import { wbcFileDragHandlers } from "./file-pointer-drag.jsx"

var WBC_GALLERY_COLLAPSED_LIMIT = 4;

function wbcAttachmentKey(file, index) {
  return String((file && (file.id || file.url || file.path || file.name)) || index) + ":" + index;
}

function wbcIsInlineImageFile(file) {
  return !!(file && file.url && wbcFileViewKind(file) === "image");
}

function WbcInlineAttachmentActions({ file }) {
  return (
    <span className="wbc-inline-image-actions">
      {wbcCanOpenExternally(file) ? (
        <a
          className="wbc-inline-image-action"
          href={file.url}
          target="_blank"
          rel="noreferrer"
          draggable="false"
          title={wbcT("workbenchChat.viewerOpenExternal", "Open in a new window")}
          aria-label={wbcT("workbenchChat.viewerOpenExternal", "Open in a new window")}
        >{WBC_ICONS.openExternal}</a>
      ) : null}
      {wbcDownloadLink(file, {
        className: "wbc-inline-image-action",
        draggable: "false",
        "aria-label": wbcT("workbenchChat.download", "Download"),
      })}
    </span>
  );
}

function wbcImageTileTitle(hasOverflow, extraCount) {
  if (hasOverflow) {
    return wbcT("workbenchChat.showMoreImages", "Show {count} more images", { count: extraCount });
  }
  return wbcT("workbenchChat.viewInSide", "View on the right");
}

function WbcInlineImageOverlay({ file, hasOverflow, hideName }) {
  if (hasOverflow) return null;
  return (
    <>
      <WbcInlineAttachmentActions file={file} />
      {hideName ? null : (
        <span className="wbc-inline-image-caption" title={file.name}>
          {file.name || "image"}
        </span>
      )}
    </>
  );
}

function WbcInlineImageAttachment({ file, onOpenFile, setImageFailed, hideName, extraCount, onExpand }) {
  var open = function () { if (onOpenFile && file.url) onOpenFile(file); };
  var hasOverflow = extraCount > 0 && typeof onExpand === "function";
  var alt = file.name || wbcT("workbenchChat.attachmentType.image", "Image");
  return (
    <div
      className={"wbc-inline-image" + (hasOverflow ? " has-overflow" : "")}
      {...fileSurfaceContextProps(file, { onPreview: open })}
      {...wbcFileDragHandlers(file)}
    >
      <button
        type="button"
        className="wbc-inline-image-preview"
        data-file-drag-handle=""
        onClick={hasOverflow ? onExpand : open}
        title={wbcImageTileTitle(hasOverflow, extraCount)}
      >
        <img
          src={file.url}
          alt={alt}
          draggable="false"
          onError={function () { if (setImageFailed) setImageFailed(true); }}
        />
        {hasOverflow ? (
          <span className="wbc-inline-image-overflow" aria-hidden="true">
            <b>{"+" + extraCount}</b>
          </span>
        ) : null}
      </button>
      <WbcInlineImageOverlay file={file} hasOverflow={hasOverflow} hideName={hideName} />
    </div>
  );
}

function WbcInlineMediaAttachment({ file, onOpenFile, viewKind }) {
  var open = function () { if (onOpenFile && file.url) onOpenFile(file); };
  return (
    <div
      className={"wbc-inline-media " + viewKind}
      data-cyrene-context-menu="true"
      onContextMenu={function (event) { openFileContextMenu(event, file, { onPreview: onOpenFile && file.url ? open : null }); }}
      {...wbcFileDragHandlers(file)}
    >
      {viewKind === "video"
        ? <video src={file.url} controls preload="metadata" playsInline draggable="false" />
        : <audio src={file.url} controls preload="metadata" draggable="false" />}
      <div className="wbc-inline-media-footer">
        <button type="button" data-file-drag-handle="" onClick={open} title={wbcT("workbenchChat.viewInSide", "View on the right")}>
          {file.name || viewKind}
        </button>
        <WbcInlineAttachmentActions file={file} />
      </div>
    </div>
  );
}

function wbcPrewarmPdfAsset(file) {
  if (!file || wbcFileViewKind(file) !== "pdf") return;
  try {
    var pdf = workbenchServices.pdf();
    if (pdf && !pdf.lib && typeof pdf.ensureReady === "function") {
      pdf.ensureReady().catch(function () {});
    }
  } catch (error) {}
}

function WbcGenericAttachment({ file, onOpenFile }) {
  var open = function () { if (onOpenFile && file.url) onOpenFile(file); };
  var prewarm = function () { wbcPrewarmPdfAsset(file); };
  var canOpen = !!(onOpenFile && file.url);
  var dragHandlers = wbcFileDragHandlers(file);
  var content = (
    <>
      <WbcFileVisual file={file} />
      <span className="wbc-attach-file-meta">
        <b title={file.name}>{file.name || "file"}</b>
        <small>{wbcAttachmentTypeLabel(file)}</small>
      </span>
      {canOpen ? (
        <span className="wbc-attach-file-open">
          <span>{wbcT("workbenchChat.openPreview", "Open preview")}</span>
          {WBC_ICONS.chevronsRight}
        </span>
      ) : null}
    </>
  );
  var openMenu = function (event) { openFileContextMenu(event, file, { onPreview: canOpen ? open : null }); };
  if (!canOpen) return <div className="wbc-attach-file" data-cyrene-context-menu="true" onContextMenu={openMenu} {...dragHandlers}>{content}</div>;
  return (
    <button type="button" className="wbc-attach-file" data-cyrene-context-menu="true" data-file-drag-handle="" onContextMenu={openMenu} onPointerEnter={prewarm} onFocus={prewarm} onClick={open} title={wbcT("workbenchChat.viewInSide", "View on the right")} {...dragHandlers}>
      {content}
    </button>
  );
}

function WbcMessageAttachment({ file, onOpenFile }) {
  var [imageFailed, setImageFailed] = useWbcState(false);
  var viewKind = wbcFileViewKind(file);
  if (viewKind === "image" && file.url && !imageFailed) {
    return <WbcInlineImageAttachment file={file} onOpenFile={onOpenFile} setImageFailed={setImageFailed} />;
  }
  if ((viewKind === "video" || viewKind === "audio") && file.url) {
    return <WbcInlineMediaAttachment file={file} onOpenFile={onOpenFile} viewKind={viewKind} />;
  }
  return <WbcGenericAttachment file={file} onOpenFile={onOpenFile} />;
}

function wbcGalleryCountClass(count) {
  if (count === 2) return "count-2";
  if (count === 3) return "count-3";
  return "count-4";
}

function WbcUserImageGallery({ items, onOpenFile, onImageFailed }) {
  var [expanded, setExpanded] = useWbcState(false);
  if (!items.length) return null;
  if (items.length === 1) {
    var single = items[0];
    return (
      <div className="wbc-user-media-single">
        <WbcInlineImageAttachment
          key={single.key}
          file={single.file}
          onOpenFile={onOpenFile}
          setImageFailed={function () { onImageFailed(single.key); }}
        />
      </div>
    );
  }
  var canCollapse = items.length > WBC_GALLERY_COLLAPSED_LIMIT;
  var hasOverflow = !expanded && canCollapse;
  var visible = hasOverflow ? items.slice(0, WBC_GALLERY_COLLAPSED_LIMIT) : items;
  var extraCount = hasOverflow ? items.length - WBC_GALLERY_COLLAPSED_LIMIT : 0;
  var countClass = wbcGalleryCountClass(visible.length);
  return (
    <div className="wbc-user-media-group">
      <div className={"wbc-user-media-grid " + countClass}>
        {visible.map(function (item, idx) {
          var isOverflowTile = hasOverflow && idx === visible.length - 1;
          return (
            <WbcInlineImageAttachment
              key={item.key}
              file={item.file}
              onOpenFile={onOpenFile}
              hideName={visible.length >= 3}
              extraCount={isOverflowTile ? extraCount : 0}
              onExpand={isOverflowTile ? function () { setExpanded(true); } : null}
              setImageFailed={function () { onImageFailed(item.key); }}
            />
          );
        })}
      </div>
      {expanded && canCollapse ? (
        <button type="button" className="wbc-user-media-collapse" onClick={function () { setExpanded(false); }}>
          {wbcT("workbenchChat.collapseImages", "Collapse")}
        </button>
      ) : null}
    </div>
  );
}

function WbcUserAttachments({ attachments, onOpenFile }) {
  var [failedKeys, setFailedKeys] = useWbcState({});
  var list = Array.isArray(attachments) ? attachments : [];
  if (!list.length) return null;
  var imageItems = [];
  var otherItems = [];
  for (var i = 0; i < list.length; i += 1) {
    var file = list[i];
    var key = wbcAttachmentKey(file, i);
    if (wbcIsInlineImageFile(file) && !failedKeys[key]) {
      imageItems.push({ file: file, key: key });
    } else {
      otherItems.push({ file: file, key: key });
    }
  }
  function markFailed(key) {
    setFailedKeys(function (prev) {
      if (prev[key]) return prev;
      var next = Object.assign({}, prev);
      next[key] = true;
      return next;
    });
  }
  return (
    <div className="wbc-user-attachments">
      <WbcUserImageGallery items={imageItems} onOpenFile={onOpenFile} onImageFailed={markFailed} />
      {otherItems.length > 0 ? (
        <div className="wbc-user-file-list">
          {otherItems.map(function (item) {
            return <WbcMessageAttachment key={item.key} file={item.file} onOpenFile={onOpenFile} />;
          })}
        </div>
      ) : null}
    </div>
  );
}

export {
  WbcGenericAttachment,
  WbcInlineAttachmentActions,
  WbcInlineImageAttachment,
  WbcInlineMediaAttachment,
  WbcMessageAttachment,
  WbcUserAttachments,
  WbcUserImageGallery,
  wbcIsInlineImageFile,
}
