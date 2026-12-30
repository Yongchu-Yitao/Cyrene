import { WBC_ICONS, useWbcEffect, useWbcLayoutEffect, useWbcRef, useWbcState, wbcT } from "../../workbench-chat.jsx"
import { openFileContextMenu } from "../../shared/file-context-menu/index.jsx"
import { useWbcMessageActions } from "./message-actions.jsx"
import { usePluginToolResults, WbcPluginToolResultView } from "./plugin-chat-extensions.jsx"
import { buildTraceDetailModel } from "./trace-detail.mjs"

const TILE_ICONS = {
  code: WBC_ICONS.code,
  doc: WBC_ICONS.fileText,
  pdf: WBC_ICONS.pdf,
  layers: WBC_ICONS.layers,
  checklist: WBC_ICONS.checklist,
  json: <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round"><path d="M8 4H6a2 2 0 0 0-2 2v4a2 2 0 0 1-2 2 2 2 0 0 1 2 2v4a2 2 0 0 0 2 2h2"/><path d="M16 4h2a2 2 0 0 1 2 2v4a2 2 0 0 0 2 2 2 2 0 0 0-2 2v4a2 2 0 0 1-2 2h-2"/></svg>,
  cube: <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round"><path d="m12 3 8 4.5v9L12 21l-8-4.5v-9Z"/><path d="m12 12 8-4.5M12 12v9M12 12 4 7.5"/></svg>,
  brokenImg: <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="m3 3 18 18"/></svg>,
};

function traceOpenResource(item, isImage) {
  return {
    name: item.name || (isImage ? "image.png" : "file"),
    path: item.path || item.fullPath || item.name || "",
    url: item.url || "",
    content_type: item.mimeType || item.contentType || (isImage ? "image/png" : ""),
    kind: isImage ? "image" : "file",
    projectId: item.projectId || "",
    source: item.projectId ? "project" : undefined,
  };
}

function imageSubLabel(image, canPreview) {
  var dims = image.width && image.height ? (image.width + " × " + image.height) : "";
  var missing = canPreview
    ? ""
    : (image.running
      ? wbcT("workbenchChat.traceImage.reading", "Reading…")
      : wbcT("workbenchChat.traceImage.unavailable", "Snapshot unavailable"));
  return [image.format, dims, missing].filter(Boolean).join(" · ");
}

function summaryButtonClass(summary, hasDetails) {
  var cls = "wbc-trace-summary";
  if (summary.isThinking) cls += " is-thinking";
  if (summary.quiet) cls += " is-quiet";
  if (summary.failed) cls += " is-failed";
  if (!hasDetails) cls += " is-static";
  return cls;
}

function WbcTraceSummaryMeta({ summary }) {
  var targetCls = summary.proseTarget ? "wbc-trace-summary-target is-prose" : "wbc-trace-summary-target";
  var badgeCls = summary.badgeTone === "err" ? "wbc-trace-summary-badge is-err" : "wbc-trace-summary-badge";
  return (
    <>
      {summary.target ? <span className={targetCls} title={summary.target}>{summary.target}</span> : null}
      {summary.badge ? <span className={badgeCls}>{summary.badge}</span> : null}
    </>
  );
}

function WbcTraceSummaryButton({ summary, hasDetails, expanded, summaryRunning, onToggle }) {
  return (
    <button type="button" className={summaryButtonClass(summary, hasDetails)} onClick={onToggle} aria-expanded={hasDetails ? expanded : undefined} disabled={!hasDetails}>
      <span className="wbc-trace-summary-items">
        <span className="wbc-trace-summary-item">
          <span className="wbc-trace-summary-icon" aria-hidden="true">{summary.icon}</span>
          <b>{summary.label}</b>
          <WbcTraceSummaryMeta summary={summary} />
          {summaryRunning ? <span className="wb-spinner small" aria-hidden="true" /> : null}
          {hasDetails ? <span className="wbc-trace-summary-chevron" aria-hidden="true">{WBC_ICONS.chevronRight}</span> : null}
        </span>
      </span>
    </button>
  );
}

function WbcTraceImageLightbox({ image, onClose }) {
  useWbcEffect(function () {
    if (!image) return undefined;
    var overlays = typeof window !== "undefined" && window.CyreneUI && window.CyreneUI.browserOverlays;
    if (overlays && typeof overlays.adjust === "function") overlays.adjust(1);
    function onKey(event) { if (event.key === "Escape") onClose(); }
    window.addEventListener("keydown", onKey);
    return function () {
      window.removeEventListener("keydown", onKey);
      if (overlays && typeof overlays.adjust === "function") overlays.adjust(-1);
    };
  }, [image, onClose]);
  if (!image) return null;
  var meta = imageSubLabel(image, true);
  return (
    <div className="wbc-trace-lightbox" role="dialog" aria-modal="true" aria-label={image.name} onClick={onClose}>
      <div className="wbc-trace-lightbox-dialog" onClick={function (event) { event.stopPropagation(); }}>
        <div className="wbc-trace-lightbox-head">
          <div className="wbc-trace-lightbox-title">
            <b>{image.name}</b>
            {meta ? <small>{meta}</small> : null}
          </div>
          <button type="button" className="wbc-trace-lightbox-close" onClick={onClose} aria-label={wbcT("common.close", "Close")}>
            {WBC_ICONS.x}
          </button>
        </div>
        <div className="wbc-trace-lightbox-stage">
          <img src={image.url} alt={image.name} />
        </div>
        {image.path ? <div className="wbc-trace-lightbox-foot" title={image.path}>{image.path}</div> : null}
      </div>
    </div>
  );
}

function WbcTraceThinkingBlock({ text, expanded }) {
  var [full, setFull] = useWbcState(false);
  var [overflows, setOverflows] = useWbcState(false);
  var textRef = useWbcRef(null);

  useWbcLayoutEffect(function () {
    var el = textRef.current;
    if (!el || !expanded) return undefined;
    function measure() {
      var node = textRef.current;
      if (!node) return;
      node.dataset.measuring = "clamp";
      var next = node.scrollHeight > node.clientHeight + 2;
      delete node.dataset.measuring;
      setOverflows(next);
    }
    measure();
    if (typeof ResizeObserver !== "function") return undefined;
    var ro = new ResizeObserver(measure);
    ro.observe(el);
    return function () { ro.disconnect(); };
  }, [text, expanded]);

  return (
    <div className="wbc-thinking-block" data-full={full ? "true" : "false"}>
      <p ref={textRef} className="wbc-thinking-block-text">{text}</p>
      {overflows ? (
        <button type="button" className="wbc-thinking-toggle" onClick={function () { setFull(!full); }}>
          <span>{full ? wbcT("workbenchChat.thinkingShowLess", "Show less") : wbcT("workbenchChat.thinkingShowAll", "Show all")}</span>
          <span className="wbc-thinking-toggle-chevron" aria-hidden="true">{WBC_ICONS.chevronRight}</span>
        </button>
      ) : null}
    </div>
  );
}

function WbcTraceCardMeta({ name, tag, sub, proseSub, showArrow }) {
  return (
    <>
      <span className="wbc-trace-mini-meta">
        <span className="wbc-trace-mini-title-row">
          <span className="wbc-trace-mini-name">{name}</span>
          {tag ? <span className="wbc-trace-mini-tag">{tag}</span> : null}
        </span>
        {sub ? <span className={"wbc-trace-mini-sub" + (proseSub ? " is-prose" : "")}>{sub}</span> : null}
      </span>
      {showArrow ? <span className="wbc-trace-mini-arrow" aria-hidden="true">{WBC_ICONS.chevronRight}</span> : null}
    </>
  );
}

function WbcTraceImageCard({ image, onOpenFile, onPreviewImage }) {
  var [imgBroken, setImgBroken] = useWbcState(false);
  var canPreview = Boolean(image.url && !imgBroken);
  var resource = traceOpenResource(image, true);
  function handleOpen() {
    if (!canPreview) return;
    if (typeof onOpenFile === "function") onOpenFile(resource);
    else if (typeof onPreviewImage === "function") onPreviewImage(image);
  }
  function handleMenu(event) { openFileContextMenu(event, resource, { onPreview: canPreview ? handleOpen : null }); }
  var thumb = (
    <span className={"wbc-trace-thumb" + (!canPreview ? " is-missing" : "")}>
      {canPreview ? <img src={image.url} alt={image.name} loading="lazy" onError={function () { setImgBroken(true); }} /> : TILE_ICONS.brokenImg}
    </span>
  );
  var body = <>{thumb}<WbcTraceCardMeta name={image.name} tag={image.tag} sub={imageSubLabel(image, canPreview)} showArrow={canPreview} /></>;
  var title = image.path || image.name;
  if (!canPreview) return <div className="wbc-trace-mini-card is-image is-static" title={title} data-cyrene-context-menu="true" onContextMenu={handleMenu}>{body}</div>;
  return <button type="button" className="wbc-trace-mini-card is-image" title={title} data-cyrene-context-menu="true" onClick={handleOpen} onContextMenu={handleMenu}>{body}</button>;
}

function WbcTraceImageGridTile({ image, onOpenFile, onPreviewImage }) {
  var [imgBroken, setImgBroken] = useWbcState(false);
  var canPreview = Boolean(image.url && !imgBroken);
  var dims = image.width && image.height ? (image.width + "×" + image.height) : image.format;
  var resource = traceOpenResource(image, true);
  function handleOpen() {
    if (!canPreview) return;
    if (typeof onOpenFile === "function") onOpenFile(resource);
    else if (typeof onPreviewImage === "function") onPreviewImage(image);
  }
  return (
    <button type="button" className="wbc-trace-grid-tile" disabled={!canPreview} title={image.path || image.name} onClick={handleOpen} onContextMenu={function (event) { openFileContextMenu(event, resource, { onPreview: canPreview ? handleOpen : null }); }}>
      <span className={"wbc-trace-grid-stage" + (!canPreview ? " is-missing" : "")}>
        {canPreview ? <img src={image.url} alt={image.name} loading="lazy" onError={function () { setImgBroken(true); }} /> : TILE_ICONS.brokenImg}
      </span>
      <span className="wbc-trace-grid-caption">
        <span className="wbc-trace-grid-name">{image.name}</span>
        {dims ? <span className="wbc-trace-grid-meta">{dims}</span> : null}
      </span>
    </button>
  );
}

function WbcTraceFileCard({ file, onOpenFile }) {
  var canOpen = Boolean(!file.noOpen && file.url && typeof onOpenFile === "function");
  var resource = traceOpenResource(file, false);
  function handleOpen() { if (canOpen) onOpenFile(resource); }
  function handleMenu(event) { if (!file.noOpen) openFileContextMenu(event, resource, { onPreview: canOpen ? handleOpen : null }); }
  var tile = <span className={"wbc-trace-file-tile " + (file.tone || "slate")} aria-hidden="true">{TILE_ICONS[file.tileIcon] || WBC_ICONS.fileText}</span>;
  var body = <>{tile}<WbcTraceCardMeta name={file.name} tag={file.tag} sub={file.dir} proseSub={file.proseSub} showArrow={canOpen} /></>;
  var title = file.fullPath || file.name;
  if (!canOpen) return <div className="wbc-trace-mini-card is-static" title={title} data-cyrene-context-menu={file.noOpen ? undefined : "true"} onContextMenu={handleMenu}>{body}</div>;
  return <button type="button" className="wbc-trace-mini-card" title={title} data-cyrene-context-menu="true" onClick={handleOpen} onContextMenu={handleMenu}>{body}</button>;
}

function WbcTraceCommandBox({ model }) {
  var exitNode = model.running
    ? <span className="wbc-trace-cmd-exit is-running">{wbcT("workbenchChat.traceCmd.running", "running")}</span>
    : <span className={"wbc-trace-cmd-exit" + (model.failed ? " is-err" : " is-ok")}>{"exit " + model.exitCode}</span>;
  return (
    <div className={"wbc-trace-box wbc-trace-cmd" + (model.failed ? " is-failed" : "")}>
      <div className="wbc-trace-cmd-head">
        <code className="wbc-trace-cmd-line" title={model.command}>{"$ " + model.command}</code>
        {exitNode}
      </div>
      {model.output ? <pre className="wbc-trace-cmd-out" role={model.failed ? "alert" : undefined}>{model.output}</pre> : null}
    </div>
  );
}

function WbcTraceSearchBox({ model }) {
  return (
    <div className="wbc-trace-box wbc-trace-search">
      {model.hits.map(function (hit, idx) {
        return (
          <div className="wbc-trace-search-hit" key={idx}>
            <span className="wbc-trace-search-title" title={hit.title}>{hit.title}</span>
            {hit.host ? <span className="wbc-trace-search-host">{hit.host}</span> : null}
          </div>
        );
      })}
    </div>
  );
}

function WbcTraceNoteBox({ model }) {
  return (
    <div className={"wbc-trace-box wbc-trace-note" + (model.failed ? " is-failed" : "")} role={model.failed ? "alert" : undefined}>
      {model.title ? <div className="wbc-trace-note-title">{model.title}</div> : null}
      {model.body ? <div className="wbc-trace-note-body">{model.body}</div> : null}
    </div>
  );
}

function WbcTraceProgressBar({ entry, live }) {
  var isRunning = Boolean(live) && String(entry?.status || "").trim().toLowerCase() === "running";
  if (!isRunning || !(Number(entry?.progressTotal) > 0)) return null;
  var percent = Math.round(Number(entry.progress || 0) * 100);
  return (
    <span className="wbc-transfer-progress" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow={percent}>
      <span style={{ width: percent + "%" }} />
      <small>{percent}%</small>
    </span>
  );
}

function WbcTraceDetailItem({ entry, live, onOpenFile, onPreviewImage }) {
  var model = buildTraceDetailModel(entry, wbcT);
  var progress = <WbcTraceProgressBar entry={entry} live={live} />;
  if (model.kind === "image_card") return <><WbcTraceImageCard image={model.image} onOpenFile={onOpenFile} onPreviewImage={onPreviewImage} />{progress}</>;
  if (model.kind === "file_card") return <><WbcTraceFileCard file={model.file} onOpenFile={onOpenFile} />{progress}</>;
  if (model.kind === "command_box") return <><WbcTraceCommandBox model={model} />{progress}</>;
  if (model.kind === "search_box") return <><WbcTraceSearchBox model={model} />{progress}</>;
  if (model.kind === "note_box") return <><WbcTraceNoteBox model={model} />{progress}</>;
  return progress;
}

export function WbcTraceDetailsList({ items, live, expanded, onOpenFile }) {
  var [lightboxImage, setLightboxImage] = useWbcState(null);
  var list = Array.isArray(items) ? items : [];
  var results = usePluginToolResults(list);
  var { projectId } = useWbcMessageActions();
  if (!list.length) return null;

  var allImageModels = !results.some(Boolean) && list.length >= 2 && list.every(function (item) {
    return item.kind === "trace" && buildTraceDetailModel(item.entry, wbcT).kind === "image_card";
  }) ? list.map(function (item) { return buildTraceDetailModel(item.entry, wbcT).image; }) : null;

  return (
    <>
      {allImageModels ? (
        <div className="wbc-trace-thumb-grid">
          {allImageModels.map(function (img, idx) {
            return <WbcTraceImageGridTile key={(img.path || img.name) + ":" + idx} image={img} onOpenFile={onOpenFile} onPreviewImage={setLightboxImage} />;
          })}
        </div>
      ) : (
        <div className="wbc-trace-detail-stack" aria-live="polite">
          {list.map(function (item, idx) {
            if (item.kind === "reasoning") {
              return <WbcTraceThinkingBlock key={"reasoning:" + idx} text={item.text} expanded={expanded} />;
            }
            var entry = item.entry || {};
            return (
              <div className="wbc-trace-detail-item" key={(entry.toolCallId || "trace") + ":" + item.index}>
                {results[idx]
                  ? <WbcPluginToolResultView {...results[idx]} projectId={projectId} instanceId={entry.toolCallId} />
                  : <WbcTraceDetailItem entry={entry} live={live} onOpenFile={onOpenFile} onPreviewImage={setLightboxImage} />}
              </div>
            );
          })}
        </div>
      )}
      <WbcTraceImageLightbox image={lightboxImage} onClose={function () { setLightboxImage(null); }} />
    </>
  );
}

export { WbcTraceSummaryButton, WbcTraceThinkingBlock, WbcTraceImageCard, WbcTraceFileCard }
