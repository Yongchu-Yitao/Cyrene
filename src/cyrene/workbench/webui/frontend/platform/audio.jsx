// Unified Workbench plugin audio service: Web Audio built-in cues, pack SFX
// asset playback, and optional Cyrene Voice TTS playback with per-pack
// rate limiting, mute control, and clean teardown.

import { resolvePackAssetUrl } from "../shared/icons/icon-registry.jsx"

var MUTE_STORAGE_KEY = "cyrene-plugin-audio-muted";
var MIN_PLAY_INTERVAL_MS = 180;
var MAX_TTS_CHARS = 600;
var AUDIO_EXT_RE = /\.(mp3|wav|ogg|m4a|webm)$/i;

var CUE_PRESETS = Object.freeze({
  chime: [
    { freq: 659.25, duration: 0.14, delay: 0, type: "sine", gain: 0.16 },
    { freq: 987.77, duration: 0.24, delay: 0.09, type: "triangle", gain: 0.14 },
  ],
  bell: [
    { freq: 880, duration: 0.34, delay: 0, type: "sine", gain: 0.16 },
    { freq: 1760, duration: 0.2, delay: 0, type: "sine", gain: 0.05 },
  ],
  success: [
    { freq: 523.25, duration: 0.11, delay: 0, type: "sine", gain: 0.14 },
    { freq: 659.25, duration: 0.11, delay: 0.08, type: "sine", gain: 0.14 },
    { freq: 783.99, duration: 0.22, delay: 0.16, type: "triangle", gain: 0.15 },
  ],
  warning: [
    { freq: 440, duration: 0.13, delay: 0, type: "triangle", gain: 0.15 },
    { freq: 349.23, duration: 0.18, delay: 0.14, type: "triangle", gain: 0.14 },
  ],
  error: [
    { freq: 329.63, duration: 0.14, delay: 0, type: "triangle", gain: 0.16 },
    { freq: 246.94, duration: 0.22, delay: 0.15, type: "triangle", gain: 0.16 },
  ],
  urgent: [
    { freq: 880, duration: 0.1, delay: 0, type: "triangle", gain: 0.18 },
    { freq: 1046.5, duration: 0.1, delay: 0.11, type: "triangle", gain: 0.18 },
    { freq: 880, duration: 0.18, delay: 0.22, type: "triangle", gain: 0.16 },
  ],
  pop: [
    { freq: 520, duration: 0.07, delay: 0, type: "sine", gain: 0.13 },
  ],
});

var AUDIO_CUE_NAMES = Object.freeze(Object.keys(CUE_PRESETS));

var sharedCtx = null;
var activeByPack = Object.create(null);
var pendingSpeech = Object.create(null);
var lastPlayAt = Object.create(null);

function resolveCuePreset(name) {
  var key = String(name || "").trim().toLowerCase();
  if (!key || key === "default") return "chime";
  return Object.prototype.hasOwnProperty.call(CUE_PRESETS, key) ? key : "";
}

function clampVolume(raw) {
  var num = Number(raw);
  if (!Number.isFinite(num)) return 0.7;
  return Math.max(0, Math.min(1, num));
}

function scheduleTone(ctx, note, baseTime, volume) {
  var osc = ctx.createOscillator();
  var gain = ctx.createGain();
  var start = baseTime + (note.delay || 0);
  var peak = Math.max(0.001, (note.gain || 0.14) * volume);
  osc.type = note.type || "sine";
  osc.frequency.setValueAtTime(note.freq, start);
  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.exponentialRampToValueAtTime(peak, start + 0.012);
  gain.gain.exponentialRampToValueAtTime(0.0001, start + (note.duration || 0.15));
  osc.connect(gain);
  gain.connect(ctx.destination);
  osc.start(start);
  osc.stop(start + (note.duration || 0.15) + 0.02);
}

function isMuted() {
  try { return localStorage.getItem(MUTE_STORAGE_KEY) === "1"; }
  catch (error) { return false; }
}

function setMuted(flag) {
  try {
    if (flag) localStorage.setItem(MUTE_STORAGE_KEY, "1");
    else localStorage.removeItem(MUTE_STORAGE_KEY);
  } catch (error) {}
  if (flag) stop("");
  return isMuted();
}

function isRateLimited(packKey) {
  var now = Date.now();
  var prev = lastPlayAt[packKey] || 0;
  if (now - prev < MIN_PLAY_INTERVAL_MS) return true;
  lastPlayAt[packKey] = now;
  return false;
}

function getAudioContext() {
  if (sharedCtx) return sharedCtx;
  var Ctor = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
  if (typeof Ctor !== "function") return null;
  try {
    sharedCtx = new Ctor();
    return sharedCtx;
  } catch (error) {
    return null;
  }
}

function revokeObjectUrlSafe(url) {
  if (url && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
    try { URL.revokeObjectURL(url); } catch (error) {}
  }
}

function cleanupEntry(key) {
  var entry = activeByPack[key];
  if (!entry) return;
  delete activeByPack[key];
  try { entry.el.pause(); } catch (error) {}
  try { entry.el.src = ""; } catch (error) {}
  revokeObjectUrlSafe(entry.revokeUrl);
}

function cancelSpeech(key) {
  var request = pendingSpeech[key];
  if (!request) return;
  delete pendingSpeech[key];
  if (request.controller) request.controller.abort();
}

function stop(packId) {
  var key = String(packId || "").trim();
  if (key) {
    cancelSpeech(key);
    cleanupEntry(key);
    return true;
  }
  Object.keys(pendingSpeech).forEach(cancelSpeech);
  Object.keys(activeByPack).forEach(cleanupEntry);
  return true;
}

function playCue(preset, options) {
  var opts = options && typeof options === "object" ? options : {};
  var key = String(opts.packId || "__host__").trim() || "__host__";
  var resolved = resolveCuePreset(preset);
  if (!resolved) return Promise.resolve({ ok: false, error: "Unsupported audio cue: " + String(preset || "") });
  if (isMuted()) return Promise.resolve({ ok: true, skipped: "muted", preset: resolved });
  if (isRateLimited(key)) return Promise.resolve({ ok: true, skipped: "throttled", preset: resolved });
  var ctx = getAudioContext();
  if (!ctx) return Promise.resolve({ ok: false, error: "Web Audio API unavailable" });
  var vol = clampVolume(opts.volume);
  var resume = ctx.state === "suspended" && typeof ctx.resume === "function"
    ? Promise.resolve(ctx.resume()).catch(function () {})
    : Promise.resolve();
  return resume.then(function () {
    var now = ctx.currentTime || 0;
    CUE_PRESETS[resolved].forEach(function (note) { scheduleTone(ctx, note, now, vol); });
    return { ok: true, preset: resolved };
  }).catch(function (error) {
    return { ok: false, error: String(error && error.message || error || "cue_failed") };
  });
}

function playMediaUrl(packKey, url, volume, revokeUrl) {
  if (typeof Audio !== "function") {
    revokeObjectUrlSafe(revokeUrl);
    return Promise.resolve({ ok: false, error: "HTMLAudioElement unavailable" });
  }
  cleanupEntry(packKey);
  var el = new Audio(url);
  el.volume = clampVolume(volume);
  var entry = { el: el, revokeUrl: revokeUrl || "" };
  activeByPack[packKey] = entry;
  var release = function () {
    if (activeByPack[packKey] === entry) cleanupEntry(packKey);
  };
  el.onended = release;
  el.onerror = release;
  try {
    var maybePromise = el.play();
    if (maybePromise && typeof maybePromise.then === "function") {
      return maybePromise.then(function () { return { ok: true }; }).catch(function (error) {
        release();
        return { ok: false, error: String(error && error.message || "playback_blocked") };
      });
    }
    return Promise.resolve({ ok: true });
  } catch (error) {
    release();
    return Promise.resolve({ ok: false, error: String(error && error.message || "playback_failed") });
  }
}

function playAsset(packId, relativePath, options) {
  var opts = options && typeof options === "object" ? options : {};
  var pid = String(packId || "").trim();
  var rel = String(relativePath || "").trim();
  var url = pid && rel && AUDIO_EXT_RE.test(rel) ? resolvePackAssetUrl(pid, rel) : "";
  if (!url) return Promise.resolve({ ok: false, error: "Invalid audio asset path" });
  if (isMuted()) return Promise.resolve({ ok: true, skipped: "muted", url: url });
  if (isRateLimited(pid)) return Promise.resolve({ ok: true, skipped: "throttled", url: url });
  cancelSpeech(pid);
  return playMediaUrl(pid, url, opts.volume, "").then(function (res) {
    return Object.assign({ url: url }, res);
  });
}

async function speak(text, options) {
  var opts = options && typeof options === "object" ? options : {};
  var clean = String(text || "").trim().slice(0, MAX_TTS_CHARS);
  var key = String(opts.packId || "__host__").trim() || "__host__";
  if (!clean) return { ok: false, error: "text is required" };
  if (isMuted()) return { ok: true, skipped: "muted" };
  if (isRateLimited(key)) return { ok: true, skipped: "throttled" };
  if (typeof fetch !== "function") return { ok: false, error: "fetch unavailable" };
  cancelSpeech(key);
  var request = { controller: typeof AbortController === "function" ? new AbortController() : null };
  pendingSpeech[key] = request;
  // A response or decoded blob may already be queued when stop() aborts.
  function cancelled() {
    return pendingSpeech[key] !== request || isMuted();
  }
  try {
    var res = await fetch("/api/voice/tts", {
      method: "POST",
      signal: request.controller ? request.controller.signal : undefined,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: clean }),
    });
    if (cancelled()) return { ok: true, skipped: "cancelled" };
    if (res.status === 204) return { ok: true, spoken: false };
    if (!res.ok) return { ok: false, error: "TTS unavailable (" + res.status + ")" };
    var blob = await res.blob();
    if (cancelled()) return { ok: true, skipped: "cancelled" };
    if (!blob || !blob.size || typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
      return { ok: false, error: "Empty TTS audio response" };
    }
    var objectUrl = URL.createObjectURL(blob);
    return playMediaUrl(key, objectUrl, opts.volume, objectUrl);
  } catch (error) {
    if (cancelled()) return { ok: true, skipped: "cancelled" };
    return { ok: false, error: String(error && error.message || "tts_failed") };
  } finally {
    if (pendingSpeech[key] === request) delete pendingSpeech[key];
  }
}

function playNotificationSound(sound, packId) {
  var raw = String(sound || "").trim();
  if (!raw || raw.toLowerCase() === "none" || raw.toLowerCase() === "silent") {
    return Promise.resolve({ ok: true, skipped: "silent" });
  }
  var preset = resolveCuePreset(raw);
  if (preset) return playCue(preset, { packId: packId || "__notif__" });
  if (packId && AUDIO_EXT_RE.test(raw)) return playAsset(packId, raw);
  return Promise.resolve({ ok: false, error: "Unknown notification sound: " + raw });
}

function listCues() {
  return AUDIO_CUE_NAMES;
}

var AudioService = {
  playCue: playCue,
  playAsset: playAsset,
  speak: speak,
  stop: stop,
  playNotificationSound: playNotificationSound,
  isMuted: isMuted,
  setMuted: setMuted,
  listCues: listCues,
};

if (typeof window !== "undefined" && window.CyreneUI) {
  window.CyreneUI.audio = window.CyreneUI.register("audio", AudioService);
}

export {
  AUDIO_CUE_NAMES,
  AudioService,
  resolveCuePreset,
}
