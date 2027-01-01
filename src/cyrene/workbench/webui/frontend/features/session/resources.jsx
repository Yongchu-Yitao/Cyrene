import { workbenchServices } from "../../shared/runtime/services.jsx"

var sessionTabResourceCache = new Map();
var SESSION_TAB_RESOURCE_CACHE_TTL = 30000;
var SESSION_TAB_RESOURCE_CACHE_LIMIT = 8;

function pruneSessionTabResourceCache(now) {
  var current = now || Date.now();
  sessionTabResourceCache.forEach(function (entry, key) {
    if (!entry || (!entry.promise && entry.updatedAt && current - entry.updatedAt >= SESSION_TAB_RESOURCE_CACHE_TTL)) {
      sessionTabResourceCache.delete(key);
    }
  });
  while (sessionTabResourceCache.size > SESSION_TAB_RESOURCE_CACHE_LIMIT) {
    var oldestKey = sessionTabResourceCache.keys().next().value;
    if (oldestKey === undefined) break;
    var oldest = sessionTabResourceCache.get(oldestKey);
    if (oldest && oldest.promise) break;
    sessionTabResourceCache.delete(oldestKey);
  }
}

function sessionTabResourceKey(item) {
  return String(item && item.kind || "") + ":" + String(item && item.id || "");
}

function peekSessionTabResources(item) {
  var key = sessionTabResourceKey(item);
  var entry = sessionTabResourceCache.get(key);
  if (!entry) return null;
  if (!entry.promise && entry.updatedAt && Date.now() - entry.updatedAt >= SESSION_TAB_RESOURCE_CACHE_TTL) {
    sessionTabResourceCache.delete(key);
    return null;
  }
  return entry.value || null;
}

function loadSessionTabBrowserPreview(item) {
  if (!item || !item.id) return Promise.resolve(null);
  var bridge = window.cyrene && window.cyrene.browser;
  var browserStatePromise = item.kind === "chat" && bridge && typeof bridge.getState === "function"
    ? bridge.getState(item.id).catch(function () { return null; })
    : Promise.resolve(null);
  return browserStatePromise.then(function (browserState) {
    var hasBrowser = !!(browserState && Array.isArray(browserState.tabs) && browserState.tabs.length);
    if (!hasBrowser) return null;
    var activeTab = browserState.tabs.find(function (tab) {
      return String(tab && tab.id || "") === String(browserState.activeTabId || "");
    }) || browserState.tabs[0] || {};
    var fallback = { title: String(activeTab.title || ""), url: String(activeTab.url || ""), previewUrl: "" };
    if (!bridge || typeof bridge.screenshot !== "function") return fallback;
    return bridge.screenshot({
      sessionId: item.id,
      tabId: browserState.activeTabId || activeTab.id || "",
    }).then(function (shot) {
      if (!shot || !shot.ok || !shot.pngBase64) return fallback;
      return {
        title: String(shot.title || fallback.title),
        url: String(shot.url || fallback.url),
        previewUrl: "data:image/png;base64," + shot.pngBase64,
      };
    }).catch(function () { return fallback; });
  });
}

function loadSessionTabResources(item) {
  if (!item || !item.id) return Promise.resolve({ browser: false, files: [] });
  var now = Date.now();
  pruneSessionTabResourceCache(now);
  var cacheKey = sessionTabResourceKey(item);
  var cached = sessionTabResourceCache.get(cacheKey);
  if (cached && cached.promise) return cached.promise;
  if (cached && cached.value && now - cached.updatedAt < SESSION_TAB_RESOURCE_CACHE_TTL) {
    sessionTabResourceCache.delete(cacheKey);
    sessionTabResourceCache.set(cacheKey, cached);
    return Promise.resolve(cached.value);
  }
  var browserPreviewPromise = loadSessionTabBrowserPreview(item);
  var filesPromise = item.kind === "chat"
    ? workbenchServices.api().json("/api/workbench/chats/" + encodeURIComponent(item.id), { toast: false })
      .then(function (payload) {
        var files = [];
        var seen = {};
        var messages = payload && payload.chat && Array.isArray(payload.chat.messages) ? payload.chat.messages : [];
        messages.forEach(function (message) {
          (Array.isArray(message && message.attachments) ? message.attachments : []).forEach(function (file) {
            if (!file) return;
            var key = String(file.id || file.url || file.name || "");
            if (!key || seen[key]) return;
            seen[key] = true;
            files.push(file);
          });
        });
        return files;
      }).catch(function () { return []; })
    : Promise.resolve([]);
  var promise = Promise.all([browserPreviewPromise, filesPromise]).then(function (results) {
    var value = { browser: results[0], files: results[1] };
    sessionTabResourceCache.delete(cacheKey);
    sessionTabResourceCache.set(cacheKey, { value: value, updatedAt: Date.now(), promise: null });
    pruneSessionTabResourceCache();
    return value;
  }).catch(function (error) {
    if (cached && cached.value) {
      sessionTabResourceCache.delete(cacheKey);
      sessionTabResourceCache.set(cacheKey, cached);
      return cached.value;
    }
    sessionTabResourceCache.delete(cacheKey);
    throw error;
  });
  sessionTabResourceCache.delete(cacheKey);
  sessionTabResourceCache.set(cacheKey, {
    value: cached && cached.value || null,
    updatedAt: cached && cached.updatedAt || 0,
    promise: promise,
  });
  return promise;
}

loadSessionTabResources.peek = peekSessionTabResources;

var chatFileIndexCache = new Map();
var CHAT_FILE_INDEX_CACHE_TTL = 30000;
var CHAT_FILE_INDEX_CACHE_LIMIT = 24;

function pruneChatFileIndexCache(now) {
  var current = now || Date.now();
  chatFileIndexCache.forEach(function (entry, key) {
    if (!entry || (!entry.promise && entry.updatedAt && current - entry.updatedAt >= CHAT_FILE_INDEX_CACHE_TTL)) {
      chatFileIndexCache.delete(key);
    }
  });
  while (chatFileIndexCache.size > CHAT_FILE_INDEX_CACHE_LIMIT) {
    var oldestKey = chatFileIndexCache.keys().next().value;
    if (oldestKey === undefined) break;
    var oldest = chatFileIndexCache.get(oldestKey);
    if (oldest && oldest.promise) break;
    chatFileIndexCache.delete(oldestKey);
  }
}

function peekChatFileIndex(chatId) {
  var key = String(chatId || "");
  if (!key) return null;
  var entry = chatFileIndexCache.get(key);
  if (!entry) return null;
  if (!entry.promise && entry.updatedAt && Date.now() - entry.updatedAt >= CHAT_FILE_INDEX_CACHE_TTL) {
    chatFileIndexCache.delete(key);
    return null;
  }
  return entry.value || null;
}

function loadChatFileIndex(chatId) {
  var key = String(chatId || "");
  if (!key) return Promise.resolve(null);
  var now = Date.now();
  pruneChatFileIndexCache(now);
  var cached = chatFileIndexCache.get(key);
  if (cached && cached.promise) return cached.promise;
  if (cached && cached.value && now - cached.updatedAt < CHAT_FILE_INDEX_CACHE_TTL) {
    return Promise.resolve(cached.value);
  }
  var promise = workbenchServices.api()
    .json("/api/workbench/chats/" + encodeURIComponent(key) + "/resources", { toast: false })
    .then(function (payload) {
      var chat = payload && payload.chat ? payload.chat : null;
      chatFileIndexCache.set(key, { value: chat, updatedAt: Date.now(), promise: null });
      pruneChatFileIndexCache();
      return chat;
    })
    .catch(function () {
      chatFileIndexCache.delete(key);
      return cached && cached.value || null;
    });
  chatFileIndexCache.set(key, {
    value: cached && cached.value || null,
    updatedAt: cached && cached.updatedAt || 0,
    promise: promise,
  });
  return promise;
}

export {
  loadChatFileIndex,
  loadSessionTabBrowserPreview,
  loadSessionTabResources,
  peekChatFileIndex,
  peekSessionTabResources,
}
