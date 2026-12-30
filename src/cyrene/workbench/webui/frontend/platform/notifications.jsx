// Unified frontend notification service: SSE toast + desktop delivery bridge,
// interactive notification action dispatch, dismissal, and dynamic categories.

import { workbenchServices } from "../shared/runtime/services.jsx"
import { pluginLocalizedField } from "./plugins.jsx"

function mapSeverityToToastType(severity) {
  var sev = String(severity || "info").toLowerCase();
  if (sev === "urgent" || sev === "error") return "error";
  if (sev === "warning") return "warning";
  if (sev === "success") return "success";
  return "info";
}

function desktopNotificationsEnabled() {
  try { return localStorage.getItem("cyrene-desktop-notifications") === "1"; }
  catch (error) { return false; }
}

function showDesktopNotificationIfHidden(item) {
  if (typeof document === "undefined" || !document.hidden) return;
  if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
  if (!desktopNotificationsEnabled()) return;
  var delivery = item && item.delivery && typeof item.delivery === "object" ? item.delivery : {};
  if (!delivery.desktop) return;
  try {
    var n = new Notification(String(item.title || "Cyrene"), {
      body: String(item.body || ""),
      tag: String(item.dedupeKey || item.id || ""),
    });
    n.onclick = function () {
      try { window.focus(); } catch (error) {}
      if (item.target) {
        try { workbenchServices.navigation().navigate(item.target); } catch (error) {}
      }
      n.close();
    };
  } catch (error) {}
}

function invokeNotificationAction(notificationId, action, options) {
  var opts = options || {};
  var kind = String(action && action.kind || "rpc");
  if (kind === "dismiss") {
    return dismissNotification(notificationId).then(function () {
      if (typeof opts.onAfter === "function") opts.onAfter();
      return { ok: true, kind: "dismiss" };
    });
  }
  if (kind === "navigate") {
    if (action.target) {
      try { workbenchServices.navigation().navigate(action.target); } catch (error) {}
    }
    if (action.dismissOnClick !== false && notificationId) {
      try { workbenchServices.model().markNotificationsRead([notificationId], false); } catch (error) {}
    }
    if (typeof opts.onAfter === "function") opts.onAfter();
    return Promise.resolve({ ok: true, kind: "navigate", target: action.target });
  }
  var api = workbenchServices.api();
  return api.json(
    "/api/workbench/notifications/" + encodeURIComponent(String(notificationId || ""))
      + "/actions/" + encodeURIComponent(String(action && action.id || "")),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project_id: String(opts.projectId || "") }),
      toast: false,
    }
  ).then(function (result) {
    if (result && result.target) {
      try { workbenchServices.navigation().navigate(result.target); } catch (error) {}
    }
    if (typeof opts.onAfter === "function") opts.onAfter();
    return result;
  });
}

function dismissNotification(notificationId) {
  return workbenchServices.api().json(
    "/api/workbench/notifications/" + encodeURIComponent(String(notificationId || "")) + "/dismiss",
    { method: "POST", toast: false }
  );
}

function sendPluginNotification(packId, payload) {
  return workbenchServices.api().json(
    "/api/plugins/packs/" + encodeURIComponent(String(packId || "")) + "/notify",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
      toast: false,
    }
  );
}

function listNotificationCategories(t) {
  var builtIn = [
    { id: "all", label: t("notifications.tab.all"), builtin: true, order: 0 },
    { id: "mention", label: t("notifications.tab.mention"), builtin: true, order: 1 },
    { id: "comment", label: t("notifications.tab.comment"), builtin: true, order: 2 },
    { id: "system", label: t("notifications.tab.system"), builtin: true, order: 3 },
  ];
  var extra = [];
  try {
    var snap = workbenchServices.plugins().snapshot();
    extra = Array.isArray(snap && snap.notificationCategories) ? snap.notificationCategories : [];
  } catch (error) {}
  var mapped = extra.slice().sort(function (a, b) {
    return Number(a.order || 100) - Number(b.order || 100);
  }).map(function (cat) {
    return {
      id: String(cat.id || ""),
      label: pluginLocalizedField(cat, "title") || String(cat.title || cat.id || ""),
      iconName: String(cat.icon_name || "bell"),
      iconAsset: String(cat.icon_asset || ""),
      packId: String(cat.pack_id || ""),
      tone: String(cat.tone || "accent"),
      builtin: false,
    };
  }).filter(function (cat) { return Boolean(cat.id); });
  return builtIn.concat(mapped);
}

function resolveToastDuration(severity) {
  if (severity === "urgent") return 9000;
  if (severity === "error") return 6500;
  return 4200;
}

function buildNotificationToastActions(item) {
  if (!Array.isArray(item.actions)) return [];
  return item.actions.slice(0, 3).map(function (act) {
    return {
      id: act.id,
      label: pluginLocalizedField(act, "label") || act.label || act.id,
      tone: act.tone || "default",
      onClick: function () { return invokeNotificationAction(item.id, act); },
    };
  });
}

function triggerNotificationSound(item, event) {
  var delivery = item && item.delivery && typeof item.delivery === "object" ? item.delivery : {};
  var sound = String(delivery.sound || (item && item.sound) || (event && event.sound) || "").trim();
  if (!sound) return;
  try {
    workbenchServices.audio().playNotificationSound(sound, String((item && item.packId) || ""));
  } catch (error) {}
}

function handleToastEvent(event) {
  var item = event && typeof event.notification === "object" && event.notification ? event.notification : event;
  if (!item || !item.title) return;
  showDesktopNotificationIfHidden(item);
  triggerNotificationSound(item, event);
  var feedback;
  try { feedback = workbenchServices.feedback(); } catch (error) { return; }
  if (!feedback || typeof feedback.showToast !== "function") return;
  var message = item.body ? (item.title + " — " + item.body) : item.title;
  var toastKey = "notif:" + (item.dedupeKey || item.id || "");
  feedback.showToast(message, mapSeverityToToastType(item.severity), {
    key: toastKey,
    title: item.title,
    body: item.body || "",
    progress: item.progress,
    actions: buildNotificationToastActions(item),
    notification: item,
    duration: resolveToastDuration(item.severity),
  });
}

var NotificationService = (function () {
  var started = false;
  var unsubscribe = null;

  function startBridge() {
    if (started) return;
    started = true;
    try {
      unsubscribe = workbenchServices.events().subscribe(function (event) {
        if (event && event.type === "notification_toast") handleToastEvent(event);
      });
    } catch (error) {
      started = false;
    }
  }

  function stopBridge() {
    if (typeof unsubscribe === "function") unsubscribe();
    unsubscribe = null;
    started = false;
  }

  return {
    startBridge: startBridge,
    stopBridge: stopBridge,
    invokeAction: invokeNotificationAction,
    dismiss: dismissNotification,
    sendFromPlugin: sendPluginNotification,
    listCategories: listNotificationCategories,
    mapSeverityToToastType: mapSeverityToToastType,
  };
})();

if (typeof window !== "undefined" && window.CyreneUI) {
  window.CyreneUI.notifications = window.CyreneUI.register("notifications", NotificationService);
}

export {
  NotificationService,
  dismissNotification,
  invokeNotificationAction,
  listNotificationCategories,
  mapSeverityToToastType,
  sendPluginNotification,
}
