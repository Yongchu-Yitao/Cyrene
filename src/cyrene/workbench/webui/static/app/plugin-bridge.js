// Optional lightweight helper script for Cyrene sandboxed PluginView iframes.
// Usage in plugin ui/index.html:
//   <script src="/static/app/plugin-bridge.js"></script>
//   const bridge = window.CyrenePluginBridge.connect();
(function (root) {
  "use strict";

  function applyThemeTokens(payload) {
    if (!payload || typeof document === "undefined") return;
    if (payload.theme) document.documentElement.dataset.theme = payload.theme;
    var tokens = payload.tokens;
    if (tokens && typeof tokens === "object") {
      Object.keys(tokens).forEach(function (key) {
        if (key.indexOf("--") === 0) {
          document.documentElement.style.setProperty(key, String(tokens[key]));
        }
      });
    }
  }

  function connect(options) {
    var opts = options || {};
    var seq = 0;
    var pending = Object.create(null);
    var initListeners = [];
    var themeListeners = [];
    var eventListeners = [];
    var lastInit = null;

    function post(message) {
      root.parent.postMessage(Object.assign({ source: "cyrene-plugin" }, message), "*");
    }

    function sendRequest(type, method, args, extra) {
      return new Promise(function (resolve, reject) {
        var requestId = "req_" + (++seq) + "_" + Date.now();
        pending[requestId] = { resolve: resolve, reject: reject };
        post(Object.assign({ type: type, requestId: requestId, method: method, args: args || {} }, extra || {}));
      });
    }

    root.addEventListener("message", function (event) {
      var data = event.data && typeof event.data === "object" ? event.data : null;
      if (!data || data.source !== "cyrene-host") return;
      if (data.type === "init") {
        lastInit = data.context || {};
        applyThemeTokens({ theme: lastInit.theme, tokens: lastInit.tokens });
        initListeners.forEach(function (fn) { try { fn(lastInit); } catch (e) {} });
        return;
      }
      if (data.type === "theme") {
        applyThemeTokens(data);
        themeListeners.forEach(function (fn) { try { fn(data); } catch (e) {} });
        return;
      }
      if (data.type === "event") {
        eventListeners.forEach(function (fn) { try { fn(data.event); } catch (e) {} });
        return;
      }
      if (data.type === "response" || data.type === "host-response") {
        var req = pending[data.requestId];
        if (!req) return;
        delete pending[data.requestId];
        if (data.ok) req.resolve(data.result);
        else req.reject(new Error(data.error || "Plugin bridge request failed"));
      }
    });

    function reportResize(height) {
      var h = height != null ? Number(height) : Math.ceil(document.documentElement.scrollHeight);
      if (Number.isFinite(h) && h > 0) post({ type: "resize", height: h });
    }

    if (opts.autoResize !== false && typeof ResizeObserver !== "undefined") {
      new ResizeObserver(function () { reportResize(); }).observe(document.documentElement);
    }

    return {
      call: function (method, args, timeoutMs) { return sendRequest("call", method, args, timeoutMs ? { timeoutMs: timeoutMs } : null); },
      hostCall: function (method, args) { return sendRequest("host-call", method, args); },
      notify: function (payload) { return sendRequest("host-call", "notifications.send", payload); },
      audio: {
        playCue: function (preset, opts) { return sendRequest("host-call", "audio.playCue", Object.assign({ preset: preset || "chime" }, opts || {})); },
        playAsset: function (path, opts) { return sendRequest("host-call", "audio.playAsset", Object.assign({ path: path || "" }, opts || {})); },
        speak: function (text, opts) { return sendRequest("host-call", "audio.speak", Object.assign({ text: text || "" }, opts || {})); },
        stop: function () { return sendRequest("host-call", "audio.stop", {}); },
        listCues: function () { return sendRequest("host-call", "audio.listCues", {}); },
      },
      composer: {
        getDraft: function () { return sendRequest("host-call", "composer.getDraft", {}); },
        setDraft: function (text) { return sendRequest("host-call", "composer.setDraft", { text: String(text == null ? "" : text) }); },
        insertText: function (text) { return sendRequest("host-call", "composer.insertText", { text: String(text || "") }); },
        attachChip: function (chip) { return sendRequest("host-call", "composer.attachChip", typeof chip === "string" ? { label: chip } : (chip || {})); },
        focus: function () { return sendRequest("host-call", "composer.focus", {}); },
      },
      setState: function (patch) { post({ type: "state", state: patch || {} }); },
      resize: reportResize,
      onInit: function (fn) { initListeners.push(fn); if (lastInit) fn(lastInit); },
      onTheme: function (fn) { themeListeners.push(fn); },
      onEvent: function (fn) { eventListeners.push(fn); },
    };
  }

  root.CyrenePluginBridge = { connect: connect, applyThemeTokens: applyThemeTokens };
})(window);
