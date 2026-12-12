var DEFAULT_MIN_DWELL_MS = 1600;
var DEFAULT_TOOL_TTL_MS = 45000;

var SENSOR_KINDS = {
  screen: {
    id: "screen",
    color: "#8b5cf6",
    broadcastKey: "liveStatus.screen.broadcast",
    broadcastFallback: "Viewing screen",
    titleKey: "liveStatus.screen.title",
    titleFallback: "Viewing screen content",
    stopKey: "liveStatus.screen.stop",
    stopFallback: "Stop viewing",
    defaultSourceKey: "liveStatus.screen.defaultSource",
    defaultSourceFallback: "Desktop & screen understanding",
  },
  mic: {
    id: "mic",
    color: "#f97316",
    broadcastKey: "liveStatus.mic.broadcast",
    broadcastFallback: "Using microphone",
    titleKey: "liveStatus.mic.title",
    titleFallback: "Using microphone",
    stopKey: "liveStatus.mic.stop",
    stopFallback: "Mute & stop",
    defaultSourceKey: "liveStatus.mic.defaultSource",
    defaultSourceFallback: "Voice input listening",
  },
  location: {
    id: "location",
    color: "#3b82f6",
    broadcastKey: "liveStatus.location.broadcast",
    broadcastFallback: "Using location",
    titleKey: "liveStatus.location.title",
    titleFallback: "Using location",
    stopKey: "liveStatus.location.stop",
    stopFallback: "Stop location",
    defaultSourceKey: "liveStatus.location.defaultSource",
    defaultSourceFallback: "Location lookup",
  },
  camera: {
    id: "camera",
    color: "#10b981",
    broadcastKey: "liveStatus.camera.broadcast",
    broadcastFallback: "Using camera",
    titleKey: "liveStatus.camera.title",
    titleFallback: "Using camera",
    stopKey: "liveStatus.camera.stop",
    stopFallback: "Stop camera",
    defaultSourceKey: "liveStatus.camera.defaultSource",
    defaultSourceFallback: "Camera capture",
  },
  clipboard: {
    id: "clipboard",
    color: "#6366f1",
    broadcastKey: "liveStatus.clipboard.broadcast",
    broadcastFallback: "Reading clipboard",
    titleKey: "liveStatus.clipboard.title",
    titleFallback: "Accessing clipboard",
    stopKey: "liveStatus.clipboard.stop",
    stopFallback: "Stop",
    defaultSourceKey: "liveStatus.clipboard.defaultSource",
    defaultSourceFallback: "Clipboard access",
  },
};

var SCREEN_TOOLS = {
  app_use: "App-Use",
  appuiinspect: "App-Use",
  appuisnapshot: "App-Use",
  appuiclick: "App-Use",
  appuidoubleclick: "App-Use",
  appuitype: "App-Use",
  appuiscroll: "App-Use",
  appuidrag: "App-Use",
  inspectremotedesktop: "Remote Desktop",
  cyreneuiinspect: "Cyrene UI",
  cyreneuisnapshot: "Cyrene UI",
  browser_screenshot: "Browser",
  browser_snapshot: "Browser",
};

var LOCATION_TOOLS = {
  pin_location: "Map",
  connect_pins: "Map",
};

function wbReadToolDetail(data, fallback) {
  if (!data || typeof data !== "object") return fallback || "";
  var args = data.arguments || data.args || data.input || {};
  if (typeof args === "string") {
    try { args = JSON.parse(args); } catch (e) { args = {}; }
  }
  var keys = ["app", "application", "window", "title", "url", "city", "query"];
  for (var i = 0; i < keys.length; i += 1) {
    var val = String(args[keys[i]] || "").trim();
    if (val) return val;
  }
  return String(data.summary || fallback || "").trim();
}

function wbClassifySensorTool(toolName, eventData) {
  var raw = String(toolName || "").trim();
  if (!raw) return null;
  var lower = raw.toLowerCase();
  if (SCREEN_TOOLS[lower] || /(?:screen_?capture|screenshot|view_?screen|inspect_?screen|inspect_?desktop)/i.test(raw)) {
    return { kind: "screen", source: SCREEN_TOOLS[lower] || raw, detail: wbReadToolDetail(eventData, raw) };
  }
  if (/(?:microphone|record_?audio|voice_?listen|audio_?capture)/i.test(raw)) {
    return { kind: "mic", source: raw, detail: wbReadToolDetail(eventData, raw) };
  }
  if (LOCATION_TOOLS[lower] || /(?:^|_)(?:location|geolocation|get_location|current_location|home_weather)(?:$|_)/i.test(lower)) {
    return { kind: "location", source: LOCATION_TOOLS[lower] || raw, detail: wbReadToolDetail(eventData, raw) };
  }
  if (/(?:^|_)(?:camera|webcam|take_photo)(?:$|_)/i.test(lower)) {
    return { kind: "camera", source: raw, detail: wbReadToolDetail(eventData, raw) };
  }
  return null;
}

function wbRegisterSensorKind(kindId, meta) {
  var id = String(kindId || "").trim();
  if (!id) return null;
  var src = meta && typeof meta === "object" ? meta : {};
  var fallback = src.label || id;
  SENSOR_KINDS[id] = Object.assign({
    id: id,
    color: src.color || "#6366f1",
    broadcastKey: "",
    broadcastFallback: fallback,
    titleKey: "",
    titleFallback: fallback,
    stopKey: "",
    stopFallback: "Stop",
    defaultSourceKey: "",
    defaultSourceFallback: id,
  }, src);
  return SENSOR_KINDS[id];
}

function wbGetSensorKindMeta(kindId) {
  return SENSOR_KINDS[kindId] || wbRegisterSensorKind(kindId, {});
}

function wbClearLeaseTimers(entry) {
  if (!entry) return;
  if (entry.releaseTimer) { clearTimeout(entry.releaseTimer); entry.releaseTimer = 0; }
  if (entry.ttlTimer) { clearTimeout(entry.ttlTimer); entry.ttlTimer = 0; }
}

function wbBuildLeaseEntry(leaseId, kind, opts, existing) {
  var minDwell = Math.max(0, Number(opts.minDwellMs) || 0);
  var stopFn = typeof opts.onStop === "function" ? opts.onStop : (existing ? existing.onStop : null);
  return {
    id: leaseId,
    kind: kind,
    source: String(opts.source || ""),
    detail: String(opts.detail || ""),
    sessionId: String(opts.sessionId || ""),
    startedAt: existing ? existing.startedAt : Date.now(),
    minDwellMs: minDwell,
    onStop: stopFn,
    releaseTimer: 0,
    ttlTimer: 0,
  };
}

function wbSnapshotLeases(leases, latestEvent) {
  var list = Array.from(leases.values()).sort(function (a, b) { return b.startedAt - a.startedAt; });
  var byKind = {};
  var activeKinds = [];
  list.forEach(function (entry) {
    if (!byKind[entry.kind]) {
      byKind[entry.kind] = [];
      activeKinds.push(entry.kind);
    }
    byKind[entry.kind].push(entry);
  });
  return { entries: list, byKind: byKind, activeKinds: activeKinds, latestEvent: latestEvent };
}

function createLiveStatusRegistry() {
  var leases = new Map();
  var listeners = new Set();
  var nextSeq = 1;
  var latestEvent = { seq: 0, kind: "", action: "" };

  function snapshot() { return wbSnapshotLeases(leases, latestEvent); }

  function emit() {
    var snap = snapshot();
    listeners.forEach(function (fn) { try { fn(snap); } catch (e) {} });
  }

  function removeLeaseNow(leaseId) {
    var entry = leases.get(leaseId);
    if (!entry) return false;
    wbClearLeaseTimers(entry);
    leases.delete(leaseId);
    latestEvent = { seq: nextSeq++, kind: entry.kind, action: "release" };
    emit();
    return true;
  }

  function release(leaseId, immediate) {
    var entry = leases.get(leaseId);
    if (!entry) return false;
    var remaining = immediate || !entry.minDwellMs ? 0 : entry.startedAt + entry.minDwellMs - Date.now();
    if (remaining <= 0) return removeLeaseNow(leaseId);
    if (!entry.releaseTimer) entry.releaseTimer = setTimeout(function () { removeLeaseNow(leaseId); }, remaining);
    return true;
  }

  function acquire(options) {
    var opts = options && typeof options === "object" ? options : {};
    var kind = String(opts.kind || "").trim();
    if (!kind) return function () {};
    if (!SENSOR_KINDS[kind]) wbRegisterSensorKind(kind, opts.kindMeta || {});
    var leaseId = String(opts.id || (kind + ":" + (nextSeq++)));
    var existing = leases.get(leaseId);
    wbClearLeaseTimers(existing);
    var entry = wbBuildLeaseEntry(leaseId, kind, opts, existing);
    var ttlMs = Math.max(0, Number(opts.ttlMs) || 0);
    if (ttlMs > 0) entry.ttlTimer = setTimeout(function () { removeLeaseNow(leaseId); }, ttlMs);
    leases.set(leaseId, entry);
    if (!existing) latestEvent = { seq: nextSeq++, kind: kind, action: "acquire" };
    emit();
    return function (immediate) { release(leaseId, !!immediate); };
  }

  function pulse(options) {
    var opts = options && typeof options === "object" ? options : {};
    var end = acquire(Object.assign({}, opts, { minDwellMs: Math.max(600, Number(opts.minDwellMs) || DEFAULT_MIN_DWELL_MS) }));
    end(false);
    return end;
  }

  function stopLease(entry) {
    var stopFn = entry && entry.onStop;
    removeLeaseNow(entry.id);
    if (typeof stopFn === "function") {
      try { Promise.resolve(stopFn(entry)).catch(function () {}); } catch (e) {}
    }
  }

  function stopKind(kind) {
    Array.from(leases.values()).forEach(function (e) { if (e.kind === kind) stopLease(e); });
  }

  function stopAll() { Array.from(leases.values()).forEach(stopLease); }

  function releaseBySession(sessionId) {
    var target = String(sessionId || "");
    if (!target) return;
    Array.from(leases.values()).forEach(function (e) { if (e.sessionId === target) release(e.id, false); });
  }

  function subscribe(fn) {
    if (typeof fn !== "function") return function () {};
    listeners.add(fn);
    return function () { listeners.delete(fn); };
  }

  return {
    acquire: acquire,
    release: release,
    pulse: pulse,
    stopKind: stopKind,
    stopAll: stopAll,
    releaseBySession: releaseBySession,
    registerKind: wbRegisterSensorKind,
    getKindMeta: wbGetSensorKindMeta,
    subscribe: subscribe,
    snapshot: snapshot,
  };
}

var wbLiveStatus = createLiveStatusRegistry();

function wbInstallGeolocationHook() {
  var geo = typeof navigator !== "undefined" ? navigator.geolocation : null;
  if (!geo || geo.__wbLiveStatusHooked) return;
  geo.__wbLiveStatusHooked = true;
  if (typeof geo.getCurrentPosition === "function") {
    var origGet = geo.getCurrentPosition.bind(geo);
    geo.getCurrentPosition = function (success, error, options) {
      var done = wbLiveStatus.acquire({ kind: "location", source: "Geolocation", minDwellMs: DEFAULT_MIN_DWELL_MS, ttlMs: 20000 });
      return origGet(
        function (pos) { done(false); if (typeof success === "function") success(pos); },
        function (err) { done(false); if (typeof error === "function") error(err); },
        options
      );
    };
  }
  if (typeof geo.watchPosition === "function" && typeof geo.clearWatch === "function") {
    var watchLeases = new Map();
    var origWatch = geo.watchPosition.bind(geo);
    var origClear = geo.clearWatch.bind(geo);
    geo.watchPosition = function (success, error, options) {
      var watchId = 0;
      var done = wbLiveStatus.acquire({ kind: "location", source: "Geolocation", minDwellMs: DEFAULT_MIN_DWELL_MS, onStop: function () { if (watchId) origClear(watchId); } });
      watchId = origWatch(success, error, options);
      if (watchId) watchLeases.set(watchId, done);
      return watchId;
    };
    geo.clearWatch = function (watchId) {
      var done = watchLeases.get(watchId);
      if (done) { watchLeases.delete(watchId); done(false); }
      return origClear(watchId);
    };
  }
}

function wbInstallLiveStatusWindowBridge() {
  if (typeof window === "undefined" || window.__wbLiveStatusBridgeInstalled) return;
  window.__wbLiveStatusBridgeInstalled = true;
  window.addEventListener("cyrene:live-status", function (event) {
    var detail = event && event.detail && typeof event.detail === "object" ? event.detail : null;
    if (!detail) return;
    var action = String(detail.action || "acquire");
    if (action === "register") { wbLiveStatus.registerKind(detail.kind, detail.meta || detail); return; }
    if (action === "release") { wbLiveStatus.release(detail.id, !!detail.immediate); return; }
    if (action === "pulse") { wbLiveStatus.pulse(detail); return; }
    if (action === "stop") { if (detail.kind) wbLiveStatus.stopKind(detail.kind); else wbLiveStatus.stopAll(); return; }
    wbLiveStatus.acquire(detail);
  });
  wbInstallGeolocationHook();
}

wbInstallLiveStatusWindowBridge();

export {
  DEFAULT_MIN_DWELL_MS,
  DEFAULT_TOOL_TTL_MS,
  createLiveStatusRegistry,
  wbClassifySensorTool,
  wbLiveStatus,
};
