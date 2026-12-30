import { wbLiveStatus } from "../../shared/runtime/live-status.jsx"
import { wbcT } from "./core.jsx"
import {
  BINARY_FRAME_AUDIO_DOWN,
  BINARY_FRAME_AUDIO_UP,
  hashUtteranceId,
  packDuplexBinaryFrame,
  unpackDuplexBinaryFrame,
} from "./assistant-duplex-state.mjs"
import {
  attachDuplexAudioCapture,
  connectAecAwarePlaybackOutput,
  createAdaptiveSpeechDetector,
} from "./assistant-duplex-vad.mjs"

var DUPLEX_TARGET_SAMPLE_RATE = 16000;
var DUPLEX_VAD_RMS = 0.015;
var DUPLEX_VAD_RMS_SPEAKING = 0.036;
var DUPLEX_VAD_RMS_SPEAKING_AEC = 0.028;
var DUPLEX_VAD_PEAK = 0.09;
var DUPLEX_VAD_PEAK_SPEAKING = 0.16;
var DUPLEX_VAD_MIN_SPEECH_MS = 180;
var DUPLEX_VAD_MIN_SPEECH_MS_SPEAKING = 260;
var DUPLEX_VAD_PAUSE_MS = 1050;
var DUPLEX_MAX_UTTERANCE_MS = 18000;
var DUPLEX_PREROLL_CHUNKS = 3;
var DUPLEX_PREROLL_HOLD_CHUNKS = 10;
var DUPLEX_RECOGNITION_HOLD_MS = 4500;
var DUPLEX_POST_UTTERANCE_COOLDOWN_MS = 420;
var DUPLEX_POST_SETTLE_COOLDOWN_MS = 260;
var DUPLEX_METER_INTERVAL_MS = 85;
var DUPLEX_CHIME_REVERB_CLEANUP_MS = 2400;

function resampleFloatToPcm16(samples, sourceRate, targetRate) {
  var len = samples ? samples.length : 0;
  if (!len) return new Uint8Array(0);
  var outLen = sourceRate === targetRate
    ? len
    : Math.max(1, Math.round(len * targetRate / sourceRate));
  var out = new Int16Array(outLen);
  var scale = (len - 1) / Math.max(1, outLen - 1);
  for (var i = 0; i < outLen; i += 1) {
    var pos = sourceRate === targetRate ? i : i * scale;
    var left = Math.floor(pos);
    var right = Math.min(len - 1, left + 1);
    var weight = pos - left;
    var sample = samples[left] * (1 - weight) + samples[right] * weight;
    var clamped = Math.max(-1, Math.min(1, sample));
    out[i] = clamped < 0 ? clamped * 32768 : clamped * 32767;
  }
  return new Uint8Array(out.buffer);
}

function computeAudioWaveformBars(samples, barCount) {
  var count = Math.max(3, Number(barCount) || 5);
  var len = samples ? samples.length : 0;
  var out = new Array(count);
  if (!len) {
    for (var z = 0; z < count; z += 1) out[z] = 0;
    return out;
  }
  var step = Math.max(1, Math.floor(len / count));
  for (var i = 0; i < count; i += 1) {
    var start = i * step;
    var end = i === count - 1 ? len : Math.min(len, start + step);
    var sum = 0;
    for (var j = start; j < end; j += 1) {
      var s = samples[j];
      sum += s * s;
    }
    var rms = Math.sqrt(sum / Math.max(1, end - start));
    out[i] = Math.max(0, Math.min(1, Math.pow(rms * 11, 0.72)));
  }
  return out;
}

function shouldPauseMicMeter() {
  if (typeof document === "undefined") return false;
  return Boolean(
    document.hidden
    || (document.documentElement && document.documentElement.dataset.wbModalOpen === "true")
  );
}

function publishMicLevels(levels) {
  if (typeof window === "undefined") return;
  window.__cyreneMicLevels = levels || null;
  if (typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
    window.dispatchEvent(new CustomEvent("cyrene:mic-levels", { detail: { levels: levels || null } }));
  }
}

function measureFrameEnergy(samples) {
  var sumSquares = 0;
  var peak = 0;
  for (var i = 0; i < samples.length; i += 1) {
    var amp = Math.abs(samples[i]);
    sumSquares += amp * amp;
    if (amp > peak) peak = amp;
  }
  return { rms: Math.sqrt(sumSquares / Math.max(1, samples.length)), peak: peak };
}

function buildPlaybackWatermark(meta, minGeneration, spokenMs) {
  return {
    utterance_id: String(meta.utterance_id || ""),
    generation: Number(meta.generation || minGeneration),
    spoken_segment_id: Number(meta.segment_id || 0),
    spoken_ms: Math.max(0, Math.round(Number(spokenMs) || 0)),
    rendered_chars: Number(meta.display_end_char || 0),
  };
}

function storeAudioMeta(metaByKey, meta) {
  if (!meta) return;
  var key = Number(meta.generation || 1) + ":" + Number(meta.seq || 0);
  metaByKey.set(key, meta);
  if (metaByKey.size > 64) metaByKey.delete(metaByKey.keys().next().value);
}

function setPlayerGainDucked(gainNode, context, ducked) {
  var target = ducked ? 0.0 : 1.0;
  try { gainNode.gain.setTargetAtTime(target, context.currentTime, 0.02); }
  catch (_) { gainNode.gain.value = target; }
}

function shouldPreemptQueuedReply(st, audioEpoch, utteranceId, queueMode) {
  if (audioEpoch > st.activeAudioEpoch) return true;
  if (queueMode === "append") return false;
  return Boolean(utteranceId && st.activeUtteranceId && utteranceId !== st.activeUtteranceId && audioEpoch >= st.activeAudioEpoch);
}

function stopSourceWithFade(context, source, sourceGain, fadeSec) {
  try { source.onended = null; } catch (_) {}
  var now = Number(context && context.currentTime) || 0;
  var canFade = fadeSec > 0
    && sourceGain
    && sourceGain.gain
    && typeof sourceGain.gain.setValueAtTime === "function"
    && typeof sourceGain.gain.exponentialRampToValueAtTime === "function";
  if (canFade) {
    try {
      var current = Math.max(0.001, Number(sourceGain.gain.value) || 1);
      if (typeof sourceGain.gain.cancelScheduledValues === "function") sourceGain.gain.cancelScheduledValues(now);
      sourceGain.gain.setValueAtTime(current, now);
      sourceGain.gain.exponentialRampToValueAtTime(0.0001, now + fadeSec);
      source.stop(now + fadeSec + 0.015);
      return;
    } catch (_) {}
  }
  try { source.stop(); } catch (_) {}
}

function attachPlaybackOutput(context, gainNode) {
  if (typeof connectAecAwarePlaybackOutput === "function") {
    return connectAecAwarePlaybackOutput(context, gainNode);
  }
  gainNode.connect(context.destination);
  return { aecRouted: false, ensureStarted: function () {}, cleanup: function () {} };
}

function canChainSameUtterance(st, item) {
  if (!st.scheduledSources.length || !item || !item.utteranceId) return false;
  return item.utteranceId === st.activeUtteranceId
    && item.audioEpoch === st.activeAudioEpoch
    && item.generation === st.activeGeneration;
}

function stopScheduledEntries(context, entries, fadeSec) {
  entries.forEach(function (entry) {
    stopSourceWithFade(context, entry.source, entry.sourceGain, fadeSec || 0);
  });
}

function dropStaleQueueEntries(st) {
  while (st.queue.length && (st.queue[0].generation < st.minGeneration || st.queue[0].audioEpoch < st.minAudioEpoch)) {
    st.queue.shift();
  }
}

function startScheduledAudioEntry(context, gainNode, st, item, startAt, callbacks) {
  var source = context.createBufferSource();
  var sourceGain = context.createGain();
  sourceGain.gain.value = 1.0;
  source.buffer = item.buffer;
  source.connect(sourceGain);
  sourceGain.connect(gainNode);
  var duration = Number(item.buffer && item.buffer.duration) || 0;
  var entry = { source: source, sourceGain: sourceGain, meta: item.meta, startAt: startAt, duration: duration };
  st.scheduledSources.push(entry);
  st.scheduledUntil = Math.max(st.scheduledUntil, startAt + duration);
  if (st.scheduledSources.length === 1) {
    st.activeMeta = item.meta;
    st.activeStartedAt = startAt;
    st.activeGeneration = item.generation;
    st.activeAudioEpoch = Math.max(st.activeAudioEpoch, item.audioEpoch);
    st.activeUtteranceId = item.utteranceId;
    callbacks.setDucked(false);
    callbacks.setSpeaking(true);
    if (item.meta) callbacks.reportWatermark(item.meta, 0);
  }
  source.onended = function () {
    var idx = st.scheduledSources.indexOf(entry);
    if (idx < 0) return;
    st.scheduledSources.splice(idx, 1);
    if (item.meta) callbacks.reportWatermark(item.meta, duration * 1000);
    if (st.scheduledSources.length) {
      st.activeMeta = st.scheduledSources[0].meta;
      st.activeStartedAt = st.scheduledSources[0].startAt;
      return;
    }
    st.activeMeta = null;
    st.scheduledUntil = 0;
    callbacks.playNext();
  };
  try { source.start(startAt); } catch (_) {
    var pos = st.scheduledSources.indexOf(entry);
    if (pos >= 0) st.scheduledSources.splice(pos, 1);
    if (!st.scheduledSources.length) { st.activeMeta = null; st.scheduledUntil = 0; callbacks.playNext(); }
  }
}

function enqueueDecodedAudio(st, parsed, audioEpoch, utteranceId, queueMode, meta, audioBuffer, stopCurrentSource, playNext) {
  if (parsed.generation < st.minGeneration || audioEpoch < st.minAudioEpoch) return;
  if (shouldPreemptQueuedReply(st, audioEpoch, utteranceId, queueMode)) {
    st.minAudioEpoch = Math.max(st.minAudioEpoch, audioEpoch);
    st.queue = st.queue.filter(function (q) { return q.audioEpoch >= st.minAudioEpoch && (!utteranceId || q.utteranceId === utteranceId); });
    stopCurrentSource(true, 0.16);
  }
  st.queue.push({ generation: parsed.generation, audioEpoch: audioEpoch, utteranceId: utteranceId, seq: parsed.seq, buffer: audioBuffer, meta: meta });
  playNext();
}

function createDownlinkAudioPlayer(context, { sendJson, onSpeakingChange }) {
  var gainNode = context.createGain();
  gainNode.gain.value = 1.0;
  var outputRoute = attachPlaybackOutput(context, gainNode);
  var st = {
    minGeneration: 1, minAudioEpoch: 0, activeGeneration: 1, activeAudioEpoch: 0,
    activeUtteranceId: "", scheduledSources: [], scheduledUntil: 0,
    activeMeta: null, activeStartedAt: 0, latestWatermark: null,
    playing: false, queue: [], metaByKey: new Map(), decodeChain: Promise.resolve(),
  };

  function setSpeaking(next) {
    if (st.playing === next) return;
    st.playing = next;
    sendJson({ type: "client.playback_state", speaking: next, generation: st.activeGeneration, audio_epoch: st.activeAudioEpoch, utterance_id: st.activeUtteranceId });
    if (typeof onSpeakingChange === "function") onSpeakingChange(next);
  }
  function reportWatermark(meta, spokenMs) {
    if (!meta) return;
    st.latestWatermark = buildPlaybackWatermark(meta, st.minGeneration, spokenMs);
    sendJson(Object.assign({ type: "client.watermark" }, st.latestWatermark));
  }
  function setDucked(ducked) { setPlayerGainDucked(gainNode, context, ducked); }
  function stopCurrentSource(reportCurrent, fadeSec) {
    if (reportCurrent && st.activeMeta) reportWatermark(st.activeMeta, (context.currentTime - st.activeStartedAt) * 1000);
    var entries = st.scheduledSources;
    st.scheduledSources = []; st.scheduledUntil = 0; st.activeMeta = null;
    if (entries.length) stopScheduledEntries(context, entries, fadeSec);
  }
  var callbacks = { setDucked: setDucked, setSpeaking: setSpeaking, reportWatermark: reportWatermark, playNext: playNext };

  function playNext() {
    dropStaleQueueEntries(st);
    if (!st.scheduledSources.length) {
      if (!st.queue.length) { st.activeUtteranceId = ""; st.scheduledUntil = 0; setSpeaking(false); return; }
      startScheduledAudioEntry(context, gainNode, st, st.queue.shift(), Number(context.currentTime) || 0, callbacks);
    }
    while (st.queue.length && canChainSameUtterance(st, st.queue[0])) {
      var startAt = Math.max((Number(context.currentTime) || 0) + 0.004, st.scheduledUntil);
      startScheduledAudioEntry(context, gainNode, st, st.queue.shift(), startAt, callbacks);
    }
  }

  function onBinaryAudio(arrayBuffer) {
    var parsed = unpackDuplexBinaryFrame(arrayBuffer);
    if (!parsed || parsed.kind !== BINARY_FRAME_AUDIO_DOWN || parsed.generation < st.minGeneration) return;
    var key = parsed.generation + ":" + parsed.seq;
    var meta = st.metaByKey.get(key) || { generation: parsed.generation, segment_id: parsed.seq };
    st.metaByKey.delete(key);
    var audioEpoch = Number(meta.audio_epoch || 0), utteranceId = String(meta.utterance_id || "");
    var queueMode = String(meta.queue_mode || "");
    if (audioEpoch < st.minAudioEpoch) return;
    var copy = parsed.payload.buffer.slice(parsed.payload.byteOffset, parsed.payload.byteOffset + parsed.payload.byteLength);
    if (context.state === "suspended") context.resume().catch(function () {});
    if (typeof outputRoute.ensureStarted === "function") outputRoute.ensureStarted();
    var decoded = context.decodeAudioData(copy);
    st.decodeChain = st.decodeChain.then(function () { return decoded; }).then(function (audioBuffer) {
      enqueueDecodedAudio(st, parsed, audioEpoch, utteranceId, queueMode, meta, audioBuffer, stopCurrentSource, playNext);
    }).catch(function () {});
  }

  function flushBelow(targetGen, targetEpoch) {
    st.minGeneration = Math.max(st.minGeneration, Number(targetGen) || 1);
    st.minAudioEpoch = Math.max(st.minAudioEpoch, Number(targetEpoch) || 0);
    st.queue = st.queue.filter(function (item) { return item.generation >= st.minGeneration && item.audioEpoch >= st.minAudioEpoch; });
    if (st.scheduledSources.length && (st.activeGeneration < st.minGeneration || st.activeAudioEpoch < st.minAudioEpoch || !st.queue.length)) stopCurrentSource(true, 0.16);
    if (!st.scheduledSources.length && !st.queue.length) { st.activeUtteranceId = ""; st.scheduledUntil = 0; setSpeaking(false); }
    setDucked(false);
  }
  function interruptSpeaking() {
    st.minAudioEpoch = Math.max(st.minAudioEpoch, st.activeAudioEpoch) + 1;
    st.queue = []; stopCurrentSource(true, 0.18); st.activeUtteranceId = ""; setSpeaking(false); setDucked(false);
  }
  function stopAll() { flushBelow(st.minGeneration + 1000, st.minAudioEpoch + 1000); outputRoute.cleanup(); }
  function getLatestWatermark() {
    return st.activeMeta ? buildPlaybackWatermark(st.activeMeta, st.minGeneration, (context.currentTime - st.activeStartedAt) * 1000) : st.latestWatermark;
  }
  return {
    isPlaying: function () { return st.playing; }, isAecRouted: function () { return Boolean(outputRoute.aecRouted); },
    onAudioMeta: function (meta) { storeAudioMeta(st.metaByKey, meta); }, onBinaryAudio: onBinaryAudio,
    flushBelow: flushBelow, interruptSpeaking: interruptSpeaking, setDucked: setDucked,
    getLatestWatermark: getLatestWatermark, stopAll: stopAll,
  };
}

function isFrameVoiced(energy, speaking) {
  var rmsThreshold = speaking ? DUPLEX_VAD_RMS_SPEAKING : DUPLEX_VAD_RMS;
  var peakThreshold = speaking ? DUPLEX_VAD_PEAK_SPEAKING : DUPLEX_VAD_PEAK;
  return energy.rms >= rmsThreshold || energy.peak >= peakThreshold;
}

function updateHoldingPreroll(state, samples, voiced, durationMs) {
  if (voiced) {
    state.preroll.push(samples);
    if (state.preroll.length > DUPLEX_PREROLL_HOLD_CHUNKS) state.preroll.shift();
    state.speechMs = Math.min(DUPLEX_VAD_MIN_SPEECH_MS, state.speechMs + durationMs);
  } else {
    state.speechMs = Math.max(0, state.speechMs - durationMs);
    if (!state.speechMs) state.preroll = [];
  }
}

function scheduleAudioNodeDisconnect(nodes, delayMs) {
  if (typeof setTimeout !== "function") return;
  setTimeout(function () {
    nodes.forEach(function (node) {
      if (node && typeof node.disconnect === "function") {
        try { node.disconnect(); } catch (_) {}
      }
    });
  }, delayMs);
}

function createAiryReverbBus(context) {
  var bus = context.createGain();
  bus.gain.value = 1.0;
  var dry = context.createGain();
  dry.gain.value = 0.72;
  bus.connect(dry);
  dry.connect(context.destination);
  if (typeof context.createConvolver !== "function" || typeof context.createBuffer !== "function") {
    scheduleAudioNodeDisconnect([bus, dry], DUPLEX_CHIME_REVERB_CLEANUP_MS);
    return bus;
  }
  var rate = Math.max(8000, Number(context.sampleRate) || 48000);
  var length = Math.round(rate * 1.15);
  var impulse = context.createBuffer(2, length, rate);
  for (var ch = 0; ch < 2; ch += 1) {
    var data = impulse.getChannelData(ch);
    var prev = 0;
    for (var i = 0; i < length; i += 1) {
      var decay = Math.pow(1 - i / length, 2.75);
      var white = (Math.random() * 2 - 1) * decay;
      prev = prev * 0.62 + white * 0.38;
      data[i] = prev * (i < 900 ? (i / 900) : 1);
    }
  }
  var convolver = context.createConvolver();
  convolver.buffer = impulse;
  var wet = context.createGain();
  wet.gain.value = 0.46;
  bus.connect(convolver);
  convolver.connect(wet);
  wet.connect(context.destination);
  scheduleAudioNodeDisconnect([bus, dry, convolver, wet], DUPLEX_CHIME_REVERB_CLEANUP_MS);
  return bus;
}

function scheduleAiryPartial(context, dest, startAt, freq, detuneCents, duration, peakGain) {
  var osc = context.createOscillator();
  var gain = context.createGain();
  osc.type = "sine";
  osc.frequency.setValueAtTime(freq, startAt);
  if (detuneCents && osc.detune && typeof osc.detune.setValueAtTime === "function") {
    osc.detune.setValueAtTime(detuneCents, startAt);
  }
  gain.gain.setValueAtTime(0.0001, startAt);
  gain.gain.linearRampToValueAtTime(peakGain, startAt + 0.012);
  gain.gain.exponentialRampToValueAtTime(0.0001, startAt + duration);
  osc.connect(gain);
  gain.connect(dest);
  osc.start(startAt);
  osc.stop(startAt + duration + 0.03);
}

function scheduleChimeTone(context, bus, startAt, freq, duration, peakGain, pan) {
  var out = bus;
  if (typeof context.createStereoPanner === "function") {
    var panner = context.createStereoPanner();
    panner.pan.setValueAtTime(pan || 0, startAt);
    panner.connect(bus);
    out = panner;
  }
  scheduleAiryPartial(context, out, startAt, freq, 0, duration, peakGain);
  scheduleAiryPartial(context, out, startAt, freq * 2, 4.5, duration * 0.78, peakGain * 0.22);
  scheduleAiryPartial(context, out, startAt, freq * 3, -3.5, Math.min(0.24, duration * 0.42), peakGain * 0.065);
}

function playDuplexChime(context, kind) {
  if (!context || typeof context.createOscillator !== "function" || typeof context.createGain !== "function") return;
  try {
    if (context.state === "suspended" && typeof context.resume === "function") context.resume().catch(function () {});
    var base = Number(context.currentTime) || 0;
    var bus = createAiryReverbBus(context);
    if (kind === "close") {
      scheduleChimeTone(context, bus, base, 880.0, 0.38, 0.065, 0.18);
      scheduleChimeTone(context, bus, base + 0.075, 587.33, 0.54, 0.058, -0.18);
      return;
    }
    scheduleChimeTone(context, bus, base, 587.33, 0.48, 0.078, -0.24);
    scheduleChimeTone(context, bus, base + 0.065, 880.0, 0.58, 0.086, 0.04);
    scheduleChimeTone(context, bus, base + 0.135, 1318.51, 0.82, 0.072, 0.26);
  } catch (_) {}
}

function classifyChunkVoiced(detector, samples, speaking, isAecRouted) {
  var aecRouted = typeof isAecRouted === "function" ? Boolean(isAecRouted()) : false;
  if (detector) return detector.classifyFrame(samples, { speaking: speaking, aecRouted: aecRouted }).voiced;
  return isFrameVoiced(measureFrameEnergy(samples), speaking);
}

function advanceIdleVadState(st, samples, voiced, durationMs, speaking, now, startUtterance) {
  if (now < st.cooldownUntil) { st.speechMs = 0; st.preroll = []; return; }
  if (st.pendingRecognitionId) { updateHoldingPreroll(st, samples, voiced, durationMs); return; }
  st.preroll.push(samples);
  if (st.preroll.length > DUPLEX_PREROLL_CHUNKS) st.preroll.shift();
  st.speechMs = voiced ? (st.speechMs + durationMs) : Math.max(0, st.speechMs - durationMs);
  var thresholdMs = speaking ? DUPLEX_VAD_MIN_SPEECH_MS_SPEAKING : DUPLEX_VAD_MIN_SPEECH_MS;
  if (st.speechMs >= thresholdMs) startUtterance(now);
}

function createUplinkVadProcessor({
  sourceRate, getGeneration, isSpeaking, isAecRouted, sendBinary, sendJson,
  setDucked, interruptSpeaking, getLatestWatermark, onUtteranceState, nowFn, initialCooldownMs,
}) {
  var getNow = typeof nowFn === "function" ? nowFn : Date.now;
  var initialHold = Math.max(0, Number(initialCooldownMs) || 0);
  var detector = typeof createAdaptiveSpeechDetector === "function"
    ? createAdaptiveSpeechDetector({
        sampleRate: sourceRate,
        rmsThreshold: DUPLEX_VAD_RMS,
        rmsSpeakingThreshold: DUPLEX_VAD_RMS_SPEAKING,
        rmsSpeakingAecThreshold: DUPLEX_VAD_RMS_SPEAKING_AEC,
        peakThreshold: DUPLEX_VAD_PEAK,
        peakSpeakingThreshold: DUPLEX_VAD_PEAK_SPEAKING,
      })
    : null;
  var st = {
    preroll: [], speechMs: 0, silenceMs: 0, utteranceMs: 0,
    activeSpeech: false, activeRequestId: "", activeUtteranceHash: 0, bargeInSpeaking: false,
    pendingRecognitionId: "", pendingRecognitionUntil: 0, cooldownUntil: initialHold ? (getNow() + initialHold) : 0, seq: 0, lastMeterAt: 0,
  };

  function sendPcm(pcm16, uttHash) {
    if (!pcm16 || !pcm16.byteLength) return;
    st.seq = (st.seq + 1) & 0xFFFF;
    sendBinary(packDuplexBinaryFrame({ kind: BINARY_FRAME_AUDIO_UP, generation: getGeneration(), utteranceHash: uttHash || 0, seq: st.seq, payload: pcm16 }));
  }

  function startUtterance(now) {
    var wasSpeaking = isSpeaking(), watermark = getLatestWatermark();
    st.activeSpeech = true;
    st.activeRequestId = "voice_" + now + "_" + Math.random().toString(36).slice(2, 8);
    st.activeUtteranceHash = hashUtteranceId(st.activeRequestId);
    st.bargeInSpeaking = wasSpeaking; st.silenceMs = 0; st.utteranceMs = st.speechMs;
    if (wasSpeaking && typeof interruptSpeaking === "function") {
      interruptSpeaking();
      sendJson({ type: "client.barge_in", reason: "user_speaking", generation: getGeneration(), watermark: watermark });
    } else {
      setDucked(true);
    }
    if (typeof onUtteranceState === "function") onUtteranceState({ phase: "listening", requestId: st.activeRequestId });
    sendJson({ type: "client.input_activity", state: "active", modality: "vad" });
    st.preroll.forEach(function (chunk) {
      sendPcm(resampleFloatToPcm16(chunk, sourceRate, DUPLEX_TARGET_SAMPLE_RATE), st.activeUtteranceHash);
    });
    st.preroll = [];
  }

  function finishUtterance(now) {
    var reqId = st.activeRequestId || ("voice_" + now + "_" + Math.random().toString(36).slice(2, 8));
    var uttHash = st.activeUtteranceHash || hashUtteranceId(reqId);
    var assistantWasSpeaking = Boolean(st.bargeInSpeaking || isSpeaking());
    st.activeSpeech = false; st.activeRequestId = ""; st.activeUtteranceHash = 0; st.bargeInSpeaking = false;
    st.speechMs = 0; st.silenceMs = 0; st.utteranceMs = 0; st.preroll = [];
    st.pendingRecognitionId = reqId;
    st.pendingRecognitionUntil = now + DUPLEX_RECOGNITION_HOLD_MS;
    st.cooldownUntil = now + DUPLEX_POST_UTTERANCE_COOLDOWN_MS;
    if (typeof onUtteranceState === "function") onUtteranceState({ phase: "recognizing", requestId: reqId });
    sendJson({ type: "client.input_activity", state: "idle", modality: "vad" });
    sendJson({ type: "client.voice_utterance_end", client_request_id: reqId, utterance_hash: uttHash, assistant_speaking: assistantWasSpeaking, watermark: getLatestWatermark() });
  }

  function onRecognitionSettled(reqId) {
    if (!st.pendingRecognitionId || (reqId && reqId !== st.pendingRecognitionId)) return;
    st.pendingRecognitionId = ""; st.pendingRecognitionUntil = 0;
    st.cooldownUntil = Math.max(st.cooldownUntil, getNow() + DUPLEX_POST_SETTLE_COOLDOWN_MS);
    if (!st.activeSpeech) setDucked(false);
  }

  function onAudioChunk(samples) {
    var now = getNow();
    if (now - st.lastMeterAt >= DUPLEX_METER_INTERVAL_MS) {
      st.lastMeterAt = now;
      if (!shouldPauseMicMeter()) publishMicLevels(computeAudioWaveformBars(samples, 5));
    }
    if (st.pendingRecognitionId && now >= st.pendingRecognitionUntil) onRecognitionSettled(st.pendingRecognitionId);
    var durationMs = (samples.length * 1000) / Math.max(8000, sourceRate);
    var speaking = isSpeaking();
    var voiced = classifyChunkVoiced(detector, samples, speaking, isAecRouted);

    if (!st.activeSpeech) {
      advanceIdleVadState(st, samples, voiced, durationMs, speaking, now, startUtterance);
      return;
    }

    sendPcm(resampleFloatToPcm16(samples, sourceRate, DUPLEX_TARGET_SAMPLE_RATE), st.activeUtteranceHash);
    st.utteranceMs += durationMs;
    st.silenceMs = voiced ? 0 : (st.silenceMs + durationMs);
    if (st.silenceMs >= DUPLEX_VAD_PAUSE_MS || st.utteranceMs >= DUPLEX_MAX_UTTERANCE_MS) finishUtterance(now);
  }

  return { onAudioChunk: onAudioChunk, onRecognitionSettled: onRecognitionSettled };
}

function startDuplexVoiceEngine({ sendBinary, sendJson, getGeneration, onSpeakingChange, onUtteranceState, onExternalStop }) {
  if (typeof navigator === "undefined" || !navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== "function") {
    return Promise.reject(new Error(wbcT("workbenchChat.microphoneUnavailable", "Microphone access is unavailable")));
  }
  var AudioContextClass = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
  if (!AudioContextClass) {
    return Promise.reject(new Error(wbcT("workbenchChat.microphoneUnavailable", "Microphone access is unavailable")));
  }
  var context = new AudioContextClass();
  if (context.state === "suspended") context.resume().catch(function () {});

  return navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  }).then(async function (stream) {
    var player = createDownlinkAudioPlayer(context, { sendJson: sendJson, onSpeakingChange: onSpeakingChange });
    var vad = createUplinkVadProcessor({
      sourceRate: context.sampleRate,
      getGeneration: getGeneration,
      isSpeaking: player.isPlaying,
      isAecRouted: player.isAecRouted,
      sendBinary: sendBinary,
      sendJson: sendJson,
      setDucked: player.setDucked,
      interruptSpeaking: player.interruptSpeaking,
      getLatestWatermark: player.getLatestWatermark,
      onUtteranceState: onUtteranceState,
      initialCooldownMs: 750,
    });
    var capture = await attachDuplexAudioCapture(context, stream, vad.onAudioChunk);
    playDuplexChime(context, "open");

    var stopped = false;
    if (typeof window !== "undefined") window.__cyreneDuplexVoiceActive = true;
    var releaseLease = wbLiveStatus && typeof wbLiveStatus.acquire === "function"
      ? wbLiveStatus.acquire({
          kind: "mic",
          source: wbcT("assistant.duplex.voiceLiveSource", "Assistant voice chat"),
          minDwellMs: 0,
          onStop: function () { if (typeof onExternalStop === "function") onExternalStop(); },
        })
      : null;

    function stop() {
      if (stopped) return;
      stopped = true;
      if (typeof window !== "undefined") window.__cyreneDuplexVoiceActive = false;
      publishMicLevels(null);
      player.stopAll();
      if (releaseLease) { releaseLease(true); releaseLease = null; }
      if (capture && typeof capture.detach === "function") capture.detach();
      stream.getTracks().forEach(function (track) { track.stop(); });
      playDuplexChime(context, "close");
      setTimeout(function () { context.close().catch(function () {}); }, 820);
    }

    stream.getTracks().forEach(function (track) {
      if (track && typeof track.addEventListener === "function") {
        track.addEventListener("ended", function () {
          if (!stopped && typeof onExternalStop === "function") onExternalStop();
        }, { once: true });
      }
    });

    return {
      onAudioMeta: player.onAudioMeta,
      onBinaryAudio: player.onBinaryAudio,
      flushBelow: player.flushBelow,
      interruptSpeaking: player.interruptSpeaking,
      setDucked: player.setDucked,
      onRecognitionSettled: vad.onRecognitionSettled,
      stop: stop,
    };
  }).catch(function (err) {
    context.close().catch(function () {});
    throw err;
  });
}

function duplexVoiceButtonMeta(voice) {
  var active = Boolean(voice.active);
  var busy = Boolean(voice.busy);
  var speaking = Boolean(voice.speaking);
  var label = active
    ? wbcT("assistant.duplex.voiceStop", "End voice conversation")
    : busy
      ? wbcT("assistant.duplex.voiceStarting", "Starting voice conversation…")
      : wbcT("assistant.duplex.voiceStart", "Start voice conversation");
  var className = [
    "wbc-duplex-voice-btn",
    active ? "is-active" : "",
    speaking ? "is-speaking" : "",
    busy ? "is-busy" : "",
  ].filter(Boolean).join(" ");
  return { active: active, busy: busy, label: label, className: className };
}

function DuplexWaveIcon() {
  return <svg className="wbc-duplex-wave-icon" viewBox="0 0 18 18" width="16" height="16" aria-hidden="true">
    <rect className="wbc-duplex-bar b1" x="2.5" y="6.5" width="2" height="5" rx="1" fill="currentColor" />
    <rect className="wbc-duplex-bar b2" x="6" y="3.5" width="2" height="11" rx="1" fill="currentColor" />
    <rect className="wbc-duplex-bar b3" x="9.5" y="5" width="2" height="8" rx="1" fill="currentColor" />
    <rect className="wbc-duplex-bar b4" x="13" y="7" width="2" height="4" rx="1" fill="currentColor" />
  </svg>;
}

function AssistantDuplexVoiceButton({ voice, disabled }) {
  if (!voice || !voice.ready) return null;
  var meta = duplexVoiceButtonMeta(voice);
  return <button
    type="button"
    className={meta.className}
    onClick={voice.toggle}
    disabled={Boolean(disabled || meta.busy)}
    title={meta.label}
    aria-label={meta.label}
    aria-pressed={meta.active}
    aria-busy={meta.busy}
  >
    {meta.busy ? <span className="wb-spinner small" /> : <DuplexWaveIcon />}
  </button>;
}

export {
  AssistantDuplexVoiceButton,
  DuplexWaveIcon,
  computeAudioWaveformBars,
  createDownlinkAudioPlayer,
  createUplinkVadProcessor,
  measureFrameEnergy,
  playDuplexChime,
  publishMicLevels,
  resampleFloatToPcm16,
  startDuplexVoiceEngine,
};
