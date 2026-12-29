const BINARY_MAGIC = [0x43, 0x59, 0x44, 0x58]; // "CYDX"
const BINARY_HEADER_BYTES = 16;
const BINARY_FRAME_AUDIO_UP = 0x01;
const BINARY_FRAME_AUDIO_DOWN = 0x02;

function hashUtteranceId(requestId) {
  var text = String(requestId || "");
  var hash = 2166136261;
  for (var i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 16777619) >>> 0;
  }
  return (hash & 0xFFFF) || 1;
}

function packDuplexBinaryFrame({ kind, generation = 1, utteranceHash = 0, seq = 0, payload, flags = 0 }) {
  var body = payload instanceof Uint8Array ? payload : new Uint8Array(payload || 0);
  var out = new Uint8Array(BINARY_HEADER_BYTES + body.byteLength);
  var view = new DataView(out.buffer);
  for (var i = 0; i < 4; i += 1) out[i] = BINARY_MAGIC[i];
  view.setUint8(4, Number(kind) & 0xFF);
  view.setUint8(5, Number(flags) & 0xFF);
  view.setUint32(6, Number(generation) >>> 0, false);
  view.setUint16(10, Number(utteranceHash) & 0xFFFF, false);
  view.setUint16(12, Number(seq) & 0xFFFF, false);
  view.setUint16(14, 0, false);
  out.set(body, BINARY_HEADER_BYTES);
  return out;
}

function unpackDuplexBinaryFrame(input) {
  if (!input) return null;
  var bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
  if (bytes.byteLength < BINARY_HEADER_BYTES) return null;
  for (var i = 0; i < 4; i += 1) {
    if (bytes[i] !== BINARY_MAGIC[i]) return null;
  }
  var view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return {
    kind: view.getUint8(4),
    flags: view.getUint8(5),
    generation: view.getUint32(6, false),
    utteranceHash: view.getUint16(10, false),
    seq: view.getUint16(12, false),
    payload: bytes.subarray(BINARY_HEADER_BYTES),
  };
}

function isApiVoiceDuplexReady(voiceStatus, duplexCapabilities) {
  if (voiceStatus && typeof voiceStatus === "object" && ("asr_provider" in voiceStatus || "tts_provider" in voiceStatus)) {
    var asrProvider = String(voiceStatus.asr_provider || "local").toLowerCase();
    var ttsProvider = String(voiceStatus.tts_provider || "local").toLowerCase();
    return Boolean(voiceStatus.asr_ready) && asrProvider !== "local"
      && Boolean(voiceStatus.tts_ready) && ttsProvider !== "local";
  }
  return Boolean(duplexCapabilities && duplexCapabilities.voice_duplex);
}

const ACTIVE_STATUSES = new Set([
  "accepted",
  "running",
  "holding",
  "waiting_clarification",
  "waiting_permission",
  "cancelling",
]);

function initialDuplexState() {
  return {
    connected: false,
    generation: 1,
    floorState: "idle",
    voiceMode: false,
    voiceState: "idle",
    voiceTranscript: "",
    capabilities: { text_duplex: false, voice_duplex: false, voice_policy: "api_only" },
    tasks: {},
    sideReplies: [],
    pendingStatus: "",
    pendingMainTurn: false,
    lastDecision: "",
    lastSeq: 0,
  };
}

function activeDuplexTasks(state) {
  var tasks = (state && state.tasks) || {};
  return Object.values(tasks).filter(function (task) {
    return task && ACTIVE_STATUSES.has(String(task.status || ""));
  });
}

function deriveDuplexActivityHint(state) {
  if (!state) return null;
  var tasks = activeDuplexTasks(state);
  if (tasks.some(function (t) { return t.status === "waiting_permission" || t.status === "waiting_clarification"; })) {
    return "waiting";
  }
  if (state.voiceMode && state.voiceState === "speaking") return "replying";
  var streamingSide = Array.isArray(state.sideReplies) && state.sideReplies.some(function (s) { return s && s.streaming; });
  if (state.pendingStatus || state.pendingMainTurn || streamingSide || (state.voiceMode && state.voiceState === "waking")) return "thinking";
  if (tasks.length > 0) return "tool";
  if (state.lastDecision === "PREEMPT_STOP") return "stopped";
  return null;
}

function buildDuplexWsUrl(loc, sessionId, lastSeq) {
  var originLoc = loc || { protocol: "http:", host: "127.0.0.1:4242" };
  var proto = originLoc.protocol === "https:" ? "wss:" : "ws:";
  var seq = Math.max(0, Number(lastSeq) || 0);
  var query = seq > 0 ? ("?last_event_seq=" + encodeURIComponent(seq)) : "";
  return proto + "//" + originLoc.host + "/api/workbench/chats/" + encodeURIComponent(sessionId) + "/duplex" + query;
}

function mergeTaskMap(existing, list) {
  var next = Object.assign({}, existing || {});
  (Array.isArray(list) ? list : []).forEach(function (item) {
    if (item && item.task_id) next[item.task_id] = item;
  });
  return next;
}

function upsertSideReply(list, patch) {
  var items = Array.isArray(list) ? list.slice() : [];
  var idx = items.findIndex(function (item) { return item.sideId === patch.sideId; });
  if (idx >= 0) {
    items[idx] = Object.assign({}, items[idx], patch);
  } else {
    items.push(patch);
  }
  return items.slice(-20);
}

function reduceSideFrame(state, _base, frame) {
  var sideId = String(frame.side_id || "");
  if (!sideId) return state;
  if (frame.type === "side.reply.start") {
    var ts = Number(frame.ts_ms);
    var createdAt = Number.isFinite(ts) && ts > 0 ? new Date(ts).toISOString() : new Date().toISOString();
    return Object.assign({}, state, {
      pendingMainTurn: false,
      sideReplies: upsertSideReply(state.sideReplies, {
        sideId: sideId,
        question: String(frame.question || ""),
        text: "",
        streaming: true,
        createdAt: createdAt,
        generation: Number(frame.generation || state.generation),
      }),
    });
  }
  if (frame.type === "side.reply.delta") {
    var existing = state.sideReplies.find(function (item) { return item.sideId === sideId; });
    var nextText = (existing ? existing.text : "") + String(frame.delta || "");
    return Object.assign({}, state, {
      sideReplies: upsertSideReply(state.sideReplies, { sideId: sideId, text: nextText, streaming: true }),
    });
  }
  return Object.assign({}, state, {
    sideReplies: upsertSideReply(state.sideReplies, {
      sideId: sideId,
      text: String(frame.text || ""),
      streaming: false,
    }),
  });
}

function reduceHello(next, base, frame) {
  var floorState = String(frame.floor_state || "idle");
  return Object.assign(next, {
    connected: true,
    floorState: floorState,
    voiceMode: Boolean(frame.voice_mode),
    voiceState: frame.voice_mode ? "listening" : "idle",
    capabilities: Object.assign({}, base.capabilities, frame.capabilities || {}),
    tasks: mergeTaskMap({}, frame.tasks),
    pendingMainTurn: floorState === "idle" ? false : Boolean(base.pendingMainTurn),
    lastDecision: "",
  });
}

function reduceVoiceModeChanged(next, base, frame) {
  var enabled = frame.enabled === true;
  var voiceState = enabled ? String(frame.state || "listening") : "idle";
  return Object.assign(next, {
    voiceMode: enabled,
    voiceState: voiceState,
    pendingMainTurn: !enabled ? false : (voiceState === "waking" ? true : Boolean(base.pendingMainTurn)),
    capabilities: Object.assign({}, base.capabilities, frame.capabilities || {}),
  });
}

function reduceVoiceTranscript(next, base, frame) {
  var text = String(frame.text || "");
  var cleared = Boolean(frame.silence_only || !text.trim());
  var pendingMain = cleared ? false : (frame.is_final === false ? Boolean(base.pendingMainTurn) : true);
  return Object.assign(next, { voiceTranscript: text, pendingMainTurn: pendingMain });
}

function reduceVoiceUnavailable(next, base, frame) {
  return Object.assign(next, {
    voiceMode: false,
    voiceState: "idle",
    pendingMainTurn: false,
    capabilities: Object.assign({}, base.capabilities, frame.capabilities || {}, { voice_duplex: false }),
  });
}

function reduceAdmitted(next, base, frame) {
  var active = frame.state === "listening" || frame.state === "arbitrating";
  var pendingMain = active || frame.state === "direct";
  return Object.assign(next, {
    pendingStatus: active ? String(frame.state) : "",
    pendingMainTurn: pendingMain ? true : Boolean(base.pendingMainTurn),
    lastDecision: "",
  });
}

const MAIN_RUN_START_DECISIONS = new Set([
  "DIRECT",
  "COALESCED_FOLLOWUP",
  "PREEMPT_PIVOT",
  "ANSWER_PENDING",
]);

function reduceDecided(next, _base, frame) {
  var decision = String(frame.decision || "").trim().toUpperCase();
  return Object.assign(next, {
    pendingStatus: "",
    pendingMainTurn: MAIN_RUN_START_DECISIONS.has(decision),
    lastDecision: decision,
  });
}

function reduceFlush(next, base, frame) {
  var reason = String(frame && frame.reason || "");
  var stopPending = reason === "voice_mode_stopped" || reason === "mute_speech_keep_working";
  return Object.assign(next, {
    pendingStatus: "",
    pendingMainTurn: stopPending ? false : Boolean(base.pendingMainTurn),
  });
}

function reduceAssistantDone(next) {
  return Object.assign(next, { pendingMainTurn: false });
}

function reduceTaskPatch(next, base, frame) {
  if (!frame.task || !frame.task.task_id) return next;
  return Object.assign(next, {
    tasks: mergeTaskMap(base.tasks, [frame.task]),
    lastDecision: ACTIVE_STATUSES.has(String(frame.task.status || "")) ? "" : next.lastDecision,
  });
}

const FRAME_REDUCERS = Object.freeze({
  "session.hello": reduceHello,
  "input.admitted": reduceAdmitted,
  "arbitration.decided": reduceDecided,
  "output.flush": reduceFlush,
  "task.ledger.patch": reduceTaskPatch,
  "side.reply.start": reduceSideFrame,
  "side.reply.delta": reduceSideFrame,
  "side.reply.done": reduceSideFrame,
  "voice.mode.changed": reduceVoiceModeChanged,
  "voice.transcript": reduceVoiceTranscript,
  "voice.unavailable": reduceVoiceUnavailable,
  "assistant.done": reduceAssistantDone,
});

function nextGeneration(baseGen, frame) {
  var candidate = Number(frame.session_generation) || Number(frame.generation) || Number(frame.min_generation) || 0;
  return Math.max(baseGen || 1, candidate);
}

function reduceDuplexFrame(state, frame) {
  if (!frame || typeof frame !== "object") return state;
  var base = state || initialDuplexState();
  var seq = Math.max(base.lastSeq || 0, Number(frame.seq) || 0);
  var gen = nextGeneration(base.generation, frame);
  var next = Object.assign({}, base, { lastSeq: seq, generation: gen });
  var handler = FRAME_REDUCERS[String(frame.type || "")];
  return handler ? handler(next, base, frame, seq, gen) : next;
}

const MAIN_THREAD_DECISIONS = new Set([
  "DIRECT",
  "COALESCED_FOLLOWUP",
  "PREEMPT_PIVOT",
  "PREEMPT_STOP",
]);

function mergeOptimisticGuidanceMessage(messages, incoming) {
  var list = Array.isArray(messages) ? messages.slice() : [];
  if (!incoming) return list;
  var reqId = String(incoming.clientRequestId || "");
  var msgId = String(incoming.id || "");
  var idx = list.findIndex(function (item) {
    if (!item) return false;
    return (reqId && String(item.clientRequestId || "") === reqId)
      || (msgId && String(item.id || "") === msgId);
  });
  if (idx >= 0) {
    var existingCreatedAt = list[idx].createdAt || list[idx].created_at;
    list[idx] = Object.assign({}, list[idx], incoming, {
      createdAt: existingCreatedAt || incoming.createdAt,
      optimistic: Boolean(incoming.optimistic),
    });
    return list;
  }
  list.push(incoming);
  return list;
}

function dropOptimisticGuidanceMessages(messages, requestIds) {
  var list = Array.isArray(messages) ? messages : [];
  var targets = new Set((Array.isArray(requestIds) ? requestIds : []).map(String).filter(Boolean));
  if (!targets.size) return list;
  return list.filter(function (item) {
    if (!item || !item.optimistic) return true;
    return !targets.has(String(item.clientRequestId || ""));
  });
}

function optimisticRequestIdsToDropForFrame(frame) {
  if (!frame || frame.type !== "arbitration.decided") return [];
  var ids = Array.isArray(frame.client_request_ids) && frame.client_request_ids.length
    ? frame.client_request_ids.map(String).filter(Boolean)
    : (frame.client_request_id ? [String(frame.client_request_id)] : []);
  if (!ids.length) return [];
  var decision = String(frame.decision || "").trim().toUpperCase();
  return MAIN_THREAD_DECISIONS.has(decision) ? ids.slice(1) : ids;
}

function dedupeMessagesByIdentity(messages) {
  var list = Array.isArray(messages) ? messages : [];
  var out = [];
  var seenId = new Map();
  var seenReq = new Map();
  list.forEach(function (item) {
    if (!item || typeof item !== "object") { out.push(item); return; }
    var id = String(item.id || "");
    if (id && seenId.has(id)) { out[seenId.get(id)] = item; return; }
    var req = item.role === "user" ? String(item.clientRequestId || "") : "";
    if (req && seenReq.has(req)) {
      var idx = seenReq.get(req);
      out[idx] = Object.assign({}, out[idx], item, { optimistic: Boolean(out[idx].optimistic && item.optimistic) });
      if (id) seenId.set(id, idx);
      return;
    }
    if (id) seenId.set(id, out.length);
    if (req) seenReq.set(req, out.length);
    out.push(item);
  });
  return out;
}

function duplexFrameRunHintMode(frame) {
  if (!frame || typeof frame !== "object") return "";
  if (frame.type === "input.admitted" && frame.state === "direct") return "immediate";
  if (frame.type === "voice.mode.changed" && frame.enabled === true && frame.state === "waking") return "immediate";
  if (frame.type === "assistant.delta" || frame.type === "user.message.saved") return "immediate";
  if (frame.type === "arbitration.decided") {
    var decision = String(frame.decision || "").trim().toUpperCase();
    return MAIN_RUN_START_DECISIONS.has(decision) ? "retry" : "";
  }
  return "";
}

function shouldShowDuplexPendingProcessing(personalAssistant, duplexState, runtime, pending) {
  if (!personalAssistant || pending || !duplexState || !duplexState.pendingMainTurn) return false;
  if (!runtime) return true;
  if (runtime.pendingQuestion || runtime.finalizing) return false;
  return Boolean(runtime.reconnecting);
}

export {
  BINARY_FRAME_AUDIO_DOWN,
  BINARY_FRAME_AUDIO_UP,
  activeDuplexTasks,
  buildDuplexWsUrl,
  dedupeMessagesByIdentity,
  deriveDuplexActivityHint,
  dropOptimisticGuidanceMessages,
  duplexFrameRunHintMode,
  hashUtteranceId,
  initialDuplexState,
  isApiVoiceDuplexReady,
  mergeOptimisticGuidanceMessage,
  optimisticRequestIdsToDropForFrame,
  packDuplexBinaryFrame,
  reduceDuplexFrame,
  shouldShowDuplexPendingProcessing,
  unpackDuplexBinaryFrame,
};
