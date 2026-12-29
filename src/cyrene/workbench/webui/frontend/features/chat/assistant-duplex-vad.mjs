// Self-contained AudioWorklet capture, WebRTC AEC reference playback routing,
// and adaptive wideband speech (100-4200Hz) voice activity detection for duplex voice.

var SPEECH_HIGHPASS_HZ = 100;
var SPEECH_LOWPASS_HZ = 4200;
var SPEECH_FREQ_MIN_HZ = 55;
var SPEECH_FREQ_MAX_HZ = 5000;
var DEFAULT_WORKLET_CHUNK_SAMPLES = 2048;
var NOISE_FLOOR_MIN = 0.002;
var NOISE_FLOOR_MAX = 0.012;
var NOISE_FLOOR_ALPHA_DOWN = 0.08;
var NOISE_FLOOR_ALPHA_UP = 0.012;

function clamp(value, lo, hi) {
  return Math.max(lo, Math.min(hi, value));
}

function makeSpeechFilterCoeffs(sampleRate) {
  var fs = Math.max(8000, Number(sampleRate) || 16000);
  var nyquist = fs * 0.45;
  var hpHz = clamp(SPEECH_HIGHPASS_HZ, 60, nyquist - 200);
  var lpHz = clamp(SPEECH_LOWPASS_HZ, hpHz + 400, nyquist);
  var w0 = (2 * Math.PI * hpHz) / fs;
  var cosW0 = Math.cos(w0);
  var alpha = Math.sin(w0) / Math.SQRT2;
  var a0 = 1 + alpha;
  var rc = 1 / (2 * Math.PI * lpHz);
  var dt = 1 / fs;
  return {
    b0: ((1 + cosW0) / 2) / a0,
    b1: -(1 + cosW0) / a0,
    b2: ((1 + cosW0) / 2) / a0,
    a1: (-2 * cosW0) / a0,
    a2: (1 - alpha) / a0,
    lpAlpha: dt / (rc + dt),
  };
}

function measureBasicSignalStats(samples) {
  var len = samples ? samples.length : 0;
  if (!len) return { rms: 0, peak: 0, variance: 0, zcr: 0 };
  var sum = 0;
  var sumSq = 0;
  var peak = 0;
  var crossings = 0;
  var prevSign = samples[0] >= 0 ? 1 : -1;
  for (var i = 0; i < len; i += 1) {
    var x = samples[i];
    var abs = Math.abs(x);
    sum += x;
    sumSq += x * x;
    if (abs > peak) peak = abs;
    var sign = x >= 0 ? 1 : -1;
    if (i > 0 && sign !== prevSign) crossings += 1;
    prevSign = sign;
  }
  var mean = sum / len;
  var rms = Math.sqrt(sumSq / len);
  var variance = Math.max(0, (sumSq / len) - (mean * mean));
  return { rms: rms, peak: peak, variance: variance, zcr: crossings / Math.max(1, len - 1) };
}

function measureBandpassRms(samples, coeffs, state) {
  var len = samples ? samples.length : 0;
  if (!len) return 0;
  var x1 = state.x1;
  var x2 = state.x2;
  var y1 = state.y1;
  var y2 = state.y2;
  var lp = state.lp;
  var lpAlpha = coeffs.lpAlpha;
  var sumSq = 0;
  for (var i = 0; i < len; i += 1) {
    var x0 = samples[i];
    var y0 = coeffs.b0 * x0 + coeffs.b1 * x1 + coeffs.b2 * x2 - coeffs.a1 * y1 - coeffs.a2 * y2;
    x2 = x1;
    x1 = x0;
    y2 = y1;
    y1 = y0;
    lp = lp + lpAlpha * (y0 - lp);
    sumSq += lp * lp;
  }
  state.x1 = x1;
  state.x2 = x2;
  state.y1 = y1;
  state.y2 = y2;
  state.lp = lp;
  return Math.sqrt(sumSq / len);
}

function scoreSyntheticFrame(stats, rmsGate, peakGate, noiseFloor) {
  var voiced = stats.rms >= rmsGate || stats.peak >= peakGate;
  return {
    voiced: voiced,
    confidence: voiced ? 1.0 : 0.0,
    rms: stats.rms,
    peak: stats.peak,
    noiseFloor: noiseFloor,
    bandRatio: voiced ? 1.0 : 0.0,
    zcr: stats.zcr,
  };
}

function computeSpeechConfidence(bandRms, adaptiveGate, bandRatio, speechLikeZcr) {
  var energyScore = clamp(bandRms / Math.max(1e-4, adaptiveGate), 0, 1.5) / 1.5;
  var spectralScore = clamp((bandRatio - 0.2) / 0.6, 0, 1);
  return clamp((energyScore * 0.65 + spectralScore * 0.35) * (speechLikeZcr ? 1 : 0.35), 0, 1);
}

function resolveVadThresholds(cfg, speaking, aecRouted) {
  if (!speaking) return { rms: cfg.baseRms, peak: cfg.basePeak, floorMult: 2.4 };
  return {
    rms: aecRouted ? cfg.speakingRmsAec : cfg.speakingRms,
    peak: cfg.speakingPeak,
    floorMult: aecRouted ? 2.8 : 3.4,
  };
}

function createAdaptiveSpeechDetector(options = {}) {
  var cfg = {
    sampleRate: Math.max(8000, Number(options.sampleRate) || 16000),
    baseRms: Number(options.rmsThreshold) || 0.015,
    speakingRms: Number(options.rmsSpeakingThreshold) || 0.036,
    speakingRmsAec: Number(options.rmsSpeakingAecThreshold) || 0.028,
    basePeak: Number(options.peakThreshold) || 0.09,
    speakingPeak: Number(options.peakSpeakingThreshold) || 0.16,
  };
  var coeffs = makeSpeechFilterCoeffs(cfg.sampleRate);
  var filterState = { x1: 0, x2: 0, y1: 0, y2: 0, lp: 0 };
  var noiseFloor = 0.003;
  var hangoverFrames = 0;

  function reset() {
    filterState.x1 = 0; filterState.x2 = 0; filterState.y1 = 0; filterState.y2 = 0; filterState.lp = 0;
    noiseFloor = 0.003; hangoverFrames = 0;
  }

  function updateNoiseFloor(bandRms) {
    var alpha = bandRms < noiseFloor ? NOISE_FLOOR_ALPHA_DOWN : NOISE_FLOOR_ALPHA_UP;
    noiseFloor = clamp(noiseFloor * (1 - alpha) + bandRms * alpha, NOISE_FLOOR_MIN, NOISE_FLOOR_MAX);
  }

  function classifyFrame(samples, opts = {}) {
    var speaking = Boolean(opts.speaking);
    var stats = measureBasicSignalStats(samples);
    var gate = resolveVadThresholds(cfg, speaking, Boolean(opts.aecRouted));
    if (stats.variance < 1e-6) return scoreSyntheticFrame(stats, gate.rms, gate.peak, noiseFloor);

    var bandRms = measureBandpassRms(samples, coeffs, filterState);
    var bandRatio = bandRms / Math.max(1e-5, stats.rms);
    var adaptiveGate = Math.max(gate.rms, noiseFloor * gate.floorMult);
    var approxFreqHz = (stats.zcr * cfg.sampleRate) / 2;
    var speechLikeFreq = approxFreqHz >= SPEECH_FREQ_MIN_HZ && approxFreqHz <= SPEECH_FREQ_MAX_HZ;
    var speechLikeBand = bandRatio >= 0.30;
    var energyPass = bandRms >= adaptiveGate * 0.85 || stats.peak >= gate.peak;
    var rawVoiced = speechLikeBand && speechLikeFreq && energyPass;

    if (rawVoiced) hangoverFrames = 2;
    else {
      if (!speaking) updateNoiseFloor(bandRms);
      hangoverFrames = Math.max(0, hangoverFrames - 1);
    }

    var voiced = rawVoiced || (hangoverFrames > 0 && speechLikeBand && bandRms >= adaptiveGate * 0.60);
    return {
      voiced: voiced,
      confidence: computeSpeechConfidence(bandRms, adaptiveGate, bandRatio, speechLikeFreq),
      rms: stats.rms, peak: stats.peak, noiseFloor: noiseFloor, bandRatio: bandRatio, zcr: stats.zcr,
    };
  }

  return { classifyFrame: classifyFrame, reset: reset };
}

function buildDuplexCaptureWorkletCode(chunkSamples) {
  var size = Math.max(256, Math.min(4096, Number(chunkSamples) || DEFAULT_WORKLET_CHUNK_SAMPLES));
  return [
    "class CyreneDuplexCaptureProcessor extends AudioWorkletProcessor {",
    "  constructor() {",
    "    super();",
    "    this._buf = new Float32Array(" + size + ");",
    "    this._offset = 0;",
    "  }",
    "  process(inputs) {",
    "    const input = inputs && inputs[0] && inputs[0][0];",
    "    if (!input || !input.length) return true;",
    "    let pos = 0;",
    "    while (pos < input.length) {",
    "      const take = Math.min(input.length - pos, this._buf.length - this._offset);",
    "      this._buf.set(input.subarray(pos, pos + take), this._offset);",
    "      this._offset += take;",
    "      pos += take;",
    "      if (this._offset >= this._buf.length) {",
    "        const out = this._buf;",
    "        this._buf = new Float32Array(" + size + ");",
    "        this._offset = 0;",
    "        this.port.postMessage(out, [out.buffer]);",
    "      }",
    "    }",
    "    return true;",
    "  }",
    "}",
    "registerProcessor('cyrene-duplex-capture-processor', CyreneDuplexCaptureProcessor);",
  ].join("\n");
}

function attachScriptProcessorCapture(context, source, onChunk) {
  var processor = context.createScriptProcessor(2048, 1, 1);
  var silent = context.createGain();
  silent.gain.value = 0;
  processor.onaudioprocess = function (event) {
    onChunk(new Float32Array(event.inputBuffer.getChannelData(0)));
  };
  source.connect(processor);
  processor.connect(silent);
  silent.connect(context.destination);
  return {
    mode: "script_processor",
    detach: function () {
      processor.onaudioprocess = null;
      try { source.disconnect(); processor.disconnect(); silent.disconnect(); } catch (_) {}
    },
  };
}

async function attachDuplexAudioCapture(context, stream, onChunk, options = {}) {
  var source = context.createMediaStreamSource(stream);
  var canWorklet = Boolean(
    context.audioWorklet
    && typeof context.audioWorklet.addModule === "function"
    && typeof AudioWorkletNode === "function"
    && typeof Blob === "function"
    && typeof URL !== "undefined"
    && typeof URL.createObjectURL === "function"
  );
  if (!canWorklet) {
    return attachScriptProcessorCapture(context, source, onChunk);
  }
  var blobUrl = "";
  try {
    var chunkSamples = Number(options.chunkSamples) || DEFAULT_WORKLET_CHUNK_SAMPLES;
    var blob = new Blob([buildDuplexCaptureWorkletCode(chunkSamples)], { type: "application/javascript" });
    blobUrl = URL.createObjectURL(blob);
    await context.audioWorklet.addModule(blobUrl);
    var workletNode = new AudioWorkletNode(context, "cyrene-duplex-capture-processor", {
      numberOfInputs: 1,
      numberOfOutputs: 1,
      channelCount: 1,
    });
    var silent = context.createGain();
    silent.gain.value = 0;
    workletNode.port.onmessage = function (event) {
      var data = event && event.data;
      if (data instanceof Float32Array) onChunk(data);
      else if (data && data.buffer) onChunk(new Float32Array(data.buffer));
    };
    source.connect(workletNode);
    workletNode.connect(silent);
    silent.connect(context.destination);
    return {
      mode: "worklet",
      detach: function () {
        workletNode.port.onmessage = null;
        try { source.disconnect(); workletNode.disconnect(); silent.disconnect(); } catch (_) {}
        if (blobUrl && typeof URL.revokeObjectURL === "function") {
          try { URL.revokeObjectURL(blobUrl); } catch (_) {}
        }
      },
    };
  } catch (_) {
    if (blobUrl && typeof URL.revokeObjectURL === "function") {
      try { URL.revokeObjectURL(blobUrl); } catch (_) {}
    }
    return attachScriptProcessorCapture(context, source, onChunk);
  }
}

function connectAecAwarePlaybackOutput(context, gainNode) {
  var canRoute = Boolean(
    typeof context.createMediaStreamDestination === "function"
    && typeof Audio === "function"
  );
  if (!canRoute) {
    gainNode.connect(context.destination);
    return { aecRouted: false, ensureStarted: function () {}, cleanup: function () {} };
  }
  try {
    var routeState = { aecRouted: true };
    var dest = context.createMediaStreamDestination();
    var audioEl = new Audio();
    audioEl.autoplay = true;
    audioEl.playsInline = true;
    audioEl.muted = false;
    audioEl.volume = 1.0;
    audioEl.srcObject = dest.stream;
    gainNode.connect(dest);
    function fallbackToDirect() {
      if (!routeState.aecRouted) return;
      routeState.aecRouted = false;
      try { gainNode.disconnect(dest); } catch (_) {}
      try { gainNode.connect(context.destination); } catch (_) {}
    }
    function startAudioEl() {
      if (!routeState.aecRouted || typeof audioEl.play !== "function") return;
      var playPromise = audioEl.play();
      if (playPromise && typeof playPromise.catch === "function") {
        playPromise.catch(fallbackToDirect);
      }
    }
    startAudioEl();
    return {
      get aecRouted() { return routeState.aecRouted; },
      ensureStarted: function () {
        if (routeState.aecRouted && audioEl.paused) startAudioEl();
      },
      cleanup: function () {
        routeState.aecRouted = false;
        try { audioEl.pause(); } catch (_) {}
        try { audioEl.srcObject = null; } catch (_) {}
        try { gainNode.disconnect(dest); } catch (_) {}
      },
    };
  } catch (_) {
    gainNode.connect(context.destination);
    return { aecRouted: false, ensureStarted: function () {}, cleanup: function () {} };
  }
}

export {
  attachDuplexAudioCapture,
  buildDuplexCaptureWorkletCode,
  connectAecAwarePlaybackOutput,
  createAdaptiveSpeechDetector,
};
