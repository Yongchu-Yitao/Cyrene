// Runtime ESM <PluginSlot> host with Safe Mode, ErrorBoundary isolation,
// and automatic lifecycle disposal when packs are disabled or reloaded.

import { workbenchServices } from "../shared/runtime/services.jsx"
import { PluginFrontendService } from "./plugins.jsx"
import { createPluginSdk } from "./plugin-sdk.jsx"

var { useEffect: useSlotEffect, useRef: useSlotRef, useState: useSlotState } = React;
var SAFE_MODE_STORAGE_KEY = "cyrene-plugin-safe-mode";

function clampText(value, limit) {
  var text = String(value || "").trim();
  if (text.length > limit) return text.slice(0, limit - 1) + "…";
  return text;
}

function serializeSlotError(err, phase) {
  if (!err) return null;
  if (typeof err === "string") {
    return { phase: phase || "unknown", name: "Error", message: clampText(err, 400), stack: "" };
  }
  return {
    phase: phase || "unknown",
    name: clampText(err.name || "Error", 120),
    message: clampText(err.message || String(err), 400),
    stack: clampText(err.stack || "", 1200),
  };
}

function roundCoord(value) {
  var num = Number(value);
  if (!Number.isFinite(num)) return 0;
  return Math.round(num * 10) / 10;
}

function rectToObj(r) {
  if (!r) return null;
  return {
    x: roundCoord(r.left),
    y: roundCoord(r.top),
    width: roundCoord(r.width),
    height: roundCoord(r.height),
    top: roundCoord(r.top),
    left: roundCoord(r.left),
    right: roundCoord(r.right),
    bottom: roundCoord(r.bottom),
  };
}

function isFullViewportPointerNoneWrapper(rect, cs) {
  if (typeof window === "undefined" || !rect || !cs) return false;
  return (
    cs.position === "fixed"
    && cs.pointerEvents === "none"
    && rect.width >= window.innerWidth - 4
    && rect.height >= window.innerHeight - 4
  );
}

function slotStyle(el) {
  return typeof window === "undefined" ? null : window.getComputedStyle?.(el);
}

function styleHidden(cs) {
  return cs && (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) === 0);
}

function visibleBounds(el) {
  var rect = el.getBoundingClientRect?.();
  var cs = slotStyle(el);
  if (!rect || rect.width <= 0 || rect.height <= 0 || styleHidden(cs)) return null;
  return isFullViewportPointerNoneWrapper(rect, cs) ? null : rect;
}

function computeVisualRect(elements) {
  var boxes = [];
  for (var root of elements) {
    if (styleHidden(slotStyle(root))) continue;
    boxes.push(visibleBounds(root));
    var children = root.querySelectorAll?.("*") || [];
    for (var i = 0; i < Math.min(24, children.length); i++) boxes.push(visibleBounds(children[i]));
  }
  boxes = boxes.filter(Boolean);
  if (!boxes.length) return null;
  var left = Math.min(...boxes.map(r => r.left));
  var top = Math.min(...boxes.map(r => r.top));
  var right = Math.max(...boxes.map(r => r.right));
  var bottom = Math.max(...boxes.map(r => r.bottom));
  return rectToObj({ left, top, right, bottom, width: right - left, height: bottom - top });
}

function measureSlotAnchor(rootEl, slotName, visualRect) {
  if (!rootEl) return null;
  if (slotName === "chat.composer.above" || slotName === "chat.composer.toolbar") {
    var composer = typeof rootEl.closest === "function" ? rootEl.closest(".wbc-composer") : null;
    var box = composer && typeof composer.querySelector === "function"
      ? composer.querySelector(".wbc-composer-box")
      : null;
    if (box && typeof box.getBoundingClientRect === "function") {
      var anchorRect = rectToObj(box.getBoundingClientRect());
      return {
        selector: ".wbc-composer-box",
        rect: anchorRect,
        gap_bottom_to_anchor_top: visualRect ? roundCoord(anchorRect.top - visualRect.bottom) : null,
      };
    }
  }
  if (slotName === "shell.overlay" && typeof window !== "undefined") {
    return {
      selector: "viewport",
      width: Number(window.innerWidth || 0),
      height: Number(window.innerHeight || 0),
    };
  }
  return null;
}

function slotStyleSummary(cs) {
  if (!cs) return null;
  var keys = ["position", "zIndex", "overflow", "pointerEvents", "opacity", "display", "animationName"];
  return Object.fromEntries(keys.map(key => [key, cs[key] || ""]));
}

function measureMountedInstance(inst) {
  var startNode = inst.startRef.current;
  var endNode = inst.endRef.current;
  if (!startNode || !endNode) return null;
  var elements = [];
  for (var node = startNode.nextElementSibling; node && node !== endNode; node = node.nextElementSibling) {
    elements.push(node);
  }
  if (!elements.length) return { rendered_elements: 0, visible: false, rect: null, visual_rect: null };
  var rootEl = elements[0];
  var visualRect = computeVisualRect(elements);
  var out = {
    rendered_elements: elements.length,
    tag: String(rootEl.tagName || "").toLowerCase(),
    class_name: clampText(typeof rootEl.className === "string" ? rootEl.className : "", 120),
    visible: Boolean(visualRect),
    rect: rectToObj(rootEl.getBoundingClientRect?.()),
    visual_rect: visualRect,
    style: slotStyleSummary(slotStyle(rootEl)),
  };
  var anchor = measureSlotAnchor(rootEl, inst.slotName, visualRect);
  if (anchor) out.anchor = anchor;
  return out;
}

// Keep failure and recovery reports in order even on a slow connection.
var pendingReports = new Map();
function defaultDiagnosticReporter(packId, payload) {
  var path = "/api/plugins/packs/" + encodeURIComponent(packId) + "/slot-diagnostics";
  var key = packId + "::" + payload.entry;
  var previous = pendingReports.get(key) || Promise.resolve();
  var pending = previous.then(() => workbenchServices.api().json(path, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload), toast: false,
  })).catch(() => {}).finally(() => {
    if (pendingReports.get(key) === pending) pendingReports.delete(key);
  });
  pendingReports.set(key, pending);
}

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

function resolveRuntimeModuleUrl(url) {
  var raw = String(url || "").trim();
  if (!raw) return "";
  if (/^(?:https?:|data:|blob:|\/)/i.test(raw)) return raw;
  if (typeof window !== "undefined" && window.location && window.location.href) {
    try { return new URL(raw, window.location.href).href; } catch (error) {}
  }
  return raw;
}

function runtimeDynamicImport(url) {
  // Keep the specifier non-literal so esbuild leaves it as a runtime URL load.
  // A plain native import() needs no eval and therefore stays inside the SPA
  // shell's `script-src 'self'` CSP (new Function() would be blocked silently).
  var specifier = resolveRuntimeModuleUrl(url);
  return import(specifier);
}

function buildEsmModuleUrl(contrib, attempt) {
  var parts = contrib.entry.replace(/\\/g, "/").split("/").filter(Boolean);
  // A versioned directory also invalidates relative static imports.
  var base = contrib.revision ? "/esm-v/" + encodeURIComponent(contrib.revision) + "/" : "/esm/";
  return "/api/plugins/packs/" + encodeURIComponent(contrib.pack_id) + base
    + parts.map(encodeURIComponent).join("/") + "?v=" + attempt;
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

function listEntriesForSlot(slotName) {
  if (isSafeModeActive()) return [];
  var snap = PluginFrontendService.snapshot();
  var all = Array.isArray(snap && snap.workbenchUiSlots) ? snap.workbenchUiSlots : [];
  return all.filter(function (item) {
    return item && item.trusted === true && Array.isArray(item.slots) && item.slots.indexOf(slotName) >= 0;
  }).sort(function (a, b) { return Number(a.order || 100) - Number(b.order || 100); });
}

function slotKey(item) {
  return item.pack_id + "::" + item.entry;
}

function slotProblem(contrib, slot, record, safeMode) {
  if (safeMode) return { status: "safe_mode" };
  if (!contrib.trusted) return { status: "untrusted" };
  if (!record) return { status: "not_loaded" };
  if (record.status === "error") return { status: "load_error", error: record.error };
  if (record.status === "loading") return { status: "loading" };
  if (record.errors.has(slot)) return { status: "render_error", error: record.errors.get(slot) };
  if (typeof record.slots[slot] !== "function") {
    return { status: "missing_slot_export", error: {
      phase: "register", name: "MissingSlotExport",
      message: "register(sdk).slots did not export a component for slot: " + slot, stack: "",
    } };
  }
  return { status: "ready" };
}

function inspectRegistry(packId, getRecord, mounted) {
  var safeMode = isSafeModeActive();
  var results = [];
  for (var item of PluginFrontendService.snapshot().workbenchUiSlots || []) {
    if (packId && item.pack_id !== packId) continue;
    var record = getRecord(item);
    for (var slot of item.slots) {
      var state = slotProblem(item, slot, record, safeMode);
      var instances = Array.from(mounted)
        .filter(inst => inst.packId === item.pack_id && inst.entry === item.entry && inst.slotName === slot)
        .map(measureMountedInstance).filter(Boolean);
      results.push({
        id: item.id, pack_id: item.pack_id, entry: item.entry, slot, trusted: item.trusted === true,
        revision: item.revision || "", status: state.status, error: state.error || null,
        url: record?.url || "", exported_slots: Object.keys(record?.slots || {}),
        mounted_count: instances.length, instances,
      });
    }
  }
  return { ok: true, safe_mode: safeMode, slots: results };
}

function createSlotDiagnostics(cache, report) {
  function post(record, slot, status, error = null) {
    try {
      report(record.packId, {
        entry: record.entry, revision: record.revision, slot, status, error,
        url: record.url, exported_slots: Object.keys(record.slots), safe_mode: isSafeModeActive(),
      });
    } catch (e) {}
  }

  function registered(item, record) {
    // A fresh module supersedes all errors, including slot-specific reports
    // left behind by another page load or a disable/enable cycle.
    post(record, "", "ready");
    for (var slot of item.slots) {
      var state = slotProblem(item, slot, record, false);
      if (state.error) post(record, slot, state.status, state.error);
    }
  }

  function recordRenderError(packId, entry, slot, err) {
    var record = cache.get(packId + "::" + entry);
    if (!record) return;
    var error = serializeSlotError(err, "render");
    if (record.errors.get(slot)?.message === error?.message && record.errors.has(slot)) return;
    record.errors.set(slot, error);
    post(record, slot, "render_error", error);
  }

  function clearRenderError(packId, entry, slot) {
    var record = cache.get(packId + "::" + entry);
    if (record?.errors.delete(slot)) post(record, slot, "ready");
  }

  return { registered, recordRenderError, clearRenderError,
    failed: record => post(record, "", "load_error", record.error) };
}

async function importSlot(item, record, cache, load, diagnostics, emit) {
  var key = slotKey(item);
  try {
    var mod = await load(record.url);
    if (cache.get(key) !== record) return record;
    hydrateSlotRecord(mod, item.pack_id, record);
    diagnostics.registered(item, record);
  } catch (err) {
    if (cache.get(key) !== record) return record;
    console.error("Cyrene PluginSlot load failed [" + key + "]:", err);
    record.status = "error";
    record.error = serializeSlotError(err, "load");
    diagnostics.failed(record);
    if (item.slots.includes("shell.overlay")) notifyOverlaySlotError(item, record);
  }
  emit();
  return record;
}

function createPluginSlotRegistry(importer, options) {
  var load = importer || runtimeDynamicImport;
  var cache = new Map();
  var diagnostics = createSlotDiagnostics(cache, options?.reportDiagnostic || defaultDiagnosticReporter);
  var mounted = new Set();
  var listeners = new Set();
  var attempt = 1;
  var subscribed = false;

  function emit() {
    listeners.forEach(fn => { try { fn(); } catch (e) {} });
  }

  function removeWhere(matches) {
    var changed = false;
    for (var [key, record] of cache) {
      if (!matches(record, key)) continue;
      cache.delete(key);
      disposeSlotRecord(record);
      changed = true;
    }
    if (changed) { attempt++; emit(); }
  }

  function reconcileWithRegistry(snap) {
    var active = new Map();
    for (var item of snap?.workbenchUiSlots || []) {
      if (item.trusted) active.set(slotKey(item), item.revision || "");
    }
    removeWhere((record, key) => active.get(key) !== record.revision);
  }

  function getRecord(item) {
    var rec = cache.get(slotKey(item));
    return rec && rec.revision === (item.revision || "") ? rec : null;
  }

  function loadSlotContribution(item) {
    var key = slotKey(item);
    var existing = getRecord(item);
    if (existing) return existing.promise;
    if (cache.has(key)) removeWhere((_, k) => k === key);
    var record = {
      packId: item.pack_id, entry: item.entry, revision: item.revision || "",
      url: buildEsmModuleUrl(item, attempt), status: "loading", slots: {}, errors: new Map(),
    };
    cache.set(key, record);
    record.promise = importSlot(item, record, cache, load, diagnostics, emit);
    return record.promise;
  }

  function subscribe(fn) {
    if (!subscribed) {
      subscribed = true;
      PluginFrontendService.subscribe(snap => { reconcileWithRegistry(snap); emit(); });
    }
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  return {
    listEntriesForSlot, loadSlotContribution, getRecord, reconcileWithRegistry, subscribe,
    retrySlotContribution(item) {
      removeWhere((_, key) => key === slotKey(item));
      return loadSlotContribution(item);
    },
    recordRenderError: diagnostics.recordRenderError,
    clearRenderError: diagnostics.clearRenderError,
    registerMountedInstance: inst => mounted.add(inst),
    unregisterMountedInstance: inst => mounted.delete(inst),
    inspectSlots: packId => inspectRegistry(packId, getRecord, mounted),
    disposePackSlots: packId => removeWhere(record => record.packId === packId),
  };
}

var PluginSlotRegistry = createPluginSlotRegistry();

function readSlotErrorLabels() {
  try {
    var i18n = workbenchServices.i18n();
    return {
      label: i18n.t("plugins.slot.error", null, "A custom plugin component failed to display"),
      retryLabel: i18n.t("plugins.slot.retry", null, "Retry"),
    };
  } catch (e) {
    return { label: "A custom plugin component failed to display", retryLabel: "Retry" };
  }
}

function notifyOverlaySlotError(entry, rec) {
  if (!rec || rec.notified) return;
  rec.notified = true;
  try {
    var labels = readSlotErrorLabels();
    workbenchServices.feedback().showToast(labels.label + " (" + String(entry.pack_id || "") + ")", "error");
  } catch (e) {}
}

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
    if (typeof this.props.onRenderError === "function") {
      try { this.props.onRenderError(error); } catch (e) {}
    }
  }
  render() {
    if (this.state.hasError) {
      var retry = () => {
        if (typeof this.props.onRetry === "function") {
          try { this.props.onRetry(); } catch (e) {}
        }
        this.setState({ hasError: false, message: "" });
      };
      var labels = readSlotErrorLabels();
      return (
        <div className="wb-plugin-slot-error" role="alert">
          <span>{labels.label}</span>
          <button type="button" className="wb-btn ghost" onClick={retry}>{labels.retryLabel}</button>
        </div>
      );
    }
    return this.props.children;
  }
}

function PluginSlotInstance({ entry, slotName, slotKey, Comp, context }) {
  var startRef = useSlotRef(null);
  var endRef = useSlotRef(null);

  useSlotEffect(function () {
    var inst = {
      packId: entry.pack_id,
      entry: entry.entry,
      slotName: slotName,
      startRef: startRef,
      endRef: endRef,
    };
    PluginSlotRegistry.registerMountedInstance(inst);
    return function () {
      PluginSlotRegistry.unregisterMountedInstance(inst);
    };
  }, [entry.pack_id, entry.entry, slotName]);

  return (
    <>
      <span
        ref={startRef}
        hidden
        aria-hidden="true"
        data-cyrene-slot-anchor="start"
        data-pack-id={entry.pack_id}
        data-slot-name={slotName}
      />
      <PluginSlotErrorBoundary
        slotId={slotKey}
        onRenderError={function (err) {
          PluginSlotRegistry.recordRenderError(entry.pack_id, entry.entry, slotName, err);
        }}
        onRetry={function () {
          PluginSlotRegistry.clearRenderError(entry.pack_id, entry.entry, slotName);
        }}
      >
        <Comp context={context || {}} slotName={slotName} />
      </PluginSlotErrorBoundary>
      <span ref={endRef} hidden aria-hidden="true" data-cyrene-slot-anchor="end" />
    </>
  );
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
  var entryKey = entries.map(function (e) { return slotKey(e) + ":" + (e.revision || ""); }).join("|");

  useSlotEffect(function () {
    if (safeMode || !entries.length) return;
    entries.forEach(function (entry) { PluginSlotRegistry.loadSlotContribution(entry); });
  }, [safeMode, entryKey, tick]);

  if (safeMode || !entries.length) return fallback || null;

  var rendered = entries.map(function (entry) {
    var rec = PluginSlotRegistry.getRecord(entry);
    if (!rec) return null;
    if (rec.status === "error") {
      if (name === "shell.overlay") return null;
      var labels = readSlotErrorLabels();
      return (
        <div key={entry.id + ":" + name + ":err"} className="wb-plugin-slot-error" role="alert">
          <span>{labels.label}</span>
          <button type="button" className="wb-btn ghost" onClick={function () { PluginSlotRegistry.retrySlotContribution(entry); }}>{labels.retryLabel}</button>
        </div>
      );
    }
    if (rec.status !== "ready") return null;
    var Comp = rec.slots[name];
    if (typeof Comp !== "function") return null;
    var key = entry.id + ":" + name + ":" + rec.url;
    return (
      <PluginSlotInstance
        key={key}
        entry={entry}
        slotName={name}
        slotKey={key}
        Comp={Comp}
        context={context}
      />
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
      <span>{t("plugins.safeMode.banner", "Plugin Safe Mode is active. Custom plugin UI components are paused.")}</span>
      <button type="button" className="wb-btn ghost" onClick={function () { setSafeModeActive(false); }}>
        {t("plugins.safeMode.exit", "Exit Safe Mode")}
      </button>
    </div>
  );
}

function matchesExpectedSlots(packId, expected) {
  var actual = PluginFrontendService.snapshot().workbenchUiSlots.filter(item => item.pack_id === packId);
  return actual.length === expected.length && expected.every(target => actual.some(item =>
    item.id === target.id && item.entry === target.entry && item.revision === target.revision && item.trusted === target.trusted
    && JSON.stringify(item.slots) === JSON.stringify(target.slots)));
}

async function inspectLiveSlots(packId, expected) {
  if (!expected?.length) return PluginSlotRegistry.inspectSlots(packId);
  // A registry event may be racing an earlier refresh, which the service coalesces.
  for (var i = 0; i < 2 && !matchesExpectedSlots(packId, expected); i++) {
    await PluginFrontendService.refresh();
  }
  if (!matchesExpectedSlots(packId, expected)) return { ok: false, error: "slot_revision_mismatch" };
  // Only mounted hosts initiate imports. Hidden pages can legitimately stay not_loaded.
  var started = Date.now();
  do {
    await new Promise(resolve => setTimeout(resolve, 20));
    if (!matchesExpectedSlots(packId, expected)) return { ok: false, error: "slot_revision_mismatch" };
    var snapshot = PluginSlotRegistry.inspectSlots(packId);
    var awaitingMount = snapshot.slots.some(s => s.status === "not_loaded" || (s.status === "ready" && !s.mounted_count));
    if (awaitingMount && Date.now() - started < 150) continue;
    if (!snapshot.slots.some(s => s.status === "loading")) break;
  } while (Date.now() - started < 900);
  return snapshot;
}

var PluginSlotsService = {
  PluginSlot: PluginSlot,
  PluginSlotErrorBoundary: PluginSlotErrorBoundary,
  PluginSafeModeBanner: PluginSafeModeBanner,
  hasEntriesForSlot: function (name) { return PluginSlotRegistry.listEntriesForSlot(name).length > 0; },
  inspectSlots: inspectLiveSlots,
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
  resolveRuntimeModuleUrl,
  runtimeDynamicImport,
  setSafeModeActive,
}
