import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbSetBrowserOverlayObscured } from "../../shared/browser/overlays.jsx"
import { pluginLocalizedField } from "../../platform/plugins.jsx"
import { wbcSetPluginViewDrag, wbcSetResourceDrag } from "../../workbench-chat.jsx"
import { WorkbenchAssetIcon } from "./topbar-session-view.jsx"
import { readTopbarMenuTop, readTopbarPortalTheme } from "./topbar-presentation.jsx"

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
  var iconName = String(tool && (tool.icon_name || tool.iconName) || "").trim();
  if (iconName === "monitor" || iconName === "desktop" || iconName === "devices") {
    return <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><rect x="2" y="3" width="20" height="14" rx="2" /><path d="M8 21h8M12 17v4" /></svg>;
  }
  if (iconName === "chart" || iconName === "sigma" || iconName === "usage") {
    return <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M18 5H7l6 7-6 7h11" /></svg>;
  }
  if (iconName === "globe" || iconName === "browser") {
    return <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" /></svg>;
  }
  var text = String(tool && (tool.icon_text || tool.iconText || tool.icon) || "").trim();
  if (text) return <span className="workbench-runtime-glyph-text">{text.slice(0, 2)}</span>;
  return <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1" /></svg>;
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

function dispatchRuntimeAction(detail, activePage, onOpenPage) {
  if (activePage !== "chat" && onOpenPage) onOpenPage("chat");
  var evt = new CustomEvent("workbench:runtime-dock-action", { detail: detail, cancelable: true });
  window.dispatchEvent(evt);
  if (!evt.defaultPrevented) {
    window.__cyrenePendingRuntimeAction = detail;
  }
}

function useRuntimeDockData(projectId, popoverOpen) {
  var [terminals, setTerminals] = useDockState([]);
  var [pluginTools, setPluginTools] = useDockState(function () {
    return readVisiblePluginTools(workbenchServices.plugins().snapshot());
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
    return workbenchServices.plugins().subscribe(function (snapshot) {
      setPluginTools(readVisiblePluginTools(snapshot));
    });
  }, []);

  return { terminals: terminals, pluginTools: pluginTools, refreshTerminals: refreshTerminals };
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

function WorkbenchTerminalChip({ compact, runningTerminals, isOpen, onClick, onKeyDown, t }) {
  var m = buildTerminalChipMeta(runningTerminals, isOpen, t);
  if (compact) return <WorkbenchRuntimeMenuItem kind="terminal" label={m.idleLabel} title={m.tip} count={m.count} isOpen={isOpen} onClick={onClick} onKeyDown={onKeyDown} />;
  return (
    <button
      type="button"
      data-workbench-topbar-item="runtime-terminals"
      className={m.cls}
      aria-haspopup="dialog"
      aria-expanded={isOpen}
      aria-label={m.tip}
      title={m.tip}
      onClick={onClick}
      onKeyDown={onKeyDown}
    >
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
    </button>
  );
}

function WorkbenchPluginIconStack({ compact, pluginTools, candidates, isOpen, onClick, onKeyDown, t }) {
  var count = pluginTools.length;
  var tip = t("workbench.runtimeDock.pluginsTip", { count: count }, "Plugins ({count})");
  if (compact) return <WorkbenchRuntimeMenuItem kind="plugin" label={t("workbench.runtimeDock.plugins", "Plugins")} title={tip} count={count} isOpen={isOpen} onClick={onClick} onKeyDown={onKeyDown} />;
  var visible = pluginTools.slice(0, 3);

  return (
    <button
      type="button"
      data-workbench-topbar-item="runtime-plugins"
      className={"workbench-runtime-plugin-btn" + (isOpen ? " active" : "")}
      aria-haspopup="dialog"
      aria-expanded={isOpen}
      aria-label={tip}
      title={tip}
      onClick={onClick}
      onKeyDown={onKeyDown}
    >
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
    </button>
  );
}

function buildDockPluginDragPayload(tool, projectId) {
  var packId = String(tool && tool.pack_id || "");
  var viewId = String(tool && tool.view || "");
  return {
    packId: packId,
    viewId: viewId,
    instanceId: String(tool && (tool.instance_id || tool.instanceId) || "default"),
    projectId: String(projectId || ""),
    paneOwnerScope: String(tool && tool.pane_owner_scope || "chat"),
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
        onStartDrag();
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

function buildPluginRowMeta(tool, active, t) {
  var canDrag = String(tool && tool.presentation || "") !== "collection" && !!(tool && tool.pack_id && tool.view);
  return {
    title: pluginLocalizedField(tool, "title") || tool.id || tool.pack_id,
    subtitle: pluginLocalizedField(tool, "subtitle") || tool.pack_id,
    canDrag: canDrag,
    rowCls: "workbench-runtime-row" + (canDrag ? " is-draggable" : ""),
    pillCls: "workbench-runtime-status-pill" + (active ? " is-active" : ""),
    pillText: active ? t("workbench.runtimeDock.running", "Running") : t("workbench.runtimeDock.ready", "Ready"),
  };
}

function WorkbenchRuntimePluginRow({ tool, index, projectId, active, onOpenPlugin, onStartDrag, onEndDrag, t }) {
  var m = buildPluginRowMeta(tool, active, t);
  function handleDragStart(event) {
    if (!m.canDrag) return;
    wbcSetPluginViewDrag(event, buildDockPluginDragPayload(tool, projectId));
    onStartDrag();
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

function WorkbenchRuntimePluginList({ pluginTools, projectId, candidates, onOpenPlugin, onStartDrag, onEndDrag, onSettings, t }) {
  if (!pluginTools.length) {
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
      {pluginTools.map(function (tool, index) {
        var key = String(tool.pack_id || "") + ":" + String(tool.id || tool.view || index);
        return (
          <WorkbenchRuntimePluginRow
            key={key}
            tool={tool}
            index={index}
            projectId={projectId}
            active={isPluginToolActive(tool, candidates)}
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

function WorkbenchRuntimePopover({ menu, tab, setTab, dragging, projectId, terminals, pluginTools, candidates, onClose, onCreateTerminal, onOpenTerminal, onDeleteTerminal, onOpenPlugin, onStartDrag, onEndDrag, onSettings, t }) {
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
          <WorkbenchRuntimePluginList pluginTools={pluginTools} projectId={projectId} candidates={candidates} onOpenPlugin={onOpenPlugin} onStartDrag={onStartDrag} onEndDrag={onEndDrag} onSettings={onSettings} t={t} />
        )}
      </div>
    </div>
  ), document.body);
}

function WorkbenchTopbarRuntimeDock({ renderCompact, activeProject, activePage, candidates, onOpenPage, onSettings, onKeyDown, t }) {
  var projectId = String(activeProject && activeProject.id || "");
  var pop = useRuntimePopoverState();
  var [dragging, setDragging] = useDockState(false);
  var data = useRuntimeDockData(projectId, pop.isOpen);
  var runningTerminals = data.terminals.filter(dockTerminalRunning);

  function handleStartDrag() {
    if (activePage !== "chat" && onOpenPage) onOpenPage("chat");
    window.requestAnimationFrame(function () { setDragging(true); });
  }

  function handleEndDrag() {
    setDragging(false);
    pop.close();
  }

  function handleOpenTerminal(terminal) {
    pop.close();
    dispatchRuntimeAction({ type: "open-terminal", terminalId: String(terminal.id || ""), side: "right" }, activePage, onOpenPage);
  }

  function handleCreateTerminal() {
    pop.close();
    dispatchRuntimeAction({ type: "create-terminal", side: "right" }, activePage, onOpenPage);
  }

  function handleDeleteTerminal(terminal) {
    var terminalId = String(terminal && terminal.id || "");
    if (!terminalId) return;
    pop.close();
    var evt = new CustomEvent("workbench:runtime-dock-action", { detail: { type: "delete-terminal", terminalId: terminalId }, cancelable: true });
    window.dispatchEvent(evt);
    if (!evt.defaultPrevented) {
      window.dispatchEvent(new CustomEvent("workbench:terminal-deleting", { detail: { terminalId: terminalId } }));
      var svc = workbenchServices.terminal();
      if (svc && svc.Client && typeof svc.Client.remove === "function") {
        svc.Client.remove(terminalId).then(data.refreshTerminals).catch(function () {});
      }
    }
  }

  function handleOpenPlugin(tool) {
    pop.close();
    dispatchRuntimeAction({
      type: "open-plugin",
      tool: tool,
      openOptions: { replaceWorkspace: false, side: "right", ownerScope: "chat" },
    }, activePage, onOpenPage);
  }

  var compact = !!renderCompact;
  var controls = (
    <div className={compact ? "workbench-avatar-runtime" : "workbench-island workbench-runtime-dock"} role="group" aria-label={t("workbench.runtimeDock.title", "Terminals and plugins")}>
      <WorkbenchTerminalChip
        compact={compact}
        runningTerminals={runningTerminals}
        isOpen={pop.isOpen && pop.tab === "terminal"}
        onClick={function (event) { pop.openOrToggle(event, "terminal"); }}
        onKeyDown={onKeyDown}
        t={t}
      />
      {!compact && <span className="workbench-island-sep" aria-hidden="true" />}
      <WorkbenchPluginIconStack
        compact={compact}
        pluginTools={data.pluginTools}
        candidates={candidates}
        isOpen={pop.isOpen && pop.tab === "plugin"}
        onClick={function (event) { pop.openOrToggle(event, "plugin"); }}
        onKeyDown={onKeyDown}
        t={t}
      />
    </div>
  );
  // The panel lives independently of the menu that launched it.
  return (
    <>
      {compact ? renderCompact(controls) : controls}
      <WorkbenchRuntimePopover
        menu={pop.menu}
        tab={pop.tab}
        setTab={pop.setTab}
        dragging={dragging}
        projectId={projectId}
        terminals={data.terminals}
        pluginTools={data.pluginTools}
        candidates={candidates}
        onClose={pop.close}
        onCreateTerminal={handleCreateTerminal}
        onOpenTerminal={handleOpenTerminal}
        onDeleteTerminal={handleDeleteTerminal}
        onOpenPlugin={handleOpenPlugin}
        onStartDrag={handleStartDrag}
        onEndDrag={handleEndDrag}
        onSettings={function () { pop.close(); if (onSettings) onSettings("plugins"); }}
        t={t}
      />
    </>
  );
}

export { WorkbenchTopbarRuntimeDock, sortDockTerminals, isPluginToolActive };
