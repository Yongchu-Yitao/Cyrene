import { workbenchFullPageConfig } from "./support.jsx"
import { wbRecentSessionTabs, wbSessionActivitySnapshot } from "../session/activity.jsx"

var { useEffect } = React;

function wbProjectAssistantTasks(snapshot, t) {
  if (!snapshot || !Array.isArray(snapshot.sessions)) return [];
  var assistantId = String(snapshot.assistant_id || "");
  var scopeId = String(snapshot.scope && snapshot.scope.id || "__personal_assistant__");
  var scopeName = String(snapshot.scope && snapshot.scope.name || "Cyrene");
  var chatsById = {};
  (Array.isArray(snapshot.chats) ? snapshot.chats : []).forEach(function (chat) {
    if (chat && chat.id) chatsById[String(chat.id)] = chat;
  });
  return snapshot.sessions.filter(function (task) {
    if (!task || !task.session_id) return false;
    var id = String(task.session_id);
    if (assistantId && id === assistantId) return false;
    return !(task.presentation && task.presentation.archived);
  }).map(function (task) {
    var id = String(task.session_id);
    var chat = chatsById[id] || {};
    var pres = task.presentation || {};
    var title = String(pres.title || task.title || chat.title || t("chat.newChat", "New chat"));
    var updatedAt = String(chat.updatedAt || task.updated_at || task.created_at || chat.createdAt || "");
    var source = Object.assign({
      id: id,
      title: title,
      updatedAt: updatedAt,
      createdAt: String(chat.createdAt || task.created_at || ""),
      status: task.status || chat.status || "idle",
      runStatus: task.run_status || chat.runStatus || task.status || "",
      pendingQuestion: task.pending_question || chat.pendingQuestion || null,
      kind: "assistant-task",
    }, chat, { title: title, updatedAt: updatedAt });
    return {
      id: id,
      kind: "chat",
      isAssistantTask: true,
      title: title,
      projectId: scopeId,
      projectName: scopeName,
      updatedAt: updatedAt,
      source: source,
    };
  });
}

function workbenchSessionTabsPresentation(
  store,
  recentChatsByProject,
  sessionKeys,
  chatRuntimes,
  sessionActivityLive,
  dataState,
  activeSessionKey,
  t,
  workspaceTabState,
  assistantSnapshot
) {
  var workspaceItems = workspaceTabState && Array.isArray(workspaceTabState.items)
    ? workspaceTabState.items : [];
  var assistantTasks = wbProjectAssistantTasks(assistantSnapshot, t);
  var workspaceKeys = workspaceItems.map(function (item) {
    return String(item.kind || "") + ":" + String(item.id || "");
  });
  var candidates = wbRecentSessionTabs(
    store.projects,
    recentChatsByProject,
    workspaceKeys.concat(sessionKeys.recent.filter(function (key) {
      return workspaceKeys.indexOf(String(key || "")) < 0;
    })),
    sessionKeys.pinned,
    sessionKeys.hidden,
    1000,
    workspaceItems.concat(assistantTasks)
  ).map(function (item) {
    var runtime = item.kind === "chat" ? chatRuntimes[item.id] : null;
    var browserByChat = dataState.browserByChat || {};
    var browserState = browserByChat[item.id] || (
      dataState.browser && String(dataState.browser.sessionId || dataState.browser.chatId || "") === item.id
        ? dataState.browser
        : null
    );
    return Object.assign({}, item, {
      activity: wbSessionActivitySnapshot(item, runtime, sessionActivityLive[item.id], browserState),
    });
  });
  var browserOwners = [];
  (Array.isArray(store.projects) ? store.projects : []).forEach(function (project) {
    var projectId = String(project && project.id || "");
    var chats = recentChatsByProject && Array.isArray(recentChatsByProject[projectId])
      ? recentChatsByProject[projectId]
      : [];
    chats.forEach(function (chat) {
      if (!chat || !chat.id) return;
      browserOwners.push({
        id: String(chat.id), kind: "chat",
        title: String(chat.title || t("workbench.page.chat", "Conversation")),
        projectId: projectId, projectName: String(project.name || ""),
      });
    });
  });
  return {
    candidates: candidates,
    browserOwners: browserOwners,
    activeTabKey: String(workspaceTabState && workspaceTabState.activeKey || activeSessionKey || ""),
  };
}

function wbResolveActiveKeys(isChat, isCyrene, activeChatId, assistantContext, sessionsTabKey) {
  var taskId = assistantContext && assistantContext.activeTaskId && assistantContext.activeTaskId !== assistantContext.sessionId
    ? String(assistantContext.activeTaskId)
    : "";
  var activeSessionKey = isChat && activeChatId ? "chat:" + activeChatId : (isCyrene && taskId ? "chat:" + taskId : "");
  var activeTabKey = isChat ? sessionsTabKey : (isCyrene && taskId ? "chat:" + taskId : "");
  return { activeSessionKey: activeSessionKey, activeTabKey: activeTabKey };
}

function wbResolveActiveDestination(fullPage, flags) {
  if (flags.isSettings) return null;
  if (flags.isPluginPage) return fullPage;
  if (flags.isSchedule) return "schedule";
  if (flags.isKnowledge) return "knowledge";
  if (flags.isMemory) return "memory";
  if (flags.isCyrene) return "cyrene";
  return "work";
}

function useIdlePageUnmount(pageKey, isActive, mountedPages, setMountedPages, delayMs) {
  var isMounted = Boolean(mountedPages && mountedPages[pageKey]);
  useEffect(function () {
    if (isActive || !isMounted) return undefined;
    var timer = setTimeout(function () {
      if (typeof document !== "undefined" && document.querySelector('.wb-settings-editor-dialog, [role="dialog"]')) return;
      setMountedPages(function (previous) {
        if (!previous[pageKey]) return previous;
        var next = Object.assign({}, previous);
        delete next[pageKey];
        return next;
      });
    }, delayMs);
    return function () { clearTimeout(timer); };
  }, [pageKey, isActive, isMounted, setMountedPages, delayMs]);
}

function useWorkbenchModulePresentation(
  fullPage,
  setFullPage,
  mountedPages,
  setMountedPages,
  store,
  activeChatId,
  recentChatsByProject,
  sessionKeys,
  chatRuntimes,
  sessionActivityLive,
  dataState,
  t,
  enabledModules,
  workspaceTabState,
  assistantContext
) {
  var knowledgeEnabled = !Array.isArray(enabledModules)
    || enabledModules.indexOf("knowledge") >= 0;
  var scheduleEnabled = !Array.isArray(enabledModules)
    || enabledModules.indexOf("schedule") >= 0;
  var memoryEnabled = !Array.isArray(enabledModules)
    || enabledModules.indexOf("memory") >= 0;
  var boardEnabled = !Array.isArray(enabledModules)
    || enabledModules.indexOf("work") >= 0;
  var isKnowledge = knowledgeEnabled && fullPage === "knowledge";
  var isSchedule = scheduleEnabled && fullPage === "schedule";
  var isMemory = memoryEnabled && fullPage === "memory";
  var isChat = fullPage === "chat";
  var isCyrene = fullPage === "cyrene";
  var isSettings = fullPage === "settings";
  var isPluginPage = typeof fullPage === "string" && fullPage.indexOf("plugin:") === 0;
  var isBoard = boardEnabled && !fullPage;
  var isModulePage = isKnowledge || isSchedule || isMemory || isChat || isBoard || isSettings || isCyrene || isPluginPage;
  var fullPageConfig = fullPage && !isModulePage ? workbenchFullPageConfig(fullPage, setFullPage, store) : null;

  useEffect(function () {
    if (!isModulePage || !fullPage) return;
    setMountedPages(function (previous) {
      if (previous[fullPage]) return previous;
      return Object.assign({}, previous, { [fullPage]: true });
    });
  }, [fullPage, isModulePage]);
  useIdlePageUnmount("settings", isSettings, mountedPages, setMountedPages, 60000);
  useIdlePageUnmount("knowledge", isKnowledge, mountedPages, setMountedPages, 120000);
  useIdlePageUnmount("memory", isMemory, mountedPages, setMountedPages, 120000);
  useIdlePageUnmount("schedule", isSchedule, mountedPages, setMountedPages, 120000);

  var activeDestination = wbResolveActiveDestination(fullPage, {
    isSettings: isSettings, isPluginPage: isPluginPage, isSchedule: isSchedule,
    isKnowledge: isKnowledge, isMemory: isMemory, isCyrene: isCyrene,
  });
  var initialKeys = wbResolveActiveKeys(isChat, isCyrene, activeChatId, assistantContext, "");
  var sessions = workbenchSessionTabsPresentation(
    store, recentChatsByProject, sessionKeys, chatRuntimes,
    sessionActivityLive, dataState, initialKeys.activeSessionKey, t, workspaceTabState,
    assistantContext && assistantContext.snapshot
  );
  var keys = wbResolveActiveKeys(isChat, isCyrene, activeChatId, assistantContext, sessions.activeTabKey);
  return {
    isKnowledge: isKnowledge,
    isSchedule: isSchedule,
    isMemory: isMemory,
    isChat: isChat,
    isCyrene: isCyrene,
    isSettings: isSettings,
    isPluginPage: isPluginPage,
    isBoard: isBoard,
    isModulePage: isModulePage,
    fullPageConfig: fullPageConfig,
    showChatPage: isChat || mountedPages.chat,
    showCyrenePage: isCyrene || mountedPages.cyrene,
    showKnowledgePage: knowledgeEnabled && (isKnowledge || mountedPages.knowledge),
    showSchedulePage: scheduleEnabled && (isSchedule || mountedPages.schedule),
    showMemoryPage: memoryEnabled && (isMemory || mountedPages.memory),
    showSettingsPage: isSettings || mountedPages.settings,
    activeDestination: activeDestination,
    activeSessionKey: keys.activeSessionKey,
    activeTabKey: keys.activeTabKey,
    sessionTabCandidates: sessions.candidates,
    browserOwnerSessions: sessions.browserOwners,
    recentSessionTabs: sessions.candidates,
    overflowSessionTabs: [],
  };
}

export { useWorkbenchModulePresentation }
