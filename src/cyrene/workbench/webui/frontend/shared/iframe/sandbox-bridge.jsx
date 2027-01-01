// Shared sandboxed iframe Host Bridge (PluginView v2) and modal host.
// Centralizes origin verification, theme CSS token push, auto-height clamping,
// capability-gated host-call dispatch, and whitelisted SSE event forwarding.

import { getComposerDraft } from "../../platform/composer-bridge.mjs"
import { workbenchServices } from "../runtime/services.jsx"
import { useBrowserOverlayGuard } from "../overlay/anchored-popover.jsx"

var { useEffect: useBridgeEffect, useState: useBridgeState } = React;

function isTrustedPluginFrameOrigin(event, frame) {
  if (!frame || event.source !== frame.contentWindow) return false;
  return event.origin === window.location.origin || event.origin === "null";
}

function clampIframeHeight(rawHeight) {
  var h = Number(rawHeight);
  if (!Number.isFinite(h) || h <= 0) return null;
  return Math.max(48, Math.min(4096, Math.ceil(h)));
}

function readHostThemePayload() {
  var theme = document.documentElement.dataset.theme === "light" ? "light" : "dark";
  var tokens = {};
  var pluginThemeId = "";
  try {
    var svc = workbenchServices.theme();
    if (svc && typeof svc.getSnapshot === "function") {
      var snap = svc.getSnapshot();
      tokens = snap.tokens || {};
      pluginThemeId = snap.pluginThemeId || "";
    }
  } catch (error) {}
  return { source: "cyrene-host", type: "theme", theme: theme, pluginThemeId: pluginThemeId, tokens: tokens };
}

function requireCapability(caps, name) {
  if (!Array.isArray(caps) || caps.indexOf(name) < 0) {
    throw new Error("Plugin host capability denied: " + name);
  }
}

function runClipboardCall(method, args) {
  if (method === "clipboard.readText") {
    if (!window.cyrene || typeof window.cyrene.readClipboardText !== "function") {
      throw new Error("Clipboard host unavailable.");
    }
    return Promise.resolve(window.cyrene.readClipboardText()).then(function (v) {
      return String(v || "").slice(0, 1024 * 1024);
    });
  }
  if (!window.cyrene || typeof window.cyrene.writeClipboardText !== "function") {
    throw new Error("Clipboard host unavailable.");
  }
  var text = String(args && args.text || "").slice(0, 1024 * 1024);
  return Promise.resolve(window.cyrene.writeClipboardText(text));
}

function runFeedbackCall(method, args) {
  var fb = workbenchServices.feedback();
  if (method === "feedback.toast") {
    fb.showToast(String(args && args.message || ""), String(args && args.type || "info"), {
      title: args && args.title,
      duration: args && args.duration,
    });
    return Promise.resolve(true);
  }
  if (method === "feedback.confirm") {
    return fb.confirmModal({
      title: String(args && args.title || ""),
      body: String(args && args.body || ""),
      confirmLabel: String(args && args.confirmLabel || ""),
      cancelLabel: String(args && args.cancelLabel || ""),
      danger: Boolean(args && args.danger),
    });
  }
  throw new Error("Unsupported feedback method: " + method);
}

function runNotificationCall(method, args, packId) {
  var action = method.split(".")[1] || "send";
  var payload = Object.assign({}, args || {}, { action: action });
  return workbenchServices.notifications().sendFromPlugin(packId, payload);
}

function runNavigationCall(method, args, packId) {
  var nav = workbenchServices.navigation();
  var a = args && typeof args === "object" ? args : {};
  var map = {
    "nav.openChat": { type: "chat", chatId: a.chatId, projectId: a.projectId },
    "nav.openPage": { type: "plugin_page", packId: a.packId || packId, pageId: a.pageId },
    "nav.openSettings": { type: "plugin_settings", packId: a.packId || packId, tab: a.tab, pageId: a.pageId, scrollTo: a.scrollTo },
    "nav.openView": { type: "plugin_view", packId: a.packId || packId, viewId: a.viewId, mode: a.mode, state: a.state, projectId: a.projectId },
    "nav.openExternal": { type: "external_url", url: a.url },
  };
  var target = map[method];
  if (!target) throw new Error("Unsupported navigation method: " + method);
  return Promise.resolve(nav.navigate(target));
}

function runComposerCall(method, args, ctx) {
  if (method === "composer.getDraft") return Promise.resolve({ text: getComposerDraft(ctx) });
  var kindMap = {
    "composer.insertText": "insert_text",
    "composer.setDraft": "set_draft",
    "composer.attachChip": "attach_chip",
    "composer.focus": "focus",
  };
  var kind = kindMap[method];
  if (!kind) throw new Error("Unsupported composer method: " + method);
  window.dispatchEvent(new CustomEvent("cyrene:composer-draft-command", { detail: { kind: kind, packId: ctx.packId, projectId: ctx.projectId, chatId: ctx.chatId, composerElement: ctx.composerElement, payload: args || {} } }));
  return Promise.resolve(true);
}

function runAudioCall(method, args, packId) {
  var audio = workbenchServices.audio();
  var a = args && typeof args === "object" ? args : {};
  if (method === "audio.playCue") return audio.playCue(a.preset || a.cue || "chime", { volume: a.volume, packId: packId });
  if (method === "audio.playAsset") return audio.playAsset(packId, a.path || a.asset || "", { volume: a.volume });
  if (method === "audio.speak") return audio.speak(a.text || "", { volume: a.volume, packId: packId });
  if (method === "audio.stop") return Promise.resolve(audio.stop(packId));
  if (method === "audio.listCues") return Promise.resolve(audio.listCues());
  throw new Error("Unsupported audio method: " + method);
}

function readWorkbenchContextState(projectId) {
  var lang = String(document.documentElement.lang || "en");
  var theme = document.documentElement.dataset.theme === "light" ? "light" : "dark";
  var activePage = "";
  try { activePage = localStorage.getItem("wb-active-page") || "chat"; } catch (error) {}
  return { projectId: String(projectId || ""), activePage: activePage, language: lang, theme: theme };
}

function dispatchPluginHostCall(method, args, ctx) {
  var caps = ctx.hostCapabilities || [];
  if (method === "clipboard.readText" || method === "clipboard.writeText") {
    requireCapability(caps, "clipboard_text");
    return runClipboardCall(method, args);
  }
  if (method === "theme.getTokens") {
    requireCapability(caps, "theme_tokens");
    return Promise.resolve(readHostThemePayload());
  }
  if (method === "feedback.toast" || method === "feedback.confirm") {
    requireCapability(caps, "ui_feedback");
    return runFeedbackCall(method, args);
  }
  if (method.indexOf("notifications.") === 0) {
    requireCapability(caps, "notifications");
    return runNotificationCall(method, args, ctx.packId);
  }
  if (method.indexOf("nav.") === 0) {
    requireCapability(caps, "navigation");
    return runNavigationCall(method, args, ctx.packId);
  }
  if (method === "context.getWorkbenchState") {
    requireCapability(caps, "context_read");
    return Promise.resolve(readWorkbenchContextState(ctx.projectId));
  }
  if (method.indexOf("composer.") === 0) {
    requireCapability(caps, "composer_draft");
    return runComposerCall(method, args, ctx);
  }
  if (method === "events.subscribe" || method === "events.unsubscribe") {
    requireCapability(caps, "events_subscribe");
    return Promise.resolve(ctx.onEventSubscription ? ctx.onEventSubscription(method, args) : false);
  }
  if (method.indexOf("audio.") === 0) {
    requireCapability(caps, "audio");
    return runAudioCall(method, args, ctx.packId);
  }
  throw new Error("Plugin host method is not supported: " + method);
}

var ALLOWED_IFRAME_EVENT_TYPES = new Set([
  "notification", "notification_changed", "notification_toast",
  "plugin_registry_changed", "plugin_topbar_island_update",
  "settings_changed", "workspace_changes", "workbench_chat_changed",
]);

function isAllowedPluginEventTopic(topic) {
  var name = String(topic || "").trim();
  return ALLOWED_IFRAME_EVENT_TYPES.has(name) || name.indexOf("plugin.") === 0;
}

function PluginViewModalHost({ renderView }) {
  var [modal, setModal] = useBridgeState(null);
  useBrowserOverlayGuard(Boolean(modal));

  useBridgeEffect(function () {
    function onOpen(event) {
      var detail = event && event.detail && typeof event.detail === "object" ? event.detail : null;
      if (detail && detail.packId && detail.viewId) setModal(detail);
    }
    function onKey(event) { if (event.key === "Escape") setModal(null); }
    window.addEventListener("cyrene:open-plugin-view-modal", onOpen);
    document.addEventListener("keydown", onKey);
    return function () {
      window.removeEventListener("cyrene:open-plugin-view-modal", onOpen);
      document.removeEventListener("keydown", onKey);
    };
  }, []);

  if (!modal || typeof ReactDOM === "undefined") return null;
  var title = String(modal.title || modal.viewId || modal.packId);
  return ReactDOM.createPortal((
    <div className="workbench-confirm-scrim wb-plugin-view-modal-scrim" onMouseDown={function (e) { if (e.target === e.currentTarget) setModal(null); }}>
      <div className="wb-plugin-view-modal" role="dialog" aria-modal="true" aria-label={title}>
        <div className="wb-plugin-view-modal-head">
          <b>{title}</b>
          <button type="button" className="wb-btn ghost" onClick={function () { setModal(null); }}>×</button>
        </div>
        <div className="wb-plugin-view-modal-body">
          {renderView(modal)}
        </div>
      </div>
    </div>
  ), document.body);
}

export {
  PluginViewModalHost,
  clampIframeHeight,
  dispatchPluginHostCall,
  isAllowedPluginEventTopic,
  isTrustedPluginFrameOrigin,
  readHostThemePayload,
}
