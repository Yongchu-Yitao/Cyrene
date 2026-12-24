// Persistent topbar island visibility and width preference store.
// Controls show/hide for the Terminal island, Plugin Menu island, and
// individual plugin topbar islands, plus user width overrides (dot / full).

var TOPBAR_VISIBILITY_STORAGE_KEY = "cyrene-topbar-visibility-v1";

function defaultTopbarVisibility() {
  return {
    showTerminal: true,
    showPlugins: true,
    hiddenIslands: {},
    widthOverrides: {},
  };
}

function normalizeBoolMap(raw) {
  var out = {};
  if (!raw || typeof raw !== "object") return out;
  Object.keys(raw).forEach(function (key) {
    if (raw[key] === true) out[String(key)] = true;
  });
  return out;
}

function normalizeWidthMap(raw) {
  var out = {};
  if (!raw || typeof raw !== "object") return out;
  Object.keys(raw).forEach(function (key) {
    var val = String(raw[key] || "").trim().toLowerCase();
    if (val === "dot" || val === "full") out[String(key)] = val;
  });
  return out;
}

function normalizeTopbarVisibility(raw) {
  var obj = raw && typeof raw === "object" ? raw : {};
  return {
    showTerminal: obj.showTerminal !== false,
    showPlugins: obj.showPlugins !== false,
    hiddenIslands: normalizeBoolMap(obj.hiddenIslands),
    widthOverrides: normalizeWidthMap(obj.widthOverrides),
  };
}

function readTopbarVisibility(storage) {
  var target = storage || (typeof localStorage !== "undefined" ? localStorage : null);
  if (!target || typeof target.getItem !== "function") return defaultTopbarVisibility();
  try {
    var raw = target.getItem(TOPBAR_VISIBILITY_STORAGE_KEY);
    if (!raw) return defaultTopbarVisibility();
    return normalizeTopbarVisibility(JSON.parse(raw));
  } catch (error) {
    return defaultTopbarVisibility();
  }
}

function writeTopbarVisibility(value, storage) {
  var target = storage || (typeof localStorage !== "undefined" ? localStorage : null);
  var normalized = normalizeTopbarVisibility(value);
  if (target && typeof target.setItem === "function") {
    try {
      target.setItem(TOPBAR_VISIBILITY_STORAGE_KEY, JSON.stringify(normalized));
    } catch (error) {}
  }
  return normalized;
}

function createTopbarVisibilityStore(storage) {
  var state = readTopbarVisibility(storage);
  var listeners = [];

  function snapshot() { return state; }

  function commit(next) {
    state = writeTopbarVisibility(next, storage);
    listeners.slice().forEach(function (listener) {
      try { listener(state); } catch (error) {}
    });
    return state;
  }

  function setShowTerminal(visible) {
    return commit(Object.assign({}, state, { showTerminal: visible !== false }));
  }

  function setShowPlugins(visible) {
    return commit(Object.assign({}, state, { showPlugins: visible !== false }));
  }

  function setIslandHidden(key, hidden) {
    var id = String(key || "").trim();
    if (!id) return state;
    var nextHidden = Object.assign({}, state.hiddenIslands);
    if (hidden) nextHidden[id] = true;
    else delete nextHidden[id];
    return commit(Object.assign({}, state, { hiddenIslands: nextHidden }));
  }

  function setIslandWidth(key, width) {
    var id = String(key || "").trim();
    if (!id) return state;
    var nextWidths = Object.assign({}, state.widthOverrides);
    var normalized = String(width || "").trim().toLowerCase();
    if (normalized === "dot" || normalized === "full") nextWidths[id] = normalized;
    else delete nextWidths[id];
    return commit(Object.assign({}, state, { widthOverrides: nextWidths }));
  }

  function reset() {
    return commit(defaultTopbarVisibility());
  }

  function subscribe(listener) {
    if (typeof listener !== "function") return function () {};
    listeners.push(listener);
    return function () {
      listeners = listeners.filter(function (item) { return item !== listener; });
    };
  }

  return {
    snapshot: snapshot,
    subscribe: subscribe,
    setShowTerminal: setShowTerminal,
    setShowPlugins: setShowPlugins,
    setIslandHidden: setIslandHidden,
    setIslandWidth: setIslandWidth,
    reset: reset,
  };
}

var TopbarVisibilityStore = createTopbarVisibilityStore();

function useTopbarVisibility() {
  var useVisState = React.useState;
  var useVisEffect = React.useEffect;
  var [visibility, setVisibility] = useVisState(function () { return TopbarVisibilityStore.snapshot(); });
  useVisEffect(function () {
    setVisibility(TopbarVisibilityStore.snapshot());
    return TopbarVisibilityStore.subscribe(setVisibility);
  }, []);
  return visibility;
}

export {
  TOPBAR_VISIBILITY_STORAGE_KEY,
  defaultTopbarVisibility,
  normalizeTopbarVisibility,
  createTopbarVisibilityStore,
  TopbarVisibilityStore,
  useTopbarVisibility,
};
