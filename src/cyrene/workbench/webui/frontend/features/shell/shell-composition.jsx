import { PersonalAssistantPage } from "./assistant-page.jsx"
import { WorkbenchPluginPage } from "./plugin-page.jsx"
import { WorkbenchPluginViewModal } from "../../platform/plugins.jsx"
import { PluginSafeModeBanner, PluginSlot } from "../../platform/plugin-slots.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"
import { WorkbenchTopbar } from "./topbar.jsx"
import { ConversationBoard } from "../chat/conversation-board.jsx"
import { wbDeliverResourceToChat } from "../session/activity.jsx"
import { loadSessionTabBrowserPreview, loadSessionTabResources } from "../session/resources.jsx"
import { wbErrorText } from "../../shared/errors.jsx"

var WorkbenchStableSurface = React.memo(
  function WorkbenchStableSurface({ active, enterMotion, children }) {
    return (
      <div
        className={"workbench-stable-surface"
          + (active ? " is-active" : " is-hidden")
          + (enterMotion ? " has-page-enter-motion" : "")}
        style={{ display: active ? "contents" : "none" }}
      >
        {children}
      </div>
    );
  },
  function keepHiddenSurfaceStable(prev, next) {
    return !prev.active && !next.active;
  }
);

function wbOpenPinnedConversation(context, resource) {
  var pinnedChatId = resource.conversationId || resource.ownerSessionId;
  var pinnedCandidate = context.sessions.candidates.find(function (item) {
    return item.kind === "chat" && String(item.id || "") === String(pinnedChatId || "");
  });
  if (pinnedCandidate && pinnedCandidate.isAssistantTask && context.assistant && context.assistant.openTask) {
    context.assistant.openTask(pinnedChatId);
    return;
  }
  context.navigation.navigate({
    type: "chat", projectId: resource.ownerProjectId,
    chatId: resource.conversationId || resource.ownerSessionId,
  });
}

function wbOpenPinnedResource(context, resource, latestBrowserPage) {
  if (!resource) return;
  var navigation = context.navigation;
  var sessions = context.sessions;
  if (resource.kind === "conversation") {
    wbOpenPinnedConversation(context, resource);
    return;
  }
  if (resource.kind === "snippet") {
    var target = navigation.fullPage === "chat" && sessions.activeChatId
      ? sessions.activeChatId : resource.ownerSessionId;
    if (target) wbDeliverResourceToChat(target, resource);
    return;
  }
  if (!resource.ownerSessionId) return;
  var owner = sessions.candidates.find(function (item) {
    return item.kind === "chat" && String(item.id || "") === String(resource.ownerSessionId || "");
  });
  if (resource.kind === "browser" && resource.tabId) {
    var page = { sessionId: resource.ownerSessionId, tabId: resource.tabId };
    latestBrowserPage.current = page;
    var browserBridge = window.cyrene && window.cyrene.browser;
    if (browserBridge && typeof browserBridge.activateTab === "function") {
      browserBridge.activateTab(page).catch(function () {});
    }
    if (!owner) return wbOpenBrowserPage(context, page, null, latestBrowserPage);
  }
  if (!owner) return;
  sessions.openResource(owner, resource.kind === "file"
    ? { type: "file", file: resource.file && Object.keys(resource.file).length ? resource.file : resource }
    : { type: "browser" });
}

function wbOpenTopbarSession(context, item) {
  if (!item) return;
  if (item.kind === "chat") {
    context.sessions.rememberOpened("chat", item.id, context.sessions.candidates
      .filter(function (candidate) { return candidate && candidate.kind === "chat"; })
      .map(function (candidate) { return "chat:" + String(candidate.id || ""); }));
    if (item.isAssistantTask && context.assistant && context.assistant.openTask) {
      context.assistant.openTask(item.id);
      return;
    }
  }
  context.sessions.requestWorkspaceTab(item, "open");
}

export async function wbOpenBrowserPage(context, page, owner, latest) {
  latest.current = page;
  var target = owner || context.sessions.browserOwners.find(function (item) {
    return String(item.id || "") === String(page && page.sessionId || "");
  });
  if (!target) {
    // Assistant tasks have a virtual project and do not appear in browserOwners.
    try {
      var assistant = await workbenchServices.api().json("/api/workbench/assistant", { toast: false });
      if (latest.current !== page) return;
      if (assistant.assistant_id === page.sessionId || assistant.sessions.some(task => task.session_id === page.sessionId)) {
        context.assistant.openBrowser(page.sessionId, page.tabId);
      }
    } catch (error) {
      if (latest.current === page) workbenchServices.feedback().showToast(wbErrorText(error), "error");
    }
    return;
  }
  context.sessions.rememberOpened("chat", target.id, context.sessions.candidates
    .filter(function (candidate) { return candidate && candidate.kind === "chat"; })
    .map(function (candidate) { return "chat:" + String(candidate.id || ""); }));
  context.navigation.navigate({ type: "chat", projectId: target.projectId, chatId: target.id });
}

function wbStopTopbarSession(context, item) {
  if (!item || item.kind !== "chat" || !context.chat.runtimeEngine) return Promise.resolve(null);
  return context.chat.runtimeEngine.interrupt(item.id, context.chat.module.Model).catch(function (error) {
    workbenchServices.feedback().showToast(wbErrorText(error), "error");
    return null;
  });
}

function WorkbenchShellTopbar({ context }) {
  var latestBrowserPage = React.useRef(null);
  var appearance = context.appearance;
  var navigation = context.navigation;
  var sessions = context.sessions;
  var dialogs = context.dialogs;
  return <WorkbenchTopbar
    compact={navigation.compact}
    projects={context.store.projects}
    activeProject={context.store.activeProject}
    activePage={navigation.fullPage}
    activeChatId={sessions.activeChatId}
    activeTabKey={sessions.activeTabKey}
    sessionCandidates={sessions.candidates}
    recentSessions={sessions.recent}
    overflowSessions={sessions.overflow}
    browserOwners={sessions.browserOwners}
    pinnedResources={context.resources.pinned}
    keyboardEnabled={!dialogs.searchOpen && !dialogs.newProjectOpen && !dialogs.editProject && !dialogs.editMemoryProject}
    onPinResource={context.resources.pin}
    onUnpinResource={context.resources.unpin}
    onOpenPinnedResource={function (resource) { wbOpenPinnedResource(context, resource, latestBrowserPage); }}
    onTogglePinnedSession={sessions.togglePinned}
    onReorderPinnedSession={sessions.reorderPinned}
    onMovePinnedSession={sessions.movePinned}
    onRemoveSessionTab={function (item) {
      if (item && item.kind !== "chat") {
        sessions.togglePinned(item, false);
        sessions.requestWorkspaceTab(item, "close");
        return;
      }
      sessions.removeTab(item);
    }}
    onLoadSessionResources={loadSessionTabResources}
    onLoadSessionBrowserPreview={loadSessionTabBrowserPreview}
    onOpenSessionResource={sessions.openResource}
    onOpenSession={function (item) { wbOpenTopbarSession(context, item); }}
    onOpenBrowserPage={function (page, owner) { wbOpenBrowserPage(context, page, owner, latestBrowserPage); }}
    onStopSession={function (item) { return wbStopTopbarSession(context, item); }}
    notifications={context.resources.notifications}
    onReloadNotifications={context.resources.reloadNotifications}
    onOpenNotification={navigation.navigateNotification}
    onSearch={function () { dialogs.setSearchOpen(true); }}
    onSettings={navigation.openSettings}
    onNewProject={context.actions.createProject}
    onSelectProject={context.actions.selectProject}
    onEditProject={dialogs.setEditProject}
    onEditMemory={dialogs.setEditMemoryProject}
    onDeleteProject={context.actions.deleteProject}
    onOpenPage={navigation.openPage}
    theme={appearance.theme}
    actualTheme={appearance.actualTheme}
    onToggleTheme={appearance.onToggleTheme}
  />;
}

function WorkbenchChatModuleSurface({ context }) {
  var presentation = context.presentation;
  var sessions = context.sessions;
  var project = context.store.activeProject;
  var sharedWorkspace = presentation.isBoard ? (
    <ConversationBoard
      project={project}
      chats={project && context.projectRail.recentChatsByProject[project.id] || []}
      loading={context.board.loading}
      error={context.board.error}
      onOpenChat={context.board.openChat}
      onCreateChat={context.actions.createChat}
    />
  ) : null;
  return presentation.showChatPage || presentation.isBoard ? (
    <WorkbenchStableSurface active={presentation.isChat || presentation.isBoard}>
      {React.createElement(workbenchServices.chat().Page || function () { return <div className="workbench-empty">{context.t("workbench.chatLoading")}</div>; }, {
        active: presentation.isChat,
        project: context.store.activeProject,
        workspaceContent: sharedWorkspace,
        onActivateWorkspace: function () { context.navigation.openPage("chat"); },
        newChatRequestId: context.chat.newChatRequestId,
        onActiveChatIdChange: sessions.setActiveChatId,
        onChatsChange: sessions.updateRecentChats,
        onWorkspaceTabsChange: sessions.updateWorkspaceTabs,
        workspaceTabRequest: sessions.workspaceTabRequest,
        onWorkspaceTabRequestHandled: sessions.completeWorkspaceTabRequest,
        pinnedSessions: sessions.pinnedView,
        navCollapsed: context.navigation.railCollapsed,
        onToggleNavCollapsed: context.navigation.toggleSidebar,
        collapseControl: presentation.isChat || presentation.isBoard ? context.navigation.renderCollapseControl() : null,
        moduleDock: presentation.isChat || presentation.isBoard ? context.navigation.renderDockSlot() : null,
      })}
    </WorkbenchStableSurface>
  ) : null;
}

function WorkbenchSecondaryModuleSurfaces({ context }) {
  var p = context.presentation;
  var navigation = context.navigation;
  var appearance = context.appearance;
  var project = context.store.activeProject;
  function fallback(key) { return function () { return <div className="workbench-empty">{context.t(key)}</div>; }; }
  return <>
    {p.showKnowledgePage && <WorkbenchStableSurface active={p.isKnowledge} enterMotion={true}>
      {React.createElement(workbenchServices.library().Page || fallback("workbench.knowledgeLoading"), {
        active: p.isKnowledge, project: project, onBack: navigation.closePage,
        onNavigate: navigation.navigate, sidebarCollapsed: navigation.railCollapsed,
        collapseControl: p.isKnowledge ? navigation.renderCollapseControl() : null,
        moduleDock: p.isKnowledge ? navigation.renderDockSlot() : null,
      })}
    </WorkbenchStableSurface>}
    {p.showSchedulePage && <WorkbenchStableSurface active={p.isSchedule} enterMotion={true}>
      {React.createElement(workbenchServices.schedule().Page || fallback("workbench.scheduleLoading"), {
        active: p.isSchedule, project: project, onBack: navigation.closePage,
        sidebarCollapsed: navigation.railCollapsed,
        collapseControl: p.isSchedule ? navigation.renderCollapseControl() : null,
        moduleDock: p.isSchedule ? navigation.renderDockSlot() : null,
      })}
    </WorkbenchStableSurface>}
    {p.showMemoryPage && <WorkbenchStableSurface active={p.isMemory} enterMotion={true}>
      {React.createElement(workbenchServices.memory().Page || fallback("workbench.memoryLoading"), {
        active: p.isMemory, project: project, onBack: navigation.closePage,
        onEditProjectMemory: context.dialogs.editActiveProjectMemory,
        sidebarCollapsed: navigation.railCollapsed,
        collapseControl: p.isMemory ? navigation.renderCollapseControl() : null,
        moduleDock: p.isMemory ? navigation.renderDockSlot() : null,
      })}
    </WorkbenchStableSurface>}
    {p.showSettingsPage && <WorkbenchStableSurface active={p.isSettings}>
      {React.createElement(workbenchServices.settings().Page, {
        active: p.isSettings, collapsed: navigation.railCollapsed,
        collapseControl: p.isSettings ? navigation.renderCollapseControl() : null,
        moduleDock: p.isSettings ? navigation.renderDockSlot() : null,
        initialTab: context.dialogs.settingsTab, scrollToId: context.dialogs.settingsScrollTo,
        theme: appearance.theme, actualTheme: appearance.actualTheme,
        onToggleTheme: appearance.onToggleTheme, project: project,
      })}
    </WorkbenchStableSurface>}
  </>;
}

function WorkbenchModuleSurfaces({ context }) {
  return <>
    {context.presentation.showCyrenePage && <WorkbenchStableSurface active={context.presentation.isCyrene}>
      <PersonalAssistantPage context={context} active={context.presentation.isCyrene} />
    </WorkbenchStableSurface>}
    <WorkbenchChatModuleSurface context={context} />
    <WorkbenchSecondaryModuleSurfaces context={context} />
    {context.presentation.isPluginPage && <WorkbenchStableSurface active={true} enterMotion={true}>
      <WorkbenchPluginPage pageId={context.navigation.fullPage} project={context.store.activeProject} t={context.t} />
    </WorkbenchStableSurface>}
    <PluginSafeModeBanner t={context.t} />
    <PluginSlot name="shell.overlay" context={{ activePage: context.navigation.fullPage, projectId: context.store.activeProject && context.store.activeProject.id || "" }} />
    <WorkbenchPluginViewModal />
  </>;
}

export { WorkbenchModuleSurfaces, WorkbenchShellTopbar, WorkbenchStableSurface }
