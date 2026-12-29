import { readTopbarMenuTop, readTopbarPortalTheme, topbarCandidates } from "./topbar-presentation.jsx"
import { WorkbenchWindowControls } from "./window-controls.jsx"
import { ProjectActionPopover } from "./project-action-popover.jsx"
import { useTopbarMenus } from "./topbar-menus.jsx"
import { useTopbarHoverPreview } from "./topbar-hover-preview.jsx"
import { useTopbarBrowserSubscription } from "./topbar-browser-subscription.jsx"
import { wbSessionStatusLabel, wbSessionActivityCopy, WorkbenchSessionStatusIcon, WorkbenchAssetIcon, WorkbenchSessionActivityPreview } from "./topbar-session-view.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbSetBrowserOverlayObscured } from "../../shared/browser/overlays.jsx"
import { AssistantDuplexVoice, DuplexWaveIcon, wbcSetPluginViewDrag } from "../../workbench-chat.jsx"
import {
  wbCopyBrowserToChat,
  wbDeliverResourceToChat,
  wbNotificationNavigationTarget,
  wbSplitOverflowSessions,
} from "../session/activity.jsx"
import { WorkbenchHelpCenter } from "./support.jsx"
import { WorkbenchTopbarIsland } from "./topbar-island.jsx"
import { WorkbenchAvatarMenu } from "./topbar-account-menu.jsx"
import { WorkbenchTopbarLeftCluster } from "./topbar-left-cluster.jsx"
import { WorkbenchTopbarRuntimeDock } from "./topbar-runtime-dock.jsx"
import { WorkbenchTopbarContextHost } from "./topbar-context-menu.jsx"
import { openTopbarFileTabMenu, openTopbarPinnedMenu, topbarManagerPageProps, topbarSessionBrowserProps, topbarSessionFileProps } from "../../shared/file-context-menu/surface-helpers.jsx"
var {
  useEffect: useWorkbenchEffect,
  useRef: useWorkbenchRef,
  useState: useWorkbenchState,
} = React;
var WorkbenchModel = workbenchServices.model();
var WORKBENCH_TOPBAR_TAB_DRAG_MIME = "application/x-cyrene-topbar-tab+json";
function wbTopbarTabKey(item) {
  return String(item && item.kind || "") + ":" + String(item && item.id || "");
}
function WorkbenchTabKindIcon({ item }) {
  var resolvedKind = String(item && item.kind || "");
  var payload = item && item.payload && typeof item.payload === "object" ? item.payload : {};
  var pluginPackId = String(payload.packId || payload.pack_id || "");
  if (resolvedKind === "terminal") {
    return <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><rect x="1.8" y="2.3" width="12.4" height="11.4" rx="2"/><path d="m4.5 5.4 2 1.8-2 1.8M8.3 10h3"/></svg>;
  }
  if (resolvedKind === "file") {
    return <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round"><path d="M3 1.8h6l4 4v8.4H3Z"/><path d="M9 1.8v4h4"/></svg>;
  }
  if (resolvedKind === "plugin-view" && pluginPackId === "cyrene_remote_desktop") {
    return <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><rect x="1.5" y="2.1" width="13" height="9.2" rx="1.8"/><path d="M5 14h6M8 11.3V14"/></svg>;
  }
  if (resolvedKind === "plugin-view") {
    return <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d="M6.2 2.2v2.1H4.1v2.1H2v3.2h2.1v2.1h2.1v2.1h3.6v-2.1h2.1V9.6H14V6.4h-2.1V4.3H9.8V2.2Z"/><circle cx="8" cy="8" r="1.7"/></svg>;
  }
  return <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d="M13.8 9.7a2.7 2.7 0 0 1-2.7 2.7H6L2.2 14V4.9a2.7 2.7 0 0 1 2.7-2.7h6.2a2.7 2.7 0 0 1 2.7 2.7Z"/><path d="M5.1 6.1h5.8M5.1 8.7h3.7"/></svg>;
}

function WorkbenchSessionMenuFileName({ name }) {
  var labelRef = useWorkbenchRef(null);
  var [overflowWidth, setOverflowWidth] = useWorkbenchState(0);
  var text = String(name || "");

  useWorkbenchEffect(function () {
    var node = labelRef.current;
    if (!node) return undefined;
    var frame = 0;
    function measure() {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(function () {
        var content = node.firstElementChild;
        var contentWidth = content ? content.scrollWidth : node.scrollWidth;
        var next = Math.max(0, Math.ceil(contentWidth - node.clientWidth));
        setOverflowWidth(function (current) { return current === next ? current : next; });
      });
    }
    measure();
    var observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (observer) observer.observe(node);
    window.addEventListener("resize", measure);
    return function () {
      cancelAnimationFrame(frame);
      if (observer) observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [text]);

  return (
    <span
      ref={labelRef}
      className={"workbench-session-menu-file-name" + (overflowWidth > 0 ? " is-overflowing" : "")}
      title={overflowWidth > 0 ? text : undefined}
      style={{
        "--wb-file-name-travel": overflowWidth + "px",
        "--wb-file-name-duration": Math.max(2.4, Math.min(8, overflowWidth / 34)) + "s",
      }}
    >
      <span>{text}</span>
    </span>
  );
}
var INACTIVE_TOPBAR_VOICE = { ready: false, active: false, busy: false, speaking: false };

function readTopbarVoiceSnapshot(duplexAvailable) {
  if (!duplexAvailable || !AssistantDuplexVoice || typeof AssistantDuplexVoice.snapshot !== "function") {
    return INACTIVE_TOPBAR_VOICE;
  }
  return AssistantDuplexVoice.snapshot();
}

function topbarVoiceIslandMeta(voice, t) {
  var active = Boolean(voice && voice.active);
  var busy = Boolean(voice && voice.busy);
  var speaking = Boolean(voice && voice.speaking);
  var label = active
    ? t("topbar.assistantVoiceStop", "End assistant voice conversation")
    : busy
      ? t("topbar.assistantVoiceStarting", "Starting assistant voice conversation…")
      : t("topbar.assistantVoiceStart", "Start assistant voice conversation");
  var stateCls = (active ? " is-active" : "") + (speaking ? " is-speaking" : "") + (busy ? " is-busy" : "");
  return { active: active, busy: busy, label: label, stateCls: stateCls };
}

function WorkbenchTopbarVoiceIsland({ duplexAvailable, t }) {
  var [voice, setVoice] = useWorkbenchState(function () { return readTopbarVoiceSnapshot(duplexAvailable); });

  useWorkbenchEffect(function () {
    if (!duplexAvailable || !AssistantDuplexVoice || typeof AssistantDuplexVoice.subscribe !== "function") {
      setVoice(INACTIVE_TOPBAR_VOICE);
      return undefined;
    }
    return AssistantDuplexVoice.subscribe(setVoice);
  }, [duplexAvailable]);

  if (!duplexAvailable || (!voice.ready && !voice.active && !voice.busy)) return null;
  var meta = topbarVoiceIslandMeta(voice, t);

  return (
    <div className={"workbench-island workbench-voice-island" + meta.stateCls}>
      <button
        type="button"
        className={"workbench-island-inner workbench-voice-command-btn" + meta.stateCls}
        onClick={function () { AssistantDuplexVoice.toggle(); }}
        title={meta.label}
        aria-label={meta.label}
        aria-pressed={meta.active}
        aria-busy={meta.busy}
        disabled={meta.busy}
      >
        {meta.busy ? <span className="wb-spinner small" /> : <DuplexWaveIcon />}
      </button>
    </div>
  );
}

function WorkbenchTopbarProjectActionsMenu({ anchor, isCyrene, memoryAvailable, onClose, onEdit, onEditMemory, onDelete, t }) {
  return (
    <ProjectActionPopover anchor={anchor} theme={readTopbarPortalTheme()} onClose={onClose}>
      <button type="button" role="menuitem" onClick={onEdit}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>
        <span>{t("rail.editProject")}</span>
      </button>
      {memoryAvailable ? <button type="button" role="menuitem" onClick={onEditMemory}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3 13.7 9.3 20 11l-6.3 1.7L12 19l-1.7-6.3L4 11l6.3-1.7Z"/><path d="M18.5 16.5 19 19l2.5.5L19 20l-.5 2.5L18 20l-2.5-.5L18 19Z"/></svg>
        <span>{t("rail.editMemory")}</span>
      </button> : null}
      {!isCyrene ? <button type="button" role="menuitem" className="danger" onClick={onDelete}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
        <span>{t("rail.deleteProject")}</span>
      </button> : null}
    </ProjectActionPopover>
  );
}

function WorkbenchTopbarProjectRow({ project, selected, actionsOpen, projectActionAnchor, memoryAvailable, onSelect, onToggleActions, onCloseActions, onEdit, onEditMemory, onDelete, t }) {
  var isCyrene = project.dataKey === "default" || project.name === "Cyrene";
  var nodeId = "project_" + String(project.id || "").replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 100);
  var badgeStyle = isCyrene ? undefined : { background: project.color || WorkbenchModel.projectGradient(project.id || project.name) };
  return (
    <div className={"workbench-top-project-row" + (selected ? " active" : "") + (actionsOpen ? " menu-open" : "")}>
      <button type="button" data-cyrene-node-id={nodeId} className="workbench-top-project-select" role="menuitemradio" aria-checked={selected} onClick={onSelect}>
        <span className={"workbench-top-project-icon" + (isCyrene ? " logo" : "")} style={badgeStyle} aria-hidden="true">
          {isCyrene ? <span className="brand-mark" /> : WorkbenchModel.initials(project.name)}
        </span>
        <span className="workbench-top-project-copy"><b>{project.name}</b><small>{WorkbenchModel.pathLabel(project.workspacePath, project.name)}</small></span>
      </button>
      <span className="workbench-top-project-check" aria-hidden="true"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round"><path d="M20 6 9 17l-5-5"/></svg></span>
      <button type="button" className="workbench-top-project-more" aria-label={t("rail.projectActions")} onClick={onToggleActions}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor"><circle cx="5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="19" cy="12" r="1.7"/></svg>
      </button>
      {actionsOpen && (
        <WorkbenchTopbarProjectActionsMenu
          anchor={projectActionAnchor}
          isCyrene={isCyrene}
          memoryAvailable={memoryAvailable}
          onClose={onCloseActions}
          onEdit={onEdit}
          onEditMemory={onEditMemory}
          onDelete={onDelete}
          t={t}
        />
      )}
    </div>
  );
}

function WorkbenchTopbar({ compact, projects, activeProject, activePage, activeChatId, activeTabKey, sessionCandidates, recentSessions, overflowSessions, browserOwners, pinnedResources, keyboardEnabled, onPinResource, onUnpinResource, onOpenPinnedResource, onOpenSession, onOpenBrowserPage, onStopSession, onTogglePinnedSession, onReorderPinnedSession, onMovePinnedSession, onRemoveSessionTab, onLoadSessionResources, onLoadSessionBrowserPreview, onOpenSessionResource, notifications, onReloadNotifications, onOpenNotification, onSearch, onSettings, onNewProject, onSelectProject, onEditProject, onEditMemory, onDeleteProject, onOpenPage, theme, actualTheme, onToggleTheme }) {
  var { t } = workbenchServices.i18n().use();
  var dataState = workbenchServices.data().state;
  var pluginModules = Array.isArray(dataState.pluginModules) ? dataState.pluginModules : [];
  var browserAvailable = pluginModules.indexOf("browser") >= 0;
  var memoryAvailable = pluginModules.indexOf("memory") >= 0;
  var duplexAvailable = pluginModules.indexOf("duplex") >= 0;
  var { candidates, selectedTabKey } = topbarCandidates(recentSessions, overflowSessions, sessionCandidates, activeTabKey, activePage, activeChatId);
  var tabs = candidates;
  var overflowTabs = candidates;
  var centerTabs = candidates;
  var overflowGroups = wbSplitOverflowSessions(centerTabs);
  var resources = (Array.isArray(pinnedResources) ? pinnedResources : []).filter(function (resource) {
    return browserAvailable || !resource || resource.kind !== "browser";
  });
  var { hoverPreview, closeSessionPreview, scheduleSessionPreview } = useTopbarHoverPreview(onLoadSessionResources, readTopbarPortalTheme);
  var { sessionMenu, resourceMenu, overflowMenu, resourceMenuRef, openSessionMenu, closeSessionMenu, runSessionMenuAction, openResourceMenu, closeResourceMenu, openOverflowMenu, closeOverflowMenu } = useTopbarMenus({ compact, browserAvailable, onLoadSessionResources, onLoadSessionBrowserPreview, hoverPreview, closeSessionPreview, readTopbarPortalTheme, readTopbarMenuTop });
  var [activityClock, setActivityClock] = useWorkbenchState(function () { return Date.now(); });
  var [resourceDropActive, setResourceDropActive] = useWorkbenchState(false);
  var [showExpandChatSide, setShowExpandChatSide] = useWorkbenchState(false);
  var [projectMenuOpen, setProjectMenuOpen] = useWorkbenchState(false);
  var [projectMenuClosing, setProjectMenuClosing] = useWorkbenchState(false);
  var [projectMenuStyle, setProjectMenuStyle] = useWorkbenchState(undefined);
  var [projectActionAnchor, setProjectActionAnchor] = useWorkbenchState(null);
  var [projectActionId, setProjectActionId] = useWorkbenchState("");
  var [helpOpen, setHelpOpen] = useWorkbenchState(false);
  var [browserManagerState, setBrowserManagerState] = useWorkbenchState({ ok: true, pageCount: 0, downloadCount: 0, pages: [], downloads: [] });
  var [browserManagerMenu, setBrowserManagerMenu] = useWorkbenchState(null);
  var topbarRef = useWorkbenchRef(null);
  var projectMenuRef = useWorkbenchRef(null);
  var projectPanelRef = useWorkbenchRef(null);
  var projectMenuCloseTimerRef = useWorkbenchRef(0);
  var browserManagerRef = useWorkbenchRef(null);
  var browserMenuCloseTimerRef = useWorkbenchRef(0);
  var projectMenuVisible = projectMenuOpen || projectMenuClosing;
  var terminalMorphKey = candidates.map(function (item) {
    return item.kind + ":" + item.id + ":" + Number(item.activity && item.activity.morphUntil || 0);
  }).join("|");

  function openProjectMenu() {
    if (projectMenuCloseTimerRef.current) clearTimeout(projectMenuCloseTimerRef.current);
    projectMenuCloseTimerRef.current = 0;
    setProjectActionId("");
    var anchor = projectMenuRef.current?.getBoundingClientRect();
    setProjectMenuStyle(anchor ? { "--wb-project-anchor-center": (anchor.left + anchor.width / 2) + "px" } : undefined);
    setProjectMenuClosing(false);
    setProjectMenuOpen(true);
  }

  function closeProjectMenuAnimated() {
    setProjectActionId("");
    if (!projectMenuOpen) return;
    if (projectMenuCloseTimerRef.current) clearTimeout(projectMenuCloseTimerRef.current);
    var reduced = typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    setProjectMenuOpen(false);
    if (reduced) {
      projectMenuCloseTimerRef.current = 0;
      setProjectMenuClosing(false);
      return;
    }
    setProjectMenuClosing(true);
    projectMenuCloseTimerRef.current = setTimeout(function () {
      projectMenuCloseTimerRef.current = 0;
      setProjectMenuClosing(false);
    }, 150);
  }

  function closeBrowserManagerMenu() {
    if (browserMenuCloseTimerRef.current) clearTimeout(browserMenuCloseTimerRef.current);
    var reduced = typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
      browserMenuCloseTimerRef.current = 0;
      setBrowserManagerMenu(null);
      return;
    }
    setBrowserManagerMenu(function (current) {
      return current ? Object.assign({}, current, { closing: true }) : current;
    });
    browserMenuCloseTimerRef.current = setTimeout(function () {
      browserMenuCloseTimerRef.current = 0;
      setBrowserManagerMenu(null);
    }, 150);
  }

  useWorkbenchEffect(function () {
    return function () {
      if (projectMenuCloseTimerRef.current) clearTimeout(projectMenuCloseTimerRef.current);
      if (browserMenuCloseTimerRef.current) clearTimeout(browserMenuCloseTimerRef.current);
    };
  }, []);

  useTopbarBrowserSubscription(browserAvailable, browserManagerMenu, browserManagerState, setBrowserManagerState, setBrowserManagerMenu, closeBrowserManagerMenu);

  useWorkbenchEffect(function () {
    if (!compact || !projectMenuVisible) return undefined;
    wbSetBrowserOverlayObscured(1);
    return function () { wbSetBrowserOverlayObscured(-1); };
  }, [compact, projectMenuVisible]);

  useWorkbenchEffect(function () {
    if (!projectMenuOpen) return undefined;
    function closeProjectMenu(event) {
      if (event && event.key && event.key !== "Escape") return;
      if (event && !event.key && event.type === "mousedown" && (projectMenuRef.current?.contains(event.target) || projectPanelRef.current?.contains(event.target) || event.target.closest?.(".workbench-top-project-actions.is-floating"))) return;
      closeProjectMenuAnimated();
    }
    window.addEventListener("resize", closeProjectMenu);
    document.addEventListener("mousedown", closeProjectMenu);
    document.addEventListener("keydown", closeProjectMenu);
    return function () {
      window.removeEventListener("resize", closeProjectMenu);
      document.removeEventListener("mousedown", closeProjectMenu);
      document.removeEventListener("keydown", closeProjectMenu);
    };
  }, [projectMenuOpen]);

  // Project switching is navigation on the user's current surface. Expose the
  // same menu/select handlers to the semantic surface; the agent cannot pass a
  // hidden project id directly to a renderer action.
  useWorkbenchEffect(function () {
    if (!window.CyreneUI.has("uiSurface")) return undefined;
    var uiSurface = workbenchServices.uiSurface();
    var unregister = [];
    unregister.push(uiSurface.register({
      node_id: "project_switcher",
      parent_id: "root",
      scope: "main",
      order: 10,
      get_node: function () {
        return {
          role: "button",
          name: t("rail.projects", "Projects"),
          value_summary: activeProject ? String(activeProject.name || "") : "",
          state: { expanded: projectMenuOpen, project_id: String(activeProject && activeProject.id || "") },
        };
      },
      actions: [{
        action_id: "open_menu", kind: "open_menu", risk: "R1", gesture_aliases: ["press", "keyboard"],
        outcome: { effect: "opens_menu", target_node_id: "project_menu", target_scope: "project_menu", inspect_after: true },
      }],
      handlers: { open_menu: openProjectMenu },
    }));
    if (projectMenuOpen) {
      uiSurface.setScope("project_menu");
      unregister.push(uiSurface.register({
        node_id: "project_menu",
        parent_id: "root",
        scope: "project_menu",
        get_node: function () { return { role: "menu", name: t("rail.projects", "Projects") }; },
        actions: [{ action_id: "dismiss", kind: "dismiss", risk: "R1", gesture_aliases: ["escape_key", "scrim"] }],
        handlers: { dismiss: closeProjectMenuAnimated },
      }));
      (Array.isArray(projects) ? projects : []).forEach(function (project) {
        var projectId = String(project.id || "");
        unregister.push(uiSurface.register({
          node_id: "project_" + projectId.replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 100),
          parent_id: "project_menu",
          scope: "project_menu",
          get_node: function () {
            return projectId ? {
              role: "menuitemradio",
              name: String(project.name || t("workbench.selectProject", "Select project")),
              value_summary: WorkbenchModel.pathLabel(project.workspacePath, project.name),
              state: {
                project_id: projectId,
                selected: String(activeProject && activeProject.id || "") === projectId,
              },
            } : null;
          },
          actions: [{ action_id: "select", kind: "select", risk: "R1", gesture_aliases: ["press", "keyboard"] }],
          handlers: {
            select: function () {
              closeProjectMenuAnimated();
              return onSelectProject && onSelectProject(projectId);
            },
          },
        }));
      });
    } else if (uiSurface.getScope() === "project_menu") {
      uiSurface.setScope("main");
    }
    return function () { unregister.forEach(function (remove) { remove(); }); };
  }, [projects, activeProject && activeProject.id, activeProject && activeProject.name, projectMenuOpen, onSelectProject, t]);

  useWorkbenchEffect(function () {
    var now = Date.now();
    var nextExpiry = tabs.reduce(function (soonest, item) {
      var expiry = Number(item.activity && item.activity.morphUntil || 0);
      if (expiry <= now) return soonest;
      return !soonest || expiry < soonest ? expiry : soonest;
    }, 0);
    setActivityClock(now);
    if (!nextExpiry) return undefined;
    var timer = setTimeout(function () { setActivityClock(Date.now()); }, Math.max(16, nextExpiry - now + 20));
    return function () { clearTimeout(timer); };
  }, [terminalMorphKey]);
  function acceptsResourceDrag(event, resourceApi, includeConversation) {
    var transfer = event && event.dataTransfer;
    if (!transfer || !resourceApi) return false;
    var types = Array.prototype.slice.call(transfer.types || []);
    if (types.indexOf(resourceApi.mime) >= 0) return true;
    if (includeConversation && resourceApi.chatMime && types.indexOf(resourceApi.chatMime) >= 0) return true;
    // Selected text on macOS uses Chromium's native text/plain drag. Files are
    // deliberately excluded because their cards have the richer custom type.
    return types.indexOf("text/plain") >= 0 && types.indexOf("Files") < 0;
  }
  function readTopbarTabDrag(event) {
    var transfer = event && event.dataTransfer;
    if (!transfer) return null;
    try {
      var raw = transfer.getData(WORKBENCH_TOPBAR_TAB_DRAG_MIME);
      return raw ? JSON.parse(raw) : null;
    } catch (e) {
      return null;
    }
  }
  function hasTopbarTabDrag(event) {
    var transfer = event && event.dataTransfer;
    if (!transfer) return false;
    return Array.prototype.slice.call(transfer.types || []).indexOf(WORKBENCH_TOPBAR_TAB_DRAG_MIME) >= 0;
  }
  function topbarTabResource(item) {
    var common = {
      ownerProjectId: String(item && item.projectId || ""),
      title: String(item && item.title || ""),
      stableRef: String(item && item.id || ""),
    };
    if (item.kind === "chat") return Object.assign(common, {
      kind: "conversation",
      ownerSessionId: String(item.id || ""),
      conversationId: String(item.id || ""),
    });
    if (item.kind === "terminal") return Object.assign(common, {
      kind: "terminal",
      terminalId: String(item.id || ""),
      ownerSessionId: String(item.ownerChatId || ""),
    });
    return Object.assign(common, item.payload || {}, {
      kind: "file",
      file: item.payload || {},
      ownerSessionId: String(item.ownerChatId || ""),
    });
  }
  function startTopbarTabDrag(event, item) {
    closeSessionPreview();
    var transfer = event.dataTransfer;
    if (item && item.kind === "plugin-view") {
      wbcSetPluginViewDrag(event, item.payload || {});
    }
    var resourceApi = workbenchServices.resources();
    if (resourceApi && resourceApi.setDrag) resourceApi.setDrag(event, topbarTabResource(item));
    try {
      transfer.setData(WORKBENCH_TOPBAR_TAB_DRAG_MIME, JSON.stringify({
        key: wbTopbarTabKey(item),
        pinned: !!item.pinned,
      }));
      transfer.effectAllowed = "copyMove";
    } catch (e) {}
    var dragVisual = event.currentTarget.closest(".workbench-session-tab, .workbench-session-overflow-group-items > button");
    if (dragVisual) dragVisual.classList.add("dragging");
    if (event.currentTarget.closest(".workbench-session-overflow-menu")) {
      document.documentElement.classList.add("wbc-tab-center-drag-active");
    }
  }
  function finishTopbarTabDrag(event) {
    var dragVisual = event && event.currentTarget
      ? event.currentTarget.closest(".workbench-session-tab, .workbench-session-overflow-group-items > button")
      : null;
    if (dragVisual) dragVisual.classList.remove("dragging");
    document.documentElement.classList.remove("wbc-tab-center-drag-active", "wbc-tab-center-external-drag");
    document.querySelectorAll(".is-reorder-target").forEach(function (node) {
      node.classList.remove("is-reorder-target");
    });
  }
  function tabDragTargetNode(node) {
    return node && (node.closest(".workbench-session-tab-group") || node);
  }
  function previewPinnedTabReorder(event, item) {
    var dragged = hasTopbarTabDrag(event) ? readTopbarTabDrag(event) : null;
    if (!dragged || !dragged.pinned || !item.pinned || dragged.key === wbTopbarTabKey(item)) return false;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    var target = tabDragTargetNode(event.currentTarget);
    if (target) target.classList.add("is-reorder-target");
    return true;
  }
  function clearPinnedTabReorder(event) {
    var target = tabDragTargetNode(event.currentTarget);
    if (target) target.classList.remove("is-reorder-target");
  }
  function commitPinnedTabReorder(event, item) {
    var dragged = readTopbarTabDrag(event);
    if (!dragged || !dragged.pinned || !item.pinned || dragged.key === wbTopbarTabKey(item)) return false;
    var rect = event.currentTarget.getBoundingClientRect();
    if (onReorderPinnedSession) onReorderPinnedSession(
      dragged.key,
      wbTopbarTabKey(item),
      event.clientX > rect.left + rect.width / 2
    );
    return true;
  }
  function leaveTabCenterDragSurface(event) {
    var rect = event.currentTarget.getBoundingClientRect();
    if (event.clientX <= rect.left || event.clientX >= rect.right
      || event.clientY <= rect.top || event.clientY >= rect.bottom) {
      document.documentElement.classList.add("wbc-tab-center-external-drag");
    }
  }
  function topbarTabKindLabel(item) {
    if (item.kind === "terminal") return t("workbench.tabKind.terminal", "Terminal");
    if (item.kind === "file") return t("workbench.tabKind.file", "File");
    if (item.kind === "plugin-view") return t("workbench.tabKind.plugin", "Plugin");
    return t("workbench.page.chat", "Conversation");
  }

  function browserOwnerSession(page) {
    return (Array.isArray(browserOwners) ? browserOwners : tabs.concat(overflowTabs)).find(function (item) {
      return item.kind === "chat" && String(item.id || "") === String(page && page.sessionId || "");
    }) || null;
  }

  function browserPageDomain(page) {
    try { return new URL(String(page && page.url || "")).hostname.replace(/^www\./, ""); } catch (e) { return ""; }
  }

  function browserDownloadSize(value) {
    var bytes = Math.max(0, Number(value) || 0);
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(bytes < 10 * 1024 ? 1 : 0) + " KB";
    if (bytes < 1024 * 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0) + " MB";
    return (bytes / (1024 * 1024 * 1024)).toFixed(1) + " GB";
  }

  function pinnedBrowserResource(page) {
    if (!page) return null;
    return resources.find(function (resource) {
      if (!resource || resource.kind !== "browser") return false;
      if (String(resource.ownerSessionId || "") !== String(page.sessionId || "")) return false;
      var stableRef = String(resource.stableRef || "");
      return !stableRef || stableRef === String(page.sessionId || "") || stableRef === String(page.sessionId || "") + ":" + String(page.tabId || "");
    }) || null;
  }

  function openBrowserManagerMenu(event) {
    event.preventDefault();
    event.stopPropagation();
    if (browserMenuCloseTimerRef.current) clearTimeout(browserMenuCloseTimerRef.current);
    browserMenuCloseTimerRef.current = 0;
    var rect = event.currentTarget.getBoundingClientRect();
    var width = Math.min(390, window.innerWidth - 16);
    var left = Math.max(8, Math.min(rect.left + rect.width / 2 - width / 2, window.innerWidth - width - 8));
    var originX = Math.max(16, Math.min(width - 16, Math.round(rect.left + rect.width / 2 - left)));
    setBrowserManagerMenu({
      left: left,
      top: Math.min(window.innerHeight - 12, readTopbarMenuTop(rect)),
      width: width,
      originX: originX,
      portalTheme: readTopbarPortalTheme(),
      closing: false,
    });
  }

  function openManagedBrowserPage(page) {
    if (!page || page.closed) return;
    var bridge = window.cyrene && window.cyrene.browser;
    if (bridge && typeof bridge.activateTab === "function") {
      bridge.activateTab({ sessionId: page.sessionId, tabId: page.tabId }).catch(function () {});
    }
    closeBrowserManagerMenu();
    if (onOpenBrowserPage) onOpenBrowserPage(page, browserOwnerSession(page));
  }

  function reloadManagedBrowserPage(page, event) {
    if (event) event.stopPropagation();
    var bridge = window.cyrene && window.cyrene.browser;
    if (!bridge || !page || page.closed || typeof bridge.reload !== "function") return;
    bridge.reload({ sessionId: page.sessionId, tabId: page.tabId }).catch(function () {});
  }

  function muteManagedBrowserPage(page, event) {
    if (event) event.stopPropagation();
    var bridge = window.cyrene && window.cyrene.browser;
    if (!bridge || !page || page.closed || typeof bridge.setMuted !== "function") return;
    bridge.setMuted({ sessionId: page.sessionId, tabId: page.tabId, muted: !page.muted }).catch(function () {});
  }

  function closeManagedBrowserPage(page, event) {
    if (event) event.stopPropagation();
    var bridge = window.cyrene && window.cyrene.browser;
    if (!bridge || !page || page.closed || typeof bridge.closeTab !== "function") return;
    bridge.closeTab({ sessionId: page.sessionId, tabId: page.tabId }).catch(function () {});
  }

  function controlManagedBrowserDownload(download, action, event) {
    if (event) event.stopPropagation();
    var bridge = window.cyrene && window.cyrene.browser;
    if (!bridge || !download || typeof bridge.controlDownload !== "function") return;
    bridge.controlDownload({ downloadId: download.id, action: action }).then(function (result) {
      if (result && result.state && result.state.ok !== false) setBrowserManagerState(result.state);
    }).catch(function () {});
  }

  function toggleManagedBrowserPin(page, event) {
    if (event) event.stopPropagation();
    if (!page || page.closed) return;
    var pinned = pinnedBrowserResource(page);
    if (pinned) {
      if (onUnpinResource) onUnpinResource(pinned);
      return;
    }
    if (!onPinResource) return;
    var owner = browserOwnerSession(page);
    onPinResource({
      kind: "browser",
      ownerSessionId: String(page.sessionId || ""),
      ownerProjectId: String(owner && owner.projectId || ""),
      ownerProjectName: String(owner && owner.projectName || ""),
      stableRef: String(page.sessionId || ""),
      title: String(page.title || browserPageDomain(page) || page.url || t("workbench.resourceShelf.browser", "Browser")),
      url: String(page.url || ""),
      tabId: String(page.tabId || ""),
      favicon: String(page.favicon || ""),
    });
  }

  function renderOverflowSession(item) {
    var status = wbSessionStatusLabel(item.activity, t);
    var detail = wbSessionActivityCopy(item.activity, t);
    var kindLabel = topbarTabKindLabel(item);
    return (
      <button
        key={item.kind + ":" + item.id}
        type="button"
        draggable="true"
        role="menuitem"
        className={"phase-" + String(item.activity.phase || "idle") + (item.pinned ? " pinned" : "")}
        data-kind={item.kind}
        aria-label={kindLabel + ": " + item.title + " · " + t("workbench.sessionTab.drag", "Drag to split")}
        title={t("workbench.sessionTab.drag", "Drag to split")}
        onDragStart={function (event) { startTopbarTabDrag(event, item); }}
        onDragEnd={finishTopbarTabDrag}
        onDragOver={function (event) { previewPinnedTabReorder(event, item); }}
        onDragLeave={clearPinnedTabReorder}
        onDrop={function (event) {
          event.preventDefault();
          clearPinnedTabReorder(event);
          commitPinnedTabReorder(event, item);
        }}
        onContextMenu={function (event) {
          handleOpenSessionMenu(event, item, item.activity || { phase: "idle" }, false);
        }}
        onClick={function () {
          closeOverflowMenu();
          if (onOpenSession) onOpenSession(item);
        }}
      >
        <span className={"workbench-session-overflow-icon " + String(item.activity.phase || "idle")}>{item.kind === "chat"
          ? <WorkbenchSessionStatusIcon phase={item.activity.phase} active={item.activity.isLive} />
          : <WorkbenchTabKindIcon item={item} />}</span>
        <span className="workbench-session-overflow-copy"><b title={item.title}>{item.title}</b><small>{item.kind === "chat"
          ? (detail && detail !== status ? status + " · " + detail : status)
          : [kindLabel, item.projectName].filter(Boolean).join(" · ")}</small></span>
        <span
          className="workbench-session-overflow-drag-handle"
          aria-hidden="true"
        />
      </button>
    );
  }

  function activeSessionIndex() {
    return tabs.findIndex(function (item) {
      return wbTopbarTabKey(item) === selectedTabKey;
    });
  }

  function openSessionAt(index) {
    if (!tabs.length) return;
    var normalized = ((Number(index) || 0) % tabs.length + tabs.length) % tabs.length;
    if (tabs[normalized] && onOpenSession) onOpenSession(tabs[normalized]);
  }

  function copyBrowserToConversation(targetChatId, resource) {
    return wbCopyBrowserToChat(targetChatId, resource).then(function (copied) {
      workbenchServices.feedback().showToast(
        copied
          ? t("workbench.resourceShelf.browserCopiedToChat", "Webpage copied to conversation browser")
          : t("workbench.resourceShelf.browserCopyFailed", "Could not copy webpage to conversation"),
        copied ? "success" : "error"
      );
      return copied;
    });
  }

  function handleTopbarItemKeyDown(event, onRemove, item) {
    var key = String(event.key || "");
    if (event.altKey && item && item.pinned && (key === "ArrowLeft" || key === "ArrowRight")) {
      event.preventDefault();
      if (onMovePinnedSession) onMovePinnedSession(wbTopbarTabKey(item), key === "ArrowLeft" ? -1 : 1);
      return;
    }
    if (key === "Delete" || key === "Backspace") {
      if (onRemove) {
        event.preventDefault();
        onRemove();
      }
      return;
    }
    if (["ArrowLeft", "ArrowRight", "Home", "End"].indexOf(key) < 0) return;
    var root = topbarRef.current;
    var items = root ? Array.prototype.slice.call(root.querySelectorAll("[data-workbench-topbar-item]")) : [];
    if (compact) {
      var tools = event.currentTarget.closest(".workbench-avatar-tools");
      items = items.filter(function (node) { return node.closest(".workbench-avatar-tools") === tools; });
    }
    if (!items.length) return;
    var current = items.indexOf(event.currentTarget);
    if (current < 0) return;
    var next = key === "Home"
      ? 0
      : key === "End"
        ? items.length - 1
        : (current + (key === "ArrowRight" ? 1 : -1) + items.length) % items.length;
    event.preventDefault();
    items[next].focus();
  }

  useWorkbenchEffect(function () {
    function handleChatSideVisibility(event) {
      var detail = event && event.detail || {};
      setShowExpandChatSide(!!detail.active && !!detail.hidden && !detail.hasPinnedCards);
    }
    window.addEventListener("workbench:chat-side-visibility", handleChatSideVisibility);
    return function () {
      window.removeEventListener("workbench:chat-side-visibility", handleChatSideVisibility);
    };
  }, []);

  useWorkbenchEffect(function () {
    if (!browserAvailable) return undefined;
    function handleBrowserCopy(event) {
      var detail = event && event.detail || {};
      if (!detail.targetChatId || !detail.resource) return;
      copyBrowserToConversation(detail.targetChatId, detail.resource);
    }
    window.addEventListener("cyrene:copy-browser-to-chat", handleBrowserCopy);
    return function () {
      window.removeEventListener("cyrene:copy-browser-to-chat", handleBrowserCopy);
    };
  }, [browserAvailable]);

  useWorkbenchEffect(function () {
    function handleSessionShortcut(event) {
      if (!keyboardEnabled) return;
      var sc = workbenchServices.shortcuts();
      if (!sc) return;
      var direct = ["switch-session-1", "switch-session-2", "switch-session-3"];
      for (var index = 0; index < direct.length; index += 1) {
        if (sc.matches(event, direct[index])) {
          if (!tabs[index]) return;
          event.preventDefault();
          openSessionAt(index);
          return;
        }
      }
      if (sc.matches(event, "next-session") || sc.matches(event, "previous-session")) {
        event.preventDefault();
        var current = activeSessionIndex();
        var direction = sc.matches(event, "previous-session") ? -1 : 1;
        openSessionAt((current < 0 ? 0 : current) + direction);
        return;
      }
      if (sc.matches(event, "close-session-tab")) {
        var activeIndex = activeSessionIndex();
        if (activeIndex < 0 || !tabs[activeIndex] || !onRemoveSessionTab) return;
        event.preventDefault();
        onRemoveSessionTab(tabs[activeIndex]);
      }
    }
    window.addEventListener("keydown", handleSessionShortcut);
    return function () { window.removeEventListener("keydown", handleSessionShortcut); };
  }, [keyboardEnabled, tabs, activePage, activeChatId, onOpenSession, onRemoveSessionTab]);

  useWorkbenchEffect(function () {
    function handlePointerShelfDrag(event) {
      setResourceDropActive(!!(event && event.detail && event.detail.active));
    }
    window.addEventListener("cyrene:resource-shelf-drag-state", handlePointerShelfDrag);
    return function () {
      window.removeEventListener("cyrene:resource-shelf-drag-state", handlePointerShelfDrag);
    };
  }, []);

  function handleOpenSessionMenu(event, item, activity, anchored) {
    var handled = openTopbarFileTabMenu(event, item, {
      t: t,
      closeMenus: function () { closeOverflowMenu(); closeSessionMenu(); },
      onOpenSession: onOpenSession,
      onTogglePinnedSession: onTogglePinnedSession,
      onRemoveSessionTab: onRemoveSessionTab,
    });
    if (!handled) openSessionMenu(event, item, activity, anchored);
  }

  function copySessionTitle(item) {
    var title = String((item && item.title) || "");
    var copy = navigator.clipboard && navigator.clipboard.writeText
      ? navigator.clipboard.writeText(title)
      : Promise.reject(new Error("Clipboard unavailable"));
    copy.then(function () {
      workbenchServices.feedback().showToast(t("workbench.sessionMenu.copied", "Title copied"), "success");
    }).catch(function () {
      workbenchServices.feedback().showToast(title, "info");
    });
  }

  function copyResourceReference(resource) {
    var text = String(resource && (resource.path || resource.url || resource.title) || "");
    var promise = navigator.clipboard && navigator.clipboard.writeText
      ? navigator.clipboard.writeText(text)
      : Promise.reject(new Error("Clipboard unavailable"));
    promise.then(function () {
      workbenchServices.feedback().showToast(t("workbench.resourceShelf.copied", "Resource reference copied"), "success");
    }).catch(function () {
      workbenchServices.feedback().showToast(text, "info");
    });
  }

  var sessionMenuCurrentItem = sessionMenu && (tabs.concat(overflowTabs).find(function (item) {
    return item.kind === sessionMenu.item.kind && item.id === sessionMenu.item.id;
  }) || sessionMenu.item);
  var sessionMenuCurrentActivity = sessionMenuCurrentItem && sessionMenuCurrentItem.activity || (sessionMenu && sessionMenu.activity);
  var sessionMenuPortal = sessionMenu && typeof ReactDOM !== "undefined"
    ? ReactDOM.createPortal((
      <div className="workbench-session-menu-portal" style={sessionMenu.portalTheme}>
        <div className="workbench-session-menu-scrim" onPointerDown={closeSessionMenu} />
        <div
          className="workbench-account-menu workbench-session-menu workbench-session-context-menu"
          role="menu"
          aria-label={sessionMenuCurrentItem.title}
          style={{ ...sessionMenu.portalTheme, left: sessionMenu.left, top: sessionMenu.top }}
          onContextMenu={function (event) { event.preventDefault(); }}
        >
          <div className="workbench-session-activity-menu-head">
            <span className={"workbench-session-activity-menu-state " + String(sessionMenuCurrentActivity.phase || "idle")}>
              {sessionMenuCurrentItem.kind === "chat"
                ? <WorkbenchSessionStatusIcon phase={sessionMenuCurrentActivity.phase} active={sessionMenuCurrentActivity.isLive} />
                : <WorkbenchTabKindIcon item={sessionMenuCurrentItem} />}
            </span>
            <div>
              <b>{sessionMenuCurrentItem.title}</b>
              <small>{sessionMenuCurrentItem.kind === "chat"
                ? wbSessionStatusLabel(sessionMenuCurrentActivity, t)
                : topbarTabKindLabel(sessionMenuCurrentItem)}</small>
            </div>
          </div>
          {sessionMenuCurrentItem.kind === "chat" ? <div className="workbench-session-activity-menu-list">
            <div className="workbench-session-activity-menu-row">
              <span className={"workbench-session-activity-agent-mark main " + (sessionMenuCurrentActivity.isLive ? "running" : "idle")} aria-hidden="true" />
              <span><b>{t("workbench.sessionActivity.mainAgent", "Main Agent")}</b><small>{sessionMenuCurrentActivity.isLive ? (wbSessionActivityCopy(sessionMenuCurrentActivity, t) || t("workbench.sessionStatus.running", "Running")) : wbSessionStatusLabel(sessionMenuCurrentActivity, t)}</small></span>
            </div>
            {(sessionMenuCurrentActivity.agents || []).slice(0, 5).map(function (agent) {
              return (
                <div className="workbench-session-activity-menu-row" key={agent.id}>
                  <span className={"workbench-session-activity-agent-mark " + String(agent.status || "idle")} aria-hidden="true" />
                  <span><b>{agent.name || agent.id}</b><small>{agent.task || String(agent.status || "")}</small></span>
                </div>
              );
            })}
          </div> : null}
          {sessionMenuCurrentItem.kind === "chat" && sessionMenuCurrentActivity.progress && sessionMenuCurrentActivity.progress.total ? (
            <div className="workbench-session-activity-menu-progress">
              <span>{t("workbench.sessionStatus.step", {
                current: sessionMenuCurrentActivity.progress.current || sessionMenuCurrentActivity.progress.completed,
                total: sessionMenuCurrentActivity.progress.total,
              }, "Step {current}/{total}")}</span>
              <b>{sessionMenuCurrentActivity.progress.title}</b>
            </div>
          ) : null}
          {sessionMenu.resources.browser ? (
            <button type="button" role="menuitem" className="workbench-session-browser-preview" {...topbarSessionBrowserProps(sessionMenu.resources.browser, sessionMenuCurrentItem, closeSessionMenu, onOpenSessionResource)} onClick={function () {
              var item = sessionMenuCurrentItem;
              runSessionMenuAction(function () {
                if (onOpenSessionResource) onOpenSessionResource(item, { type: "browser" });
              });
            }}>
              <span className="workbench-session-browser-preview-head">
                <span className="workbench-session-menu-icon" aria-hidden="true">
                  <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 8h18M6 6h.01M9 6h.01"/></svg>
                </span>
                <span>
                  <b>{sessionMenu.resources.browser.title || t("workbench.resourceShelf.browser", "Browser")}</b>
                  <small>{sessionMenu.resources.browser.url}</small>
                </span>
                <svg className="workbench-session-resource-chevron" viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m6 3.5 4.5 4.5L6 12.5" /></svg>
              </span>
              {sessionMenu.resources.browser.previewUrl ? (
                <img src={sessionMenu.resources.browser.previewUrl} alt="" draggable="false" />
              ) : (
                <span className="workbench-session-browser-preview-empty">
                  {t("workbench.sessionMenu.browserPreview", "Browser preview")}
                </span>
              )}
            </button>
          ) : null}
          {sessionMenu.resources.files.length ? (
            <div className="workbench-session-resource-section">
              <div className="wb-menu-head workbench-session-menu-label">{t("workbench.sessionMenu.files", "Files")}</div>
              {sessionMenu.resources.files.map(function (file, index) {
                var fileKey = String(file.id || file.url || file.name || index);
                return (
                  <button key={fileKey} type="button" role="menuitem" className="workbench-session-menu-file" {...topbarSessionFileProps(file, sessionMenuCurrentItem, closeSessionMenu, onOpenSessionResource)} onClick={function () {
                    var item = sessionMenuCurrentItem;
                    runSessionMenuAction(function () {
                      if (onOpenSessionResource) onOpenSessionResource(item, { type: "file", file: file });
                    });
                  }}>
                    <span className="workbench-session-menu-icon" aria-hidden="true">
                      <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M6 2h8l4 4v16H6Z"/><path d="M14 2v5h5"/></svg>
                    </span>
                    <WorkbenchSessionMenuFileName name={file.name || t("workbench.sessionMenu.untitledFile", "Untitled file")} />
                  </button>
                );
              })}
            </div>
          ) : null}
          <div className={"workbench-session-primary-actions" + (sessionMenuCurrentActivity.capabilities && (sessionMenuCurrentActivity.capabilities.canPause || sessionMenuCurrentActivity.capabilities.canStop) ? " has-runtime-control" : "")}>
            {sessionMenuCurrentActivity.capabilities && sessionMenuCurrentActivity.capabilities.canStop ? (
              <button type="button" role="menuitem" className="stop" onClick={function () {
                var item = sessionMenuCurrentItem;
                runSessionMenuAction(function () { if (onStopSession) onStopSession(item); });
              }}>
                <span className="workbench-session-menu-icon" aria-hidden="true">
                  <svg viewBox="0 0 16 16" width="13" height="13" fill="currentColor"><rect x="3.5" y="3.5" width="9" height="9" rx="1.5"/></svg>
                </span>
                <span>{t("workbench.sessionActivity.stop", "Stop")}</span>
              </button>
            ) : null}
            <button type="button" role="menuitem" className="open-session" onClick={function () {
              var item = sessionMenuCurrentItem;
              runSessionMenuAction(function () { if (onOpenSession) onOpenSession(item); });
            }}>
              <span className="workbench-session-menu-icon" aria-hidden="true">
                <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>
              </span>
              <span>{t("workbench.sessionActivity.openSession", "Open Session")}</span>
            </button>
          </div>
          <div className="workbench-session-utility-actions">
            <button type="button" role="menuitem" onClick={function () {
              runSessionMenuAction(function () { if (onTogglePinnedSession) onTogglePinnedSession(sessionMenuCurrentItem); });
            }}>
              <span className="workbench-session-menu-icon" aria-hidden="true">
                <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M12 17v5"/><path d="M5 17h14"/><path d="M17 3a1 1 0 0 1 1 1v4.6a2 2 0 0 0 .6 1.4l1.7 1.7A1 1 0 0 1 19.6 13H4.4a1 1 0 0 1-.7-1.7l1.7-1.7A2 2 0 0 0 6 8.2V4a1 1 0 0 1 1-1Z"/></svg>
              </span>
              <span>{sessionMenuCurrentItem.pinned ? t("workbench.sessionMenu.unpin", "Unpin tab") : t("workbench.sessionMenu.pin", "Pin tab")}</span>
            </button>
            <button type="button" role="menuitem" onClick={function () {
              var item = sessionMenuCurrentItem;
              runSessionMenuAction(function () { copySessionTitle(item); });
            }}>
              <span className="workbench-session-menu-icon" aria-hidden="true"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg></span>
              <span>{t("workbench.sessionMenu.copyTitle", "Copy title")}</span>
            </button>
            <button type="button" role="menuitem" className="danger" onClick={function () {
              var item = sessionMenuCurrentItem;
              runSessionMenuAction(function () { if (onRemoveSessionTab) onRemoveSessionTab(item); });
            }}>
              <span className="workbench-session-menu-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="9"/><path d="m9 9 6 6m0-6-6 6"/></svg></span>
              <span>{t("workbench.sessionMenu.remove", "Remove")}</span>
            </button>
          </div>
        </div>
      </div>
    ), document.body)
    : null;

  var overflowMenuPortal = overflowMenu && typeof ReactDOM !== "undefined"
    ? ReactDOM.createPortal((
      <div className={"workbench-session-menu-portal workbench-tab-center-portal" + (overflowMenu.closing ? " is-closing" : "")} style={overflowMenu.portalTheme}>
        <div className="workbench-session-menu-scrim" onPointerDown={closeOverflowMenu} />
        <div
          className={"workbench-session-overflow-menu workbench-session-context-menu" + (overflowGroups.regular.length && overflowGroups.exceptional.length ? " split-scroll" : "") + (overflowMenu.closing ? " is-closing" : "")}
          role="menu"
          aria-label={t("workbench.sessionOverflow.title", "Tab Center")}
          style={{
            ...overflowMenu.portalTheme,
            left: overflowMenu.left,
            top: overflowMenu.top,
            maxHeight: overflowMenu.height,
            height: overflowGroups.regular.length && overflowGroups.exceptional.length
              ? overflowMenu.height : undefined,
          }}
          onDragLeave={leaveTabCenterDragSurface}
        >
          <div className="workbench-session-overflow-head">
            <b>{t("workbench.sessionOverflow.title", "Tab Center")}</b>
            <small>{t("workbench.sessionOverflow.count", { count: centerTabs.length }, "{count} more")}</small>
          </div>
          <div className={"workbench-session-overflow-list" + (overflowGroups.regular.length ? " has-regular" : "") + (overflowGroups.exceptional.length ? " has-exceptions" : "")}>
            {overflowGroups.exceptional.length ? (
              <div className="workbench-session-overflow-group exceptional" role="group" aria-label={t("workbench.sessionOverflow.exceptions", "Exceptions")}>
                <div className="workbench-session-overflow-group-head"><span>{t("workbench.sessionOverflow.exceptions", "Exceptions")}</span><small>{overflowGroups.exceptional.length}</small></div>
                <div className="workbench-session-overflow-group-items">{overflowGroups.exceptional.map(renderOverflowSession)}</div>
              </div>
            ) : null}
            {overflowGroups.regular.length && overflowGroups.exceptional.length ? <div className="workbench-session-overflow-divider" /> : null}
            {overflowGroups.regular.length ? (
              <div className="workbench-session-overflow-group" role="group" aria-label={t("workbench.sessionOverflow.other", "Other tabs")}>
                <div className="workbench-session-overflow-group-head"><span>{t("workbench.sessionOverflow.other", "Other tabs")}</span><small>{overflowGroups.regular.length}</small></div>
                <div className="workbench-session-overflow-group-items">{overflowGroups.regular.map(renderOverflowSession)}</div>
              </div>
            ) : null}
          </div>
        </div>
      </div>
    ), document.body)
    : null;

  var resourceMenuPortal = resourceMenu && typeof ReactDOM !== "undefined"
    ? ReactDOM.createPortal((
      <div className="workbench-session-menu-portal" style={resourceMenu.portalTheme}>
        <div className="workbench-session-menu-scrim" onPointerDown={closeResourceMenu} />
        <div
          ref={resourceMenuRef}
          className="workbench-account-menu workbench-session-menu workbench-session-context-menu workbench-resource-menu"
          role="menu"
          aria-label={resourceMenu.resource.title}
          style={{ ...resourceMenu.portalTheme, left: resourceMenu.left, top: resourceMenu.top }}
          onContextMenu={function (event) { event.preventDefault(); }}
        >
          <button type="button" role="menuitem" onClick={function () {
            var resource = resourceMenu.resource;
            closeResourceMenu();
            if (onOpenPinnedResource) onOpenPinnedResource(resource);
          }}>
            <span className="workbench-session-menu-icon" aria-hidden="true">
              {resourceMenu.resource.kind === "conversation"
                ? <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z"/><path d="M8 9h8M8 13h5"/></svg>
                : resourceMenu.resource.kind === "browser"
                ? <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 8h18M6 6h.01M9 6h.01"/></svg>
                : <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M6 2h8l4 4v16H6Z"/><path d="M14 2v5h5"/></svg>}
            </span>
            <span>{resourceMenu.resource.kind === "conversation"
              ? t("workbench.resourceShelf.openConversation", "Open conversation")
              : resourceMenu.resource.kind === "browser"
              ? t("workbench.resourceShelf.openBrowser", "Open owner conversation")
              : resourceMenu.resource.kind === "snippet"
                ? t("workbench.resourceShelf.useSnippet", "Add to current conversation")
                : t("workbench.resourceShelf.openFile", "Open file")}</span>
          </button>
          {resourceMenu.resource.kind === "browser" || resourceMenu.resource.kind === "conversation" ? (
            <div className="workbench-resource-readonly-note">
              {resourceMenu.resource.kind === "conversation"
                ? t("workbench.resourceShelf.conversationReadOnly", "Other agents receive a read-only conversation summary")
                : t("workbench.resourceShelf.readOnly", "Other sessions can only view this browser")}
            </div>
          ) : null}
          <button type="button" role="menuitem" onClick={function () {
            var resource = resourceMenu.resource;
            closeResourceMenu();
            copyResourceReference(resource);
          }}>
            <span className="workbench-session-menu-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg>
            </span>
            <span>{t("workbench.resourceShelf.copyReference", "Copy reference")}</span>
          </button>
          <div className="workbench-session-menu-separator" />
          <button type="button" role="menuitem" className="danger" onClick={function () {
            var resource = resourceMenu.resource;
            closeResourceMenu();
            if (onUnpinResource) onUnpinResource(resource);
          }}>
            <span className="workbench-session-menu-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="9"/><path d="m9 9 6 6m0-6-6 6"/></svg>
            </span>
            <span>{t("workbench.resourceShelf.remove", "Remove from topbar")}</span>
          </button>
        </div>
      </div>
    ), document.body)
    : null;

  var browserManagerPages = Array.isArray(browserManagerState.pages)
    ? browserManagerState.pages.slice().sort(function (left, right) {
        var leftActive = left.sessionActive && left.active ? 1 : 0;
        var rightActive = right.sessionActive && right.active ? 1 : 0;
        return rightActive - leftActive;
      })
    : [];
  var browserManagerDownloads = Array.isArray(browserManagerState.downloads)
    ? browserManagerState.downloads.slice().sort(function (left, right) {
        return Number(right && right.startedAt || 0) - Number(left && left.startedAt || 0);
      })
    : [];
  var browserManagerGroups = [];
  var browserManagerGroupByKey = {};
  browserManagerPages.forEach(function (page) {
    var owner = browserOwnerSession(page);
    var groupKey = String(owner ? (owner.projectId || page.sessionId || "other") : "other");
    if (!browserManagerGroupByKey[groupKey]) {
      var group = {
        key: groupKey,
        label: String(owner && owner.projectName || t("workbench.browserManager.otherProject", "Other pages")),
        pages: [],
      };
      browserManagerGroupByKey[groupKey] = group;
      browserManagerGroups.push(group);
    }
    browserManagerGroupByKey[groupKey].pages.push({ page: page, owner: owner });
  });
  var browserManagerPreviewPages = [];
  var browserManagerPreviewDomains = {};
  browserManagerPages.forEach(function (page) {
    if (page.closed || browserManagerPreviewPages.length >= 4) return;
    var domain = browserPageDomain(page);
    var previewKey = domain || String(page.key || page.sessionId + ":" + page.tabId);
    if (browserManagerPreviewDomains[previewKey]) return;
    browserManagerPreviewDomains[previewKey] = true;
    browserManagerPreviewPages.push(page);
  });

  var browserManagerMenuPortal = browserAvailable && browserManagerMenu && typeof ReactDOM !== "undefined"
    ? ReactDOM.createPortal((
      <div className={"workbench-browser-manager-layer" + (browserManagerMenu.closing ? " is-closing" : "")} style={browserManagerMenu.portalTheme || {}}>
        <div className="workbench-browser-manager-scrim" onMouseDown={closeBrowserManagerMenu} />
        <section
          className="workbench-browser-manager-menu"
          role="dialog"
          aria-modal="false"
          aria-label={t("workbench.browserManager.title", "Browser pages")}
          style={{
            left: browserManagerMenu.left + "px",
            top: browserManagerMenu.top + "px",
            width: browserManagerMenu.width + "px",
            transformOrigin: (browserManagerMenu.originX || Math.round(browserManagerMenu.width / 2)) + "px 0px",
          }}
          onMouseDown={function (event) { event.stopPropagation(); }}
        >
          <header className="workbench-browser-manager-head">
            <span>
              <WorkbenchAssetIcon name="devices" className="workbench-browser-manager-title-icon" />
              <strong>{t("workbench.browserManager.title", "Browser pages")}</strong>
              <b>{browserManagerState.pageCount || 0}</b>
            </span>
            {browserManagerState.downloadCount ? (
              <em><WorkbenchAssetIcon name="download" />{t("workbench.browserManager.downloadingCount", { count: browserManagerState.downloadCount }, "{count} downloading")}</em>
            ) : null}
          </header>
          <div className="workbench-browser-manager-list">
            {!browserManagerGroups.length ? (
              <div className="workbench-browser-manager-empty">
                <WorkbenchAssetIcon name="browser" />
                <strong>{t("workbench.browserManager.empty", "No browser pages are open")}</strong>
                <span>{t("workbench.browserManager.emptyHint", "Pages opened by any project will appear here.")}</span>
              </div>
            ) : browserManagerGroups.map(function (group) {
              return (
                <div className="workbench-browser-manager-group" key={group.key}>
                  <div className="workbench-browser-manager-group-head"><span>{group.label}</span><b>{group.pages.length}</b></div>
                  {group.pages.map(function (entry) {
                    var page = entry.page;
                    var owner = entry.owner;
                    var pinnedResource = pinnedBrowserResource(page);
                    var pageTitle = String(page.title || browserPageDomain(page) || page.url || t("workbench.resourceShelf.browser", "Browser"));
                    var pageDetail = [String(owner && owner.title || ""), browserPageDomain(page)].filter(Boolean).join(" · ");
                    return (
                      <div key={page.key || page.sessionId + ":" + page.tabId} className={"workbench-browser-manager-page" + (page.sessionActive && page.active ? " active" : "") + (page.closed ? " closed" : "")}>
                        <div className="workbench-browser-manager-page-main">
                          <button type="button" className="workbench-browser-manager-page-select" disabled={!!page.closed} {...topbarManagerPageProps(page, pageTitle, closeBrowserManagerMenu, openManagedBrowserPage)} onClick={function () { openManagedBrowserPage(page); }}>
                            <span className="workbench-browser-manager-favicon" aria-hidden="true">
                              {page.favicon ? <img key={page.favicon} src={page.favicon} alt="" draggable="false" onLoad={function (event) { event.currentTarget.dataset.loaded = "true"; }} onError={function (event) { event.currentTarget.hidden = true; }} /> : null}
                              <WorkbenchAssetIcon name="browser" />
                            </span>
                            <span className="workbench-browser-manager-page-copy">
                              <b title={pageTitle}>{pageTitle}</b>
                              <small title={pageDetail || page.url}>{pageDetail || page.url}</small>
                            </span>
                          </button>
                          {!page.closed ? (
                            <span className="workbench-browser-manager-page-actions">
                              <button type="button" className={pinnedResource ? "active" : ""} onClick={function (event) { toggleManagedBrowserPin(page, event); }} title={pinnedResource ? t("workbench.browserManager.unpin", "Remove from topbar") : t("workbench.browserManager.pin", "Pin to topbar")} aria-label={pinnedResource ? t("workbench.browserManager.unpin", "Remove from topbar") : t("workbench.browserManager.pin", "Pin to topbar")}><WorkbenchAssetIcon name={pinnedResource ? "pinned-off" : "pin"} /></button>
                              <button type="button" onClick={function (event) { reloadManagedBrowserPage(page, event); }} title={t("browser.context.reload", "Reload")} aria-label={t("browser.context.reload", "Reload")}><WorkbenchAssetIcon name="reload" /></button>
                              <button type="button" className={page.muted ? "active" : ""} onClick={function (event) { muteManagedBrowserPage(page, event); }} title={page.muted ? t("browser.context.unmute", "Unmute") : t("browser.context.mute", "Mute")} aria-label={page.muted ? t("browser.context.unmute", "Unmute") : t("browser.context.mute", "Mute")}><WorkbenchAssetIcon name={page.muted ? "volume-off" : "volume"} /></button>
                              <button type="button" onClick={function (event) { closeManagedBrowserPage(page, event); }} title={t("browser.context.closeTab", "Close tab")} aria-label={t("browser.context.closeTab", "Close tab")}><WorkbenchAssetIcon name="x" /></button>
                            </span>
                          ) : null}
                        </div>
                      </div>
                    );
                  })}
                </div>
              );
            })}
          </div>
          {browserManagerDownloads.length ? (
            <section className="workbench-browser-manager-download-center" aria-label={t("workbench.browserManager.downloads", "Downloads")}>
              <header className="workbench-browser-manager-download-head">
                <span><WorkbenchAssetIcon name="download" /><strong>{t("workbench.browserManager.downloads", "Downloads")}</strong></span>
                <b>{browserManagerDownloads.length}</b>
              </header>
              <div className="workbench-browser-manager-download-list">
                {browserManagerDownloads.map(function renderBrowserDownload(download) {
                  var total = Math.max(0, Number(download.totalBytes) || 0);
                  var received = Math.max(0, Number(download.receivedBytes) || 0);
                  var percent = total > 0 ? Math.max(0, Math.min(100, Math.round(received / total * 100))) : 0;
                  var byteProgress = total > 0
                    ? percent + "% · " + browserDownloadSize(received) + " / " + browserDownloadSize(total)
                    : browserDownloadSize(received);
                  var progressText = download.paused
                    ? t("workbench.browserManager.paused", "Paused") + " · " + byteProgress
                    : byteProgress;
                  var sourceTitle = String(download.pageTitle || browserPageDomain({ url: download.pageUrl }) || "");
                  return (
                    <article className={"workbench-browser-manager-download" + (download.paused ? " paused" : "")} key={download.id}>
                      <span className="workbench-browser-manager-download-icon" aria-hidden="true"><WorkbenchAssetIcon name="download" /></span>
                      <span className="workbench-browser-manager-download-copy">
                        <b title={download.filename}>{download.filename || t("workbench.browserManager.download", "Download")}</b>
                        <small title={[progressText, sourceTitle].filter(Boolean).join(" · ")}>{[progressText, sourceTitle].filter(Boolean).join(" · ")}</small>
                      </span>
                      <span className="workbench-browser-manager-download-actions">
                        <button type="button" onClick={function (event) { controlManagedBrowserDownload(download, download.paused ? "resume" : "pause", event); }} title={download.paused ? t("workbench.browserManager.resume", "Resume download") : t("workbench.browserManager.pause", "Pause download")} aria-label={download.paused ? t("workbench.browserManager.resume", "Resume download") : t("workbench.browserManager.pause", "Pause download")}><WorkbenchAssetIcon name={download.paused ? "player-play" : "player-pause"} /></button>
                        <button type="button" onClick={function (event) { controlManagedBrowserDownload(download, "cancel", event); }} title={t("workbench.browserManager.cancel", "Cancel download")} aria-label={t("workbench.browserManager.cancel", "Cancel download")}><WorkbenchAssetIcon name="x" /></button>
                      </span>
                      <span className={"workbench-browser-manager-progress" + (!total ? " indeterminate" : "")} role="progressbar" aria-label={download.filename || t("workbench.browserManager.download", "Download")} aria-valuemin={0} aria-valuemax={100} aria-valuenow={total ? percent : undefined}><i style={total ? { width: percent + "%" } : undefined} /></span>
                    </article>
                  );
                })}
              </div>
            </section>
          ) : null}
        </section>
      </div>
    ), document.body)
    : null;

  var hoverPreviewPortal = hoverPreview && typeof ReactDOM !== "undefined"
    ? ReactDOM.createPortal((
      <WorkbenchSessionActivityPreview preview={hoverPreview} t={t} />
    ), document.body)
    : null;

  var shelfDragHandlers = {
    onDragEnter: function (event) {
      var resourceApi = workbenchServices.resources();
      if (acceptsResourceDrag(event, resourceApi, true)) {
        event.preventDefault();
        setResourceDropActive(true);
      }
    },
    onDragOver: function (event) {
      var resourceApi = workbenchServices.resources();
      if (acceptsResourceDrag(event, resourceApi, true)) {
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
        setResourceDropActive(true);
      }
    },
    onDragLeave: function (event) {
      if (!event.currentTarget.contains(event.relatedTarget)) setResourceDropActive(false);
    },
    onDrop: function (event) {
      event.preventDefault();
      setResourceDropActive(false);
      var resourceApi = workbenchServices.resources();
      var resource = resourceApi && resourceApi.readDrag(event);
      if (resource && onPinResource) onPinResource(resource);
    },
  };

  function handleIslandResourceDrop(stage, event, item) {
    if (!item || item.kind !== "chat") return;
    var resourceApi = workbenchServices.resources();
    if (stage === "over") {
      if (acceptsResourceDrag(event, resourceApi)) {
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
        event.currentTarget.classList.add("resource-drop-target");
      }
      return;
    }
    event.currentTarget.classList.remove("resource-drop-target");
    if (stage !== "drop") return;
    event.preventDefault();
    var resource = resourceApi && resourceApi.readDrag(event);
    if (!resource) return;
    if (resource.kind === "browser") {
      copyBrowserToConversation(item.id, resource);
      return;
    }
    if (wbDeliverResourceToChat(item.id, resource)) {
      workbenchServices.feedback().showToast(
        t("workbench.resourceShelf.addedToChat", "Added to conversation input"),
        "success"
      );
    }
  }

  var projectPanel = projectMenuVisible && (
    <div ref={projectPanelRef} className={"workbench-top-project-menu" + (projectMenuClosing ? " is-closing" : "")} style={projectMenuStyle} role="menu" aria-label={t("rail.projects")}>
      <div className="workbench-top-project-menu-head">
        <strong>{t("rail.projects")}</strong>
        <button type="button" onClick={function () { closeProjectMenuAnimated(); if (onNewProject) onNewProject(); }}>
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><path d="M12 5v14M5 12h14"/></svg>
          <span>{t("rail.newProject")}</span>
        </button>
      </div>
      <div className="workbench-top-project-menu-list">
        {(Array.isArray(projects) ? projects : []).map(function (project) {
          var selected = Boolean(activeProject && String(activeProject.id || "") === String(project.id || ""));
          var actionsOpen = projectActionId === project.id;
          return (
            <WorkbenchTopbarProjectRow
              key={project.id}
              project={project}
              selected={selected}
              actionsOpen={actionsOpen}
              projectActionAnchor={projectActionAnchor}
              memoryAvailable={memoryAvailable}
              onSelect={function () { closeProjectMenuAnimated(); if (onSelectProject) onSelectProject(project.id); }}
              onToggleActions={function (event) { event.stopPropagation(); setProjectActionAnchor(event.currentTarget); setProjectActionId(actionsOpen ? "" : project.id); }}
              onCloseActions={function () { setProjectActionId(""); }}
              onEdit={function () { closeProjectMenuAnimated(); if (onEditProject) onEditProject(project); }}
              onEditMemory={function () { closeProjectMenuAnimated(); if (onEditMemory) onEditMemory(project); }}
              onDelete={function () { closeProjectMenuAnimated(); if (onDeleteProject) onDeleteProject(project); }}
              t={t}
            />
          );
        })}
      </div>
    </div>
  );
  var projectControls = (
    <WorkbenchTopbarLeftCluster
      compact={compact}
      activePage={activePage}
      activeProject={activeProject}
      onOpenPage={onOpenPage}
      onKeyDown={handleTopbarItemKeyDown}
      t={t}
      motherRef={projectMenuRef}
    >
      <div className="workbench-island workbench-island-project" ref={projectMenuRef}>
        <button
          data-cyrene-node-id="project_switcher"
          role={compact ? "menuitem" : undefined}
          type="button"
          className={"workbench-brand-btn workbench-project-switcher-btn" + (projectMenuOpen ? " active" : "")}
          onClick={function () { closeOverflowMenu(); if (projectMenuOpen) closeProjectMenuAnimated(); else openProjectMenu(); }}
          title={t("rail.projects")}
          aria-label={t("rail.projects")}
          aria-haspopup="menu"
          aria-expanded={projectMenuOpen}
        >
          <span
            className={"workbench-top-project-icon" + (activeProject && (activeProject.dataKey === "default" || activeProject.name === "Cyrene") ? " logo" : "")}
            style={activeProject && activeProject.dataKey !== "default" && activeProject.name !== "Cyrene" ? { background: activeProject.color || WorkbenchModel.projectGradient(activeProject.id || activeProject.name) } : undefined}
            aria-hidden="true"
          >
            {activeProject && (activeProject.dataKey === "default" || activeProject.name === "Cyrene")
              ? <span className="brand-mark" />
              : WorkbenchModel.initials(activeProject && activeProject.name)}
          </span>
          <strong>{activeProject ? activeProject.name : t("workbench.selectProject", "Select project")}</strong>
          <span className="workbench-project-switcher-chevron" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m6 9 6 6 6-6"/></svg>
          </span>
        </button>
        {!compact && projectPanel}
      </div>
    </WorkbenchTopbarLeftCluster>
  );
  function renderAvatarMenu(controls) {
    return (
      <WorkbenchAvatarMenu
        tools={controls ? <>{projectControls}{controls}</> : null}
        user={dataState.user}
        activePage={activePage}
        theme={theme}
        onToggleTheme={onToggleTheme}
        onOpenPage={onOpenPage}
        onSettings={onSettings}
        onOpenHelp={function () { setHelpOpen(true); }}
        t={t}
      />
    );
  }
  // The key keeps terminal data and subscriptions alive when the dock moves
  // between the first and last positions in the actions row.
  var runtimeDock = (
    <WorkbenchTopbarRuntimeDock
      key="runtime-dock"
      renderCompact={compact ? renderAvatarMenu : null}
      activeProject={activeProject}
      activePage={activePage}
      candidates={candidates}
      onOpenPage={onOpenPage}
      onSettings={onSettings}
      onKeyDown={handleTopbarItemKeyDown}
      t={t}
    />
  );

  return (
    <div ref={topbarRef} className="workbench-topbar">
      <WorkbenchWindowControls t={t} />
      <div className="workbench-brand">
        <div className="workbench-traffic-space"></div>
        {!compact && projectControls}
        {compact && projectPanel}
      </div>
      <nav className="workbench-session-tabs workbench-island-nav" aria-label={t("workbench.recentSessions", "Recent sessions")}>
        <WorkbenchTopbarIsland
          compact={compact}
          candidates={candidates}
          selectedTabKey={selectedTabKey}
          resources={resources}
          notifications={notifications}
          onReloadNotifications={onReloadNotifications}
          onOpenNotification={onOpenNotification}
          onStopSession={onStopSession}
          onSettings={onSettings}
          browserManager={{
            available: !!(window.cyrene && window.cyrene.browser && typeof window.cyrene.browser.getManagerState === "function"),
            active: !!(browserManagerPages.length || browserManagerDownloads.length),
            previewPages: browserManagerPreviewPages,
            pageCount: browserManagerState.pageCount || 0,
            downloadCount: browserManagerState.downloadCount || 0,
            menuOpen: !!(browserManagerMenu && !browserManagerMenu.closing),
            anchorRef: browserManagerRef,
            onToggle: function (event) {
              if (browserManagerMenu && !browserManagerMenu.closing) closeBrowserManagerMenu();
              else openBrowserManagerMenu(event);
            },
          }}
          resourceDropActive={resourceDropActive}
          overflowOpen={!!overflowMenu}
          activityClock={activityClock}
          renderKindIcon={function (item) { return <WorkbenchTabKindIcon item={item} />; }}
          t={t}
          onOpenTabCenter={function (event) {
            closeProjectMenuAnimated();
            if (overflowMenu) closeOverflowMenu();
            else openOverflowMenu(event);
          }}
          onOpenSessionMenu={handleOpenSessionMenu}
          onSchedulePreview={scheduleSessionPreview}
          onClosePreview={closeSessionPreview}
          onStartTabDrag={startTopbarTabDrag}
          onFinishTabDrag={finishTopbarTabDrag}
          onOpenPinnedResource={onOpenPinnedResource}
          onUnpinResource={onUnpinResource}
          onOpenResourceMenu={function (event, resource) {
            var handled = openTopbarPinnedMenu(event, resource, {
              t: t,
              closeMenus: function () { closeSessionMenu(); closeOverflowMenu(); },
              onOpenPinnedResource: onOpenPinnedResource,
              onUnpinResource: onUnpinResource,
            });
            if (!handled) openResourceMenu(event, resource);
          }}
          onCopyResourceReference={copyResourceReference}
          onSearch={onSearch}
          showExpandChatSide={activePage !== "cyrene" && showExpandChatSide}
          onExpandChatSide={function () { window.dispatchEvent(new CustomEvent("workbench:show-chat-side")); }}
          onKeyDown={handleTopbarItemKeyDown}
          onDropResourceToItem={handleIslandResourceDrop}
          shelfDragHandlers={shelfDragHandlers}
        />
      </nav>
      <div className="workbench-top-actions">
        {!compact && runtimeDock}
        <WorkbenchTopbarVoiceIsland duplexAvailable={duplexAvailable} t={t} />
        <WorkbenchHelpCenter
          onNewProject={onNewProject}
          onOpenPage={onOpenPage}
          onSettings={onSettings}
          controlledOpen={helpOpen}
          onControlledClose={function () { setHelpOpen(false); }}
          hideTrigger={true}
        />
        {compact ? runtimeDock : renderAvatarMenu(null)}
      </div>
      {sessionMenuPortal}
      {overflowMenuPortal}
      {resourceMenuPortal}
      {browserManagerMenuPortal}
      {hoverPreviewPortal}
      <WorkbenchTopbarContextHost
        topbarRef={topbarRef}
        activePage={activePage}
        onOpenPage={onOpenPage}
        onSettings={onSettings}
        t={t}
      />
    </div>
  );
}

function WorkbenchNotificationCenter({ notifications, onReload, onOpenNotification, onSettings }) {
  var { t } = workbenchServices.i18n().use();
  var model = workbenchServices.model();
  var [open, setOpen] = useWorkbenchState(false);
  var [tab, setTab] = useWorkbenchState("all");
  var [busy, setBusy] = useWorkbenchState(false);
  var rootRef = useWorkbenchRef(null);
  var items = notifications && Array.isArray(notifications.items) ? notifications.items : [];
  var unreadCount = notifications && notifications.unreadCount ? notifications.unreadCount : 0;
  var counts = notifications && notifications.counts ? notifications.counts : { all: 0, mention: 0, comment: 0, system: 0 };

  useWorkbenchEffect(function () {
    if (!open) return undefined;
    function handlePointer(event) {
      if (rootRef.current && !rootRef.current.contains(event.target)) setOpen(false);
    }
    function handleKey(event) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", handlePointer);
    document.addEventListener("keydown", handleKey);
    return function () {
      document.removeEventListener("mousedown", handlePointer);
      document.removeEventListener("keydown", handleKey);
    };
  }, [open]);

  // A WebContentsView is a native sibling of the renderer, so it otherwise
  // paints over this popover regardless of its CSS z-index.
  useWorkbenchEffect(function () {
    if (!open) return undefined;
    wbSetBrowserOverlayObscured(1);
    return function () { wbSetBrowserOverlayObscured(-1); };
  }, [open]);

  useWorkbenchEffect(function () {
    if (!open) return;
    onReload && onReload(tab, 80);
  }, [open, tab]);

  function markRead(ids, markAll) {
    setBusy(true);
    return model.markNotificationsRead(ids, markAll).then(function (payload) {
      if (onReload) onReload(tab, 80);
      return payload;
    }).finally(function () {
      setBusy(false);
    });
  }

  function openNotification(item) {
    if (!item) return;
    if (!item.read) markRead([item.id], false);
    if (onOpenNotification && onOpenNotification(item)) setOpen(false);
  }

  return (
    <div className={"workbench-notif-anchor" + (open ? " open" : "")} ref={rootRef}>
      <button type="button" data-tour="topbar_notifications" className={"workbench-icon-btn workbench-notif-btn" + (open ? " active" : "")} title={t("notifications.title")} onClick={function () { setOpen(!open); }}>
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M18 8a6 6 0 1 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/></svg>
        {unreadCount > 0 ? <span className="workbench-notif-badge">{unreadCount > 99 ? "99+" : unreadCount}</span> : null}
      </button>
      {open ? (
        <div className="workbench-notif-popover">
          <div className="workbench-notif-head">
            <b>{t("notifications.title")}</b>
            <button type="button" className="workbench-notif-markread" disabled={busy || !unreadCount} onClick={function () { markRead([], true); }}>{t("notifications.markAllRead")}</button>
          </div>
          <div className="workbench-notif-tabs">
            {[
              { id: "all", label: t("notifications.tab.all") },
              { id: "mention", label: t("notifications.tab.mention") },
              { id: "comment", label: t("notifications.tab.comment") },
              { id: "system", label: t("notifications.tab.system") },
            ].map(function (item) {
              return (
                <button key={item.id} type="button" className={"workbench-notif-tab" + (tab === item.id ? " active" : "")} onClick={function () { setTab(item.id); }}>
                  <span>{item.label}</span>
                </button>
              );
            })}
            <button type="button" className="workbench-notif-settings" onClick={onSettings} title={t("notifications.settings")}>
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2Z"/><circle cx="12" cy="12" r="3"/></svg>
            </button>
          </div>
          <div className="workbench-notif-list">
            {!items.length ? <div className="workbench-notif-empty">{t("notifications.empty")}</div> : items.map(function (item) {
              return <WorkbenchNotificationItem key={item.id} item={item} onOpen={function () { openNotification(item); }} />;
            })}
          </div>
        </div>
      ) : null}
    </div>
  );
}

function WorkbenchNotificationItem({ item, onOpen }) {
  var { t } = workbenchServices.i18n().use();
  var target = wbNotificationNavigationTarget(item);
  var isUpdate = item && item.meta && item.meta.category === "app_update";
  var isHookApproval = item && item.meta && item.meta.category === "hook_approval";
  var canNavigate = !!target || !!isUpdate || !!isHookApproval || String(item && item.source || "") === "updater";
  var tab = String(item && item.tab || "system");
  var iconClass = "system";
  var icon = null;
  if (tab === "mention") {
    iconClass = "mention";
    icon = <svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="4.5"/><path d="M16.5 12v1a2.5 2.5 0 0 0 5 0V12a9.5 9.5 0 1 0-3 6.9"/></svg>;
  } else if (tab === "comment") {
    iconClass = "comment";
    icon = <svg viewBox="0 0 24 24" width="19" height="19" fill="currentColor"><path d="M12 2.5 13.7 9 20 10.7 13.7 12.4 12 19l-1.7-6.6L4 10.7 10.3 9Z"/></svg>;
  } else {
    var src = String(item && item.source || "");
    if (src.indexOf("knowledge") === 0) {
      iconClass = "upload";
      icon = <svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M12 16V6"/><path d="m8.5 9.5 3.5-3.5 3.5 3.5"/><path d="M20 16.5a4 4 0 0 1-4 4H8a4 4 0 1 1 .9-7.9A5 5 0 0 1 18 10a4 4 0 0 1 2 6.5Z"/></svg>;
    } else if (src.indexOf("schedule") === 0 || src.indexOf("scheduled") === 0) {
      iconClass = "schedule";
      icon = <svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 9.5h17M8 3v4M16 3v4"/></svg>;
    } else {
      iconClass = "system";
      icon = <svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2Z"/><circle cx="12" cy="12" r="3"/></svg>;
    }
  }
  return (
    <button
      type="button"
      className={"workbench-notif-item" + (item.read ? "" : " unread") + (canNavigate ? " navigable" : "")}
      onClick={onOpen}
      aria-label={canNavigate ? t("notifications.open", { title: item.title }) : item.title}
    >
      <span className={"workbench-notif-item-icon " + iconClass}>{icon}</span>
      <span className="workbench-notif-item-main">
        <span className="workbench-notif-item-top">
          <b>{item.title}</b>
          <time>{workbenchServices.model().formatRelativeTime(item.createdAt)}</time>
        </span>
        {item.body ? <span className="workbench-notif-item-body">{item.body}</span> : null}
        <span className="workbench-notif-item-footer">
          <span className="workbench-notif-item-meta">{item.linkLabel || item.sourceLabel || item.projectName || t("notifications.title")}</span>
          {canNavigate ? (
            <span className="workbench-notif-item-jump" aria-hidden="true">
              {t("notifications.view")}
              <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="m6 3 5 5-5 5"/></svg>
            </span>
          ) : null}
        </span>
      </span>
    </button>
  );
}


export { WorkbenchTopbar }
