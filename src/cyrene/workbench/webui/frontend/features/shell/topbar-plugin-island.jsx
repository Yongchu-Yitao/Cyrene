// Declarative Plugin Topbar Island droplets (dot / full) + lazy Popover.
// Pills are always host-rendered from structured state; iframes only mount
// lazily inside the popover when popover.mode === "view".

import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbSetBrowserOverlayObscured } from "../../shared/browser/overlays.jsx"
import { PluginFrontendService, PluginView, pluginLocalizedField } from "../../platform/plugins.jsx"
import { wbcSetPluginViewDrag } from "../../workbench-chat.jsx"
import { readTopbarMenuTop, readTopbarPortalTheme } from "./topbar-presentation.jsx"

var useIslandEffect = React.useEffect;
var useIslandRef = React.useRef;
var useIslandState = React.useState;

function pluginIslandGlyph(decl) {
  var iconName = String(decl && (decl.icon_name || decl.iconName) || "").trim().toLowerCase();
  if (iconName === "monitor" || iconName === "desktop" || iconName === "devices") {
    return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><rect x="2" y="3" width="20" height="14" rx="2" /><path d="M8 21h8M12 17v4" /></svg>;
  }
  if (iconName === "chart" || iconName === "sigma" || iconName === "usage") {
    return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M18 5H7l6 7-6 7h11" /></svg>;
  }
  if (iconName === "globe" || iconName === "browser") {
    return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" /></svg>;
  }
  if (iconName === "terminal") {
    return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="4" width="18" height="16" rx="3" /><path d="m7.5 9.5 3 2.5-3 2.5M13 14.5h3.5" /></svg>;
  }
  var text = String(decl && (decl.icon_text || decl.iconText || decl.icon) || "").trim();
  if (text) return <span className="workbench-plugin-island-glyph-text">{text.slice(0, 2)}</span>;
  return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1" /></svg>;
}

function resolveIslandTone(decl, state) {
  var tone = String(state && state.tone || decl && decl.accent || "accent").trim().toLowerCase();
  if (["accent", "green", "amber", "blue", "red", "neutral"].indexOf(tone) >= 0) return tone;
  return "accent";
}

function resolveIslandText(decl, state) {
  var title = pluginLocalizedField(decl, "title") || String(decl && decl.id || "");
  var label = String(state && state.label || "").trim() || title;
  var badge = String(state && state.badge || "").trim();
  return { title: title, label: label, badge: badge };
}

function WorkbenchPluginIslandIndicator({ indicator, progress }) {
  var kind = String(indicator || "none").trim().toLowerCase();
  if (kind === "none") return null;
  if (kind === "spinner") {
    return <span className="workbench-plugin-island-ind is-spinner" aria-hidden="true" />;
  }
  if (kind === "equalizer") {
    return (
      <span className="workbench-plugin-island-ind is-equalizer" aria-hidden="true">
        <i /><i /><i />
      </span>
    );
  }
  if (kind === "progress") {
    var pct = Math.round(Math.max(0, Math.min(1, Number(progress) || 0)) * 100);
    return <span className="workbench-plugin-island-ind is-progress" style={{ "--wb-pi-progress": pct + "%" }} aria-hidden="true" />;
  }
  return <span className={"workbench-plugin-island-ind " + (kind === "pulse" ? "is-pulse" : "is-dot")} aria-hidden="true" />;
}

function useIslandBroadcast(state) {
  var text = String(state && state.broadcast || "").trim();
  var updatedAt = Number(state && state.updated_at || 0);
  var duration = Number(state && state.broadcast_ms || 2800);
  var [visibleText, setVisibleText] = useIslandState("");
  var lastKeyRef = useIslandRef("");

  useIslandEffect(function () {
    if (!text) { setVisibleText(""); return undefined; }
    var sig = text + "@" + updatedAt;
    if (sig === lastKeyRef.current) return undefined;
    lastKeyRef.current = sig;
    setVisibleText(text);
    var timer = window.setTimeout(function () { setVisibleText(""); }, Math.max(800, Math.min(10000, duration)));
    return function () { window.clearTimeout(timer); };
  }, [text, updatedAt, duration]);

  return visibleText;
}

function WorkbenchPluginIslandSizer({ decl, state, onMeasure }) {
  var sizerRef = useIslandRef(null);
  var copy = resolveIslandText(decl, state);
  var indicator = String(state && state.indicator || "none");
  var key = String(decl && decl.key || "");

  useIslandEffect(function () {
    var node = sizerRef.current;
    if (!node || typeof onMeasure !== "function") return undefined;
    function report() {
      var width = Math.ceil(node.getBoundingClientRect().width);
      if (width > 0) onMeasure(key, width);
    }
    report();
    var ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(report) : null;
    if (ro) ro.observe(node);
    return function () { if (ro) ro.disconnect(); };
  }, [key, copy.label, copy.badge, indicator]);

  return (
    <div ref={sizerRef} className="workbench-island-sat-sizer workbench-plugin-island-sizer" aria-hidden="true">
      <span className="workbench-plugin-island-btn is-full">
        <span className="workbench-plugin-island-glyph">{pluginIslandGlyph(decl)}</span>
        {indicator !== "none" ? <WorkbenchPluginIslandIndicator indicator={indicator} progress={state && state.progress} /> : null}
        <span className="workbench-plugin-island-label">{copy.label}</span>
        {copy.badge ? <span className="workbench-plugin-island-badge">{copy.badge}</span> : null}
      </span>
    </div>
  );
}

function buildDropletClasses(tone, isDot, isSplit, isOpen) {
  var widthCls = isDot ? " is-dot" : " is-full";
  var splitCls = isSplit ? " is-split" : " is-merged";
  return {
    satCls: "workbench-plugin-island-sat tone-" + tone + widthCls + splitCls + (isOpen ? " is-open" : ""),
    btnCls: "workbench-plugin-island-btn" + widthCls + (isOpen ? " active" : ""),
  };
}

function buildDropletMeta(slot, isOpen, broadcast) {
  var isDot = slot.resolvedWidth === "dot";
  var isSplit = slot.phase === "split";
  var copy = resolveIslandText(slot.decl, slot.state);
  var cls = buildDropletClasses(resolveIslandTone(slot.decl, slot.state), isDot, isSplit, isOpen);
  var state = slot.state || {};
  return {
    isDot: isDot,
    isSplit: isSplit,
    indicator: String(state.indicator || "none"),
    progress: state.progress,
    tip: copy.badge ? (copy.label + " · " + copy.badge) : copy.label,
    displayLabel: broadcast || copy.label,
    showBadge: !!(copy.badge && !broadcast),
    badge: copy.badge,
    satStyle: { width: (isSplit ? slot.slotWidthPx : 36) + "px", marginRight: (isSplit ? 10 : -36) + "px" },
    satCls: cls.satCls,
    btnCls: cls.btnCls,
  };
}

function WorkbenchPluginIslandDropletFullBody({ m, broadcast }) {
  return (
    <>
      {m.indicator !== "none" ? <WorkbenchPluginIslandIndicator indicator={m.indicator} progress={m.progress} /> : null}
      <span className={"workbench-plugin-island-label" + (broadcast ? " is-broadcast" : "")}>{m.displayLabel}</span>
      {m.showBadge ? <span className="workbench-plugin-island-badge">{m.badge}</span> : null}
    </>
  );
}

function WorkbenchPluginIslandDroplet({ slot, isOpen, onToggle, onContextMenu, onKeyDown }) {
  var broadcast = useIslandBroadcast(slot.state);
  var m = buildDropletMeta(slot, isOpen, broadcast);
  var showDotInd = m.isDot && m.indicator !== "none";
  return (
    <div className={m.satCls} style={m.satStyle} aria-hidden={!m.isSplit}>
      <button
        type="button"
        data-workbench-topbar-item={"plugin-island:" + slot.key}
        data-cyrene-context-menu="true"
        className={m.btnCls}
        tabIndex={m.isSplit ? 0 : -1}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        aria-label={m.tip}
        title={m.tip}
        onClick={function (event) { onToggle(event, slot); }}
        onContextMenu={function (event) { onContextMenu(event, slot); }}
        onKeyDown={onKeyDown}
      >
        <span className="workbench-plugin-island-glyph" aria-hidden="true">
          {pluginIslandGlyph(slot.decl)}
          {showDotInd ? <span className="workbench-plugin-island-dot-corner"><WorkbenchPluginIslandIndicator indicator={m.indicator} progress={m.progress} /></span> : null}
        </span>
        {!m.isDot ? <WorkbenchPluginIslandDropletFullBody m={m} broadcast={broadcast} /> : null}
      </button>
    </div>
  );
}

function WorkbenchPiMetrics({ metrics }) {
  if (!metrics.length) return null;
  return (
    <div className="workbench-pi-metrics">
      {metrics.map(function (metric, idx) {
        return <div key={idx} className="workbench-pi-metric"><span>{metric.label}</span><b>{metric.value}</b></div>;
      })}
    </div>
  );
}

function WorkbenchPiItems({ items }) {
  if (!items.length) return null;
  return (
    <div className="workbench-pi-items">
      {items.map(function (item, idx) {
        return (
          <div key={item.id || idx} className={"workbench-pi-item" + (item.active ? " is-active" : "")}>
            <span className="workbench-pi-item-copy">
              <b>{item.title}</b>
              {item.subtitle ? <small>{item.subtitle}</small> : null}
            </span>
            {item.badge ? <span className="workbench-pi-item-badge">{item.badge}</span> : null}
          </div>
        );
      })}
    </div>
  );
}

function WorkbenchPiActions({ actions, busyId, onRun }) {
  if (!actions.length) return null;
  return (
    <div className="workbench-pi-actions">
      {actions.map(function (action) {
        var label = pluginLocalizedField(action, "label") || action.label || action.id;
        var toneCls = action.tone === "danger" ? " is-danger" : (action.tone === "primary" ? " is-primary" : "");
        return (
          <button key={action.id} type="button" className={"workbench-pi-action-btn" + toneCls} disabled={busyId === action.id} onClick={function () { onRun(action); }}>
            {label}
          </button>
        );
      })}
    </div>
  );
}

function extractNativeBodyData(decl, state, t) {
  var popData = state && state.popover_data && typeof state.popover_data === "object" ? state.popover_data : {};
  return {
    metrics: Array.isArray(popData.metrics) ? popData.metrics : [],
    items: Array.isArray(popData.items) ? popData.items : [],
    actions: Array.isArray(decl && decl.actions) ? decl.actions : [],
    emptyCopy: popData.subtitle || pluginLocalizedField(decl, "subtitle") || t("workbench.pluginIsland.activeReady", "Plugin island is active"),
  };
}

function WorkbenchPluginIslandNativeBody({ decl, state, projectId, onActionDone, t }) {
  var [busyId, setBusyId] = useIslandState("");
  var d = extractNativeBodyData(decl, state, t);

  function runAction(action) {
    if (!action || !action.method || busyId) return;
    setBusyId(action.id);
    PluginFrontendService.call(decl.pack_id, action.method, {
      island_id: decl.id,
      action_id: action.id,
      state: state ? state.state : null,
    }, projectId).catch(function () {}).finally(function () {
      setBusyId("");
      if (typeof onActionDone === "function") onActionDone();
    });
  }

  return (
    <div className="workbench-pi-native-body">
      <WorkbenchPiMetrics metrics={d.metrics} />
      <WorkbenchPiItems items={d.items} />
      {!d.metrics.length && !d.items.length ? <div className="workbench-pi-empty">{d.emptyCopy}</div> : null}
      <WorkbenchPiActions actions={d.actions} busyId={busyId} onRun={runAction} />
    </div>
  );
}

function buildIslandPopoverViewPayload(decl, state, projectId) {
  var viewId = String(decl && decl.popover && decl.popover.view || "");
  return {
    packId: String(decl && decl.pack_id || ""),
    viewId: viewId,
    instanceId: "island:" + String(decl && decl.id || "default"),
    projectId: String(projectId || ""),
    paneOwnerScope: "chat",
    title: pluginLocalizedField(decl, "title") || String(decl && decl.id || ""),
    subtitle: pluginLocalizedField(decl, "subtitle") || String(decl && decl.pack_id || ""),
    state: state && state.state != null ? state.state : null,
  };
}

function resolveIslandPopoverDims(popCfg, isViewMode) {
  var maxW = window.innerWidth - 16;
  var widthPx = Math.min(isViewMode ? (Number(popCfg.width) || 360) : 320, maxW);
  var viewHeightPx = Math.min(Number(popCfg.height) || 320, Math.max(220, window.innerHeight - 140));
  return { widthPx: widthPx, viewHeightPx: viewHeightPx };
}

function buildIslandPopoverBoxStyle(popover, widthPx) {
  var originX = popover.originX || Math.round(widthPx / 2);
  return Object.assign({}, popover.portalTheme, {
    left: popover.left,
    top: popover.top,
    width: widthPx + "px",
    transformOrigin: originX + "px 0px",
  });
}

function resolveIslandPopoverSubtitle(decl, state) {
  var popSub = state && state.popover_data ? state.popover_data.subtitle : "";
  return String(popSub || pluginLocalizedField(decl, "subtitle") || "").trim();
}

function buildIslandPopoverMeta(popover, projectId) {
  var decl = popover.decl || {};
  var state = popover.state || null;
  var popCfg = decl.popover && typeof decl.popover === "object" ? decl.popover : { mode: "native" };
  var viewId = String(popCfg.view || "");
  var isViewMode = popCfg.mode === "view" && !!viewId;
  var dims = resolveIslandPopoverDims(popCfg, isViewMode);
  return {
    decl: decl,
    state: state,
    viewId: viewId,
    isViewMode: isViewMode,
    copy: resolveIslandText(decl, state),
    subtitle: resolveIslandPopoverSubtitle(decl, state),
    tone: resolveIslandTone(decl, state),
    viewHeightPx: dims.viewHeightPx,
    dragPayload: viewId ? buildIslandPopoverViewPayload(decl, state, projectId) : null,
    portalCls: "workbench-session-menu-portal workbench-pi-popover-portal" + (popover.closing ? " is-closing" : "") + (popover.dragging ? " is-dragging" : ""),
    boxStyle: buildIslandPopoverBoxStyle(popover, dims.widthPx),
  };
}

function WorkbenchPiSplitButton({ onClick, t }) {
  var label = t("workbench.pluginIsland.openInSplit", "Open in split pane");
  return (
    <button type="button" className="workbench-pi-split-btn" title={label} aria-label={label} onClick={onClick}>
      <svg viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="2" y="2.5" width="12" height="11" rx="2" /><path d="M8.5 2.5v11" />
      </svg>
    </button>
  );
}

function WorkbenchPiPopoverHeader({ meta, onOpenSplitView, onStartDrag, onEndDrag, t }) {
  var drag = meta.dragPayload;
  var dragProps = drag ? {
    draggable: "true",
    onDragStart: function (event) { wbcSetPluginViewDrag(event, drag); if (typeof onStartDrag === "function") onStartDrag(); },
    onDragEnd: onEndDrag,
  } : {};
  return (
    <div className={"workbench-pi-popover-head" + (drag ? " is-draggable" : "")} {...dragProps}>
      <span className={"workbench-pi-popover-icon tone-" + meta.tone} aria-hidden="true">{pluginIslandGlyph(meta.decl)}</span>
      <span className="workbench-pi-popover-title">
        <b>{meta.copy.title}</b>
        {meta.subtitle ? <small>{meta.subtitle}</small> : null}
      </span>
      {meta.copy.badge ? <span className="workbench-pi-popover-badge">{meta.copy.badge}</span> : null}
      {meta.viewId ? <WorkbenchPiSplitButton onClick={function () { onOpenSplitView(meta.decl, meta.state); }} t={t} /> : null}
    </div>
  );
}

function WorkbenchPluginIslandPopover({ popover, projectId, onClose, onOpenSplitView, onStartDrag, onEndDrag, t }) {
  useIslandEffect(function () {
    if (!popover) return undefined;
    wbSetBrowserOverlayObscured(1);
    function onKey(event) { if (event.key === "Escape") onClose(); }
    window.addEventListener("resize", onClose);
    document.addEventListener("keydown", onKey);
    return function () {
      wbSetBrowserOverlayObscured(-1);
      window.removeEventListener("resize", onClose);
      document.removeEventListener("keydown", onKey);
    };
  }, [!!popover]);

  if (!popover || typeof ReactDOM === "undefined") return null;
  var meta = buildIslandPopoverMeta(popover, projectId);
  return ReactDOM.createPortal((
    <div className={meta.portalCls} style={popover.portalTheme}>
      <div className="workbench-session-menu-scrim" onPointerDown={onClose} />
      <div className={"workbench-pi-popover tone-" + meta.tone} role="dialog" aria-label={meta.copy.title} style={meta.boxStyle}>
        <WorkbenchPiPopoverHeader meta={meta} onOpenSplitView={onOpenSplitView} onStartDrag={onStartDrag} onEndDrag={onEndDrag} t={t} />
        {meta.isViewMode ? (
          <div className="workbench-pi-view-frame-wrap" style={{ height: meta.viewHeightPx + "px" }}>
            <PluginView payload={meta.dragPayload} projectId={projectId} />
          </div>
        ) : (
          <WorkbenchPluginIslandNativeBody decl={meta.decl} state={meta.state} projectId={projectId} t={t} />
        )}
      </div>
    </div>
  ), document.body);
}

function computePluginIslandPopoverAnchor(anchorEl, widthPx) {
  var rect = anchorEl.getBoundingClientRect();
  var clampedW = Math.min(widthPx || 320, window.innerWidth - 16);
  var left = Math.max(8, Math.min(rect.left + rect.width / 2 - clampedW / 2, window.innerWidth - clampedW - 8));
  var originX = Math.max(24, Math.min(clampedW - 24, Math.round(rect.left + rect.width / 2 - left)));
  return {
    left: Math.round(left),
    top: Math.min(window.innerHeight - 16, readTopbarMenuTop(rect)),
    originX: originX,
    portalTheme: readTopbarPortalTheme(),
  };
}

export {
  pluginIslandGlyph,
  resolveIslandTone,
  resolveIslandText,
  WorkbenchPluginIslandIndicator,
  WorkbenchPluginIslandSizer,
  WorkbenchPluginIslandDroplet,
  WorkbenchPluginIslandPopover,
  computePluginIslandPopoverAnchor,
};
