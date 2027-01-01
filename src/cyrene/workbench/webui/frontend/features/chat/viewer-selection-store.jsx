import { useWbcEffect, useWbcState } from "../../workbench-chat.jsx"
import { MAX_QUEUED_SELECTIONS, wbcLoadViewerSelections, wbcNormalizeViewerSelection, wbcSaveViewerSelections, wbcViewerSelectionDedupKey } from "./viewer-selection-model.mjs"

var storeCache = new Map();
var STORE_CACHE_LIMIT = 16;
var listenersByKey = new Map();
var globalListeners = new Set();
var STORAGE_PREFIX = "cyrene_wbc_viewer_selections_v1:";

function setCachedBucket(key, value) {
  if (storeCache.has(key)) storeCache.delete(key);
  storeCache.set(key, value);
  while (storeCache.size > STORE_CACHE_LIMIT) {
    var evicted = false;
    var iter = storeCache.keys();
    for (var step = iter.next(); !step.done; step = iter.next()) {
      var candidate = step.value;
      if (candidate !== key && !listenersByKey.has(candidate)) {
        storeCache.delete(candidate);
        evicted = true;
        break;
      }
    }
    if (!evicted) break;
  }
}

function notifyGlobalListeners() {
  globalListeners.forEach(function (fn) {
    try { fn(); } catch (error) {}
  });
}

function syncBucketFromStorageKey(storageKey) {
  if (!storageKey || storageKey.indexOf(STORAGE_PREFIX) !== 0) return;
  var key = storageKey.slice(STORAGE_PREFIX.length);
  var sep = key.lastIndexOf(":");
  var draftNs = sep >= 0 ? key.slice(0, sep) : "";
  var id = sep >= 0 ? key.slice(sep + 1) : key;
  var chatId = id === "__draft__" ? "" : id;
  var loaded = wbcLoadViewerSelections(chatId, draftNs);
  setCachedBucket(key, loaded);
  var listeners = listenersByKey.get(key);
  if (listeners) {
    listeners.forEach(function (fn) {
      try { fn(loaded); } catch (error) {}
    });
  }
  notifyGlobalListeners();
}

if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  window.addEventListener("storage", function (event) {
    if (event && event.key) syncBucketFromStorageKey(event.key);
  });
}

function normalizeSelectionNamespace(draftNs) {
  var ns = String(draftNs || "").trim();
  // Main chat, split chat panes, and personal assistant share one viewer
  // selection queue per chatId; only the separate Quick Chat window isolates.
  if (!ns || ns === "chat-split:" || ns === "personal-assistant:") return "";
  return ns;
}

function bucketKey(chatId, draftNs) {
  var ns = normalizeSelectionNamespace(draftNs);
  var id = String(chatId || "__draft__").trim();
  return (ns ? ns + ":" : "") + id;
}

function readBucket(chatId, draftNs) {
  var normNs = normalizeSelectionNamespace(draftNs);
  var key = bucketKey(chatId, normNs);
  if (!storeCache.has(key)) {
    setCachedBucket(key, wbcLoadViewerSelections(chatId, normNs));
  }
  return storeCache.get(key) || [];
}

function writeBucket(chatId, nextItems, draftNs) {
  var normNs = normalizeSelectionNamespace(draftNs);
  var key = bucketKey(chatId, normNs);
  var normalized = (Array.isArray(nextItems) ? nextItems : [])
    .slice(0, MAX_QUEUED_SELECTIONS)
    .map(wbcNormalizeViewerSelection)
    .filter(Boolean);
  setCachedBucket(key, normalized);
  wbcSaveViewerSelections(chatId, normalized, normNs);
  var listeners = listenersByKey.get(key);
  if (listeners) {
    listeners.forEach(function (fn) {
      try { fn(normalized); } catch (error) {}
    });
  }
  notifyGlobalListeners();
  return normalized;
}

var ViewerSelectionStore = {
  get: function (chatId, draftNs) {
    return readBucket(chatId, draftNs);
  },
  subscribeAny: function (listener) {
    if (typeof listener !== "function") return function () {};
    globalListeners.add(listener);
    return function () { globalListeners.delete(listener); };
  },
  subscribe: function (chatId, listener, draftNs) {
    var key = bucketKey(chatId, draftNs);
    var set = listenersByKey.get(key);
    if (!set) {
      set = new Set();
      listenersByKey.set(key, set);
    }
    set.add(listener);
    return function () {
      set.delete(listener);
      if (set.size === 0) listenersByKey.delete(key);
    };
  },
  add: function (chatId, rawSelection, draftNs) {
    var normalized = wbcNormalizeViewerSelection(rawSelection);
    if (!normalized) return readBucket(chatId, draftNs);
    var current = readBucket(chatId, draftNs);
    var dedupKey = wbcViewerSelectionDedupKey(normalized);
    var existingIndex = current.findIndex(function (item) {
      return wbcViewerSelectionDedupKey(item) === dedupKey;
    });
    if (existingIndex >= 0) {
      var updated = current.slice();
      updated[existingIndex] = {
        ...updated[existingIndex],
        ...normalized,
        id: updated[existingIndex].id,
        note: normalized.note || updated[existingIndex].note || "",
      };
      return writeBucket(chatId, updated, draftNs);
    }
    return writeBucket(chatId, current.concat([normalized]), draftNs);
  },
  updateNote: function (chatId, id, note, draftNs) {
    var current = readBucket(chatId, draftNs);
    var next = current.map(function (item) {
      if (item.id !== id) return item;
      return { ...item, note: String(note == null ? "" : note) };
    });
    return writeBucket(chatId, next, draftNs);
  },
  remove: function (chatId, id, draftNs) {
    var current = readBucket(chatId, draftNs);
    var next = current.filter(function (item) { return item.id !== id; });
    return writeBucket(chatId, next, draftNs);
  },
  clear: function (chatId, draftNs) {
    var previous = readBucket(chatId, draftNs).slice();
    writeBucket(chatId, [], draftNs);
    return previous;
  },
  restore: function (chatId, items, draftNs) {
    if (!Array.isArray(items) || !items.length) return readBucket(chatId, draftNs);
    var current = readBucket(chatId, draftNs);
    var merged = items.slice();
    current.forEach(function (item) {
      if (!merged.some(function (m) { return m.id === item.id; })) merged.push(item);
    });
    return writeBucket(chatId, merged, draftNs);
  },
};

function useViewerSelections(chatId, draftNs) {
  var [items, setItems] = useWbcState(function () {
    return ViewerSelectionStore.get(chatId, draftNs);
  });
  useWbcEffect(function () {
    setItems(ViewerSelectionStore.get(chatId, draftNs));
    return ViewerSelectionStore.subscribe(chatId, setItems, draftNs);
  }, [chatId, draftNs]);
  return items;
}

function dispatchWindowEvent(name, detail) {
  if (typeof window === "undefined" || typeof window.dispatchEvent !== "function") return;
  window.dispatchEvent(new CustomEvent(name, { detail: detail || {} }));
}

function wbcDispatchViewerRequestEdit(detail) {
  dispatchWindowEvent("cyrene:viewer-request-edit", detail);
}

function wbcDispatchViewerAnalyzeSelection(detail) {
  dispatchWindowEvent("cyrene:viewer-analyze-selection", detail);
}

function wbcDispatchViewerJumpTo(detail) {
  dispatchWindowEvent("cyrene:viewer-jump-to", detail);
}

export {
  ViewerSelectionStore,
  useViewerSelections,
  wbcDispatchViewerAnalyzeSelection,
  wbcDispatchViewerJumpTo,
  wbcDispatchViewerRequestEdit,
}
