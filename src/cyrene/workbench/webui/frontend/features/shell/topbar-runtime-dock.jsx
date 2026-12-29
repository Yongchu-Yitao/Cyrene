import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbSetBrowserOverlayObscured } from "../../shared/browser/overlays.jsx"
import { pluginLocalizedField } from "../../platform/plugins.jsx"
import { wbcSetPluginViewDrag, wbcSetResourceDrag } from "../../workbench-chat.jsx"
import { WorkbenchAssetIcon } from "./topbar-session-view.jsx"
import { readTopbarMenuTop, readTopbarPortalTheme } from "./topbar-presentation.jsx"
import { useTopbarVisibility } from "./topbar-visibility-store.jsx"
import { openTopbarContextMenu } from "./topbar-context-menu.jsx"
import {
  pluginIslandGlyph,
  resolveIslandTone,
  resolveIslandText,
  WorkbenchPluginIslandSizer,
  WorkbenchPluginIslandDroplet,
  WorkbenchPluginIslandPopover,
  computePluginIslandPopoverAnchor,
} from "./topbar-plugin-island.jsx"
import {
  MOTHER_SEP_WIDTH_PX,
  buildPluginIslandCandidates,
  useIslandExpirationClock,
  computeMotherCapsuleWidth,
  useMotherSlotMeasurements,
  useRightClusterBudget,
  useAnimatedPluginIslandSlots,
  useAnimatedMotherPresence,
  buildGooBlobStyle,
  computeRightClusterLayout,
  WorkbenchRightGooStage,
  allocatePluginIslands,
} from "./topbar-right-goo.jsx"

var useDockEffect = React.useEffect;
var useDockRef = React.useRef;
var useDockState = React.useState;

function dockTerminalVisible(terminal) {
  if (!terminal) return false;
  var launchMode = String(terminal.launchMode || "").trim().toLowerCase();
  var status = String(terminal.status || "").trim().toLowerCase();
  return launchMode !== "one_shot" || status === "starting" || status === "running";
}

function dockTerminalRunning(terminal) {
  var status = String(terminal && terminal.status || "").trim().toLowerCase();
  return status === "running" || status === "starting";
}

function sortDockTerminals(list) {
  return (Array.isArray(list) ? list : []).filter(dockTerminalVisible).slice().sort(function (a, b) {
    var ar = dockTerminalRunning(a) ? 0 : 1;
    var br = dockTerminalRunning(b) ? 0 : 1;
    if (ar !== br) return ar - br;
    return Number(a && a.orderIndex || 0) - Number(b && b.orderIndex || 0);
  });
}

function readVisiblePluginTools(snapshot) {
  var entries = Array.isArray(snapshot && snapshot.workbenchEntries) ? snapshot.workbenchEntries : [];
  var tools = Array.isArray(snapshot && snapshot.projectTools) ? snapshot.projectTools : [];
  return tools.filter(function (tool) {
    var key = String(tool && tool.pack_id || "") + "/" + String(tool && (tool.id || tool.view) || "");
    var entry = entries.find(function (item) { return String(item && item.key || "") === key; });
    return !entry || entry.configured_visible !== false;
  });
}

function pluginToolGlyph(tool) {
  return pluginIslandGlyph(tool);
}

function isPluginToolActive(tool, candidates) {
  var packId = String(tool && tool.pack_id || "");
  var viewId = String(tool && tool.view || "");
  return (Array.isArray(candidates) ? candidates : []).some(function (item) {
    if (!item || item.kind !== "plugin-view") return false;
    var payload = item.payload && typeof item.payload === "object" ? item.payload : {};
    var samePack = packId && String(payload.packId || payload.pack_id || "") === packId;
    if (!samePack) return false;
    return !viewId || String(payload.viewId || payload.view_id || "") === viewId;
  });
}

function isCollectionPluginTool(tool) {
  return String(tool && tool.presentation || "") === "collection";
}

function resolveRuntimeActionPage(detail, activePage) {
  if (activePage === "cyrene" && detail && detail.type === "open-plugin" && !isCollectionPluginTool(detail.tool)) {
    return "cyrene";
  }
  return "chat";
}

function resolveDockDragPage(kind, activePage) {
  if (kind === "plugin" && activePage === "cyrene") return "cyrene";
  return "chat";
}

function readAssistantPluginViews() {
  var list = typeof window !== "undefined" ? window.__cyreneAssistantPluginViews : null;
  return Array.isArray(list) ? list : [];
}

function mergeDockCandidates(candidates, assistantPluginViews) {
  var base = Array.isArray(candidates) ? candidates : [];
  if (!Array.isArray(assistantPluginViews) || !assistantPluginViews.length) return base;
  return base.concat(assistantPluginViews);
}

function dispatchRuntimeAction(detail, activePage, onOpenPage) {
  var targetPage = resolveRuntimeActionPage(detail, activePage);
  var payload = Object.assign({}, detail, { targetPage: targetPage });
  if (activePage !== targetPage && onOpenPage) onOpenPage(targetPage);
  var evt = new CustomEvent("workbench:runtime-dock-action", { detail: payload, cancelable: true });
  window.dispatchEvent(evt);
  if (!evt.defaultPrevented) {
    window.__cyrenePendingRuntimeAction = payload;
  }
}

function useRuntimeDockData(projectId, popoverOpen) {
  var [terminals, setTerminals] = useDockState([]);
  var [assistantPluginViews, setAssistantPluginViews] = useDockState(readAssistantPluginViews);
  var [pluginSnapshot, setPluginSnapshot] = useDockState(function () {
    return workbenchServices.plugins().snapshot();
  });

  function refreshTerminals() {
    var svc = workbenchServices.terminal();
    var client = svc && svc.Client;
    if (!projectId || !client || typeof client.list !== "function") {
      setTerminals([]);
      return Promise.resolve([]);
    }
    return client.list(projectId).then(function (payload) {
      var sorted = sortDockTerminals(payload && payload.terminals);
      setTerminals(sorted);
      return sorted;
    }).catch(function () { return []; });
  }

  useDockEffect(function () {
    refreshTerminals();
    var frame = 0;
    function schedule() {
      if (frame) return;
      frame = window.requestAnimationFrame(function () { frame = 0; refreshTerminals(); });
    }
    function onEvent(event) {
      if (!event || event.type !== "terminal_list_changed") return;
      var eventPid = String(event.project_id || "");
      if (!eventPid || eventPid === String(projectId || "")) schedule();
    }
    function onTerminalsSync(event) {
      var detail = event && event.detail;
      if (!detail || String(detail.projectId || "") !== String(projectId || "")) return;
      if (Array.isArray(detail.terminals)) setTerminals(sortDockTerminals(detail.terminals));
    }
    var unsubEvents = workbenchServices.events().subscribe(onEvent);
    window.addEventListener("workbench:terminals-sync", onTerminalsSync);
    window.addEventListener("focus", schedule);
    return function () {
      if (frame) window.cancelAnimationFrame(frame);
      unsubEvents();
      window.removeEventListener("workbench:terminals-sync", onTerminalsSync);
      window.removeEventListener("focus", schedule);
    };
  }, [projectId]);

  useDockEffect(function () {
    if (popoverOpen) refreshTerminals();
  }, [popoverOpen]);

  useDockEffect(function () {
    return workbenchServices.plugins().subscribe(setPluginSnapshot);
  }, []);

  useDockEffect(function () {
    function onAssistantPluginsSync(event) {
      var items = event && event.detail && event.detail.items;
      setAssistantPluginViews(Array.isArray(items) ? items : []);
    }
    window.addEventListener("workbench:assistant-plugins-sync", onAssistantPluginsSync);
    return function () {
      window.removeEventListener("workbench:assistant-plugins-sync", onAssistantPluginsSync);
    };
  }, []);

  return {
    terminals: terminals,
    assistantPluginViews: assistantPluginViews,
    pluginTools: readVisiblePluginTools(pluginSnapshot),
    topbarIslands: Array.isArray(pluginSnapshot && pluginSnapshot.topbarIslands) ? pluginSnapshot.topbarIslands : [],
    topbarIslandStates: pluginSnapshot && pluginSnapshot.topbarIslandStates && typeof pluginSnapshot.topbarIslandStates === "object" ? pluginSnapshot.topbarIslandStates : {},
    refreshTerminals: refreshTerminals,
  };
}

function useRuntimePopoverState() {
  var [menu, setMenu] = useDockState(null);
  var [tab, setTab] = useDockState("terminal");
  var closeTimerRef = useDockRef(0);

  useDockEffect(function () {
    return function () { if (closeTimerRef.current) clearTimeout(closeTimerRef.current); };
  }, []);

  function close() {
    if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    var reduced = typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) { closeTimerRef.current = 0; setMenu(null); return; }
    setMenu(function (cur) { return cur ? Object.assign({}, cur, { closing: true }) : cur; });
    closeTimerRef.current = setTimeout(function () { closeTimerRef.current = 0; setMenu(null); }, 150);
  }

  function openOrToggle(event, targetTab) {
    event.preventDefault();
    event.stopPropagation();
    if (menu && !menu.closing && tab === targetTab) { close(); return; }
    if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    closeTimerRef.current = 0;
    setTab(targetTab);
    if (menu && !menu.closing) return;
    var anchor = event.currentTarget.closest(".workbench-runtime-dock") || event.currentTarget;
    var rect = anchor.getBoundingClientRect();
    var width = Math.min(340, window.innerWidth - 16);
    var left = Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8));
    var originX = Math.max(24, Math.min(width - 24, Math.round(rect.left + rect.width / 2 - left)));
    setMenu({
      left: left,
      top: Math.min(window.innerHeight - 16, readTopbarMenuTop(rect)),
      originX: originX,
      portalTheme: readTopbarPortalTheme(),
      closing: false,
    });
  }

  return { menu: menu, tab: tab, setTab: setTab, isOpen: !!(menu && !menu.closing), openOrToggle: openOrToggle, close: close };
}

function usePluginIslandPopoverState(topbarIslands, topbarIslandStates) {
  var [popover, setPopover] = useDockState(null);
  var closeTimerRef = useDockRef(0);

  useDockEffect(function () {
    return function () { if (closeTimerRef.current) clearTimeout(closeTimerRef.current); };
  }, []);

  function close() {
    if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    var reduced = typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) { closeTimerRef.current = 0; setPopover(null); return; }
    setPopover(function (cur) { return cur ? Object.assign({}, cur, { closing: true }) : cur; });
    closeTimerRef.current = setTimeout(function () { closeTimerRef.current = 0; setPopover(null); }, 150);
  }

  function openOrToggle(event, slot) {
    event.preventDefault();
    event.stopPropagation();
    if (popover && !popover.closing && popover.key === slot.key) { close(); return; }
    if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    closeTimerRef.current = 0;
    var popCfg = slot.decl && slot.decl.popover;
    var widthPx = popCfg && popCfg.mode === "view" ? (Number(popCfg.width) || 360) : 320;
    var anchor = computePluginIslandPopoverAnchor(event.currentTarget, widthPx);
    setPopover(Object.assign({}, anchor, {
      key: slot.key,
      decl: slot.decl,
      state: slot.state,
      closing: false,
      dragging: false,
    }));
  }

  function setDragging(flag) {
    setPopover(function (cur) { return cur ? Object.assign({}, cur, { dragging: !!flag }) : cur; });
  }

  var livePopover = null;
  if (popover) {
    var freshDecl = (topbarIslands || []).find(function (item) {
      return String(item && item.key || (item.pack_id + "/" + item.id)) === popover.key;
    }) || popover.decl;
    var freshState = (topbarIslandStates && topbarIslandStates[popover.key]) || popover.state;
    livePopover = Object.assign({}, popover, { decl: freshDecl, state: freshState });
  }

  return { popover: livePopover, openKey: livePopover && !livePopover.closing ? livePopover.key : "", openOrToggle: openOrToggle, close: close, setDragging: setDragging };
}

function WorkbenchTerminalIcon() {
  return (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3" y="4" width="18" height="16" rx="3" />
      <path d="m7.5 9.5 3 2.5-3 2.5M13 14.5h3.5" />
    </svg>
  );
}

function buildTerminalChipMeta(runningTerminals, isOpen, t) {
  var count = runningTerminals.length;
  var primary = runningTerminals[0] || null;
  var hasRunning = count > 0;
  return {
    count: count,
    hasRunning: hasRunning,
    extra: Math.max(0, count - 1),
    title: primary && primary.title ? String(primary.title) : t("terminal.title", "Terminal"),
    idleLabel: t("terminal.title", "Terminal"),
    tip: hasRunning
      ? t("workbench.runtimeDock.terminalsRunningTip", { count: count }, "{count} running terminals")
      : t("workbench.runtimeDock.terminalsIdleTip", "Terminals"),
    cls: "workbench-runtime-term-chip" + (hasRunning ? " is-running" : " is-idle") + (isOpen ? " active" : ""),
  };
}

function WorkbenchRuntimeMenuItem({ kind, label, title, count, isOpen, onClick, onKeyDown }) {
  var terminal = kind === "terminal";
  return (
    <button
      type="button"
      role="menuitem"
      className="workbench-avatar-menu-item"
      data-workbench-topbar-item={terminal ? "runtime-terminals" : "runtime-plugins"}
      aria-haspopup="dialog"
      aria-expanded={isOpen}
      aria-label={title}
      onClick={onClick}
      onKeyDown={onKeyDown}
    >
      {terminal ? <WorkbenchTerminalIcon /> : <WorkbenchAssetIcon name="puzzle" />}
      <span>{label}</span>
      {count > 0 && <span className="workbench-avatar-tool-count">{count}</span>}
    </button>
  );
}

function WorkbenchTerminalChipBody({ m }) {
  return (
    <>
      {m.hasRunning ? <span className="workbench-runtime-live-dot" aria-hidden="true" /> : null}
      <span className="workbench-runtime-term-icon" aria-hidden="true"><WorkbenchTerminalIcon /></span>
      {m.hasRunning ? (
        <>
          <span className="workbench-runtime-term-label">{m.title}</span>
          <span className="workbench-runtime-term-compact-count">{m.count}</span>
          {m.extra > 0 ? <span className="workbench-runtime-term-extra">{"+" + m.extra}</span> : null}
        </>
      ) : (
        <span className="workbench-runtime-term-label is-idle-text">{m.idleLabel}</span>
      )}
    </>
  );
}

function WorkbenchTerminalChip({ compact, asSizer, hidden, runningTerminals, isOpen, onClick, onContextMenu, onKeyDown, t }) {
  var m = buildTerminalChipMeta(runningTerminals, isOpen, t);
  if (compact) return <WorkbenchRuntimeMenuItem kind="terminal" label={m.idleLabel} title={m.tip} count={m.count} isOpen={isOpen} onClick={onClick} onKeyDown={onKeyDown} />;
  if (asSizer) return <span className={m.cls} aria-hidden="true"><WorkbenchTerminalChipBody m={m} /></span>;
  return (
    <button
      type="button"
      data-workbench-topbar-item={hidden ? undefined : "runtime-terminals"}
      data-cyrene-context-menu={hidden ? undefined : "true"}
      className={m.cls}
      tabIndex={hidden ? -1 : 0}
      aria-hidden={hidden || undefined}
      aria-haspopup="dialog"
      aria-expanded={isOpen}
      aria-label={m.tip}
      title={m.tip}
      onClick={onClick}
      onContextMenu={onContextMenu}
      onKeyDown={onKeyDown}
    >
      <WorkbenchTerminalChipBody m={m} />
    </button>
  );
}

function WorkbenchPluginIconStackBody({ pluginTools, overflowCount, candidates }) {
  var count = pluginTools.length;
  var visible = pluginTools.slice(0, 3);
  return (
    <>
      <span className="workbench-runtime-plugin-stack" aria-hidden="true">
        {visible.length ? visible.map(function (tool, index) {
          var key = String(tool.pack_id || "") + ":" + String(tool.id || tool.view || index);
          var active = isPluginToolActive(tool, candidates);
          return (
            <span key={key} className={"workbench-runtime-plugin-icon tone-" + (index % 4) + (active ? " is-active" : "")}>
              {pluginToolGlyph(tool)}
              {active ? <span className="workbench-runtime-plugin-active-dot" /> : null}
            </span>
          );
        }) : (
          <span className="workbench-runtime-plugin-icon is-empty">
            <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1" />
            </svg>
          </span>
        )}
      </span>
      <span className="workbench-runtime-plugin-count">{count}</span>
      {overflowCount > 0 ? <span className="workbench-runtime-overflow-dot" aria-hidden="true" /> : null}
    </>
  );
}

function WorkbenchPluginIconStack({ compact, asSizer, hidden, pluginTools, overflowCount, candidates, isOpen, onClick, onContextMenu, onKeyDown, t }) {
  var count = pluginTools.length;
  var tip = t("workbench.runtimeDock.pluginsTip", { count: count }, "Plugins ({count})");
  if (compact) return <WorkbenchRuntimeMenuItem kind="plugin" label={t("workbench.runtimeDock.plugins", "Plugins")} title={tip} count={count} isOpen={isOpen} onClick={onClick} onKeyDown={onKeyDown} />;
  var cls = "workbench-runtime-plugin-btn" + (isOpen ? " active" : "") + (overflowCount > 0 ? " has-overflow-islands" : "");
  if (asSizer) return <span className={cls} aria-hidden="true"><WorkbenchPluginIconStackBody pluginTools={pluginTools} overflowCount={overflowCount} candidates={candidates} /></span>;

  return (
    <button
      type="button"
      data-workbench-topbar-item={hidden ? undefined : "runtime-plugins"}
      data-cyrene-context-menu={hidden ? undefined : "true"}
      className={cls}
      tabIndex={hidden ? -1 : 0}
      aria-hidden={hidden || undefined}
      aria-haspopup="dialog"
      aria-expanded={isOpen}
      aria-label={tip}
      title={tip}
      onClick={onClick}
      onContextMenu={onContextMenu}
      onKeyDown={onKeyDown}
    >
      <WorkbenchPluginIconStackBody pluginTools={pluginTools} overflowCount={overflowCount} candidates={candidates} />
    </button>
  );
}

function resolveDockPluginOwnerScope(tool, activePage) {
  if (activePage === "cyrene") return "chat";
  return String(tool && tool.pane_owner_scope || "chat");
}

function buildDockPluginDragPayload(tool, projectId, activePage) {
  var packId = String(tool && tool.pack_id || "");
  var viewId = String(tool && tool.view || "");
  return {
    packId: packId,
    viewId: viewId,
    instanceId: String(tool && (tool.instance_id || tool.instanceId) || "default"),
    projectId: String(projectId || ""),
    paneOwnerScope: resolveDockPluginOwnerScope(tool, activePage),
    title: pluginLocalizedField(tool, "title") || tool.id || packId,
    subtitle: pluginLocalizedField(tool, "subtitle") || packId,
    state: !tool || tool.state == null ? null : tool.state,
  };
}

function WorkbenchRuntimeTerminalRow({ terminal, onOpenTerminal, onDeleteTerminal, onStartDrag, onEndDrag, t }) {
  var running = dockTerminalRunning(terminal);
  var title = String(terminal.displayTitle || terminal.title || t("terminal.title", "Terminal"));
  var detail = String(terminal.cwd || (running ? t("workbench.runtimeDock.running", "Running") : t("workbench.runtimeDock.idle", "Exited")));
  return (
    <div
      className="workbench-runtime-row is-draggable"
      draggable="true"
      onDragStart={function (event) {
        if (event.target && event.target.closest && event.target.closest(".workbench-runtime-row-actions")) {
          event.preventDefault();
          return;
        }
        wbcSetResourceDrag(event, { kind: "terminal", terminalId: String(terminal.id || ""), title: title });
        onStartDrag("terminal");
      }}
      onDragEnd={onEndDrag}
    >
      <div
        role="button"
        tabIndex={0}
        className="workbench-runtime-row-main"
        onClick={function () { onOpenTerminal(terminal); }}
        onKeyDown={function (event) {
          if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onOpenTerminal(terminal); }
        }}
      >
        <span className={"workbench-runtime-row-badge is-term" + (running ? " is-running" : "")} aria-hidden="true">
          <WorkbenchTerminalIcon />
          {running ? <span className="workbench-runtime-live-dot" /> : null}
        </span>
        <span className="workbench-runtime-row-copy">
          <b>{title}</b>
          <small>{detail}</small>
        </span>
      </div>
      <div className="workbench-runtime-row-actions">
        <button type="button" className="workbench-runtime-open-btn" onClick={function () { onOpenTerminal(terminal); }}>
          {t("workbench.runtimeDock.open", "Open")}
        </button>
        <button
          type="button"
          className="workbench-runtime-stop-btn"
          title={t("workbench.runtimeDock.closeTerminal", "Close terminal")}
          aria-label={t("workbench.runtimeDock.closeTerminal", "Close terminal")}
          onClick={function () { onDeleteTerminal(terminal); }}
        >
          <svg viewBox="0 0 16 16" width="11" height="11" fill="currentColor" aria-hidden="true"><rect x="3.5" y="3.5" width="9" height="9" rx="1.6" /></svg>
        </button>
      </div>
    </div>
  );
}

function WorkbenchRuntimeTerminalList({ terminals, onOpenTerminal, onDeleteTerminal, onStartDrag, onEndDrag, t }) {
  if (!terminals.length) {
    return (
      <div className="workbench-runtime-empty">
        <b>{t("workbench.runtimeDock.noTerminals", "No terminals yet")}</b>
        <span>{t("workbench.runtimeDock.noTerminalsHint", "Click + New terminal to launch a workspace shell")}</span>
      </div>
    );
  }
  return (
    <div className="workbench-runtime-list">
      {terminals.map(function (terminal) {
        return (
          <WorkbenchRuntimeTerminalRow
            key={terminal.id}
            terminal={terminal}
            onOpenTerminal={onOpenTerminal}
            onDeleteTerminal={onDeleteTerminal}
            onStartDrag={onStartDrag}
            onEndDrag={onEndDrag}
            t={t}
          />
        );
      })}
    </div>
  );
}

function resolveLivePluginRowInfo(liveIsland) {
  if (!liveIsland || !liveIsland.active) return { hasLive: false, subtitle: "", badge: "" };
  var copy = resolveIslandText(liveIsland.decl, liveIsland.state);
  var popSub = liveIsland.state && liveIsland.state.popover_data && liveIsland.state.popover_data.subtitle;
  return { hasLive: true, subtitle: String(popSub || copy.label || ""), badge: copy.badge };
}

function canDragPluginTool(tool) {
  return !!(tool && tool.pack_id && tool.view && String(tool.presentation || "") !== "collection");
}

function buildPluginRowMeta(tool, active, liveIsland, t) {
  var canDrag = canDragPluginTool(tool);
  var live = resolveLivePluginRowInfo(liveIsland);
  var isRunning = active || live.hasLive;
  return {
    title: pluginLocalizedField(tool, "title") || tool.id || tool.pack_id,
    subtitle: live.subtitle || pluginLocalizedField(tool, "subtitle") || tool.pack_id,
    canDrag: canDrag,
    rowCls: "workbench-runtime-row" + (canDrag ? " is-draggable" : ""),
    pillCls: "workbench-runtime-status-pill" + (isRunning ? " is-active" : ""),
    pillText: live.badge || (isRunning ? t("workbench.runtimeDock.running", "Running") : t("workbench.runtimeDock.ready", "Ready")),
  };
}

function WorkbenchRuntimePluginRow({ tool, index, projectId, activePage, active, liveIsland, onOpenPlugin, onStartDrag, onEndDrag, t }) {
  var m = buildPluginRowMeta(tool, active, liveIsland, t);
  function handleDragStart(event) {
    if (!m.canDrag) return;
    wbcSetPluginViewDrag(event, buildDockPluginDragPayload(tool, projectId, activePage));
    onStartDrag("plugin");
  }
  return (
    <div
      className={m.rowCls}
      draggable={m.canDrag ? "true" : undefined}
      onDragStart={m.canDrag ? handleDragStart : undefined}
      onDragEnd={m.canDrag ? onEndDrag : undefined}
    >
      <div
        role="button"
        tabIndex={0}
        className="workbench-runtime-row-main"
        onClick={function () { onOpenPlugin(tool); }}
        onKeyDown={function (event) {
          if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onOpenPlugin(tool); }
        }}
      >
        <span className={"workbench-runtime-row-badge tone-" + (index % 4)} aria-hidden="true">
          {pluginToolGlyph(tool)}
        </span>
        <span className="workbench-runtime-row-copy">
          <b>{m.title}</b>
          <small>{m.subtitle}</small>
        </span>
      </div>
      <span className={m.pillCls}>{m.pillText}</span>
    </div>
  );
}

function WorkbenchRuntimeIslandRow({ item, onSelectIsland, t }) {
  var copy = resolveIslandText(item.decl, item.state);
  var tone = resolveIslandTone(item.decl, item.state);
  var popSub = item.state && item.state.popover_data && item.state.popover_data.subtitle;
  var subtitle = String(popSub || (copy.label !== copy.title ? copy.label : "") || pluginLocalizedField(item.decl, "subtitle") || item.decl.pack_id);
  var pillText = copy.badge || (item.active ? t("workbench.runtimeDock.running", "Running") : t("workbench.runtimeDock.ready", "Ready"));
  return (
    <div className="workbench-runtime-row">
      <div
        role="button"
        tabIndex={0}
        className="workbench-runtime-row-main"
        onClick={function (event) { onSelectIsland(event, item); }}
        onKeyDown={function (event) {
          if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelectIsland(event, item); }
        }}
      >
        <span className={"workbench-runtime-row-badge workbench-pi-row-badge tone-" + tone} aria-hidden="true">
          {pluginIslandGlyph(item.decl, item.state)}
        </span>
        <span className="workbench-runtime-row-copy">
          <b>{copy.title}</b>
          <small>{subtitle}</small>
        </span>
      </div>
      <span className={"workbench-runtime-status-pill" + (item.active ? " is-active" : "")}>{pillText}</span>
    </div>
  );
}

function WorkbenchRuntimePluginList({ pluginTools, overflowIslands, allLiveIslands, projectId, activePage, candidates, onOpenPlugin, onSelectIsland, onStartDrag, onEndDrag, onSettings, t }) {
  var menuIslands = Array.isArray(overflowIslands) ? overflowIslands : [];
  var liveList = Array.isArray(allLiveIslands) ? allLiveIslands : [];
  if (!pluginTools.length && !menuIslands.length) {
    return (
      <div className="workbench-runtime-empty">
        <b>{t("workbench.runtimeDock.noPlugins", "No plugin views available")}</b>
        <span>{t("workbench.runtimeDock.noPluginsHint", "Enable plugins in Settings to access them here")}</span>
        {onSettings ? (
          <button type="button" className="workbench-runtime-empty-btn" onClick={onSettings}>
            {t("workbench.runtimeDock.managePlugins", "Plugin settings")}
          </button>
        ) : null}
      </div>
    );
  }
  return (
    <div className="workbench-runtime-list">
      {menuIslands.length > 0 ? (
        <div className="workbench-runtime-section">
          <div className="workbench-runtime-section-title">{t("workbench.pluginIsland.menuSection", "Live plugin islands")}</div>
          {menuIslands.map(function (item) {
            return <WorkbenchRuntimeIslandRow key={item.key} item={item} onSelectIsland={onSelectIsland} t={t} />;
          })}
        </div>
      ) : null}
      {pluginTools.map(function (tool, index) {
        var key = String(tool.pack_id || "") + ":" + String(tool.id || tool.view || index);
        var liveIsland = liveList.find(function (item) { return item.decl && item.decl.pack_id === tool.pack_id; }) || null;
        return (
          <WorkbenchRuntimePluginRow
            key={key}
            tool={tool}
            index={index}
            projectId={projectId}
            activePage={activePage}
            active={isPluginToolActive(tool, candidates)}
            liveIsland={liveIsland}
            onOpenPlugin={onOpenPlugin}
            onStartDrag={onStartDrag}
            onEndDrag={onEndDrag}
            t={t}
          />
        );
      })}
    </div>
  );
}

function WorkbenchRuntimePopoverHeader({ tab, setTab, terminalCount, pluginCount, activePluginCount, onCreateTerminal, t }) {
  var isTerm = tab === "terminal";
  return (
    <div className="workbench-runtime-popover-head">
      <div className="workbench-runtime-tabs" role="tablist">
        <button type="button" role="tab" aria-selected={isTerm} className={"workbench-runtime-tab" + (isTerm ? " active" : "")} onClick={function () { setTab("terminal"); }}>
          {t("terminal.title", "Terminal")} ({terminalCount})
        </button>
        <button type="button" role="tab" aria-selected={!isTerm} className={"workbench-runtime-tab" + (!isTerm ? " active" : "")} onClick={function () { setTab("plugin"); }}>
          {t("workbench.runtimeDock.plugins", "Plugins")} ({pluginCount})
        </button>
      </div>
      {isTerm ? (
        <button type="button" className="workbench-runtime-new-btn" onClick={onCreateTerminal}>
          + {t("terminal.new", "New terminal")}
        </button>
      ) : (
        <span className="workbench-runtime-active-meta">
          {t("workbench.runtimeDock.activeCount", { count: activePluginCount }, "{count} active")}
        </span>
      )}
    </div>
  );
}

function WorkbenchRuntimePopover({ menu, tab, setTab, dragging, projectId, activePage, terminals, pluginTools, overflowIslands, allLiveIslands, candidates, onClose, onCreateTerminal, onOpenTerminal, onDeleteTerminal, onOpenPlugin, onSelectIsland, onStartDrag, onEndDrag, onSettings, t }) {
  useDockEffect(function () {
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
  var portalCls = "workbench-session-menu-portal workbench-runtime-popover-portal"
    + (menu.closing ? " is-closing" : "")
    + (dragging ? " is-dragging" : "");
  var popoverStyle = Object.assign({}, menu.portalTheme, {
    left: menu.left,
    top: menu.top,
    transformOrigin: (menu.originX || 170) + "px 0px",
  });
  var activePluginCount = pluginTools.filter(function (tool) { return isPluginToolActive(tool, candidates); }).length;

  return ReactDOM.createPortal((
    <div className={portalCls} style={menu.portalTheme}>
      <div className="workbench-session-menu-scrim" onPointerDown={onClose} />
      <div className="workbench-runtime-popover" role="dialog" aria-label={t("workbench.runtimeDock.title", "Terminals and plugins")} style={popoverStyle}>
        <WorkbenchRuntimePopoverHeader
          tab={tab}
          setTab={setTab}
          terminalCount={terminals.length}
          pluginCount={pluginTools.length}
          activePluginCount={activePluginCount}
          onCreateTerminal={onCreateTerminal}
          t={t}
        />
        {tab === "terminal" ? (
          <WorkbenchRuntimeTerminalList terminals={terminals} onOpenTerminal={onOpenTerminal} onDeleteTerminal={onDeleteTerminal} onStartDrag={onStartDrag} onEndDrag={onEndDrag} t={t} />
        ) : (
          <WorkbenchRuntimePluginList
            pluginTools={pluginTools}
            overflowIslands={overflowIslands}
            allLiveIslands={allLiveIslands}
            projectId={projectId}
            activePage={activePage}
            candidates={candidates}
            onOpenPlugin={onOpenPlugin}
            onSelectIsland={onSelectIsland}
            onStartDrag={onStartDrag}
            onEndDrag={onEndDrag}
            onSettings={onSettings}
            t={t}
          />
        )}
      </div>
    </div>
  ), document.body);
}

function WorkbenchRightMotherSizer({ termSizerRef, pluginSizerRef, runningTerminals, pluginTools, overflowCount, candidates, t }) {
  return (
    <div className="workbench-island-sat-sizer workbench-runtime-dock-sizer" aria-hidden="true">
      <span ref={termSizerRef} className="workbench-runtime-dock-sizer-item">
        <WorkbenchTerminalChip asSizer runningTerminals={runningTerminals} isOpen={false} t={t} />
      </span>
      <span ref={pluginSizerRef} className="workbench-runtime-dock-sizer-item">
        <WorkbenchPluginIconStack asSizer pluginTools={pluginTools} overflowCount={overflowCount} candidates={candidates} isOpen={false} t={t} />
      </span>
    </div>
  );
}

function buildMotherSlotStyle(visible, measuredWidth) {
  if (!visible) return { width: "0px" };
  return measuredWidth > 0 ? { width: measuredWidth + "px" } : undefined;
}

function WorkbenchRightCompactMother({ runningTerminals, pluginTools, overflowCount, candidates, pop, onOpenContextMenu, onKeyDown, t }) {
  var termOpen = pop.isOpen && pop.tab === "terminal";
  var plugOpen = pop.isOpen && pop.tab === "plugin";
  return (
    <div className="workbench-avatar-runtime" role="group" aria-label={t("workbench.runtimeDock.title", "Terminals and plugins")}>
      <WorkbenchTerminalChip compact runningTerminals={runningTerminals} isOpen={termOpen} onClick={function (e) { pop.openOrToggle(e, "terminal"); }} onContextMenu={function (e) { onOpenContextMenu(e, { kind: "terminal" }); }} onKeyDown={onKeyDown} t={t} />
      <WorkbenchPluginIconStack compact pluginTools={pluginTools} overflowCount={overflowCount} candidates={candidates} isOpen={plugOpen} onClick={function (e) { pop.openOrToggle(e, "plugin"); }} onContextMenu={function (e) { onOpenContextMenu(e, { kind: "plugin-menu" }); }} onKeyDown={onKeyDown} t={t} />
    </div>
  );
}

function slotVisibilityClass(base, visible) {
  return base + (visible ? " is-visible" : " is-hidden");
}

function buildMotherCapsuleView(gooReady, motherGeo, showTerminal, showPlugins, slotWidths) {
  var interactive = motherGeo.visualPhase === "visible";
  var termVisible = Boolean(showTerminal);
  var plugVisible = Boolean(showPlugins);
  var sepVisible = termVisible && plugVisible;
  return {
    interactive: interactive,
    termHidden: !interactive || !termVisible,
    plugHidden: !interactive || !plugVisible,
    dockCls: "workbench-island workbench-runtime-dock is-" + motherGeo.visualPhase,
    dockStyle: gooReady ? buildGooBlobStyle(motherGeo, false) : undefined,
    termCls: slotVisibilityClass("workbench-runtime-dock-slot is-terminal", termVisible),
    termStyle: buildMotherSlotStyle(termVisible, slotWidths.termWidth),
    sepCls: slotVisibilityClass("workbench-runtime-dock-sep-slot", sepVisible),
    sepStyle: { width: (sepVisible ? MOTHER_SEP_WIDTH_PX : 0) + "px" },
    plugCls: slotVisibilityClass("workbench-runtime-dock-slot is-plugins", plugVisible),
    plugStyle: buildMotherSlotStyle(plugVisible, slotWidths.pluginWidth),
  };
}

function WorkbenchRightMotherCapsule({ compact, gooReady, motherGeo, showTerminal, showPlugins, slotWidths, runningTerminals, pluginTools, overflowCount, candidates, pop, onOpenContextMenu, onKeyDown, t }) {
  if (compact) {
    return <WorkbenchRightCompactMother runningTerminals={runningTerminals} pluginTools={pluginTools} overflowCount={overflowCount} candidates={candidates} pop={pop} onOpenContextMenu={onOpenContextMenu} onKeyDown={onKeyDown} t={t} />;
  }
  if (!motherGeo) return null;
  var v = buildMotherCapsuleView(gooReady, motherGeo, showTerminal, showPlugins, slotWidths);
  return (
    <div className={v.dockCls} style={v.dockStyle} role="group" aria-hidden={!v.interactive} aria-label={t("workbench.runtimeDock.title", "Terminals and plugins")}>
      <span className={v.termCls} style={v.termStyle}>
        <WorkbenchTerminalChip hidden={v.termHidden} runningTerminals={runningTerminals} isOpen={pop.isOpen && pop.tab === "terminal"} onClick={function (e) { pop.openOrToggle(e, "terminal"); }} onContextMenu={function (e) { onOpenContextMenu(e, { kind: "terminal" }); }} onKeyDown={onKeyDown} t={t} />
      </span>
      <span className={v.sepCls} style={v.sepStyle} aria-hidden="true">
        <span className="workbench-island-sep" />
      </span>
      <span className={v.plugCls} style={v.plugStyle}>
        <WorkbenchPluginIconStack hidden={v.plugHidden} pluginTools={pluginTools} overflowCount={overflowCount} candidates={candidates} isOpen={pop.isOpen && pop.tab === "plugin"} onClick={function (e) { pop.openOrToggle(e, "plugin"); }} onContextMenu={function (e) { onOpenContextMenu(e, { kind: "plugin-menu" }); }} onKeyDown={onKeyDown} t={t} />
      </span>
    </div>
  );
}

function createRuntimeDockActions({ activePage, onOpenPage, pop, islandPop, setDragging, refreshTerminals }) {
  function deleteTerminal(terminal) {
    var terminalId = String(terminal && terminal.id || "");
    if (!terminalId) return;
    pop.close();
    var evt = new CustomEvent("workbench:runtime-dock-action", { detail: { type: "delete-terminal", terminalId: terminalId }, cancelable: true });
    window.dispatchEvent(evt);
    if (evt.defaultPrevented) return;
    window.dispatchEvent(new CustomEvent("workbench:terminal-deleting", { detail: { terminalId: terminalId } }));
    var svc = workbenchServices.terminal();
    if (svc && svc.Client && typeof svc.Client.remove === "function") {
      svc.Client.remove(terminalId).then(refreshTerminals).catch(function () {});
    }
  }
  function openIslandSplitView(decl, state) {
    islandPop.close();
    var viewId = String(decl && decl.popover && decl.popover.view || "");
    if (!viewId) return;
    var tool = { pack_id: decl.pack_id, id: decl.id, view: viewId, title: decl.title, subtitle: decl.subtitle, i18n: decl.i18n, state: state && state.state != null ? state.state : null };
    dispatchRuntimeAction({ type: "open-plugin", tool: tool, openOptions: { replaceWorkspace: false, restore: false, side: "right", ownerScope: "chat" } }, activePage, onOpenPage);
  }
  function startDrag(kind) {
    var target = resolveDockDragPage(kind, activePage);
    if (activePage !== target && onOpenPage) onOpenPage(target);
    window.requestAnimationFrame(function () { setDragging(true); });
  }
  function startIslandDrag() {
    var target = resolveDockDragPage("plugin", activePage);
    if (activePage !== target && onOpenPage) onOpenPage(target);
    window.requestAnimationFrame(function () { islandPop.setDragging(true); });
  }
  return {
    startDrag: startDrag,
    endDrag: function () { setDragging(false); pop.close(); },
    startIslandDrag: startIslandDrag,
    endIslandDrag: function () { islandPop.setDragging(false); islandPop.close(); },
    openTerminal: function (terminal) { pop.close(); dispatchRuntimeAction({ type: "open-terminal", terminalId: String(terminal.id || ""), side: "right" }, activePage, onOpenPage); },
    createTerminal: function () { pop.close(); dispatchRuntimeAction({ type: "create-terminal", side: "right" }, activePage, onOpenPage); },
    deleteTerminal: deleteTerminal,
    openPlugin: function (tool) { pop.close(); dispatchRuntimeAction({ type: "open-plugin", tool: tool, openOptions: { replaceWorkspace: false, restore: false, side: "right", ownerScope: "chat" } }, activePage, onOpenPage); },
    openIslandSplitView: openIslandSplitView,
    selectOverflowIsland: function (event, item) { pop.close(); islandPop.openOrToggle(event, item); },
  };
}

function WorkbenchRightDesktopCluster({ clusterRef, gooReady, layout, animatedSlots, eligibleIslands, mother, motherSizer, islandPop, pop, onMeasureIsland, onKeyDown }) {
  var hasVisibleItems = !!(layout.mother || animatedSlots.length);
  var soloCls = layout.soloState !== "idle" ? (" is-solo-" + layout.soloState) : "";
  var cls = "workbench-right-cluster"
    + (gooReady ? " is-goo-ready" : "")
    + (animatedSlots.length ? " has-plugin-islands" : "")
    + (hasVisibleItems ? "" : " is-empty")
    + soloCls;
  return (
    <div ref={clusterRef} className={cls}>
      <WorkbenchRightGooStage ready={gooReady} layout={layout} />
      {animatedSlots.map(function (slot, index) {
        return (
          <WorkbenchPluginIslandDroplet
            key={slot.key}
            slot={slot}
            geo={layout.slots[index]}
            isOpen={islandPop.openKey === slot.key}
            onToggle={function (event, item) { pop.close(); islandPop.openOrToggle(event, item); }}
            onContextMenu={function (event, item) { openTopbarContextMenu(event, { kind: "plugin-island", slot: item }); }}
            onKeyDown={onKeyDown}
          />
        );
      })}
      {mother}
      {motherSizer}
      {eligibleIslands.map(function (item) {
        return <WorkbenchPluginIslandSizer key={item.key} decl={item.decl} state={item.state} onMeasure={onMeasureIsland} />;
      })}
    </div>
  );
}

function buildRightDockSizerDeps(compact, runningTerminals, pluginCount) {
  var primary = runningTerminals[0];
  return [compact ? 1 : 0, runningTerminals.length, primary ? String(primary.title || "") : "", pluginCount].join(":");
}

function WorkbenchTopbarRuntimeDock({ renderCompact, activeProject, activePage, candidates, onOpenPage, onSettings, onKeyDown, t }) {
  var projectId = String(activeProject && activeProject.id || "");
  var pop = useRuntimePopoverState();
  var [dragging, setDragging] = useDockState(false);
  var [measuredWidths, setMeasuredWidths] = useDockState({});
  var clusterRef = useDockRef(null);
  var termSizerRef = useDockRef(null);
  var pluginSizerRef = useDockRef(null);
  var visibility = useTopbarVisibility();
  var data = useRuntimeDockData(projectId, pop.isOpen);
  var islandPop = usePluginIslandPopoverState(data.topbarIslands, data.topbarIslandStates);
  var nowMs = useIslandExpirationClock(data.topbarIslandStates);
  var runningTerminals = data.terminals.filter(dockTerminalRunning);
  var compact = Boolean(renderCompact);
  var hasMother = visibility.showTerminal || visibility.showPlugins;

  function handleMeasureIsland(key, width) {
    setMeasuredWidths(function (prev) {
      if (prev[key] === width) return prev;
      var next = Object.assign({}, prev);
      next[key] = width;
      return next;
    });
  }

  var islandSet = buildPluginIslandCandidates(data.topbarIslands, data.topbarIslandStates, projectId, visibility.hiddenIslands, measuredWidths, nowMs);
  var sizerDeps = buildRightDockSizerDeps(compact, runningTerminals, data.pluginTools.length);
  var slotWidths = useMotherSlotMeasurements(termSizerRef, pluginSizerRef, sizerDeps);
  var budgetMotherW = computeMotherCapsuleWidth(slotWidths.termWidth, slotWidths.pluginWidth, visibility.showTerminal, visibility.showPlugins);
  var budgetPx = useRightClusterBudget(clusterRef, budgetMotherW, islandSet.eligible.length);
  var allocation = compact ? { docked: [], overflow: islandSet.allLive } : allocatePluginIslands(islandSet.eligible, budgetPx, visibility.widthOverrides);
  var animatedSlots = useAnimatedPluginIslandSlots(allocation.docked, hasMother);
  var hasSplitSlot = animatedSlots.some(function (s) { return s.phase !== "merging"; });
  var motherPresence = useAnimatedMotherPresence(hasMother, visibility.showTerminal, visibility.showPlugins, hasSplitSlot);
  var renderedMotherW = computeMotherCapsuleWidth(slotWidths.termWidth, slotWidths.pluginWidth, motherPresence.showTerminal, motherPresence.showPlugins);
  var layout = computeRightClusterLayout(animatedSlots, motherPresence, renderedMotherW);
  var dockedKeys = new Set(allocation.docked.map(function (item) { return item.key; }));
  var menuOverflowIslands = islandSet.allLive.filter(function (item) { return !dockedKeys.has(item.key); });
  var dockCandidates = mergeDockCandidates(candidates, data.assistantPluginViews);
  var actions = createRuntimeDockActions({ activePage: activePage, onOpenPage: onOpenPage, pop: pop, islandPop: islandPop, setDragging: setDragging, refreshTerminals: data.refreshTerminals });
  var gooReady = !compact && (layout.mother ? renderedMotherW > 0 : animatedSlots.length > 0);
  var mother = <WorkbenchRightMotherCapsule compact={compact} gooReady={gooReady} motherGeo={layout.mother} showTerminal={motherPresence.showTerminal} showPlugins={motherPresence.showPlugins} slotWidths={slotWidths} runningTerminals={runningTerminals} pluginTools={data.pluginTools} overflowCount={menuOverflowIslands.length} candidates={dockCandidates} pop={pop} onOpenContextMenu={openTopbarContextMenu} onKeyDown={onKeyDown} t={t} />;
  var motherSizer = <WorkbenchRightMotherSizer termSizerRef={termSizerRef} pluginSizerRef={pluginSizerRef} runningTerminals={runningTerminals} pluginTools={data.pluginTools} overflowCount={menuOverflowIslands.length} candidates={dockCandidates} t={t} />;

  return (
    <>
      {compact ? renderCompact(mother) : <WorkbenchRightDesktopCluster clusterRef={clusterRef} gooReady={gooReady} layout={layout} animatedSlots={animatedSlots} eligibleIslands={islandSet.eligible} mother={mother} motherSizer={motherSizer} islandPop={islandPop} pop={pop} onMeasureIsland={handleMeasureIsland} onKeyDown={onKeyDown} />}
      <WorkbenchRuntimePopover menu={pop.menu} tab={pop.tab} setTab={pop.setTab} dragging={dragging} projectId={projectId} activePage={activePage} terminals={data.terminals} pluginTools={data.pluginTools} overflowIslands={menuOverflowIslands} allLiveIslands={islandSet.allLive} candidates={dockCandidates} onClose={pop.close} onCreateTerminal={actions.createTerminal} onOpenTerminal={actions.openTerminal} onDeleteTerminal={actions.deleteTerminal} onOpenPlugin={actions.openPlugin} onSelectIsland={actions.selectOverflowIsland} onStartDrag={actions.startDrag} onEndDrag={actions.endDrag} onSettings={function () { pop.close(); if (onSettings) onSettings("plugins"); }} t={t} />
      <WorkbenchPluginIslandPopover popover={islandPop.popover} projectId={projectId} onClose={islandPop.close} onOpenSplitView={actions.openIslandSplitView} onStartDrag={actions.startIslandDrag} onEndDrag={actions.endIslandDrag} t={t} />
    </>
  );
}

export { WorkbenchTopbarRuntimeDock, sortDockTerminals, isPluginToolActive, resolveRuntimeActionPage, resolveDockDragPage, dispatchRuntimeAction, createRuntimeDockActions };
