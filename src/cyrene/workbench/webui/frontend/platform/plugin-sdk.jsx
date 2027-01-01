// Frozen, pack-scoped CyrenePluginSDK v1 passed to trusted elevated ESM UI slots.
// Exposes shared host React singletons, UI primitives, read-only context, and
// imperative commands — never internal React state setters.

import { AnchoredPopoverPortal, useAnchoredPopover, useBrowserOverlayGuard } from "../shared/overlay/anchored-popover.jsx"
import { WorkbenchIcon, resolvePackAssetUrl } from "../shared/icons/icon-registry.jsx"
import { isAllowedPluginEventTopic } from "../shared/iframe/sandbox-bridge.jsx"
import { workbenchServices } from "../shared/runtime/services.jsx"
import { attachComposerChip, focusComposer, getComposerDraft, insertComposerText, setComposerDraft } from "./composer-bridge.mjs"
import { PluginFrontendService, PluginView } from "./plugins.jsx"

function createScopedEventsApi(cleanupFns) {
  return Object.freeze({
    subscribe: function (listener) {
      if (typeof listener !== "function") return function () {};
      var unsub = workbenchServices.events().subscribe(function (ev) {
        if (ev && isAllowedPluginEventTopic(ev.type)) listener(ev);
      });
      cleanupFns.push(unsub);
      return unsub;
    },
  });
}

function createScopedThemeApi(cleanupFns) {
  return Object.freeze({
    getSnapshot: function () { return workbenchServices.theme().getSnapshot(); },
    subscribe: function (listener) {
      var unsub = workbenchServices.theme().subscribe(listener);
      cleanupFns.push(unsub);
      return unsub;
    },
  });
}

function createScopedNotificationsApi(packId) {
  return Object.freeze({
    send: function (payload) {
      return workbenchServices.notifications().sendFromPlugin(packId, Object.assign({}, payload || {}, { action: "send" }));
    },
    update: function (id, patch) {
      return workbenchServices.notifications().sendFromPlugin(packId, Object.assign({}, patch || {}, { action: "update", id: id }));
    },
    dismiss: function (id) {
      return workbenchServices.notifications().sendFromPlugin(packId, { action: "dismiss", id: id });
    },
  });
}

function createScopedFeedbackApi() {
  return Object.freeze({
    toast: function (message, type, options) {
      return workbenchServices.feedback().showToast(String(message || ""), String(type || "info"), options || {});
    },
    confirm: function (options) {
      return workbenchServices.feedback().confirmModal(options || {});
    },
  });
}

function createScopedI18nApi() {
  return Object.freeze({
    t: function (key, params, fallback) {
      try { return workbenchServices.i18n().t(key, params || null, fallback); }
      catch (error) { return fallback || key; }
    },
    getLang: function () {
      return String((typeof document !== "undefined" && document.documentElement.lang) || "en");
    },
  });
}

function createScopedStorageApi(packId) {
  var prefix = "cyrene-plugin:" + String(packId || "") + ":";
  return Object.freeze({
    get: function (key, fallback) {
      try {
        var raw = localStorage.getItem(prefix + String(key || ""));
        return raw !== null ? JSON.parse(raw) : fallback;
      } catch (error) {
        return fallback;
      }
    },
    set: function (key, value) {
      try {
        if (value === undefined) localStorage.removeItem(prefix + String(key || ""));
        else localStorage.setItem(prefix + String(key || ""), JSON.stringify(value));
      } catch (error) {}
    },
    remove: function (key) {
      try { localStorage.removeItem(prefix + String(key || "")); } catch (error) {}
    },
  });
}

function createScopedAssetsApi(packId) {
  return Object.freeze({
    url: function (relativePath) {
      return resolvePackAssetUrl(packId, relativePath);
    },
  });
}

function createScopedAudioApi(packId, cleanupFns) {
  cleanupFns.push(function () {
    try { workbenchServices.audio().stop(packId); } catch (e) {}
  });
  return Object.freeze({
    playCue: function (preset, options) {
      return workbenchServices.audio().playCue(preset || "chime", Object.assign({}, options || {}, { packId: packId }));
    },
    playAsset: function (relativePath, options) {
      return workbenchServices.audio().playAsset(packId, relativePath, options || {});
    },
    speak: function (text, options) {
      return workbenchServices.audio().speak(text, Object.assign({}, options || {}, { packId: packId }));
    },
    stop: function () {
      return workbenchServices.audio().stop(packId);
    },
    listCues: function () {
      return workbenchServices.audio().listCues();
    },
  });
}

function createScopedComposerApi() {
  return Object.freeze({
    getDraft: function () { return getComposerDraft(); },
    setDraft: function (text) { return setComposerDraft(text); },
    insertText: function (text) { return insertComposerText(text); },
    attachChip: function (chip) { return attachComposerChip(chip); },
    focus: function () { return focusComposer(); },
  });
}

function createPluginSdk(packId) {
  var pid = String(packId || "");
  var cleanups = [];
  var sdk = Object.freeze({
    sdkVersion: 1,
    packId: pid,
    React: React,
    ReactDOM: typeof ReactDOM !== "undefined" ? ReactDOM : null,
    ui: Object.freeze({
      Icon: WorkbenchIcon,
      PluginView: PluginView,
      AnchoredPopoverPortal: AnchoredPopoverPortal,
      useAnchoredPopover: useAnchoredPopover,
      useBrowserOverlayGuard: useBrowserOverlayGuard,
    }),
    assets: createScopedAssetsApi(pid),
    audio: createScopedAudioApi(pid, cleanups),
    composer: createScopedComposerApi(),
    storage: createScopedStorageApi(pid),
    rpc: Object.freeze({
      call: function (method, args, projectId) {
        return PluginFrontendService.call(pid, method, args, projectId || "");
      },
    }),
    notifications: createScopedNotificationsApi(pid),
    feedback: createScopedFeedbackApi(),
    nav: Object.freeze({
      open: function (target) { return workbenchServices.navigation().navigate(target || {}); },
    }),
    events: createScopedEventsApi(cleanups),
    theme: createScopedThemeApi(cleanups),
    i18n: createScopedI18nApi(),
    getContext: function () {
      var activePage = "";
      try { activePage = localStorage.getItem("wb-active-page") || "chat"; } catch (e) {}
      return Object.freeze({
        activePage: activePage,
        theme: typeof document !== "undefined" && document.documentElement.dataset.theme === "light" ? "light" : "dark",
        language: String((typeof document !== "undefined" && document.documentElement.lang) || "en"),
      });
    },
  });
  return {
    sdk: sdk,
    dispose: function () {
      cleanups.splice(0).forEach(function (fn) { try { fn(); } catch (e) {} });
    },
  };
}

export { createPluginSdk }
