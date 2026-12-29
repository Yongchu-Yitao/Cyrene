import { workbenchServices } from "../../shared/runtime/services.jsx"
import { openFileContextMenu, openUrlContextMenu } from "../../shared/file-context-menu/index.jsx"
import { wbSetBrowserOverlayObscured } from "../../shared/browser/overlays.jsx"
import { WbcHoverMarquee } from "../chat/rail.jsx"
import { readTopbarMenuTop, readTopbarPortalTheme } from "./topbar-presentation.jsx"
import { wbSessionStatusLabel, WorkbenchSessionStatusIcon, WorkbenchAssetIcon } from "./topbar-session-view.jsx"
import {
  WorkbenchNotifDropletSatellite,
  WorkbenchNotifPopoverPortal,
  useIslandNotifController,
} from "./topbar-notifications.jsx"
import {
  WorkbenchStatusDropletSatellite,
  WorkbenchStatusPopoverPortal,
  useIslandStatusController,
} from "./topbar-status.jsx"

var useWbEffect = React.useEffect;
var useWbLayoutEffect = React.useLayoutEffect || React.useEffect;
var useWbRef = React.useRef;
var useWbState = React.useState;

function wbResourceLabel(resource, t) {
  if (!resource) return "";
  if (resource.kind === "file") return resource.name || resource.title || t("workbench.tabKind.file", "File");
  if (resource.kind === "conversation") return resource.title || t("workbench.page.chat", "Conversation");
  if (resource.kind === "snippet") return resource.title || String(resource.text || "").slice(0, 48) || t("workbench.resourceShelf.snippet", "Text");
  return resource.title || resource.url || t("workbench.resourceShelf.browser", "Browser");
}

function WorkbenchResourceIcon({ resource }) {
  var kind = String(resource && resource.kind || "");
  if (kind === "conversation") {
    return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z" /><path d="M8 9h8M8 13h5" /></svg>;
  }
  if (kind === "browser") {
    return <><WorkbenchAssetIcon name="browser" />{resource.favicon ? <img src={resource.favicon} alt="" draggable="false" onError={function (event) { event.currentTarget.hidden = true; }} /> : null}</>;
  }
  if (kind === "snippet") {
    return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"><path d="M7 8h10M7 12h7M7 16h5" /><rect x="3" y="3" width="18" height="18" rx="3" /></svg>;
  }
  return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M6 2h8l4 4v16H6Z" /><path d="M14 2v5h5" /></svg>;
}

function WorkbenchPinIcon() {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 17v5" /><path d="M5 17h14" /><path d="M17 3a1 1 0 0 1 1 1v4.6a2 2 0 0 0 .6 1.4l1.7 1.7A1 1 0 0 1 19.6 13H4.4a1 1 0 0 1-.7-1.7l1.7-1.7A2 2 0 0 0 6 8.2V4a1 1 0 0 1 1-1Z" />
    </svg>
  );
}

function WorkbenchPinChip({ resource, t, onOpenPinnedResource, onUnpinResource, onOpenResourceMenu, onKeyDown }) {
  var label = wbResourceLabel(resource, t);
  var isBrowser = resource.kind === "browser";
  return (
    <div
      className={"workbench-island-pin-chip " + String(resource.kind || "")}
      data-workbench-topbar-item="resource"
      data-cyrene-context-menu="true"
      title={label}
      draggable={isBrowser ? "true" : undefined}
      onDragStart={isBrowser ? function (event) {
        var api = workbenchServices.resources();
        if (api && api.setDrag) api.setDrag(event, resource);
      } : undefined}
      onContextMenu={function (event) { onOpenResourceMenu && onOpenResourceMenu(event, resource); }}
    >
      <button
        type="button"
        className="workbench-island-pin-chip-main"
        aria-label={label}
        onClick={function () { onOpenPinnedResource && onOpenPinnedResource(resource); }}
        onKeyDown={function (event) { onKeyDown && onKeyDown(event, function () { onUnpinResource && onUnpinResource(resource); }); }}
      >
        <span className="workbench-island-pin-chip-icon" aria-hidden="true"><WorkbenchResourceIcon resource={resource} /></span>
        <span className="workbench-island-pin-chip-label">{label}</span>
      </button>
      <button
        type="button"
        className="workbench-island-pin-chip-remove"
        aria-label={t("workbench.resourceShelf.remove", "Remove from topbar")}
        title={t("workbench.resourceShelf.remove", "Remove from topbar")}
        onClick={function (event) { event.stopPropagation(); onUnpinResource && onUnpinResource(resource); }}
      >
        <svg viewBox="0 0 16 16" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" aria-hidden="true"><path d="m4.5 4.5 7 7m0-7-7 7" /></svg>
      </button>
    </div>
  );
}

function WorkbenchPinnedPopover({ menu, resources, t, onClose, onOpenPinnedResource, onUnpinResource, onCopyReference }) {
  useWbEffect(function () {
    if (!menu) return undefined;
    wbSetBrowserOverlayObscured(1);
    function onKey(event) { if (event.key === "Escape") onClose(); }
    window.addEventListener("resize", onClose);
    document.addEventListener("keydown", onKey);
    return function () {
      wbSetBrowserOverlayObscured(-1);
      window.removeEventListener("resize", onClose);
      document.removeEventListener("keydown", onKey);
    };
  }, [!!menu]);

  if (!menu || typeof ReactDOM === "undefined") return null;
  var portalCls = "workbench-session-menu-portal workbench-pinned-popover-portal" + (menu.closing ? " is-closing" : "");
  var popoverStyle = {
    ...menu.portalTheme,
    left: menu.left,
    top: menu.top,
    transformOrigin: (menu.originX || 170) + "px 0px",
  };
  return ReactDOM.createPortal((
    <div className={portalCls} style={menu.portalTheme}>
      <div className="workbench-session-menu-scrim" onPointerDown={onClose} />
      <div className="workbench-account-menu workbench-pinned-popover" role="dialog" aria-label={t("workbench.resourceShelf.title", "Pinned resources")} style={popoverStyle}>
        <div className="workbench-pinned-popover-head">
          <strong>{t("workbench.resourceShelf.title", "Pinned resources")}</strong>
          <span className="workbench-island-badge">{resources.length}</span>
        </div>
        {resources.length ? (
          <div className="workbench-pinned-popover-list">
            {resources.map(function (resource) {
              var label = wbResourceLabel(resource, t);
              return (
                <div
                  key={resource.id}
                  className="workbench-pinned-popover-row"
                  data-cyrene-context-menu={resource.kind === "file" || (resource.kind === "browser" && resource.url) ? "true" : undefined}
                  onContextMenu={resource.kind === "file" ? function (event) {
                    onClose();
                    openFileContextMenu(event, resource.file && Object.keys(resource.file).length ? resource.file : resource, {
                      chatId: resource.ownerSessionId,
                      projectId: resource.ownerProjectId,
                      onPreview: onOpenPinnedResource ? function () { onOpenPinnedResource(resource); } : null,
                      trailingItems: onUnpinResource ? [{
                        id: "unpin-popover-file",
                        label: t("workbench.resourceShelf.remove", "Remove from topbar"),
                        icon: "x",
                        danger: true,
                        onSelect: function () { onUnpinResource(resource); },
                      }] : [],
                    });
                  } : (resource.kind === "browser" && resource.url ? function (event) {
                    onClose();
                    openUrlContextMenu(event, { url: resource.url, title: label, chatId: resource.ownerSessionId, tabId: resource.tabId }, {
                      chatId: resource.ownerSessionId,
                      onOpenBuiltIn: onOpenPinnedResource ? function () { onOpenPinnedResource(resource); } : null,
                      trailingItems: onUnpinResource ? [{
                        id: "unpin-popover-browser",
                        label: t("workbench.resourceShelf.remove", "Remove from topbar"),
                        icon: "x",
                        danger: true,
                        onSelect: function () { onUnpinResource(resource); },
                      }] : [],
                    });
                  } : undefined)}
                >
                  <button type="button" className="workbench-pinned-popover-open" onClick={function () { onClose(); onOpenPinnedResource && onOpenPinnedResource(resource); }}>
                    <span className={"workbench-island-pin-chip-icon " + String(resource.kind || "")} aria-hidden="true"><WorkbenchResourceIcon resource={resource} /></span>
                    <span className="workbench-pinned-popover-copy"><b>{label}</b>{resource.url || resource.path ? <small>{resource.url || resource.path}</small> : null}</span>
                  </button>
                  <button type="button" className="workbench-pinned-popover-action" title={t("workbench.resourceShelf.copyReference", "Copy reference")} aria-label={t("workbench.resourceShelf.copyReference", "Copy reference")} onClick={function () { onCopyReference && onCopyReference(resource); }}>
                    <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.8"><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" /></svg>
                  </button>
                  <button type="button" className="workbench-pinned-popover-action danger" title={t("workbench.resourceShelf.remove", "Remove from topbar")} aria-label={t("workbench.resourceShelf.remove", "Remove from topbar")} onClick={function () { onUnpinResource && onUnpinResource(resource); }}>
                    <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round"><path d="m4.5 4.5 7 7m0-7-7 7" /></svg>
                  </button>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="workbench-pinned-popover-empty">
            <b>{t("workbench.island.emptyPins", "No pinned resources yet")}</b>
            <span>{t("workbench.resourceShelf.dropHint", "Drag a conversation, file, selected text, browser, or knowledge item here to pin it")}</span>
          </div>
        )}
      </div>
    </div>
  ), document.body);
}

function useIslandViewport() {
  var [width, setWidth] = useWbState(function () { return typeof window !== "undefined" ? window.innerWidth : 1200; });
  useWbEffect(function () {
    function onResize() { setWidth(window.innerWidth); }
    window.addEventListener("resize", onResize);
    return function () { window.removeEventListener("resize", onResize); };
  }, []);
  return { isNarrow: width <= 860, isMedium: width > 860 && width <= 1080 };
}

function wbIslandContextText(activeItem, t) {
  var fallback = t("workbench.page.chat", "Conversation");
  if (!activeItem) return { title: fallback, step: "", phase: "idle", isLive: false, itemKind: "chat", isChat: true, activity: { phase: "idle" } };
  var activity = activeItem.activity || { phase: "idle" };
  var progress = activity.progress || {};
  var phase = String(activity.phase || "idle");
  var hasStep = progress.total && (phase === "running" || phase === "planning");
  var step = hasStep ? String(progress.current || progress.completed || 0) + "/" + String(progress.total) : "";
  var itemKind = String(activeItem.kind || "chat");
  return { title: activeItem.title || fallback, step: step, phase: phase, isLive: !!activity.isLive, itemKind: itemKind, isChat: itemKind === "chat", activity: activity };
}

function wbContextInteractionProps(p, item, ctx) {
  if (!item) return {};
  var props = {
    "data-session-kind": ctx.itemKind,
    "data-session-id": item.id,
    "data-cyrene-context-menu": "true",
    draggable: "true",
    onContextMenu: function (e) { p.onOpenSessionMenu && p.onOpenSessionMenu(e, item, ctx.activity, false); },
    onDragStart: function (e) { p.onStartTabDrag && p.onStartTabDrag(e, item); },
    onDragEnd: p.onFinishTabDrag,
  };
  if (ctx.isChat) {
    props.onPointerEnter = function (e) { p.onSchedulePreview && p.onSchedulePreview(e, item, ctx.activity, false); };
    props.onPointerLeave = p.onClosePreview;
    props.onDragOver = function (e) { p.onDropResourceToItem && p.onDropResourceToItem("over", e, item); };
    props.onDragLeave = function (e) { p.onDropResourceToItem && p.onDropResourceToItem("leave", e, item); };
    props.onDrop = function (e) { p.onDropResourceToItem && p.onDropResourceToItem("drop", e, item); };
  }
  return props;
}

function WorkbenchIslandContextButton(p) {
  var item = p.activeItem;
  var ctx = wbIslandContextText(item, p.t);
  var interactProps = wbContextInteractionProps(p, item, ctx);
  var activeClass = p.overflowOpen ? " active" : "";
  var statusGlyph = ctx.isChat ? <WorkbenchSessionStatusIcon phase={ctx.phase} active={ctx.isLive} /> : p.renderKindIcon(item);
  var swapKey = String(item && item.id || "") + ":" + String(ctx.title || "");

  return (
    <button
      type="button"
      className={"workbench-island-inner workbench-island-context workbench-session-tab phase-" + ctx.phase + activeClass}
      data-workbench-topbar-item="session"
      aria-haspopup="menu"
      aria-expanded={p.overflowOpen}
      aria-label={ctx.title + " · " + wbSessionStatusLabel(ctx.activity, p.t)}
      title={p.t("workbench.sessionOverflow.title", "Tab Center")}
      onClick={p.onOpenTabCenter}
      onKeyDown={p.onKeyDown}
      {...interactProps}
    >
      <span key={swapKey} className="workbench-island-context-swap">
        <span className={"workbench-session-tab-status " + ctx.phase} aria-hidden="true">{statusGlyph}</span>
        <span className="workbench-island-context-title">
          <WbcHoverMarquee text={ctx.title} className="workbench-session-tab-title" auto={ctx.isLive} />
        </span>
      </span>
      {ctx.step ? <span className="workbench-island-step">{ctx.step}</span> : null}
      {p.totalCount > 1 ? <span className="workbench-island-badge">{p.totalCount}</span> : null}
    </button>
  );
}

function WorkbenchIslandMainSizer({ activeItem, totalCount, showSearchLabel, renderKindIcon, measureRef, t }) {
  var ctx = wbIslandContextText(activeItem, t);
  var statusGlyph = ctx.isChat ? <WorkbenchSessionStatusIcon phase={ctx.phase} active={ctx.isLive} /> : renderKindIcon(activeItem);
  return (
    <div ref={measureRef} className="workbench-island-main-sizer" aria-hidden="true">
      <span className={"workbench-island-inner workbench-island-context workbench-session-tab phase-" + ctx.phase}>
        <span className="workbench-island-context-swap is-sizer">
          <span className={"workbench-session-tab-status " + ctx.phase}>{statusGlyph}</span>
          <span className="workbench-island-context-title">
            <span className="workbench-session-tab-title">{ctx.title}</span>
          </span>
        </span>
        {ctx.step ? <span className="workbench-island-step">{ctx.step}</span> : null}
        {totalCount > 1 ? <span className="workbench-island-badge">{totalCount}</span> : null}
      </span>
      <span className="workbench-island-sep" />
      <span className="workbench-island-inner workbench-island-search workbench-search-btn">
        <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.2-3.2" /></svg>
        {showSearchLabel ? <span className="workbench-island-search-label">{t("workbench.search")}</span> : null}
      </span>
    </div>
  );
}

function useResourceDragInFlight() {
  var [inFlight, setInFlight] = useWbState(false);
  useWbEffect(function () {
    function isPinnableTransfer(event) {
      var transfer = event && event.dataTransfer;
      var api = workbenchServices.resources();
      if (!transfer || !api) return false;
      var types = Array.prototype.slice.call(transfer.types || []);
      if (types.indexOf(api.mime) >= 0) return true;
      if (api.chatMime && types.indexOf(api.chatMime) >= 0) return true;
      return types.indexOf("text/plain") >= 0 && types.indexOf("Files") < 0;
    }
    function onStart(event) {
      if (isPinnableTransfer(event) || document.documentElement.classList.contains("wbc-resource-drag-active")) {
        setInFlight(true);
      }
    }
    function onEnd() { setInFlight(false); }
    function onPointerDrag(event) {
      var d = event && event.detail || {};
      setInFlight(!!(d.inFlight || d.active));
    }
    document.addEventListener("dragstart", onStart, false);
    document.addEventListener("dragend", onEnd, true);
    document.addEventListener("drop", onEnd, true);
    window.addEventListener("cyrene:resource-shelf-drag-state", onPointerDrag);
    return function () {
      document.removeEventListener("dragstart", onStart, false);
      document.removeEventListener("dragend", onEnd, true);
      document.removeEventListener("drop", onEnd, true);
      window.removeEventListener("cyrene:resource-shelf-drag-state", onPointerDrag);
    };
  }, []);
  return inFlight;
}

function wbMeasureRect(ref, minVal, fallback) {
  return ref && ref.current ? Math.max(minVal, Math.ceil(ref.current.getBoundingClientRect().width)) : fallback;
}

function useMeasuredWidths(refs, depsKey, compact) {
  var [sizes, setSizes] = useWbState({ rowWidth: 0, mainCore: 0, satExpanded: 136, browserExpanded: 36, notifExpanded: 54, statusExpanded: 36 });
  useWbLayoutEffect(function () {
    var nav = compact && refs.mainCore.current?.closest(".workbench-island-nav");
    function measure() {
      var next = {
        rowWidth: nav ? nav.clientWidth : 0,
        mainCore: wbMeasureRect(refs.mainCore, 0, 0),
        satExpanded: wbMeasureRect(refs.sat, 36, 136),
        browserExpanded: wbMeasureRect(refs.browser, 36, 36),
        notifExpanded: wbMeasureRect(refs.notif, 36, 54),
        statusExpanded: wbMeasureRect(refs.status, 36, 36),
      };
      setSizes(function (cur) {
        var same = cur.rowWidth === next.rowWidth && cur.mainCore === next.mainCore && cur.satExpanded === next.satExpanded && cur.browserExpanded === next.browserExpanded && cur.notifExpanded === next.notifExpanded && cur.statusExpanded === next.statusExpanded;
        return same ? cur : next;
      });
    }
    measure();
    if (typeof ResizeObserver === "undefined") return undefined;
    var ro = new ResizeObserver(measure);
    if (nav) ro.observe(nav);
    [refs.mainCore, refs.sat, refs.browser, refs.notif, refs.status].forEach(function (ref) {
      if (ref && ref.current) ro.observe(ref.current);
    });
    return function () { ro.disconnect(); };
  }, [depsKey, compact]);
  return sizes;
}

function WorkbenchIslandGooStage({ notifWidth, notifGap, hasBrowser, browserWidth, browserGap, statusWidth, statusGap, sideGap, mainWidth, satWidth, satGap, ready }) {
  if (!ready) return null;
  return (
    <div className="workbench-island-goo-stage" aria-hidden="true">
      <svg className="workbench-island-goo-defs" width="0" height="0">
        <defs>
          <filter id="wb-island-goo-filter" x="-25%" y="-70%" width="150%" height="240%">
            <feGaussianBlur in="SourceGraphic" stdDeviation="5.5" result="blur" />
            <feColorMatrix in="blur" mode="matrix" values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 19 -9" />
          </filter>
        </defs>
      </svg>
      <div className="workbench-island-goo-layer is-border">
        <span className="workbench-island-goo-blob is-notif" style={{ width: notifWidth + "px", marginRight: notifGap + "px" }} />
        <span className="workbench-island-goo-blob is-main" style={{ width: mainWidth + "px" }} />
        <span className="workbench-island-goo-blob is-sat" style={{ width: satWidth + "px", marginLeft: satGap + "px" }} />
        {hasBrowser ? <span className="workbench-island-goo-blob is-browser" style={{ width: browserWidth + "px", marginLeft: browserGap + "px" }} /> : null}
        <span className="workbench-island-goo-blob is-status" style={{ width: statusWidth + "px", marginLeft: statusGap + "px" }} />
        <span className="workbench-island-goo-blob is-side" style={{ width: "36px", marginLeft: sideGap + "px" }} />
      </div>
      <div className="workbench-island-goo-layer is-fill">
        <span className="workbench-island-goo-blob is-notif" style={{ width: Math.max(0, notifWidth - 2) + "px", marginRight: (notifGap + 2) + "px" }} />
        <span className="workbench-island-goo-blob is-main" style={{ width: Math.max(0, mainWidth - 2) + "px" }} />
        <span className="workbench-island-goo-blob is-sat" style={{ width: Math.max(0, satWidth - 2) + "px", marginLeft: (satGap + 2) + "px" }} />
        {hasBrowser ? <span className="workbench-island-goo-blob is-browser" style={{ width: Math.max(0, browserWidth - 2) + "px", marginLeft: (browserGap + 2) + "px" }} /> : null}
        <span className="workbench-island-goo-blob is-status" style={{ width: Math.max(0, statusWidth - 2) + "px", marginLeft: (statusGap + 2) + "px" }} />
        <span className="workbench-island-goo-blob is-side" style={{ width: "34px", marginLeft: (sideGap + 2) + "px" }} />
      </div>
    </div>
  );
}

function WorkbenchSideRestoreDroplet({ sideSplit, sideGap, ready, onExpandChatSide, onKeyDown, t }) {
  var label = t("workbenchChat.showSidebar", "Show side panel");
  var rootCls = "workbench-island-side-sat" + (sideSplit ? " is-split" : " is-merged");
  var bodyCls = "workbench-island-side-body" + (sideSplit ? " is-visible" : "");
  var rootStyle = ready ? { width: "36px", marginLeft: sideGap + "px" } : undefined;
  return (
    <div className={rootCls} style={rootStyle} aria-hidden={!sideSplit}>
      <div className={bodyCls}>
        <button
          type="button"
          className="workbench-island-inner workbench-island-side-btn"
          data-chat-side-show={sideSplit ? "true" : undefined}
          data-workbench-topbar-item={sideSplit ? "chat-side-show" : undefined}
          tabIndex={sideSplit ? 0 : -1}
          onClick={onExpandChatSide}
          onKeyDown={onKeyDown}
          title={label}
          aria-label={label}
        >
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2" /><path d="M15 3v18" /><path d="m9 10-2 2 2 2" /></svg>
        </button>
      </div>
    </div>
  );
}

function WorkbenchBrowserPreviewIcons({ pages }) {
  if (!pages.length) {
    return <span className="workbench-browser-manager-preview-icon empty"><WorkbenchAssetIcon name="devices" /></span>;
  }
  return pages.map(function (page) {
    return (
      <span className="workbench-browser-manager-preview-icon" key={page.key || page.sessionId + ":" + page.tabId}>
        {page.favicon ? <img key={page.favicon} src={page.favicon} alt="" draggable="false" onLoad={function (event) { event.currentTarget.dataset.loaded = "true"; }} onError={function (event) { event.currentTarget.hidden = true; }} /> : null}
        <WorkbenchAssetIcon name="browser" />
      </span>
    );
  });
}

function wbBrowserDropletClasses(browserSplit, bm) {
  var splitCls = browserSplit ? " is-split" : " is-merged";
  var dlCls = bm.downloadCount ? " is-downloading" : "";
  var actCls = bm.menuOpen ? " active" : "";
  var btnDl = bm.downloadCount ? " downloading" : "";
  return {
    rootCls: "workbench-island-browser-sat workbench-browser-manager-anchor" + splitCls + dlCls,
    bodyCls: "workbench-island-browser-body" + (browserSplit ? " is-visible" : ""),
    btnCls: "workbench-browser-manager-button" + actCls + btnDl,
  };
}

function wbBrowserDropletMeta(p) {
  var bm = p.browserManager;
  return Object.assign(wbBrowserDropletClasses(p.browserSplit, bm), {
    rootStyle: p.ready ? { width: p.browserWidth + "px", marginLeft: p.browserGap + "px" } : undefined,
    itemAttr: p.browserSplit ? "browser-manager" : undefined,
    label: p.t("workbench.browserManager.buttonLabel", { count: bm.pageCount || 0 }, "Manage {count} browser pages"),
    title: p.t("workbench.browserManager.title", "Browser pages"),
  });
}

function WorkbenchBrowserDropletSatellite(p) {
  var bm = p.browserManager;
  var lastPagesRef = useWbRef([]);
  if (p.browserSplit && p.visiblePages.length) lastPagesRef.current = p.visiblePages;
  if (!bm || !bm.available) return null;
  var displayPages = p.browserSplit ? p.visiblePages : lastPagesRef.current;
  var m = wbBrowserDropletMeta(p);
  return (
    <div ref={bm.anchorRef} className={m.rootCls} style={m.rootStyle} aria-hidden={!p.browserSplit}>
      <span className="workbench-island-sat-accent-ring" aria-hidden="true" />
      <div className={m.bodyCls}>
        <button type="button" className={m.btnCls} data-workbench-topbar-item={m.itemAttr} tabIndex={p.browserSplit ? 0 : -1} aria-haspopup="dialog" aria-expanded={!!bm.menuOpen} aria-label={m.label} title={m.title} onClick={bm.onToggle} onKeyDown={p.onKeyDown}>
          <span className="workbench-browser-manager-preview" aria-hidden="true">
            <WorkbenchBrowserPreviewIcons pages={displayPages} />
          </span>
          {bm.downloadCount ? <span className="workbench-browser-manager-download-dot" aria-hidden="true" /> : null}
        </button>
      </div>
      <div ref={p.browserMeasureRef} className="workbench-island-sat-sizer" aria-hidden="true">
        <div className="workbench-island-browser-sizer-row">
          <span className="workbench-browser-manager-button">
            <span className="workbench-browser-manager-preview">
              <WorkbenchBrowserPreviewIcons pages={p.visiblePages} />
            </span>
          </span>
        </div>
      </div>
    </div>
  );
}

function wbSatBannerCopy(dragInFlight, resourceDropActive, visiblePins, t) {
  var dragCue = dragInFlight && !resourceDropActive;
  var showDropBanner = resourceDropActive || (dragInFlight && !visiblePins.length);
  var bannerText = resourceDropActive ? t("workbench.island.dropToPin", "Release to pin") : t("workbench.island.dragHereToPin", "Drag here to pin");
  return { dragCue: dragCue, showDropBanner: showDropBanner, bannerText: bannerText };
}

function WorkbenchSatExpandedBody({ dragInFlight, resourceDropActive, visiblePins, extraPins, pinnedMenuOpen, onToggleMenu, onOpenPinnedResource, onUnpinResource, onOpenResourceMenu, onKeyDown, interactive, t }) {
  var b = wbSatBannerCopy(dragInFlight, resourceDropActive, visiblePins, t);
  var moreLabel = t("workbench.island.managePins", "Manage pinned resources");
  if (b.showDropBanner) {
    return <div className="workbench-island-drop-hint"><WorkbenchPinIcon /><span>{b.bannerText}</span></div>;
  }
  return (
    <div className="workbench-island-sat-row">
      {visiblePins.map(function (resource) {
        return <WorkbenchPinChip key={resource.id} resource={resource} t={t} onOpenPinnedResource={onOpenPinnedResource} onUnpinResource={onUnpinResource} onOpenResourceMenu={onOpenResourceMenu} onKeyDown={onKeyDown} />;
      })}
      {b.dragCue ? (
        <span className="workbench-island-drop-inline"><WorkbenchPinIcon /><span>{t("workbench.island.dragHereToPin", "Drag here to pin")}</span></span>
      ) : (
        <button type="button" className={"workbench-island-inner workbench-island-pin-more" + (extraPins > 0 ? " has-extra" : "") + (pinnedMenuOpen ? " active" : "")} tabIndex={interactive ? 0 : -1} aria-haspopup="dialog" aria-expanded={pinnedMenuOpen} aria-label={moreLabel} title={moreLabel} onClick={onToggleMenu}>
          {extraPins > 0 ? <span className="workbench-island-pin-extra">{"+" + extraPins}</span> : (
            <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4.5 6.25 8 9.75 11.5 6.25" /></svg>
          )}
        </button>
      )}
    </div>
  );
}

function wbDropletStateCls(p) {
  if (p.resourceDropActive) return " is-split is-drag-target drop-active";
  if (p.dragInFlight) return " is-split is-drag-ready";
  return p.pinSplit ? " is-split" : " is-merged";
}

function wbDropletSatelliteMeta(p) {
  return {
    rootCls: "workbench-island-satellite workbench-island-pin-sat workbench-resource-shelf" + wbDropletStateCls(p),
    rootStyle: p.ready ? { width: p.satWidth + "px", marginLeft: p.satGap + "px" } : undefined,
    inlineCls: "workbench-island-inline-pin" + (p.pinSplit ? " is-hidden" : ""),
    expandedCls: "workbench-island-sat-expanded" + (p.pinSplit ? " is-visible" : ""),
    tip: p.count ? p.t("workbench.island.managePins", "Manage pinned resources") : p.t("workbench.resourceShelf.dropHint", "Drag a conversation, file, selected text, browser, or knowledge item here to pin it"),
    triggerCls: "workbench-island-inner workbench-island-pin-trigger" + (p.pinnedMenuOpen ? " active" : "") + (p.count ? " has-count" : ""),
  };
}

function WorkbenchDropletSatellite(p) {
  var m = wbDropletSatelliteMeta(p);
  return (
    <div className={m.rootCls} data-tour="topbar_resources" aria-label={p.t("workbench.resourceShelf.title", "Pinned resources")} style={m.rootStyle} {...p.shelfDragHandlers}>
      <span className="workbench-island-sat-accent-ring" aria-hidden="true" />
      <div className={m.inlineCls}>
        <button type="button" className={m.triggerCls} tabIndex={p.pinSplit ? -1 : 0} aria-haspopup="dialog" aria-expanded={p.pinnedMenuOpen} aria-label={p.t("workbench.resourceShelf.title", "Pinned resources")} title={m.tip} onClick={p.onToggleMenu}>
          <WorkbenchPinIcon />
          {p.count ? <span className="workbench-island-pin-count">{p.count}</span> : null}
        </button>
      </div>
      <div className={m.expandedCls}>
        <WorkbenchSatExpandedBody
          dragInFlight={p.dragInFlight}
          resourceDropActive={p.resourceDropActive}
          visiblePins={p.visiblePins}
          extraPins={p.extraPins}
          pinnedMenuOpen={p.pinnedMenuOpen}
          onToggleMenu={p.onToggleMenu}
          onOpenPinnedResource={p.onOpenPinnedResource}
          onUnpinResource={p.onUnpinResource}
          onOpenResourceMenu={p.onOpenResourceMenu}
          onKeyDown={p.onKeyDown}
          interactive={p.pinSplit}
          t={p.t}
        />
      </div>
      <div ref={p.satMeasureRef} className="workbench-island-sat-sizer" aria-hidden="true">
        <WorkbenchSatExpandedBody
          dragInFlight={p.dragInFlight || !p.visiblePins.length}
          resourceDropActive={p.resourceDropActive}
          visiblePins={p.visiblePins}
          extraPins={p.extraPins}
          pinnedMenuOpen={false}
          interactive={false}
          t={p.t}
        />
      </div>
    </div>
  );
}

function wbBrowserTopology(browserManager, isNarrow, isMedium) {
  var hasBrowser = !!(browserManager && browserManager.available);
  var browserSplit = hasBrowser && !!browserManager.active;
  var browserCap = isNarrow ? 1 : isMedium ? 2 : 4;
  var rawPages = browserManager && Array.isArray(browserManager.previewPages) ? browserManager.previewPages : [];
  return { hasBrowser: hasBrowser, browserSplit: browserSplit, visibleBrowserPages: rawPages.slice(0, browserCap) };
}

function wbIslandTopology(candidates, selectedTabKey, resources, browserManager, dragInFlight, resourceDropActive, isNarrow, isMedium) {
  var activeItem = candidates.find(function (item) {
    return String(item.kind || "") + ":" + String(item.id || "") === selectedTabKey;
  }) || candidates[0] || null;
  var pinSplit = dragInFlight || resourceDropActive || (!isNarrow && resources.length >= 1);
  var visiblePins = resources.slice(0, isMedium ? 1 : 2);
  return Object.assign({
    activeItem: activeItem,
    pinSplit: pinSplit,
    visiblePins: visiblePins,
    extraPins: Math.max(0, resources.length - visiblePins.length),
    showSearchLabel: !isNarrow,
    mergedSlotW: resources.length ? 48 : 36,
  }, wbBrowserTopology(browserManager, isNarrow, isMedium));
}

function wbClusterClass(pinSplit, browserSplit, notifSplit, statusSplit, sideSplit, ready) {
  return "workbench-island-cluster"
    + (pinSplit ? " has-pin-split" : " is-merged")
    + (browserSplit ? " has-browser-split" : " is-browser-merged")
    + (notifSplit ? " has-notif-split" : " is-notif-merged")
    + (statusSplit ? " has-status-split" : " is-status-merged")
    + (sideSplit ? " has-side-split" : " is-side-merged")
    + (ready ? " is-goo-ready" : "");
}

function wbDropletSpan(split, expandedW, collapsedW) {
  return split ? { width: expandedW, gap: 12 } : { width: collapsedW, gap: -collapsedW };
}

function wbIslandSlotClasses(notifSplit, pinSplit, rightSlot) {
  return {
    notifSlotCls: "workbench-island-notif-slot" + (notifSplit ? " is-collapsed" : ""),
    notifSepCls: "workbench-island-sep workbench-island-notif-sep" + (notifSplit ? " is-hidden" : ""),
    sepCls: "workbench-island-sep workbench-island-pin-sep" + (pinSplit ? " is-hidden" : ""),
    pinSlotCls: "workbench-island-pin-slot" + (pinSplit ? " is-collapsed" : ""),
    pinSlotStyle: pinSplit ? { width: "0px" } : { width: Math.max(0, rightSlot - 6) + "px" },
  };
}

function wbIslandGeometry(topo, sizes, notifSplit, statusSplit, sideSplit) {
  var ready = sizes.mainCore > 0;
  var leftSlot = notifSplit ? 0 : 36;
  var rightSlot = topo.pinSplit ? 0 : topo.mergedSlotW;
  var mainWidth = sizes.mainCore + 6 + leftSlot + rightSlot;
  var notif = wbDropletSpan(notifSplit, sizes.notifExpanded, 36);
  var browser = wbDropletSpan(topo.browserSplit, sizes.browserExpanded, 36);
  var pin = wbDropletSpan(topo.pinSplit, sizes.satExpanded, topo.mergedSlotW);
  var status = wbDropletSpan(statusSplit, sizes.statusExpanded, 36);
  var side = wbDropletSpan(sideSplit, 36, 36);
  if (sizes.rowWidth) {
    // Merged controls are already included in the main capsule. Keep its SVG
    // backdrop and hit targets the same width as the remaining space.
    var detachedWidth = [notif, pin, browser, status, side].reduce(function (total, part) {
      return total + part.width + part.gap;
    }, 0);
    var minimum = leftSlot + rightSlot + 120;
    mainWidth = Math.min(mainWidth, Math.max(minimum, sizes.rowWidth - detachedWidth));
  }
  return Object.assign({
    ready: ready,
    notifWidth: notif.width,
    notifGap: notif.gap,
    hasBrowser: topo.hasBrowser,
    browserWidth: browser.width,
    browserGap: browser.gap,
    statusWidth: status.width,
    statusGap: status.gap,
    sideGap: side.gap,
    mainWidth: mainWidth,
    mainStyle: ready ? { width: mainWidth + "px" } : undefined,
    satWidth: pin.width,
    satGap: pin.gap,
    clusterCls: wbClusterClass(topo.pinSplit, topo.browserSplit, notifSplit, statusSplit, sideSplit, ready),
  }, wbIslandSlotClasses(notifSplit, topo.pinSplit, rightSlot));
}

function usePinnedPopoverState() {
  var [menu, setMenu] = useWbState(null);
  var closeTimerRef = useWbRef(0);

  useWbEffect(function () {
    return function () {
      if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    };
  }, []);

  function close() {
    if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    var reduced = typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
      closeTimerRef.current = 0;
      setMenu(null);
      return;
    }
    setMenu(function (cur) { return cur ? Object.assign({}, cur, { closing: true }) : cur; });
    closeTimerRef.current = setTimeout(function () {
      closeTimerRef.current = 0;
      setMenu(null);
    }, 150);
  }

  function toggle(event) {
    event.preventDefault();
    event.stopPropagation();
    if (menu && !menu.closing) { close(); return; }
    if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    closeTimerRef.current = 0;
    var rect = event.currentTarget.getBoundingClientRect();
    var width = Math.min(340, window.innerWidth - 16);
    var left = Math.max(8, Math.min(rect.left + rect.width / 2 - width / 2, window.innerWidth - width - 8));
    var originX = Math.max(16, Math.min(width - 16, Math.round(rect.left + rect.width / 2 - left)));
    setMenu({
      left: left,
      top: Math.min(window.innerHeight - 16, readTopbarMenuTop(rect)),
      originX: originX,
      portalTheme: readTopbarPortalTheme(),
      closing: false,
    });
  }

  return { menu: menu, isOpen: !!(menu && !menu.closing), toggle: toggle, close: close };
}

function wbIslandMeasureKey(topo, notifSplit, statusSplit, sideSplit, unreadCount, notifCtrl, statusCtrl, dragInFlight, props) {
  var item = topo.activeItem;
  var ctx = wbIslandContextText(item, props.t);
  return [
    topo.pinSplit, topo.browserSplit, notifSplit, statusSplit, sideSplit, unreadCount,
    notifCtrl.toastTitle, statusCtrl.activeKinds.join(","), statusCtrl.broadcastText,
    topo.visibleBrowserPages.length, dragInFlight, props.resourceDropActive, props.resources.length,
    topo.showSearchLabel, item && item.id, ctx.title, ctx.step, ctx.phase, props.candidates.length,
  ].join(":");
}

function WorkbenchTopbarIsland(props) {
  var { isNarrow, isMedium } = useIslandViewport();
  var dragInFlight = useResourceDragInFlight();
  var pinnedPop = usePinnedPopoverState();
  var notifCtrl = useIslandNotifController({ notifications: props.notifications, onReload: props.onReloadNotifications, onOpenNotification: props.onOpenNotification, onSettings: props.onSettings });
  var statusCtrl = useIslandStatusController({ onStopSession: props.onStopSession, onSettings: props.onSettings, t: props.t });
  var unreadCount = Number(props.notifications && props.notifications.unreadCount || 0);
  var notifSplit = unreadCount > 0 || !!notifCtrl.toastTitle;
  var statusSplit = statusCtrl.activeKinds.length > 0;
  var sideSplit = !!props.showExpandChatSide;
  var measureRefs = { mainCore: useWbRef(null), sat: useWbRef(null), browser: useWbRef(null), notif: useWbRef(null), status: useWbRef(null) };
  var topo = wbIslandTopology(props.candidates, props.selectedTabKey, props.resources, props.browserManager, dragInFlight, props.resourceDropActive, isNarrow, isMedium);
  var depsKey = wbIslandMeasureKey(topo, notifSplit, statusSplit, sideSplit, unreadCount, notifCtrl, statusCtrl, dragInFlight, props);
  var sizes = useMeasuredWidths(measureRefs, depsKey, props.compact);
  var geo = wbIslandGeometry(topo, sizes, notifSplit, statusSplit, sideSplit);

  return (
    <div className={geo.clusterCls}>
      <WorkbenchIslandMainSizer activeItem={topo.activeItem} totalCount={props.candidates.length} showSearchLabel={topo.showSearchLabel} renderKindIcon={props.renderKindIcon} measureRef={measureRefs.mainCore} t={props.t} />
      <WorkbenchIslandGooStage notifWidth={geo.notifWidth} notifGap={geo.notifGap} hasBrowser={geo.hasBrowser} browserWidth={geo.browserWidth} browserGap={geo.browserGap} statusWidth={geo.statusWidth} statusGap={geo.statusGap} sideGap={geo.sideGap} mainWidth={geo.mainWidth} satWidth={geo.satWidth} satGap={geo.satGap} ready={geo.ready} />
      <WorkbenchNotifDropletSatellite notifSplit={notifSplit} unreadCount={unreadCount} toastTitle={notifCtrl.toastTitle} ringKey={notifCtrl.ringKey} menuOpen={notifCtrl.isOpen} notifWidth={geo.notifWidth} notifGap={geo.notifGap} ready={geo.ready} notifMeasureRef={measureRefs.notif} onToggleMenu={notifCtrl.toggle} onKeyDown={props.onKeyDown} t={props.t} />
      <div className="workbench-island workbench-island-main" style={geo.mainStyle}>
        <span className={geo.notifSlotCls} aria-hidden="true" />
        <span className={geo.notifSepCls} aria-hidden="true" />
        <div className="workbench-island-main-core">
          <WorkbenchIslandContextButton activeItem={topo.activeItem} totalCount={props.candidates.length} overflowOpen={props.overflowOpen} renderKindIcon={props.renderKindIcon} t={props.t} onOpenTabCenter={props.onOpenTabCenter} onOpenSessionMenu={props.onOpenSessionMenu} onSchedulePreview={props.onSchedulePreview} onClosePreview={props.onClosePreview} onStartTabDrag={props.onStartTabDrag} onFinishTabDrag={props.onFinishTabDrag} onKeyDown={props.onKeyDown} onDropResourceToItem={props.onDropResourceToItem} />
          <span className="workbench-island-sep" aria-hidden="true" />
          <button type="button" data-cyrene-node-id="open_search" className="workbench-island-inner workbench-island-search workbench-search-btn" onClick={props.onSearch} title={props.t("workbench.search")} aria-label={props.t("workbench.search")}>
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.2-3.2" /></svg>
            {topo.showSearchLabel ? <span className="workbench-island-search-label">{props.t("workbench.search")}</span> : null}
          </button>
        </div>
        <span className={geo.sepCls} aria-hidden="true" />
        <span className={geo.pinSlotCls} style={geo.pinSlotStyle} aria-hidden="true" />
      </div>
      <WorkbenchDropletSatellite pinSplit={topo.pinSplit} dragInFlight={dragInFlight} resourceDropActive={props.resourceDropActive} count={props.resources.length} visiblePins={topo.visiblePins} extraPins={topo.extraPins} pinnedMenuOpen={pinnedPop.isOpen} satWidth={geo.satWidth} satGap={geo.satGap} ready={geo.ready} satMeasureRef={measureRefs.sat} shelfDragHandlers={props.shelfDragHandlers} onToggleMenu={pinnedPop.toggle} onOpenPinnedResource={props.onOpenPinnedResource} onUnpinResource={props.onUnpinResource} onOpenResourceMenu={props.onOpenResourceMenu} onKeyDown={props.onKeyDown} t={props.t} />
      <WorkbenchBrowserDropletSatellite browserManager={props.browserManager} browserSplit={topo.browserSplit} visiblePages={topo.visibleBrowserPages} browserWidth={geo.browserWidth} browserGap={geo.browserGap} ready={geo.ready} browserMeasureRef={measureRefs.browser} onKeyDown={props.onKeyDown} t={props.t} />
      <WorkbenchStatusDropletSatellite activeKinds={statusCtrl.activeKinds} broadcastText={statusCtrl.broadcastText} menuOpen={statusCtrl.isOpen} statusWidth={geo.statusWidth} statusGap={geo.statusGap} ready={geo.ready} statusMeasureRef={measureRefs.status} onToggleMenu={statusCtrl.toggle} onKeyDown={props.onKeyDown} t={props.t} />
      <WorkbenchSideRestoreDroplet sideSplit={sideSplit} sideGap={geo.sideGap} ready={geo.ready} onExpandChatSide={props.onExpandChatSide} onKeyDown={props.onKeyDown} t={props.t} />
      <WorkbenchPinnedPopover menu={pinnedPop.menu} resources={props.resources} t={props.t} onClose={pinnedPop.close} onOpenPinnedResource={props.onOpenPinnedResource} onUnpinResource={props.onUnpinResource} onCopyReference={props.onCopyResourceReference} />
      <WorkbenchNotifPopoverPortal menu={notifCtrl.menu} notifications={props.notifications} tab={notifCtrl.tab} busy={notifCtrl.busy} onTabChange={notifCtrl.setTab} onMarkAllRead={notifCtrl.markAllRead} onMarkOneRead={notifCtrl.markOneRead} onOpenItem={notifCtrl.openItem} onSettings={notifCtrl.openSettings} onClose={notifCtrl.close} t={props.t} />
      <WorkbenchStatusPopoverPortal menu={statusCtrl.menu} snap={statusCtrl.snap} onStopKind={statusCtrl.stopKind} onStopAll={statusCtrl.stopAll} onSettings={statusCtrl.openSettings} onClose={statusCtrl.close} t={props.t} />
    </div>
  );
}

export { WorkbenchTopbarIsland, wbIslandGeometry };
