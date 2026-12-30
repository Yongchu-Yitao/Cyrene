import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbNotificationNavigationTarget } from "../session/activity.jsx"

function wbNormalizeNavigationPayload(payload) {
  if (!payload || !payload.type) return null;
  if (payload.type !== "conversation") return payload;
  return {
    ...payload, type: "chat",
    chatId: payload.chatId || payload.sessionId || payload.id,
  };
}

function wbOpenExternalTarget(url) {
  var href = String(url || "").trim();
  if (!/^https?:\/\//i.test(href)) return false;
  if (window.cyrene && typeof window.cyrene.openExternal === "function") {
    window.cyrene.openExternal(href);
  } else {
    window.open(href, "_blank", "noopener,noreferrer");
  }
  return true;
}

function wbDispatchPluginSettings(context, payload) {
  var tabId = String(payload.tab || payload.tabId || "");
  if (!tabId && payload.packId && payload.pageId) {
    tabId = "plugin:" + payload.packId + "/" + payload.pageId;
  }
  context.setSettingsTab(tabId);
  context.setSettingsScrollTo(payload.scrollTo ? String(payload.scrollTo) : null);
  context.setFullPage("settings");
  return true;
}

function wbDispatchPluginPage(context, payload) {
  var rawPage = String(payload.pageId || "");
  if (!rawPage) return false;
  var pageKey = rawPage.indexOf("plugin:") === 0
    ? rawPage
    : (payload.packId ? "plugin:" + payload.packId + "/" + rawPage : "");
  if (!pageKey) return false;
  context.setFullPage(pageKey);
  return true;
}

function wbBuildPluginViewDockDetail(packId, viewId, payload) {
  return {
    type: "open-plugin",
    targetPage: "chat",
    tool: {
      pack_id: packId,
      id: viewId,
      view: viewId,
      title: payload.title || viewId,
      state: payload.state == null ? null : payload.state,
      instance_id: payload.instanceId || payload.instance_id || "default",
    },
    openOptions: { replaceWorkspace: false, restore: false, side: "right", ownerScope: "chat" },
  };
}

function wbDispatchPluginView(context, payload) {
  var packId = String(payload.packId || payload.pack_id || "");
  var viewId = String(payload.viewId || payload.view_id || "");
  if (!packId || !viewId) return false;
  if (payload.mode === "modal") {
    window.dispatchEvent(new CustomEvent("cyrene:open-plugin-view-modal", { detail: payload }));
    return true;
  }
  var project = payload.projectId
    ? context.store.projects.find(function (item) { return item.id === payload.projectId; })
    : context.store.activeProject;
  if (project && project.id !== context.store.activeProjectId) context.getSelectProject()(project.id);
  context.setFullPage("chat");
  var detail = wbBuildPluginViewDockDetail(packId, viewId, payload);
  var evt = new CustomEvent("workbench:runtime-dock-action", { detail: detail, cancelable: true });
  window.dispatchEvent(evt);
  if (!evt.defaultPrevented) window.__cyrenePendingRuntimeAction = detail;
  return true;
}

function wbDispatchPluginTarget(context, payload) {
  var type = payload.type;
  if (type === "external_url") return wbOpenExternalTarget(payload.url);
  if (type === "settings" || type === "plugin_settings") return wbDispatchPluginSettings(context, payload);
  if (type === "plugin_page") return wbDispatchPluginPage(context, payload);
  if (type === "plugin_view") return wbDispatchPluginView(context, payload);
  return false;
}

function wbNavigateFromSearch(context, requestedPayload) {
  var payload = wbNormalizeNavigationPayload(requestedPayload);
  if (!payload) return;
  if (wbDispatchPluginTarget(context, payload)) return;
  var type = payload.type;
  var projectId = payload.projectId;
  var project = projectId
    ? context.store.projects.find(function (item) { return item.id === projectId; })
    : context.store.activeProject;
  if (!project) return;
  var pageMap = { chat: "chat", knowledge: "knowledge", memory: "memory", schedule: "schedule" };
  var moduleMap = { chat: "work", knowledge: "knowledge", memory: "memory", schedule: "schedule" };
  if (type === "project" && project) {
    context.getSelectProject()(project.id);
    context.setFullPage(null);
  } else {
    if (project && project.id !== context.store.activeProjectId) context.getSelectProject()(project.id);
    if (pageMap[type] && (
      !Array.isArray(context.enabledModules)
      || context.enabledModules.indexOf(moduleMap[type]) >= 0
    )) context.setFullPage(pageMap[type]);
  }
  var navigation = workbenchServices.navigation();
  navigation.setPending(payload);
  try { window.dispatchEvent(new CustomEvent("cyrene:workbench-navigate", { detail: payload })); } catch (error) {}
  setTimeout(function () { navigation.clearPending(payload); }, 5000);
}

function wbNavigateFromNotification(context, navigateFromSearch, item) {
  var meta = item && item.meta && typeof item.meta === "object" ? item.meta : {};
  if (meta.category === "app_update" || String(item && item.source || "") === "updater") {
    context.setSettingsTab("about");
    context.setSettingsScrollTo(null);
    context.setFullPage("settings");
    return true;
  }
  var target = wbNotificationNavigationTarget(item);
  if (!target) return false;
  navigateFromSearch(target);
  return true;
}

function createWorkbenchShellNavigation(context) {
  function navigateFromSearch(payload) { return wbNavigateFromSearch(context, payload); }
  function navigateFromNotification(item) {
    return wbNavigateFromNotification(context, navigateFromSearch, item);
  }
  return { navigateFromSearch, navigateFromNotification };
}

export { createWorkbenchShellNavigation }
