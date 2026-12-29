import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbcT } from "./core.jsx"
import { WBC_ICONS } from "./icons.jsx"
import { wbcFormatTime, wbcRenderMarkdown } from "./runtime-timeline.jsx"
import { WbcVoice } from "./voice.jsx"
import {
  buildDuplexWsUrl,
  deriveDuplexActivityHint,
  dropOptimisticGuidanceMessages,
  initialDuplexState,
  isApiVoiceDuplexReady,
  mergeOptimisticGuidanceMessage,
  optimisticRequestIdsToDropForFrame,
  reduceDuplexFrame,
} from "./assistant-duplex-state.mjs"
import { AssistantDuplexVoiceButton, startDuplexVoiceEngine } from "./assistant-duplex-voice.jsx"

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
  if (frame.type === "voice.mode.changed" && frame.enabled === false) {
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

function useAssistantDuplexVoice({ enabled, sessionId, state, setState, controllerRef, voiceEngineRef, targetRef, activeLiveVoiceReqsRef }) {
  var [voiceStatus, setVoiceStatus] = React.useState(null);
  var [busy, setBusy] = React.useState(false);
  var [speaking, setSpeaking] = React.useState(false);
  var genRef = React.useRef(state.generation);
  genRef.current = state.generation;

  React.useEffect(function () {
    if (!enabled || !WbcVoice || typeof WbcVoice.subscribe !== "function") return;
    return WbcVoice.subscribe(function (snap) { setVoiceStatus((snap && snap.status) || null); });
  }, [enabled]);

  function teardownLocalVoice() {
    var active = voiceEngineRef.current;
    voiceEngineRef.current = null;
    if (active) active.stop();
    if (activeLiveVoiceReqsRef.current && activeLiveVoiceReqsRef.current.size) {
      removeOptimisticGuidance(targetRef.current.engine, targetRef.current.setChat, sessionId, Array.from(activeLiveVoiceReqsRef.current));
      activeLiveVoiceReqsRef.current.clear();
    }
    setSpeaking(false);
    setBusy(false);
    setState(function (prev) { return prev.voiceMode ? Object.assign({}, prev, { voiceMode: false, voiceState: "idle" }) : prev; });
  }

  function stopVoiceMode() {
    teardownLocalVoice();
    postVoiceModeControl(controllerRef.current, false, false).catch(function () {});
  }

  React.useEffect(function () {
    if (!enabled && voiceEngineRef.current) stopVoiceMode();
    return function () {
      if (voiceEngineRef.current) { voiceEngineRef.current.stop(); voiceEngineRef.current = null; }
    };
  }, [enabled]);

  async function toggle() {
    if (busy) return;
    if (voiceEngineRef.current || state.voiceMode) { stopVoiceMode(); return; }
    setBusy(true);
    if (WbcVoice && typeof WbcVoice.stop === "function") WbcVoice.stop();
    try {
      var engine = await startDuplexVoiceEngine({
        sendBinary: function (bytes) { return controllerRef.current ? controllerRef.current.sendBinary(bytes) : false; },
        sendJson: function (payload) { return controllerRef.current ? controllerRef.current.sendJson(payload) : false; },
        getGeneration: function () { return genRef.current || 1; },
        onSpeakingChange: function (next) {
          setSpeaking(next);
          setState(function (prev) { return prev.voiceMode ? Object.assign({}, prev, { voiceState: next ? "speaking" : "listening" }) : prev; });
        },
        onUtteranceState: function (evt) {
          if (!evt || !evt.requestId) return;
          if (activeLiveVoiceReqsRef.current) activeLiveVoiceReqsRef.current.add(evt.requestId);
          upsertLiveVoiceUserBubble(targetRef.current.engine, targetRef.current.setChat, sessionId, evt.requestId, { voiceState: evt.phase });
        },
        onExternalStop: stopVoiceMode,
      });
      voiceEngineRef.current = engine;
      setState(function (prev) { return Object.assign({}, prev, { voiceMode: true, voiceState: "listening" }); });
      var result = await postVoiceModeControl(controllerRef.current, true, true);
      if (result && result.ok === false) stopVoiceMode();
    } catch (err) {
      stopVoiceMode();
      var msg = (err && err.message) || String(err || "");
      try {
        workbenchServices.feedback().showToast(
          wbcT("assistant.duplex.voiceStartFailed", "Could not start voice conversation: {error}", { error: msg }),
          "error",
          5000
        );
      } catch (_) {}
    } finally {
      setBusy(false);
    }
  }

  var ready = Boolean(enabled && isApiVoiceDuplexReady(voiceStatus, state.capabilities));
  return { ready: ready, active: Boolean(state.voiceMode || voiceEngineRef.current), busy: busy, speaking: speaking, toggle: toggle, teardownLocalVoice: teardownLocalVoice };
}

function useDuplexSocketLifecycle({ sessionId, enabled, setState, controllerRef, voiceEngineRef, targetRef, activeLiveVoiceReqsRef, onServerVoiceStopRef }) {
  React.useEffect(function () {
    if (!enabled || sessionId !== "assistant_global" || typeof WebSocket !== "function") {
      setState(initialDuplexState);
      return;
    }
    var ctrl = createDuplexSocketController(
      sessionId,
      function (frame) {
        setState(function (prev) { return reduceDuplexFrame(prev, frame); });
        handleDuplexVoiceFrame(voiceEngineRef.current, frame, targetRef.current, sessionId, activeLiveVoiceReqsRef.current, onServerVoiceStopRef && onServerVoiceStopRef.current);
        var toDrop = optimisticRequestIdsToDropForFrame(frame);
        if (toDrop.length) {
          toDrop.forEach(function (id) { activeLiveVoiceReqsRef.current.delete(id); });
          removeOptimisticGuidance(targetRef.current.engine, targetRef.current.setChat, sessionId, toDrop);
        }
      },
      function (connected) {
        if (!connected) notifyRecognitionSettled(voiceEngineRef.current, "");
        setState(function (prev) { return prev.connected === connected ? prev : Object.assign({}, prev, { connected: connected }); });
      },
      function (buffer) { if (voiceEngineRef.current) voiceEngineRef.current.onBinaryAudio(buffer); }
    );
    controllerRef.current = ctrl;
    return function () { controllerRef.current = null; ctrl.close(); publishDuplexActivityHint(sessionId, null); };
  }, [sessionId, enabled]);
}

function useAssistantDuplex({ sessionId, enabled, runtime, engine, setChat }) {
  var [state, setState] = React.useState(initialDuplexState);
  var controllerRef = React.useRef(null);
  var voiceEngineRef = React.useRef(null);
  var activeLiveVoiceReqsRef = React.useRef(new Set());
  var lastWatermarkCharsRef = React.useRef(-1);
  var targetRef = React.useRef({ engine: engine, setChat: setChat });
  targetRef.current = { engine: engine, setChat: setChat };
  var voice = useAssistantDuplexVoice({
    enabled: enabled, sessionId: sessionId, state: state, setState: setState,
    controllerRef: controllerRef, voiceEngineRef: voiceEngineRef, targetRef: targetRef, activeLiveVoiceReqsRef: activeLiveVoiceReqsRef,
  });
  var onServerVoiceStopRef = React.useRef(voice.teardownLocalVoice);
  onServerVoiceStopRef.current = voice.teardownLocalVoice;
  useDuplexSocketLifecycle({ sessionId: sessionId, enabled: enabled, setState: setState, controllerRef: controllerRef, voiceEngineRef: voiceEngineRef, targetRef: targetRef, activeLiveVoiceReqsRef: activeLiveVoiceReqsRef, onServerVoiceStopRef: onServerVoiceStopRef });

  React.useEffect(function () {
    publishDuplexActivityHint(sessionId, enabled ? deriveDuplexActivityHint(state) : null);
  }, [sessionId, enabled, state]);

  React.useEffect(function () {
    if (!enabled || !state.connected || !runtime) return;
    var text = String(runtime.text || runtime.reply || "");
    if (!text || text.length === lastWatermarkCharsRef.current) return;
    lastWatermarkCharsRef.current = text.length;
    if (controllerRef.current) {
      controllerRef.current.sendJson({ type: "client.watermark", utterance_id: String(runtime.runId || ""), generation: state.generation, rendered_chars: text.length });
    }
  }, [enabled, state.connected, state.generation, runtime]);

  function sendDuplexInput(text, attachments, requestId) {
    return postDuplexInputPayload(controllerRef.current, buildDuplexInputPayload(text, attachments, requestId, runtime, state.generation));
  }
  function dismissSideReply(sideId) {
    setState(function (prev) { return Object.assign({}, prev, { sideReplies: prev.sideReplies.filter(function (item) { return item.sideId !== sideId; }) }); });
  }
  function clearSideReplies() {
    setState(function (prev) { return prev.sideReplies.length ? Object.assign({}, prev, { sideReplies: [] }) : prev; });
  }
  function submitGuidance(text, attachments, fallback) {
    return submitOptimisticGuidance({
      sessionId: sessionId, text: text, attachments: attachments, connected: state.connected,
      sendDuplexInput: sendDuplexInput, fallback: fallback, engine: targetRef.current.engine, setChat: targetRef.current.setChat,
    });
  }

  return { state: state, voice: voice, sendDuplexInput: sendDuplexInput, submitGuidance: submitGuidance, dismissSideReply: dismissSideReply, clearSideReplies: clearSideReplies };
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

export { AssistantDuplexSideReplies, AssistantDuplexVoiceButton, useAssistantDuplex };
