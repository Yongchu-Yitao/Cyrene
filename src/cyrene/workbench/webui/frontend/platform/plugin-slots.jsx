// Runtime ESM <PluginSlot> host with Safe Mode, ErrorBoundary isolation,
// and automatic lifecycle disposal when packs are disabled or reloaded.

import { workbenchServices } from "../shared/runtime/services.jsx"
import { PluginFrontendService } from "./plugins.jsx"
import { createPluginSdk } from "./plugin-sdk.jsx"

var { useEffect: useSlotEffect, useState: useSlotState } = React;
var SAFE_MODE_STORAGE_KEY = "cyrene-plugin-safe-mode";

function isSafeModeActive() {
  if (typeof window === "undefined") return false;
  try {
    var params = new URLSearchParams(window.location.search || "");
    if (params.get("safe_mode") === "1" || params.get("safe_mode") === "true") return true;
    return localStorage.getItem(SAFE_MODE_STORAGE_KEY) === "1";
  } catch (error) {
    return false;
  }
}

function setSafeModeActive(enabled) {
  try {
    if (enabled) localStorage.setItem(SAFE_MODE_STORAGE_KEY, "1");
    else localStorage.removeItem(SAFE_MODE_STORAGE_KEY);
  } catch (error) {}
  try { window.dispatchEvent(new CustomEvent("cyrene:plugin-safe-mode-changed", { detail: { enabled: Boolean(enabled) } })); }
  catch (error) {}
}

function runtimeDynamicImport(url) {
  // Construct native import() dynamically so esbuild keeps it as a runtime URL load.
  return new Function("u", "return import(u)")(url);
}

function buildEsmModuleUrl(packId, entry, revision) {
  var parts = String(entry || "").replace(/\\/g, "/").split("/").filter(Boolean);
  return "/api/plugins/packs/" + encodeURIComponent(packId) + "/esm/"
    + parts.map(encodeURIComponent).join("/")
    + "?v=" + encodeURIComponent(String(revision || 1));
}

function disposeSlotRecord(record) {
  if (!record) return;
  if (typeof record.userDispose === "function") {
    try { record.userDispose(); } catch (e) {}
  }
  if (typeof record.sdkDispose === "function") {
    try { record.sdkDispose(); } catch (e) {}
  }
}

function hydrateSlotRecord(mod, packId, record) {
  var bundle = createPluginSdk(packId);
  record.sdkDispose = bundle.dispose;
  var registerFn = mod && (typeof mod.register === "function" ? mod.register : (mod.default && typeof mod.default.register === "function" ? mod.default.register : null));
  if (!registerFn) throw new Error("ESM UI slot module must export register(sdk)");
  var reg = registerFn(bundle.sdk) || {};
  record.slots = reg && typeof reg.slots === "object" && reg.slots ? reg.slots : {};
  record.userDispose = typeof reg.dispose === "function" ? reg.dispose : null;
  record.status = "ready";
  return record;
}

function createPluginSlotRegistry(importer) {
  var loadModule = importer || runtimeDynamicImport;
  var moduleCache = new Map();
  var listeners = [];
  var revisionCounter = 1;
  var subscribed = false;

  function emit() {
    listeners.slice().forEach(function (fn) { try { fn(); } catch (e) {} });
  }

  function disposePackSlots(packId) {
    var removed = false;
    Array.from(moduleCache.keys()).forEach(function (key) {
      var rec = moduleCache.get(key);
      if (rec && rec.packId === packId) {
        disposeSlotRecord(rec);
        moduleCache.delete(key);
        removed = true;
      }
    });
    if (removed) emit();
  }

  function reconcileWithRegistry(snap) {
    var activeKeys = new Set();
    var list = Array.isArray(snap && snap.workbenchUiSlots) ? snap.workbenchUiSlots : [];
    list.forEach(function (item) {
      if (item && item.trusted) activeKeys.add(String(item.pack_id) + "::" + String(item.entry));
    });
    var changed = false;
    Array.from(moduleCache.keys()).forEach(function (key) {
      if (!activeKeys.has(key)) {
        disposeSlotRecord(moduleCache.get(key));
        moduleCache.delete(key);
        changed = true;
      }
    });
    if (changed) { revisionCounter += 1; emit(); }
  }

  function ensureSubscribed() {
    if (subscribed) return;
    subscribed = true;
    try {
      PluginFrontendService.subscribe(function (snap) { reconcileWithRegistry(snap); emit(); });
    } catch (error) {}
  }

  function loadSlotContribution(contrib) {
    var key = String(contrib.pack_id) + "::" + String(contrib.entry);
    var existing = moduleCache.get(key);
    if (existing) return existing.promise;
    var url = buildEsmModuleUrl(contrib.pack_id, contrib.entry, revisionCounter);
    var record = { packId: contrib.pack_id, status: "loading", slots: {}, userDispose: null, sdkDispose: null, error: null, promise: null };
    record.promise = Promise.resolve().then(function () { return loadModule(url); }).then(function (mod) {
      hydrateSlotRecord(mod, contrib.pack_id, record);
      emit();
      return record;
    }).catch(function (err) {
      record.status = "error";
      record.error = err;
      emit();
      return record;
    });
    moduleCache.set(key, record);
    return record.promise;
  }

  function listEntriesForSlot(slotName) {
    if (isSafeModeActive()) return [];
    var snap = PluginFrontendService.snapshot();
    var all = Array.isArray(snap && snap.workbenchUiSlots) ? snap.workbenchUiSlots : [];
    return all.filter(function (item) {
      return item && item.trusted === true && Array.isArray(item.slots) && item.slots.indexOf(slotName) >= 0;
    }).sort(function (a, b) { return Number(a.order || 100) - Number(b.order || 100); });
  }

  return {
    listEntriesForSlot: listEntriesForSlot,
    loadSlotContribution: loadSlotContribution,
    getRecord: function (c) { return moduleCache.get(String(c.pack_id) + "::" + String(c.entry)) || null; },
    disposePackSlots: disposePackSlots,
    reconcileWithRegistry: reconcileWithRegistry,
    subscribe: function (fn) {
      ensureSubscribed();
      listeners.push(fn);
      return function () { listeners = listeners.filter(function (item) { return item !== fn; }); };
    },
  };
}

var PluginSlotRegistry = createPluginSlotRegistry();

class PluginSlotErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, message: "" };
  }
  static getDerivedStateFromError(error) {
    return { hasError: true, message: String(error && error.message || error || "") };
  }
  componentDidCatch(error) {
    console.error("Cyrene PluginSlot error [" + String(this.props.slotId || "") + "]:", error);
  }
  render() {
    if (this.state.hasError) {
      var retry = () => { this.setState({ hasError: false, message: "" }); };
      var label = "";
      var retryLabel = "";
      try {
        var i18n = workbenchServices.i18n();
        label = i18n.t("plugins.slot.error", null, "Plugin UI slot failed to render");
        retryLabel = i18n.t("plugins.slot.retry", null, "Retry");
      } catch (e) {
        label = "Plugin UI slot failed to render";
        retryLabel = "Retry";
      }
      return (
        <div className="wb-plugin-slot-error" role="alert">
          <span>{label}</span>
          <button type="button" className="wb-btn ghost" onClick={retry}>{retryLabel}</button>
        </div>
      );
    }
    return this.props.children;
  }
}

function PluginSlot({ name, context, fallback }) {
  var [tick, setTick] = useSlotState(0);
  var [safeMode, setSafeMode] = useSlotState(isSafeModeActive);

  useSlotEffect(function () {
    var unsub = PluginSlotRegistry.subscribe(function () { setTick(function (v) { return (v + 1) % 100000; }); });
    function onSafeMode() { setSafeMode(isSafeModeActive()); }
    window.addEventListener("cyrene:plugin-safe-mode-changed", onSafeMode);
    return function () {
      unsub();
      window.removeEventListener("cyrene:plugin-safe-mode-changed", onSafeMode);
    };
  }, []);

  var entries = safeMode ? [] : PluginSlotRegistry.listEntriesForSlot(name);
  var entryKey = entries.map(function (e) { return e.pack_id + ":" + e.entry; }).join("|");

  useSlotEffect(function () {
    if (safeMode || !entries.length) return;
    entries.forEach(function (entry) { PluginSlotRegistry.loadSlotContribution(entry); });
  }, [safeMode, entryKey, tick]);

  if (safeMode || !entries.length) return fallback || null;

  var rendered = entries.map(function (entry) {
    var rec = PluginSlotRegistry.getRecord(entry);
    if (!rec || rec.status !== "ready") return null;
    var Comp = rec.slots[name];
    if (typeof Comp !== "function") return null;
    var key = entry.id + ":" + name;
    return (
      <PluginSlotErrorBoundary key={key} slotId={key}>
        <Comp context={context || {}} slotName={name} />
      </PluginSlotErrorBoundary>
    );
  }).filter(Boolean);

  return rendered.length ? <>{rendered}</> : (fallback || null);
}

function PluginSafeModeBanner({ t }) {
  var [active, setActive] = useSlotState(isSafeModeActive);
  useSlotEffect(function () {
    function onChange() { setActive(isSafeModeActive()); }
    window.addEventListener("cyrene:plugin-safe-mode-changed", onChange);
    return function () { window.removeEventListener("cyrene:plugin-safe-mode-changed", onChange); };
  }, []);
  if (!active) return null;
  return (
    <div className="wb-plugin-safe-mode-banner" role="status">
      <span>{t("plugins.safeMode.banner", "Plugin UI Safe Mode is active. Elevated UI slots are paused.")}</span>
      <button type="button" className="wb-btn ghost" onClick={function () { setSafeModeActive(false); }}>
        {t("plugins.safeMode.exit", "Exit Safe Mode")}
      </button>
    </div>
  );
}

var PluginSlotsService = {
  PluginSlot: PluginSlot,
  PluginSlotErrorBoundary: PluginSlotErrorBoundary,
  PluginSafeModeBanner: PluginSafeModeBanner,
  hasEntriesForSlot: function (name) { return PluginSlotRegistry.listEntriesForSlot(name).length > 0; },
  isSafeMode: isSafeModeActive,
  setSafeMode: setSafeModeActive,
  createRegistry: createPluginSlotRegistry,
  disposePackSlots: PluginSlotRegistry.disposePackSlots,
};

if (typeof window !== "undefined" && window.CyreneUI) {
  window.CyreneUI.pluginSlots = window.CyreneUI.register("plugin-slots", PluginSlotsService);
}

export {
  PluginSafeModeBanner,
  PluginSlot,
  PluginSlotErrorBoundary,
  PluginSlotsService,
  createPluginSlotRegistry,
  isSafeModeActive,
  setSafeModeActive,
}
