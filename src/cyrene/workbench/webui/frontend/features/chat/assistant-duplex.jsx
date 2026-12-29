import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbcT } from "./core.jsx"
import { WBC_ICONS } from "./icons.jsx"
import { wbcFormatTime, wbcRenderMarkdown } from "./runtime-timeline.jsx"
import { WbcVoice } from "./voice.jsx"
import {
  buildDuplexWsUrl,
  deriveDuplexActivityHint,
  dropOptimisticGuidanceMessages,
  duplexFrameRunHintMode,
  initialDuplexState,
  isApiVoiceDuplexReady,
  mergeOptimisticGuidanceMessage,
  optimisticRequestIdsToDropForFrame,
  reduceDuplexFrame,
} from "./assistant-duplex-state.mjs"
import { AssistantDuplexVoiceButton, DuplexWaveIcon, startDuplexVoiceEngine } from "./assistant-duplex-voice.jsx"

var ASSISTANT_DUPLEX_SESSION_ID = "assistant_global";
var DUPLEX_CONNECT_TIMEOUT_MS = 5000;
var DUPLEX_BG_CLOSE_DELAY_MS = 320;
var INACTIVE_DUPLEX_VOICE = {
  ready: false,
  active: false,
  busy: false,
  speaking: false,
  toggle: function () { return Promise.resolve(false); },
  teardownLocalVoice: function () {},
};

function publishDuplexActivityHint(sessionId, hint) {
  if (typeof window === "undefined" || !sessionId) return;
  var map = window.__cyreneDuplexHints || (window.__cyreneDuplexHints = {});
  if (map[sessionId] === (hint || null)) return;
  map[sessionId] = hint || null;
  if (typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
    window.dispatchEvent(new CustomEvent("cyrene:duplex-activity", { detail: { sessionId: sessionId, hint: hint || null } }));
  }
}

function closeSocketSafely(active) {
  if (!active) return;
  active.onmessage = null;
  active.onclose = null;
  active.onerror = null;
  if (active.readyState === 0) {
    active.onopen = function () { try { active.close(); } catch (_) {} };
  } else if (active.readyState === 1) {
    try { active.close(); } catch (_) {}
  }
}

function sendSocketValue(socket, value) {
  if (!socket || socket.readyState !== 1) return false;
  try { socket.send(value); return true; }
  catch (_) { return false; }
}

function createDuplexSocketController(sessionId, onFrame, onConnectionChange, onBinary) {
  var closed = false;
  var socket = null;
  var reconnectTimer = 0;
  var attempt = 0;
  var lastSeq = 0;

  function clearReconnect() {
    if (!reconnectTimer) return;
    clearTimeout(reconnectTimer);
    reconnectTimer = 0;
  }

  function scheduleReconnect() {
    if (closed) return;
    clearReconnect();
    var delay = Math.min(10000, 800 * Math.pow(2, Math.min(4, attempt)));
    attempt += 1;
    reconnectTimer = setTimeout(connect, delay);
  }

  function connect() {
    if (closed || typeof WebSocket !== "function" || typeof window === "undefined") return;
    var current = null;
    try {
      current = new WebSocket(buildDuplexWsUrl(window.location, sessionId, lastSeq));
      current.binaryType = "arraybuffer";
    } catch (_) {
      scheduleReconnect();
      return;
    }
    socket = current;
    current.onopen = function () {
      if (closed || socket !== current) { try { current.close(); } catch (_) {} return; }
      attempt = 0;
      onConnectionChange(true);
    };
    current.onmessage = function (event) {
      if (closed || socket !== current) return;
      if (event && event.data instanceof ArrayBuffer) {
        if (typeof onBinary === "function") onBinary(event.data);
        return;
      }
      try {
        var frame = JSON.parse(String(event.data || "{}"));
        if (frame && Number(frame.seq) > lastSeq) lastSeq = Number(frame.seq);
        onFrame(frame);
      } catch (_) {}
    };
    current.onclose = function () {
      if (socket === current) socket = null;
      if (closed) return;
      onConnectionChange(false);
      scheduleReconnect();
    };
    current.onerror = function () {
      if (current.readyState === 1) { try { current.close(); } catch (_) {} }
    };
  }

  function close() {
    closed = true;
    clearReconnect();
    var active = socket;
    socket = null;
    closeSocketSafely(active);
  }

  reconnectTimer = setTimeout(connect, 0);
  return {
    sendJson: function (payload) { return sendSocketValue(socket, JSON.stringify(payload)); },
    sendBinary: function (bytes) { return sendSocketValue(socket, bytes); },
    close: close,
  };
}

function projectOptimisticGuidance(engine, setChat, sessionId, message) {
  if (engine && typeof engine.closeTimeline === "function") engine.closeTimeline(sessionId);
  if (engine && typeof engine.recordUserMessage === "function") engine.recordUserMessage(sessionId, message);
  if (typeof setChat === "function") {
    setChat(function (prev) {
      if (!prev || prev.id !== sessionId) return prev;
      return Object.assign({}, prev, { messages: mergeOptimisticGuidanceMessage(prev.messages, message) });
    });
  }
}

function confirmOptimisticGuidance(engine, setChat, sessionId, userMessage, optimisticId) {
  if (!userMessage) return;
  if (engine && typeof engine.recordUserMessage === "function") {
    engine.recordUserMessage(sessionId, userMessage, optimisticId);
  }
  if (typeof setChat === "function") {
    setChat(function (prev) {
      if (!prev || prev.id !== sessionId) return prev;
      return Object.assign({}, prev, { messages: mergeOptimisticGuidanceMessage(prev.messages, userMessage) });
    });
  }
}

function removeOptimisticGuidance(engine, setChat, sessionId, requestIds) {
  if (!requestIds || !requestIds.length) return;
  if (engine && typeof engine.update === "function") {
    engine.update(sessionId, function (cur) {
      if (!cur) return null;
      return Object.assign({}, cur, { userMessages: dropOptimisticGuidanceMessages(cur.userMessages, requestIds) });
    });
  }
  if (typeof setChat === "function") {
    setChat(function (prev) {
      if (!prev || prev.id !== sessionId) return prev;
      return Object.assign({}, prev, { messages: dropOptimisticGuidanceMessages(prev.messages, requestIds) });
    });
  }
}

async function postDuplexInputPayload(controller, payload) {
  if (controller && controller.sendJson(payload)) {
    return { ok: true, queued: true, client_request_id: payload.client_request_id, transport: "ws" };
  }
  var resp = await fetch("/api/workbench/assistant/duplex/input", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) throw new Error("Duplex input failed (" + resp.status + ")");
  return resp.json();
}

function buildDuplexInputPayload(text, attachments, requestId, runtime, generation) {
  var reqId = String(requestId || ("assistant_duplex_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8)));
  var renderedChars = runtime ? String(runtime.text || runtime.reply || "").length : 0;
  var watermark = renderedChars > 0
    ? { utterance_id: String((runtime && runtime.runId) || ""), generation: generation, rendered_chars: renderedChars }
    : undefined;
  return {
    type: "client.input",
    client_request_id: reqId,
    modality: "text",
    text: String(text || ""),
    attachments: Array.isArray(attachments) ? attachments : [],
    watermark: watermark,
  };
}

async function submitOptimisticGuidance({ sessionId, text, attachments, connected, sendDuplexInput, fallback, engine, setChat }) {
  var trimmed = String(text || "").trim();
  var files = Array.isArray(attachments) ? attachments : [];
  var requestId = "assistant_guide_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8);
  var optimistic = {
    id: "guidance_pending_" + requestId,
    role: "user",
    content: trimmed,
    attachments: files,
    createdAt: new Date().toISOString(),
    guidance: true,
    optimistic: true,
    clientRequestId: requestId,
  };
  if (trimmed || files.length) projectOptimisticGuidance(engine, setChat, sessionId, optimistic);
  if (connected) {
    try { return await sendDuplexInput(text, files, requestId); }
    catch (_) {}
  }
  try {
    var response = await fallback(requestId);
    if (response && response.userMessage) {
      confirmOptimisticGuidance(engine, setChat, sessionId, response.userMessage, optimistic.id);
    }
    return response;
  } catch (err) {
    removeOptimisticGuidance(engine, setChat, sessionId, [requestId]);
    throw err;
  }
}

async function postVoiceModeControl(controller, enabled, wakeAgent) {
  var payload = { type: "client.voice_mode", enabled: Boolean(enabled), wake_agent: wakeAgent !== false };
  if (controller && controller.sendJson(payload)) return { ok: true, transport: "ws" };
  var resp = await fetch("/api/workbench/assistant/duplex/voice/mode", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return resp.ok ? resp.json() : { ok: false, status: resp.status };
}

var liveVoiceTimestamps = new Map();

function upsertLiveVoiceUserBubble(engine, setChat, sessionId, requestId, patch) {
  if (!requestId) return;
  var createdAt = liveVoiceTimestamps.get(requestId);
  if (!createdAt) {
    createdAt = new Date().toISOString();
    liveVoiceTimestamps.set(requestId, createdAt);
    if (liveVoiceTimestamps.size > 32) liveVoiceTimestamps.delete(liveVoiceTimestamps.keys().next().value);
  }
  var msg = Object.assign({
    id: "voice_live_" + requestId,
    role: "user",
    content: "",
    createdAt: createdAt,
    optimistic: true,
    clientRequestId: requestId,
  }, patch);
  if (engine && typeof engine.recordUserMessage === "function") {
    engine.recordUserMessage(sessionId, msg, msg.id);
  }
  if (typeof setChat === "function") {
    setChat(function (prev) {
      if (!prev || prev.id !== sessionId) return prev;
      return Object.assign({}, prev, { messages: mergeOptimisticGuidanceMessage(prev.messages, msg) });
    });
  }
}

function notifyRecognitionSettled(voiceEngine, reqId) {
  if (voiceEngine && typeof voiceEngine.onRecognitionSettled === "function") {
    voiceEngine.onRecognitionSettled(reqId || "");
  }
}

function handleVoiceTranscriptFrame(voiceEngine, frame, target, sessionId, activeReqs) {
  var reqId = String(frame.client_request_id || "");
  var text = String(frame.text || "").trim();
  notifyRecognitionSettled(voiceEngine, reqId);
  if (activeReqs && reqId) activeReqs.delete(reqId);
  if (!reqId) return;
  if (frame.silence_only || !text) {
    removeOptimisticGuidance(target.engine, target.setChat, sessionId, [reqId]);
  } else {
    upsertLiveVoiceUserBubble(target.engine, target.setChat, sessionId, reqId, { content: text, voiceState: "" });
  }
}

function handleSavedUserMessageFrame(frame, target, sessionId, activeReqs) {
  var savedReqId = String(frame.client_request_id || frame.user_message.clientRequestId || "");
  if (activeReqs && savedReqId) activeReqs.delete(savedReqId);
  confirmOptimisticGuidance(target.engine, target.setChat, sessionId, frame.user_message, savedReqId ? ("voice_live_" + savedReqId) : "");
}

function handleDuplexVoiceFrame(voiceEngine, frame, target, sessionId, activeReqs, onServerVoiceStop) {
  if (!frame) return;
  if (frame.type === "user.message.saved" && frame.user_message) {
    handleSavedUserMessageFrame(frame, target, sessionId, activeReqs);
    return;
  }
  if ((frame.type === "voice.mode.changed" && frame.enabled === false) || frame.type === "voice.unavailable") {
    if (typeof onServerVoiceStop === "function") onServerVoiceStop();
    return;
  }
  if (frame.type === "voice.transcript") {
    handleVoiceTranscriptFrame(voiceEngine, frame, target, sessionId, activeReqs);
    return;
  }
  if (!voiceEngine) return;
  if (frame.type === "voice.audio.meta") voiceEngine.onAudioMeta(frame);
  else if (frame.type === "output.flush") {
    voiceEngine.flushBelow(frame.min_generation || frame.generation || 1, frame.min_audio_epoch || 0);
    notifyRecognitionSettled(voiceEngine, "");
  } else if (frame.type === "arbitration.decided") {
    var d = String(frame.decision || "").toUpperCase();
    if (d === "IGNORE" || d === "IGNORE_ECHO") {
      voiceEngine.setDucked(false);
      notifyRecognitionSettled(voiceEngine, "");
    }
  }
}

function isDuplexPluginAvailable() {
  try {
    var dataSvc = workbenchServices && typeof workbenchServices.data === "function" ? workbenchServices.data() : null;
    var mods = dataSvc && dataSvc.state && Array.isArray(dataSvc.state.pluginModules) ? dataSvc.state.pluginModules : null;
    return mods ? mods.indexOf("duplex") >= 0 : true;
  } catch (_) {
    return true;
  }
}

function showDuplexVoiceStartError(err) {
  var msg = (err && err.message) || String(err || "");
  try {
    workbenchServices.feedback().showToast(
      wbcT("assistant.duplex.voiceStartFailed", "Could not start voice conversation: {error}", { error: msg }),
      "error",
      5000
    );
  } catch (_) {}
}

function createDuplexOpenWaiters() {
  var waiters = new Set();
  function settleAll(kind, value) {
    var list = Array.from(waiters);
    waiters.clear();
    list.forEach(function (entry) {
      clearTimeout(entry.timer);
      entry[kind](value);
    });
  }
  function wait(timeoutMs) {
    return new Promise(function (resolve, reject) {
      var entry = { resolve: resolve, reject: reject, timer: 0 };
      entry.timer = setTimeout(function () {
        if (!waiters.delete(entry)) return;
        reject(new Error("Voice service connection timed out"));
      }, Math.max(500, Number(timeoutMs) || DUPLEX_CONNECT_TIMEOUT_MS));
      waiters.add(entry);
    });
  }
  return {
    wait: wait,
    resolveAll: function () { settleAll("resolve", true); },
    rejectAll: function (err) { settleAll("reject", err || new Error("Voice connection closed")); },
  };
}

function createDuplexManagerState(options) {
  var opts = options && typeof options === "object" ? options : {};
  return {
    sessionId: String(opts.sessionId || ASSISTANT_DUPLEX_SESSION_ID),
    createSocket: opts.createSocket || createDuplexSocketController,
    startEngine: opts.startVoiceEngine || startDuplexVoiceEngine,
    postVoiceMode: opts.postVoiceMode || postVoiceModeControl,
    voiceService: opts.voiceService !== undefined ? opts.voiceService : WbcVoice,
    isPluginEnabled: opts.isPluginEnabled || isDuplexPluginAvailable,
    onError: opts.onError || showDuplexVoiceStartError,
    connectTimeoutMs: opts.connectTimeoutMs || DUPLEX_CONNECT_TIMEOUT_MS,
    bgCloseDelayMs: opts.bgCloseDelayMs != null ? opts.bgCloseDelayMs : DUPLEX_BG_CLOSE_DELAY_MS,
    state: initialDuplexState(),
    voiceStatus: null,
    busy: false,
    speaking: false,
    controller: null,
    helloReceived: false,
    voiceEngine: null,
    voiceHeld: false,
    serverVoiceRequested: false,
    startEpoch: 0,
    bgCloseTimer: 0,
    surfaceHolders: new Set(),
    targetOwner: null,
    target: { engine: null, setChat: null },
    activeLiveVoiceReqs: new Set(),
    listeners: new Set(),
    voiceListeners: new Set(),
    lastVoiceView: null,
    voiceUnsub: null,
    waiters: createDuplexOpenWaiters(),
  };
}

function isDuplexVoiceReady(mgr) {
  if (!mgr.isPluginEnabled()) return false;
  return Boolean(isApiVoiceDuplexReady(mgr.voiceStatus, mgr.state.capabilities));
}

function buildDuplexVoiceView(mgr) {
  return {
    ready: isDuplexVoiceReady(mgr),
    active: Boolean(mgr.state.voiceMode || mgr.voiceEngine),
    busy: Boolean(mgr.busy),
    speaking: Boolean(mgr.speaking),
  };
}

function sameDuplexVoiceView(a, b) {
  return Boolean(a && b && a.ready === b.ready && a.active === b.active && a.busy === b.busy && a.speaking === b.speaking);
}

function buildDuplexSnapshot(mgr) {
  var view = buildDuplexVoiceView(mgr);
  return {
    state: mgr.state,
    voice: Object.assign(view, {
      toggle: mgr.toggleVoiceMode,
      teardownLocalVoice: mgr.teardownLocalVoice,
    }),
  };
}

function emitDuplexManager(mgr) {
  var snap = buildDuplexSnapshot(mgr);
  mgr.listeners.forEach(function (listener) {
    try { listener(snap); } catch (_) {}
  });
  var nextVoice = buildDuplexVoiceView(mgr);
  if (!sameDuplexVoiceView(mgr.lastVoiceView, nextVoice)) {
    mgr.lastVoiceView = nextVoice;
    mgr.voiceListeners.forEach(function (listener) {
      try { listener(nextVoice); } catch (_) {}
    });
  }
}

function ensureDuplexVoiceSubscription(mgr) {
  if (mgr.voiceUnsub || !mgr.voiceService || typeof mgr.voiceService.subscribe !== "function") return;
  mgr.voiceUnsub = mgr.voiceService.subscribe(function (snap) {
    mgr.voiceStatus = (snap && snap.status) || null;
    if (!isApiVoiceDuplexReady(mgr.voiceStatus, mgr.state.capabilities) && (mgr.voiceEngine || mgr.state.voiceMode)) {
      stopDuplexVoiceMode(mgr);
      return;
    }
    emitDuplexManager(mgr);
  });
}

function teardownDuplexLocalVoice(mgr) {
  var active = mgr.voiceEngine;
  mgr.voiceEngine = null;
  if (active) active.stop();
  if (mgr.activeLiveVoiceReqs.size) {
    removeOptimisticGuidance(mgr.target.engine, mgr.target.setChat, mgr.sessionId, Array.from(mgr.activeLiveVoiceReqs));
    mgr.activeLiveVoiceReqs.clear();
  }
  mgr.speaking = false;
  mgr.busy = false;
  mgr.serverVoiceRequested = false;
  if (mgr.state.voiceMode || mgr.state.voiceState !== "idle") {
    mgr.state = Object.assign({}, mgr.state, { voiceMode: false, voiceState: "idle" });
  }
  publishDuplexActivityHint(mgr.sessionId, mgr.controller ? deriveDuplexActivityHint(mgr.state) : null);
  emitDuplexManager(mgr);
}

function releaseDuplexSocketIfIdle(mgr, immediate) {
  if (mgr.surfaceHolders.size > 0 || mgr.voiceHeld || !mgr.controller) return;
  if (!immediate && mgr.bgCloseDelayMs > 0) {
    if (mgr.bgCloseTimer) clearTimeout(mgr.bgCloseTimer);
    mgr.bgCloseTimer = setTimeout(function () {
      mgr.bgCloseTimer = 0;
      releaseDuplexSocketIfIdle(mgr, true);
    }, mgr.bgCloseDelayMs);
    return;
  }
  if (mgr.bgCloseTimer) { clearTimeout(mgr.bgCloseTimer); mgr.bgCloseTimer = 0; }
  var ctrl = mgr.controller;
  mgr.controller = null;
  mgr.helloReceived = false;
  ctrl.close();
  mgr.waiters.rejectAll(new Error("Voice connection closed"));
  mgr.state = initialDuplexState();
  publishDuplexActivityHint(mgr.sessionId, null);
  emitDuplexManager(mgr);
}

function handleDuplexServerVoiceStop(mgr) {
  mgr.startEpoch += 1;
  mgr.voiceHeld = false;
  teardownDuplexLocalVoice(mgr);
  releaseDuplexSocketIfIdle(mgr, true);
}

function handleDuplexSocketFrame(mgr, frame) {
  mgr.state = reduceDuplexFrame(mgr.state, frame);
  if (frame && frame.type === "session.hello") {
    mgr.helloReceived = true;
    mgr.waiters.resolveAll();
  }
  handleDuplexVoiceFrame(mgr.voiceEngine, frame, mgr.target, mgr.sessionId, mgr.activeLiveVoiceReqs, function () {
    handleDuplexServerVoiceStop(mgr);
  });
  var toDrop = optimisticRequestIdsToDropForFrame(frame);
  if (toDrop.length) {
    toDrop.forEach(function (id) { mgr.activeLiveVoiceReqs.delete(id); });
    removeOptimisticGuidance(mgr.target.engine, mgr.target.setChat, mgr.sessionId, toDrop);
  }
  publishDuplexActivityHint(mgr.sessionId, deriveDuplexActivityHint(mgr.state));
  emitDuplexManager(mgr);
  var runHint = typeof duplexFrameRunHintMode === "function" ? duplexFrameRunHintMode(frame) : "";
  if (runHint && mgr.target && typeof mgr.target.onRunHint === "function") {
    mgr.target.onRunHint(runHint, frame);
  }
  if (!mgr.voiceHeld && !mgr.surfaceHolders.size && frame && frame.type === "voice.mode.changed" && frame.enabled === false) {
    releaseDuplexSocketIfIdle(mgr, true);
  }
}

function ensureDuplexSocket(mgr) {
  if (mgr.bgCloseTimer) { clearTimeout(mgr.bgCloseTimer); mgr.bgCloseTimer = 0; }
  if (mgr.controller) return mgr.controller;
  if (mgr.createSocket === createDuplexSocketController && typeof WebSocket !== "function") return null;
  mgr.helloReceived = false;
  mgr.controller = mgr.createSocket(
    mgr.sessionId,
    function (frame) { handleDuplexSocketFrame(mgr, frame); },
    function (connected) {
      if (!connected) {
        mgr.helloReceived = false;
        notifyRecognitionSettled(mgr.voiceEngine, "");
      }
      if (mgr.state.connected !== connected || (!connected && mgr.state.pendingMainTurn)) {
        mgr.state = Object.assign({}, mgr.state, {
          connected: connected,
          pendingMainTurn: connected ? mgr.state.pendingMainTurn : false,
        });
        publishDuplexActivityHint(mgr.sessionId, deriveDuplexActivityHint(mgr.state));
        emitDuplexManager(mgr);
      }
    },
    function (buffer) { if (mgr.voiceEngine) mgr.voiceEngine.onBinaryAudio(buffer); }
  );
  return mgr.controller;
}

function waitForDuplexSocketReady(mgr) {
  var ctrl = ensureDuplexSocket(mgr);
  if (!ctrl) return Promise.reject(new Error("WebSocket is unavailable"));
  if (mgr.state.connected && mgr.helloReceived) return Promise.resolve(true);
  return mgr.waiters.wait(mgr.connectTimeoutMs);
}

function stopDuplexVoiceMode(mgr) {
  mgr.startEpoch += 1;
  var activeCtrl = mgr.controller;
  var shouldNotifyServer = Boolean(mgr.serverVoiceRequested || mgr.state.voiceMode);
  mgr.voiceHeld = false;
  teardownDuplexLocalVoice(mgr);
  if (shouldNotifyServer) {
    mgr.postVoiceMode(activeCtrl, false, false).catch(function () {});
  }
  releaseDuplexSocketIfIdle(mgr, !shouldNotifyServer);
}

function buildDuplexVoiceEngineOptions(mgr) {
  return {
    sendBinary: function (bytes) { return mgr.controller ? mgr.controller.sendBinary(bytes) : false; },
    sendJson: function (payload) { return mgr.controller ? mgr.controller.sendJson(payload) : false; },
    getGeneration: function () { return mgr.state.generation || 1; },
    onSpeakingChange: function (next) {
      mgr.speaking = Boolean(next);
      if (mgr.state.voiceMode) {
        mgr.state = Object.assign({}, mgr.state, { voiceState: mgr.speaking ? "speaking" : "listening" });
        publishDuplexActivityHint(mgr.sessionId, deriveDuplexActivityHint(mgr.state));
      }
      emitDuplexManager(mgr);
    },
    onUtteranceState: function (evt) {
      if (!evt || !evt.requestId) return;
      mgr.activeLiveVoiceReqs.add(evt.requestId);
      upsertLiveVoiceUserBubble(mgr.target.engine, mgr.target.setChat, mgr.sessionId, evt.requestId, { voiceState: evt.phase });
    },
    onExternalStop: function () { stopDuplexVoiceMode(mgr); },
  };
}

async function ensureDuplexVoiceReadyForStart(mgr) {
  ensureDuplexVoiceSubscription(mgr);
  if (!isDuplexVoiceReady(mgr) && mgr.voiceService && typeof mgr.voiceService.refresh === "function") {
    var refreshed = await mgr.voiceService.refresh(false).catch(function () { return null; });
    if (refreshed) mgr.voiceStatus = refreshed;
  }
  return isDuplexVoiceReady(mgr);
}

async function activateDuplexVoiceEngine(mgr, myEpoch, createdEngine) {
  if (myEpoch !== mgr.startEpoch || !mgr.voiceHeld) {
    if (createdEngine) createdEngine.stop();
    return false;
  }
  if (mgr.state.capabilities && mgr.state.capabilities.voice_duplex === false) {
    throw new Error(wbcT("topbar.voiceModelsNotReady", "Configure speech recognition and playback first"));
  }
  mgr.voiceEngine = createdEngine;
  mgr.serverVoiceRequested = true;
  mgr.state = Object.assign({}, mgr.state, { voiceMode: true, voiceState: "listening" });
  publishDuplexActivityHint(mgr.sessionId, deriveDuplexActivityHint(mgr.state));
  emitDuplexManager(mgr);
  var result = await mgr.postVoiceMode(mgr.controller, true, true);
  if (myEpoch !== mgr.startEpoch || !mgr.voiceHeld) return false;
  if (result && result.ok === false) {
    stopDuplexVoiceMode(mgr);
    return false;
  }
  return true;
}

async function startDuplexVoiceMode(mgr) {
  if (mgr.busy) return false;
  if (mgr.voiceEngine || mgr.state.voiceMode) return true;
  if (!(await ensureDuplexVoiceReadyForStart(mgr))) return false;
  var myEpoch = (mgr.startEpoch += 1);
  mgr.busy = true;
  mgr.voiceHeld = true;
  emitDuplexManager(mgr);
  if (mgr.voiceService && typeof mgr.voiceService.stop === "function") mgr.voiceService.stop();
  var createdEngine = null;
  try {
    var settled = await Promise.allSettled([
      waitForDuplexSocketReady(mgr),
      mgr.startEngine(buildDuplexVoiceEngineOptions(mgr)),
    ]);
    if (settled[1].status === "fulfilled") createdEngine = settled[1].value;
    if (settled[0].status === "rejected") throw settled[0].reason;
    if (settled[1].status === "rejected") throw settled[1].reason;
    return await activateDuplexVoiceEngine(mgr, myEpoch, createdEngine);
  } catch (err) {
    if (createdEngine && createdEngine !== mgr.voiceEngine) createdEngine.stop();
    stopDuplexVoiceMode(mgr);
    mgr.onError(err);
    return false;
  } finally {
    if (myEpoch === mgr.startEpoch) {
      mgr.busy = false;
      emitDuplexManager(mgr);
    }
  }
}

function toggleDuplexVoiceMode(mgr) {
  if (mgr.busy) return Promise.resolve(false);
  if (mgr.voiceEngine || mgr.state.voiceMode) {
    stopDuplexVoiceMode(mgr);
    return Promise.resolve(false);
  }
  return startDuplexVoiceMode(mgr);
}

function createAssistantDuplexManager(options) {
  var mgr = createDuplexManagerState(options);
  mgr.toggleVoiceMode = function () { return toggleDuplexVoiceMode(mgr); };
  mgr.teardownLocalVoice = function () { teardownDuplexLocalVoice(mgr); };

  function attachSurface(token, targetObj) {
    mgr.surfaceHolders.add(token);
    mgr.targetOwner = token;
    mgr.target = targetObj || { engine: null, setChat: null };
    ensureDuplexVoiceSubscription(mgr);
    ensureDuplexSocket(mgr);
    publishDuplexActivityHint(mgr.sessionId, deriveDuplexActivityHint(mgr.state));
    emitDuplexManager(mgr);
    return function () {
      mgr.surfaceHolders.delete(token);
      if (mgr.targetOwner === token) {
        mgr.targetOwner = null;
        mgr.target = { engine: null, setChat: null };
      }
      releaseDuplexSocketIfIdle(mgr, true);
    };
  }

  return {
    snapshot: function () { return buildDuplexSnapshot(mgr); },
    voiceSnapshot: function () { return buildDuplexVoiceView(mgr); },
    subscribe: function (listener) {
      ensureDuplexVoiceSubscription(mgr);
      mgr.listeners.add(listener);
      listener(buildDuplexSnapshot(mgr));
      return function () { mgr.listeners.delete(listener); };
    },
    subscribeVoice: function (listener) {
      ensureDuplexVoiceSubscription(mgr);
      mgr.voiceListeners.add(listener);
      var current = buildDuplexVoiceView(mgr);
      mgr.lastVoiceView = current;
      listener(current);
      return function () { mgr.voiceListeners.delete(listener); };
    },
    attachSurface: attachSurface,
    updateTarget: function (token, targetObj) {
      if (mgr.targetOwner === token) mgr.target = targetObj || { engine: null, setChat: null };
    },
    canToggleVoice: function () {
      ensureDuplexVoiceSubscription(mgr);
      return Boolean(isDuplexVoiceReady(mgr) || mgr.voiceEngine || mgr.state.voiceMode);
    },
    startVoiceMode: function () { return startDuplexVoiceMode(mgr); },
    stopVoiceMode: function () { stopDuplexVoiceMode(mgr); },
    toggleVoiceMode: mgr.toggleVoiceMode,
    sendWatermark: function (payload) {
      return mgr.controller ? mgr.controller.sendJson(payload) : false;
    },
    sendDuplexInput: function (text, attachments, requestId, runtime) {
      return postDuplexInputPayload(
        mgr.controller,
        buildDuplexInputPayload(text, attachments, requestId, runtime, mgr.state.generation)
      );
    },
    dismissSideReply: function (sideId) {
      mgr.state = Object.assign({}, mgr.state, {
        sideReplies: mgr.state.sideReplies.filter(function (item) { return item.sideId !== sideId; }),
      });
      emitDuplexManager(mgr);
    },
    clearSideReplies: function () {
      if (!mgr.state.sideReplies.length) return;
      mgr.state = Object.assign({}, mgr.state, { sideReplies: [] });
      emitDuplexManager(mgr);
    },
    clearPendingMainTurn: function () {
      if (!mgr.state.pendingMainTurn) return;
      mgr.state = Object.assign({}, mgr.state, { pendingMainTurn: false });
      publishDuplexActivityHint(mgr.sessionId, deriveDuplexActivityHint(mgr.state));
      emitDuplexManager(mgr);
    },
    hasSocket: function () { return Boolean(mgr.controller); },
  };
}

var assistantDuplexManager = createAssistantDuplexManager();

var AssistantDuplexVoice = {
  snapshot: function () { return assistantDuplexManager.voiceSnapshot(); },
  subscribe: function (listener) { return assistantDuplexManager.subscribeVoice(listener); },
  canToggle: function () { return assistantDuplexManager.canToggleVoice(); },
  toggle: function () { return assistantDuplexManager.toggleVoiceMode(); },
  start: function () { return assistantDuplexManager.startVoiceMode(); },
  stop: function () { return assistantDuplexManager.stopVoiceMode(); },
};

function inactiveDuplexSnapshot() {
  return { state: initialDuplexState(), voice: INACTIVE_DUPLEX_VOICE };
}

function useAssistantDuplex({ sessionId, enabled, runtime, engine, setChat, onRunHint }) {
  var activeSession = Boolean(enabled && sessionId === ASSISTANT_DUPLEX_SESSION_ID);
  var [snap, setSnap] = React.useState(function () {
    return activeSession ? assistantDuplexManager.snapshot() : inactiveDuplexSnapshot();
  });
  var tokenRef = React.useRef(null);
  if (!tokenRef.current) tokenRef.current = {};
  var lastWatermarkCharsRef = React.useRef(-1);
  var targetRef = React.useRef({ engine: engine, setChat: setChat, onRunHint: onRunHint });
  targetRef.current = { engine: engine, setChat: setChat, onRunHint: onRunHint };
  if (activeSession) assistantDuplexManager.updateTarget(tokenRef.current, targetRef.current);

  React.useEffect(function () {
    if (!activeSession) {
      setSnap(inactiveDuplexSnapshot());
      return undefined;
    }
    var unsub = assistantDuplexManager.subscribe(setSnap);
    var detach = assistantDuplexManager.attachSurface(tokenRef.current, targetRef.current);
    return function () {
      detach();
      unsub();
    };
  }, [activeSession]);

  React.useEffect(function () {
    if (!activeSession || !snap.state.connected || !runtime) return;
    var text = String(runtime.text || runtime.reply || "");
    if (!text || text.length === lastWatermarkCharsRef.current) return;
    lastWatermarkCharsRef.current = text.length;
    assistantDuplexManager.sendWatermark({
      type: "client.watermark",
      utterance_id: String(runtime.runId || ""),
      generation: snap.state.generation,
      rendered_chars: text.length,
    });
  }, [activeSession, snap.state.connected, snap.state.generation, runtime]);

  React.useEffect(function () {
    if (!activeSession || !snap.state.pendingMainTurn) return undefined;
    if (runtime && !runtime.reconnecting) {
      assistantDuplexManager.clearPendingMainTurn();
      return undefined;
    }
    var timer = setTimeout(function () { assistantDuplexManager.clearPendingMainTurn(); }, 15000);
    return function () { clearTimeout(timer); };
  }, [activeSession, snap.state.pendingMainTurn, runtime && !runtime.reconnecting]);

  function sendDuplexInput(text, attachments, requestId) {
    return assistantDuplexManager.sendDuplexInput(text, attachments, requestId, runtime);
  }
  function submitGuidance(text, attachments, fallback) {
    return submitOptimisticGuidance({
      sessionId: sessionId, text: text, attachments: attachments, connected: snap.state.connected,
      sendDuplexInput: sendDuplexInput, fallback: fallback, engine: targetRef.current.engine, setChat: targetRef.current.setChat,
    });
  }

  return {
    state: snap.state,
    voice: snap.voice,
    sendDuplexInput: sendDuplexInput,
    submitGuidance: submitGuidance,
    dismissSideReply: assistantDuplexManager.dismissSideReply,
    clearSideReplies: assistantDuplexManager.clearSideReplies,
  };
}

function copySideReplyText(text) {
  var value = String(text || "");
  if (typeof window !== "undefined" && window.cyrene && typeof window.cyrene.writeClipboardText === "function") {
    window.cyrene.writeClipboardText(value);
    return Promise.resolve();
  }
  if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    return navigator.clipboard.writeText(value);
  }
  return Promise.resolve();
}

function AssistantDuplexSideAnswerBody({ text, streaming }) {
  var bodyHtml = React.useMemo(function () {
    if (!text) return "";
    return typeof wbcRenderMarkdown === "function" ? wbcRenderMarkdown(text, { interactive: !streaming }) : "";
  }, [text, streaming]);
  if (!text) {
    return <div className="assistant-duplex-side-loading" role="status">
      <span className="assistant-duplex-side-spinner" aria-hidden="true" />
      <span>{wbcT("assistant.duplex.sideReplyLoading", "Checking quickly…")}</span>
    </div>;
  }
  if (!bodyHtml) return <div className="wbc-msg-body">{text}</div>;
  return <div className={"wbc-msg-body markdown" + (streaming ? " streaming" : "")} dangerouslySetInnerHTML={{ __html: bodyHtml }} />;
}

function resolveSideSpeakState(sideId, text, voiceSnapshot) {
  var status = voiceSnapshot ? voiceSnapshot.status : null;
  var canSpeak = Boolean(text && status && status.tts_ready && WbcVoice && typeof WbcVoice.speak === "function");
  if (!canSpeak) return null;
  var key = "side:" + String(sideId || "");
  var speaking = voiceSnapshot.activeKey === key;
  return {
    key: key,
    speaking: speaking,
    label: speaking ? wbcT("workbenchChat.voicePlaybackStop", "Stop reading") : wbcT("workbenchChat.voicePlayback", "Read aloud"),
  };
}

function AssistantDuplexSideSpeakButton({ sideId, text, voiceSnapshot }) {
  var info = resolveSideSpeakState(sideId, text, voiceSnapshot);
  if (!info) return null;
  var browserSvc = workbenchServices && typeof workbenchServices.browser === "function" ? workbenchServices.browser() : null;
  var BrowserIcon = browserSvc ? browserSvc.Icon : null;
  return <button
    type="button"
    className={"wbc-msg-action" + (info.speaking ? " is-speaking" : "")}
    onClick={function () { WbcVoice.speak(text, info.key); }}
    title={info.label}
    aria-label={info.label}
  >
    {BrowserIcon ? <BrowserIcon name={info.speaking ? "muted" : "volume"} size={14} /> : null}
  </button>;
}

function AssistantDuplexSideAnswerFooter({ sideId, text, timeLabel, copied, onCopy, onDismiss, voiceSnapshot }) {
  var dismissLabel = wbcT("assistant.duplex.dismissSideReply", "Dismiss side reply");
  var icons = WBC_ICONS || {};
  return <div className="wbc-msg-foot">
    <AssistantDuplexSideSpeakButton sideId={sideId} text={text} voiceSnapshot={voiceSnapshot} />
    <button type="button" className="wbc-msg-action" onClick={onCopy} title={wbcT("workbenchChat.copy", "Copy")}>
      {copied ? icons.check : icons.copy}
    </button>
    {timeLabel ? <time>{timeLabel}</time> : null}
    {onDismiss && (
      <button type="button" className="wbc-msg-action assistant-duplex-side-item-dismiss" aria-label={dismissLabel} title={dismissLabel} onClick={function () { onDismiss(sideId); }}>
        {icons.x || "×"}
      </button>
    )}
  </div>;
}

function AssistantDuplexSideExchange({ item, onDismiss, voiceSnapshot }) {
  var [copied, setCopied] = React.useState(false);
  var timeLabel = React.useMemo(function () {
    return item.createdAt && typeof wbcFormatTime === "function" ? wbcFormatTime(item.createdAt) : "";
  }, [item.createdAt]);
  function onCopy() {
    copySideReplyText(item.text).then(function () {
      setCopied(true);
      setTimeout(function () { setCopied(false); }, 1600);
    }).catch(function () {});
  }
  var replyText = String(item.text || "");
  return <article className="assistant-duplex-side-exchange">
    {item.question ? (
      <div className="wbc-msg user">
        <div className="wbc-msg-row">
          {timeLabel ? <time>{timeLabel}</time> : null}
          <div className="wbc-bubble"><p>{item.question}</p></div>
        </div>
      </div>
    ) : null}
    <div className="wbc-msg assistant">
      <AssistantDuplexSideAnswerBody text={replyText} streaming={Boolean(item.streaming)} />
      {!item.streaming && (
        <AssistantDuplexSideAnswerFooter sideId={item.sideId} text={replyText} timeLabel={timeLabel} copied={copied} onCopy={onCopy} onDismiss={onDismiss} voiceSnapshot={voiceSnapshot} />
      )}
    </div>
  </article>;
}

function AssistantDuplexSideReplies({ sideReplies, onDismissSideReply }) {
  var list = Array.isArray(sideReplies) ? sideReplies : [];
  var scrollRef = React.useRef(null);
  var [voiceSnapshot, setVoiceSnapshot] = React.useState(null);
  var lastTextLen = list.length ? String((list[list.length - 1] && list[list.length - 1].text) || "").length : 0;

  React.useEffect(function () {
    if (!WbcVoice || typeof WbcVoice.subscribe !== "function") return;
    return WbcVoice.subscribe(setVoiceSnapshot);
  }, []);

  React.useEffect(function () {
    var node = scrollRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [list.length, lastTextLen]);

  if (!list.length) return null;
  return <section
    className="wbc-side-agent-split assistant-duplex-side-split"
    role="complementary"
    aria-label={wbcT("assistant.duplex.sidePaneTitle", "Side conversation")}
    aria-live="polite"
  >
    <div ref={scrollRef} className="assistant-duplex-side-scroll">
      {list.map(function (item) {
        return <AssistantDuplexSideExchange key={item.sideId} item={item} onDismiss={onDismissSideReply} voiceSnapshot={voiceSnapshot} />;
      })}
    </div>
  </section>;
}

export {
  AssistantDuplexSideReplies,
  AssistantDuplexVoice,
  AssistantDuplexVoiceButton,
  DuplexWaveIcon,
  createAssistantDuplexManager,
  useAssistantDuplex,
};
