import test from "node:test";
import assert from "node:assert/strict";
import { harness } from "./hook-harness.test.mjs";
import {
  BINARY_FRAME_AUDIO_DOWN,
  BINARY_FRAME_AUDIO_UP,
  activeDuplexTasks,
  buildDuplexWsUrl,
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
} from "./assistant-duplex-state.mjs";

test("buildDuplexWsUrl uses ws/wss and preserves last_event_seq", () => {
  assert.equal(
    buildDuplexWsUrl({ protocol: "http:", host: "127.0.0.1:4242" }, "assistant_global", 0),
    "ws://127.0.0.1:4242/api/workbench/chats/assistant_global/duplex"
  );
  assert.equal(
    buildDuplexWsUrl({ protocol: "https:", host: "localhost:8443" }, "assistant_global", 12),
    "wss://localhost:8443/api/workbench/chats/assistant_global/duplex?last_event_seq=12"
  );
});

test("reduceDuplexFrame handles hello, task ledger patches, side replies, and derives CyreneIcon activity hints", () => {
  let state = initialDuplexState();
  assert.equal(deriveDuplexActivityHint(state), null);

  state = reduceDuplexFrame(state, {
    type: "session.hello",
    session_generation: 2,
    floor_state: "idle",
    capabilities: { text_duplex: true, voice_duplex: false, voice_policy: "api_only" },
    tasks: [{ task_id: "t1", title: "查北京机票", status: "running", task_generation: 1 }],
  });
  assert.equal(state.connected, true);
  assert.equal(state.generation, 2);
  assert.equal(activeDuplexTasks(state).length, 1);
  assert.equal(deriveDuplexActivityHint(state), "tool");

  state = reduceDuplexFrame(state, { type: "input.admitted", seq: 1, state: "listening" });
  assert.equal(state.pendingStatus, "listening");
  assert.equal(deriveDuplexActivityHint(state), "thinking");

  state = reduceDuplexFrame(state, {
    type: "arbitration.decided",
    seq: 2,
    client_request_id: "r1",
    decision: "SIDE_REPLY",
  });
  assert.equal(state.pendingStatus, "");
  assert.equal(state.lastDecision, "SIDE_REPLY");

  state = reduceDuplexFrame(state, { type: "side.reply.start", seq: 3, side_id: "s1", question: "三点有会吗？" });
  assert.equal(deriveDuplexActivityHint(state), "thinking");
  state = reduceDuplexFrame(state, { type: "side.reply.delta", seq: 4, side_id: "s1", delta: "有一个架构评审会。" });
  state = reduceDuplexFrame(state, { type: "side.reply.done", seq: 5, side_id: "s1", text: "有一个架构评审会。" });
  assert.equal(state.sideReplies.length, 1);
  assert.equal(state.sideReplies[0].streaming, false);
  assert.equal(state.sideReplies[0].text, "有一个架构评审会。");
  assert.equal(deriveDuplexActivityHint(state), "tool");

  // Task waiting for permission takes priority as waiting.
  state = reduceDuplexFrame(state, {
    type: "task.ledger.patch",
    seq: 6,
    task: { task_id: "t1", title: "查北京机票", status: "waiting_permission", task_generation: 1 },
  });
  assert.equal(deriveDuplexActivityHint(state), "waiting");

  state = reduceDuplexFrame(state, {
    type: "output.flush",
    seq: 7,
    min_generation: 3,
    truncated_utterance_id: "u1",
    kept_chars: 14,
    reason: "heuristic_pivot",
  });
  assert.equal(state.generation, 3);

  // Completed task clears active count; PREEMPT_STOP yields stopped when idle.
  state = reduceDuplexFrame(state, {
    type: "task.ledger.patch",
    seq: 8,
    task: { task_id: "t1", title: "查北京机票", status: "completed", task_generation: 1 },
  });
  assert.equal(activeDuplexTasks(state).length, 0);
  assert.equal(deriveDuplexActivityHint(state), null);

  state = reduceDuplexFrame(state, {
    type: "arbitration.decided",
    seq: 9,
    client_request_id: "r2",
    decision: "PREEMPT_STOP",
  });
  assert.equal(deriveDuplexActivityHint(state), "stopped");
});

test("optimistic guidance projection merges, confirms in-place, and settles non-main-thread decisions", () => {
  const optimistic = {
    id: "guidance_pending_req1",
    role: "user",
    content: "改查高铁",
    optimistic: true,
    clientRequestId: "req1",
  };
  let messages = mergeOptimisticGuidanceMessage([], optimistic);
  assert.equal(messages.length, 1);
  assert.equal(messages[0].optimistic, true);

  // Server confirmation replaces optimistic entry in place without duplication.
  messages = mergeOptimisticGuidanceMessage(messages, {
    id: "msg_real_1",
    role: "user",
    content: "改查高铁",
    clientRequestId: "req1",
  });
  assert.equal(messages.length, 1);
  assert.equal(messages[0].id, "msg_real_1");
  assert.equal(messages[0].optimistic, false);

  // Confirmed messages are never dropped by optimistic cleanup.
  assert.equal(dropOptimisticGuidanceMessages(messages, ["req1"]).length, 1);

  // Main-thread decisions (including PREEMPT_STOP interruptions) keep the primary user message in chat history.
  assert.deepEqual(
    optimisticRequestIdsToDropForFrame({
      type: "arbitration.decided",
      decision: "PREEMPT_PIVOT",
      client_request_id: "req1",
      client_request_ids: ["req1", "req2"],
    }),
    ["req2"]
  );
  assert.deepEqual(
    optimisticRequestIdsToDropForFrame({
      type: "arbitration.decided",
      decision: "PREEMPT_STOP",
      client_request_id: "req_stop",
      client_request_ids: ["req_stop"],
    }),
    []
  );

  // Side replies / ignores drop temporary main-thread optimistic bubbles cleanly.
  assert.deepEqual(
    optimisticRequestIdsToDropForFrame({
      type: "arbitration.decided",
      decision: "SIDE_REPLY",
      client_request_id: "req3",
      client_request_ids: ["req3"],
    }),
    ["req3"]
  );
  const withSide = mergeOptimisticGuidanceMessage(messages, {
    id: "guidance_pending_req3",
    role: "user",
    content: "三点有会吗？",
    optimistic: true,
    clientRequestId: "req3",
  });
  assert.equal(dropOptimisticGuidanceMessages(withSide, ["req3"]).length, 1);
});

test("wbcToolPreviewText localizes guidance skip and preemption barrier messages", () => {
  const zh = {
    "workbenchChat.toolError.skippedForGuidance": "因执行前收到新的用户引导，已跳过。",
    "workbenchChat.toolError.blockedForPreemption": "因收到新的改道指令，已在产生副作用前拦截 {tool}。",
  };
  const wbcT = (key, fallback, params = {}) => {
    let text = zh[key] || fallback;
    for (const [k, v] of Object.entries(params)) text = text.replace(`{${k}}`, String(v));
    return text;
  };
  const mod = harness("./presentation.jsx", { wbcT }).run((m) => m);
  assert.equal(
    mod.wbcToolPreviewText("Skipped because new user guidance arrived before execution."),
    "因执行前收到新的用户引导，已跳过。"
  );
  assert.equal(
    mod.wbcToolPreviewText("Blocked 'task_start' before side effects because new user instructions preempted the current turn."),
    "因收到新的改道指令，已在产生副作用前拦截 “task_start”。"
  );
});

test("M5 API-only voice readiness and binary CYDX frame pack/unpack", () => {
  assert.equal(isApiVoiceDuplexReady({ asr_provider: "local", asr_ready: true, tts_provider: "local", tts_ready: true }, null), false);
  assert.equal(isApiVoiceDuplexReady({ asr_provider: "deepseek", asr_ready: true, tts_provider: "local", tts_ready: true }, null), false);
  assert.equal(isApiVoiceDuplexReady({ asr_provider: "deepseek", asr_ready: true, tts_provider: "minimax", tts_ready: true }, null), true);
  assert.equal(isApiVoiceDuplexReady(null, { voice_duplex: true }), true);

  const payload = new Uint8Array([1, 2, 3, 4, 5]);
  const packed = packDuplexBinaryFrame({
    kind: BINARY_FRAME_AUDIO_UP,
    generation: 7,
    utteranceHash: 4321,
    seq: 99,
    payload,
  });
  assert.equal(packed.byteLength, 16 + 5);
  const unpacked = unpackDuplexBinaryFrame(packed.buffer);
  assert.equal(unpacked.kind, BINARY_FRAME_AUDIO_UP);
  assert.equal(unpacked.generation, 7);
  assert.equal(unpacked.utteranceHash, 4321);
  assert.equal(unpacked.seq, 99);
  assert.deepEqual(Array.from(unpacked.payload), [1, 2, 3, 4, 5]);
  assert.equal(unpackDuplexBinaryFrame(new Uint8Array([0, 1, 2]).buffer), null);

  let state = initialDuplexState();
  state = reduceDuplexFrame(state, { type: "voice.mode.changed", enabled: true, state: "waking", generation: 2 });
  assert.equal(state.voiceMode, true);
  assert.equal(deriveDuplexActivityHint(state), "thinking");
  state = reduceDuplexFrame(state, { type: "voice.transcript", text: "查一下高铁" });
  assert.equal(state.voiceTranscript, "查一下高铁");
  state = reduceDuplexFrame(state, { type: "voice.unavailable", code: "api_voice_not_configured" });
  assert.equal(state.voiceMode, false);
  assert.equal(BINARY_FRAME_AUDIO_DOWN, 2);
});

test("VAD processor prevents overlapping duplicate recognition bubbles, suppresses speaking echo, and tags utteranceHash", () => {
  const voiceMod = harness("./assistant-duplex-voice.jsx", {
    wbLiveStatus: { acquire: () => () => {} },
    BINARY_FRAME_AUDIO_DOWN,
    BINARY_FRAME_AUDIO_UP,
    hashUtteranceId,
    packDuplexBinaryFrame,
    unpackDuplexBinaryFrame,
  }).run((m) => m);

  let now = 10000;
  let speaking = false;
  let ducked = false;
  const states = [];
  const jsonFrames = [];
  const binaryFrames = [];

  const vad = voiceMod.createUplinkVadProcessor({
    sourceRate: 16000,
    getGeneration: () => 2,
    isSpeaking: () => speaking,
    sendBinary: (bytes) => binaryFrames.push(unpackDuplexBinaryFrame(bytes)),
    sendJson: (payload) => jsonFrames.push(payload),
    setDucked: (next) => { ducked = Boolean(next); },
    getLatestWatermark: () => null,
    onUtteranceState: (evt) => states.push(evt),
    nowFn: () => now,
  });

  const makeChunk = (amp) => {
    const arr = new Float32Array(1600); // 100ms at 16kHz
    arr.fill(amp);
    return arr;
  };
  const step = (amp, count = 1) => {
    for (let i = 0; i < count; i += 1) {
      now += 100;
      vad.onAudioChunk(makeChunk(amp));
    }
  };

  // 1. While assistant TTS is speaking, moderate echo (0.025) must NOT trigger VAD.
  speaking = true;
  step(0.025, 6);
  assert.equal(states.length, 0);

  // 2. Normal user speech starts one utterance; a 700ms mid-sentence pause does NOT split it.
  speaking = false;
  step(0.08, 3); // 300ms speech -> starts listening
  assert.equal(states.length, 1);
  assert.equal(states[0].phase, "listening");
  assert.equal(ducked, true);

  step(0.0, 7); // 700ms pause (< 1050ms) -> still same utterance!
  step(0.08, 2); // resumes speaking
  assert.equal(states.length, 1);

  // 3. Full silence >= 1050ms finishes utterance -> recognizing, TTS stays ducked until ASR settles.
  step(0.0, 11);
  assert.equal(states.length, 2);
  assert.equal(states[1].phase, "recognizing");
  const reqId = states[1].requestId;
  assert.equal(ducked, true);
  const endFrame = jsonFrames.find((f) => f.type === "client.voice_utterance_end");
  assert.ok(endFrame);
  assert.equal(endFrame.client_request_id, reqId);
  assert.equal(endFrame.utterance_hash, hashUtteranceId(reqId));
  assert.ok(binaryFrames.length > 0);
  assert.ok(binaryFrames.every((f) => f.utteranceHash === endFrame.utterance_hash));

  // 4. While waiting for ASR (before onRecognitionSettled), speech/echo MUST NOT open a second listening bubble!
  step(0.08, 8);
  assert.equal(states.length, 2);

  // 5. Once ASR settles and post-settle cooldown elapses, TTS un-ducks and a clean new utterance can start.
  vad.onRecognitionSettled(reqId);
  assert.equal(ducked, false);
  step(0.0, 3); // 300ms cooldown
  step(0.08, 3); // new genuine speech
  assert.equal(states.length, 3);
  assert.equal(states[2].phase, "listening");
  assert.notEqual(states[2].requestId, reqId);
});

test("side reply reducer preserves timestamps and keeps multi-turn side conversation history", () => {
  let state = initialDuplexState();
  for (let i = 1; i <= 6; i += 1) {
    state = reduceDuplexFrame(state, {
      type: "side.reply.start",
      seq: i * 2 - 1,
      side_id: `s${i}`,
      question: `问题 ${i}`,
      ts_ms: 1798427900000 + i * 1000,
    });
    state = reduceDuplexFrame(state, {
      type: "side.reply.done",
      seq: i * 2,
      side_id: `s${i}`,
      text: `- 答案 ${i}`,
    });
  }
  assert.equal(state.sideReplies.length, 6);
  assert.ok(state.sideReplies[0].createdAt);
  assert.equal(state.sideReplies[5].text, "- 答案 6");
});

test("user speaking immediately stops active assistant audio and new agent reply preempts old audio", async () => {
  const voiceMod = harness("./assistant-duplex-voice.jsx", {
    wbLiveStatus: { acquire: () => () => {} },
    BINARY_FRAME_AUDIO_DOWN,
    BINARY_FRAME_AUDIO_UP,
    hashUtteranceId,
    packDuplexBinaryFrame,
    unpackDuplexBinaryFrame,
  }).run((m) => m);

  const sentJson = [];
  const createdSources = [];
  const fadeRamps = [];
  const fakeContext = {
    currentTime: 2.0,
    state: "running",
    destination: {},
    createGain: () => ({
      gain: {
        value: 1,
        setTargetAtTime() {},
        cancelScheduledValues() {},
        setValueAtTime() {},
        exponentialRampToValueAtTime(val, endTime) { fadeRamps.push({ val, endTime }); },
      },
      connect() {},
    }),
    createBufferSource: () => {
      const src = {
        buffer: null,
        started: false,
        stopped: false,
        stopAt: null,
        onended: null,
        connect() {},
        start() { this.started = true; },
        stop(when) { this.stopped = true; this.stopAt = when; },
      };
      createdSources.push(src);
      return src;
    },
    decodeAudioData: async () => ({ duration: 3.0 }),
    resume: async () => {},
  };

  let speakingState = false;
  const player = voiceMod.createDownlinkAudioPlayer(fakeContext, {
    sendJson: (payload) => sentJson.push(payload),
    onSpeakingChange: (next) => { speakingState = next; },
  });

  // 1. Old reply plays segment 1 (audio_epoch=1, utt_old).
  player.onAudioMeta({ generation: 1, seq: 1, audio_epoch: 1, utterance_id: "utt_old", segment_id: 0 });
  player.onBinaryAudio(packDuplexBinaryFrame({
    kind: BINARY_FRAME_AUDIO_DOWN, generation: 1, utteranceHash: 11, seq: 1, payload: new Uint8Array([1, 2, 3, 4]),
  }).buffer);
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(speakingState, true);
  assert.equal(createdSources.length, 1);
  assert.equal(createdSources[0].stopped, false);

  // 2. New agent reply arrives (audio_epoch=2, utt_new) -> immediately stops old BufferSource and starts new!
  player.onAudioMeta({ generation: 1, seq: 2, audio_epoch: 2, utterance_id: "utt_new", segment_id: 0 });
  player.onBinaryAudio(packDuplexBinaryFrame({
    kind: BINARY_FRAME_AUDIO_DOWN, generation: 1, utteranceHash: 22, seq: 2, payload: new Uint8Array([5, 6, 7, 8]),
  }).buffer);
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(createdSources[0].stopped, true);
  assert.equal(createdSources.length, 2);
  assert.equal(createdSources[1].started, true);
  assert.equal(createdSources[1].stopped, false);

  // 2b. Deferred work TTS arriving with queue_mode="append" at the SAME audio_epoch MUST queue behind
  //     the active side reply instead of cutting it off, then play seamlessly after onended!
  player.onAudioMeta({
    generation: 1, seq: 3, audio_epoch: 2, queue_mode: "append", utterance_id: "utt_deferred_1", segment_id: 0,
  });
  player.onBinaryAudio(packDuplexBinaryFrame({
    kind: BINARY_FRAME_AUDIO_DOWN, generation: 1, utteranceHash: 33, seq: 3, payload: new Uint8Array([9, 10, 11, 12]),
  }).buffer);
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(createdSources[1].stopped, false);
  assert.equal(createdSources.length, 2);
  createdSources[1].onended();
  assert.equal(createdSources.length, 3);
  assert.equal(createdSources[2].started, true);
  assert.equal(createdSources[2].stopped, false);

  // 3. User starts speaking while new reply is playing -> VAD calls interruptSpeaking() immediately & sends client.barge_in!
  let now = 20000;
  const vadJson = [];
  const vad = voiceMod.createUplinkVadProcessor({
    sourceRate: 16000,
    getGeneration: () => 1,
    isSpeaking: () => player.isPlaying(),
    sendBinary: () => {},
    sendJson: (payload) => vadJson.push(payload),
    setDucked: player.setDucked,
    interruptSpeaking: player.interruptSpeaking,
    getLatestWatermark: player.getLatestWatermark,
    nowFn: () => now,
  });
  const loud = new Float32Array(1600);
  loud.fill(0.2);
  for (let i = 0; i < 3; i += 1) {
    now += 100;
    vad.onAudioChunk(loud);
  }
  assert.equal(createdSources[2].stopped, true);
  assert.ok(createdSources[2].stopAt > fakeContext.currentTime); // scheduled after smooth fade-out
  assert.ok(fadeRamps.length >= 2);
  assert.equal(speakingState, false);
  assert.ok(vadJson.some((f) => f.type === "client.barge_in" && f.reason === "user_speaking"));

  const silence = new Float32Array(1600);
  for (let i = 0; i < 11; i += 1) {
    now += 100;
    vad.onAudioChunk(silence);
  }
  const endFrame = vadJson.find((f) => f.type === "client.voice_utterance_end");
  assert.ok(endFrame);
  assert.equal(endFrame.assistant_speaking, true);
});

test("playDuplexChime synthesizes ascending open cue and initialCooldownMs prevents self-triggering VAD", () => {
  const voiceMod = harness("./assistant-duplex-voice.jsx", {
    wbLiveStatus: { acquire: () => () => {} },
    BINARY_FRAME_AUDIO_DOWN,
    BINARY_FRAME_AUDIO_UP,
    hashUtteranceId,
    packDuplexBinaryFrame,
    unpackDuplexBinaryFrame,
  }).run((m) => m);

  const startedFreqs = [];
  const fakeCtx = {
    currentTime: 1.0,
    state: "running",
    destination: {},
    createOscillator: () => ({
      type: "",
      frequency: { setValueAtTime(f) { startedFreqs.push(f); } },
      connect() {},
      start() {},
      stop() {},
    }),
    createGain: () => ({
      gain: { setValueAtTime() {}, linearRampToValueAtTime() {}, exponentialRampToValueAtTime() {} },
      connect() {},
    }),
  };

  voiceMod.playDuplexChime(fakeCtx, "open");
  assert.equal(startedFreqs.length, 9); // 3 airy arpeggio notes × 3 glassy partials
  assert.ok(startedFreqs[6] > startedFreqs[3] && startedFreqs[3] > startedFreqs[0]); // ascending open arpeggio

  // Initial cooldown prevents the opening chime itself from triggering VAD.
  let now = 5000;
  const states = [];
  const vad = voiceMod.createUplinkVadProcessor({
    sourceRate: 16000,
    getGeneration: () => 1,
    isSpeaking: () => false,
    sendBinary: () => {},
    sendJson: () => {},
    setDucked: () => {},
    getLatestWatermark: () => null,
    onUtteranceState: (evt) => states.push(evt),
    nowFn: () => now,
    initialCooldownMs: 550,
  });
  const loud = new Float32Array(1600);
  loud.fill(0.15);
  for (let i = 0; i < 5; i += 1) { // 500ms < 550ms cooldown
    now += 100;
    vad.onAudioChunk(loud);
  }
  assert.equal(states.length, 0);
  for (let i = 0; i < 3; i += 1) { // after cooldown elapses -> normal listening
    now += 100;
    vad.onAudioChunk(loud);
  }
  assert.equal(states.length, 1);
  assert.equal(states[0].phase, "listening");
});

test("adaptive speech-band VAD discriminates human voice band from rumble/hiss and supports AEC threshold", async () => {
  const vadMod = await import("./assistant-duplex-vad.mjs");
  const sampleRate = 16000;
  const makeSine = (freqHz, amp, len = 1600) => {
    const out = new Float32Array(len);
    for (let i = 0; i < len; i += 1) {
      out[i] = amp * Math.sin((2 * Math.PI * freqHz * i) / sampleRate);
    }
    return out;
  };

  const detector = vadMod.createAdaptiveSpeechDetector({ sampleRate });
  // 1. Speech-band 1kHz signal is classified as voiced with strong band ratio.
  const voiceRes = detector.classifyFrame(makeSine(1000, 0.08), { speaking: false });
  assert.equal(voiceRes.voiced, true);
  assert.ok(voiceRes.bandRatio > 0.6);

  // 2. Low-frequency 50Hz desk hum is rejected despite non-zero energy.
  detector.reset();
  const humRes = detector.classifyFrame(makeSine(50, 0.08), { speaking: false });
  assert.equal(humRes.voiced, false);

  // 3. High-frequency 7.4kHz hiss (excessive ZCR) is rejected.
  detector.reset();
  const hissRes = detector.classifyFrame(makeSine(7400, 0.08), { speaking: false });
  assert.equal(hissRes.voiced, false);

  // 4. AEC reference routing allows gentler speaking-time barge-in than non-AEC playback.
  detector.reset();
  const gentleBarge = makeSine(1000, 0.045); // RMS ~0.0318 (above 0.028 AEC gate, below 0.036 non-AEC gate)
  assert.equal(detector.classifyFrame(gentleBarge, { speaking: true, aecRouted: false }).voiced, false);
  detector.reset();
  assert.equal(detector.classifyFrame(gentleBarge, { speaking: true, aecRouted: true }).voiced, true);

  // 4b. macOS 48kHz realistic male / soft speech (120-130Hz F0 + formants) MUST pass VAD reliably
  //     while 48kHz 50Hz desk hum and 7.4kHz hiss are still rejected.
  const det48 = vadMod.createAdaptiveSpeechDetector({ sampleRate: 48000 });
  const make48 = (fn) => {
    const buf = new Float32Array(2048);
    for (let i = 0; i < buf.length; i += 1) buf[i] = fn(i / 48000);
    return buf;
  };
  const maleVowel48 = make48((t) => 0.026 * Math.sin(2 * Math.PI * 120 * t) + 0.010 * Math.sin(2 * Math.PI * 500 * t) + 0.005 * Math.sin(2 * Math.PI * 1200 * t));
  assert.equal(det48.classifyFrame(maleVowel48, { speaking: false }).voiced, true);
  det48.reset();
  const softSpeech48 = make48((t) => 0.020 * Math.sin(2 * Math.PI * 130 * t) + 0.012 * Math.sin(2 * Math.PI * 650 * t));
  assert.equal(det48.classifyFrame(softSpeech48, { speaking: false }).voiced, true);
  det48.reset();
  const barge48 = make48((t) => 0.038 * Math.sin(2 * Math.PI * 130 * t) + 0.022 * Math.sin(2 * Math.PI * 700 * t));
  assert.equal(det48.classifyFrame(barge48, { speaking: true, aecRouted: true }).voiced, true);
  det48.reset();
  assert.equal(det48.classifyFrame(make48((t) => 0.08 * Math.sin(2 * Math.PI * 50 * t)), { speaking: false }).voiced, false);
  det48.reset();
  assert.equal(det48.classifyFrame(make48((t) => 0.08 * Math.sin(2 * Math.PI * 7400 * t)), { speaking: false }).voiced, false);

  // 5. Worklet capture code compiles syntactically and fallback attaches cleanly when AudioWorklet is absent.
  assert.ok(vadMod.buildDuplexCaptureWorkletCode(1024).includes("cyrene-duplex-capture-processor"));
  let disconnected = false;
  const fakeCtx = {
    destination: {},
    createMediaStreamSource: () => ({ connect() {}, disconnect() { disconnected = true; } }),
    createScriptProcessor: () => ({ connect() {}, disconnect() {}, onaudioprocess: null }),
    createGain: () => ({ gain: { value: 0 }, connect() {}, disconnect() {} }),
  };
  const cap = await vadMod.attachDuplexAudioCapture(fakeCtx, {}, () => {});
  assert.equal(cap.mode, "script_processor");
  cap.detach();
  assert.equal(disconnected, true);

  // 6. AEC-aware playback output routes via MediaStreamAudioDestinationNode when available,
  //    and dynamically flips aecRouted to false if audioEl.play() rejects asynchronously.
  let connectedToDest = false;
  const fallbackRoute = vadMod.connectAecAwarePlaybackOutput(
    { destination: "DIRECT_DEST" },
    { connect(target) { connectedToDest = target === "DIRECT_DEST"; } }
  );
  assert.equal(fallbackRoute.aecRouted, false);
  assert.equal(connectedToDest, true);

  const prevAudio = globalThis.Audio;
  try {
    globalThis.Audio = function FakeAudio() {
      this.play = () => Promise.reject(new Error("autoplay blocked"));
      this.pause = () => {};
    };
    const targets = [];
    const route = vadMod.connectAecAwarePlaybackOutput(
      {
        destination: "FALLBACK_DEST",
        createMediaStreamDestination: () => ({ stream: {} }),
      },
      {
        connect(t) { targets.push(t); },
        disconnect() {},
      }
    );
    assert.equal(route.aecRouted, true);
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(route.aecRouted, false);
    assert.ok(targets.includes("FALLBACK_DEST"));
  } finally {
    globalThis.Audio = prevAudio;
  }
});

test("shared assistant duplex manager opens voice mode in background, syncs with AssistantChat, and cleans up on stop", async () => {
  const voiceListeners = new Set();
  let voiceStatus = { asr_provider: "local", asr_ready: true, tts_provider: "local", tts_ready: true };
  let wbcVoiceStops = 0;
  const fakeVoiceService = {
    subscribe(fn) {
      voiceListeners.add(fn);
      fn({ status: voiceStatus });
      return () => voiceListeners.delete(fn);
    },
    stop() { wbcVoiceStops += 1; },
    refresh: async () => voiceStatus,
  };
  const emitVoiceStatus = (next) => {
    voiceStatus = next;
    voiceListeners.forEach((fn) => fn({ status: voiceStatus }));
  };

  const sockets = [];
  const createSocket = (sessionId, onFrame, onConnectionChange, onBinary) => {
    const sock = {
      sessionId,
      closed: false,
      sentJson: [],
      sentBinary: [],
      sendJson(payload) { this.sentJson.push(payload); return !this.closed; },
      sendBinary(bytes) { this.sentBinary.push(bytes); return !this.closed; },
      close() { this.closed = true; },
      emitFrame: onFrame,
      emitConnected: onConnectionChange,
      emitBinary: onBinary,
    };
    sockets.push(sock);
    queueMicrotask(() => {
      if (sock.closed) return;
      onConnectionChange(true);
      onFrame({
        type: "session.hello",
        session_generation: 3,
        floor_state: "idle",
        voice_mode: false,
        capabilities: { text_duplex: true, voice_duplex: true, voice_policy: "api_only" },
        tasks: [],
      });
    });
    return sock;
  };

  const engines = [];
  const startVoiceEngine = async (opts) => {
    const eng = {
      opts,
      stopped: false,
      stop() { this.stopped = true; },
      onAudioMeta() {},
      onBinaryAudio() {},
      flushBelow() {},
      setDucked() {},
      onRecognitionSettled() {},
    };
    engines.push(eng);
    return eng;
  };

  const h = harness("./assistant-duplex.jsx", {
    WbcVoice: fakeVoiceService,
    WBC_ICONS: {},
    wbcFormatTime: () => "",
    wbcRenderMarkdown: (t) => String(t || ""),
    AssistantDuplexVoiceButton: () => null,
    DuplexWaveIcon: () => null,
    startDuplexVoiceEngine: startVoiceEngine,
    workbenchServices: {},
    buildDuplexWsUrl,
    deriveDuplexActivityHint,
    dropOptimisticGuidanceMessages,
    initialDuplexState,
    isApiVoiceDuplexReady,
    mergeOptimisticGuidanceMessage,
    optimisticRequestIdsToDropForFrame,
    reduceDuplexFrame,
  });
  h.context.setTimeout = setTimeout;
  h.context.clearTimeout = clearTimeout;
  const duplexMod = h.run((m) => m);

  let pluginEnabled = true;
  const errors = [];
  const mgr = duplexMod.createAssistantDuplexManager({
    createSocket,
    startVoiceEngine,
    voiceService: fakeVoiceService,
    isPluginEnabled: () => pluginEnabled,
    onError: (err) => errors.push(err),
    bgCloseDelayMs: 25,
  });

  const voiceViews = [];
  const unsubVoice = mgr.subscribeVoice((v) => voiceViews.push(v));

  // Local voice models -> assistant cannot open voice mode, no WS opened.
  assert.equal(mgr.voiceSnapshot().ready, false);
  assert.equal(mgr.hasSocket(), false);
  assert.equal(await mgr.toggleVoiceMode(), false);
  assert.equal(sockets.length, 0);

  // Switch to API ASR + API TTS -> ready flips true, still no idle WS.
  emitVoiceStatus({ asr_provider: "deepseek", asr_ready: true, tts_provider: "minimax", tts_ready: true });
  assert.equal(mgr.voiceSnapshot().ready, true);
  assert.equal(mgr.hasSocket(), false);

  // Background toggle opens WS, waits for session.hello, starts voice engine, enables voice_mode.
  const started = await mgr.toggleVoiceMode();
  assert.equal(started, true);
  assert.equal(wbcVoiceStops, 1);
  assert.equal(sockets.length, 1);
  assert.equal(engines.length, 1);
  assert.equal(mgr.voiceSnapshot().active, true);
  assert.equal(mgr.voiceSnapshot().busy, false);
  assert.deepEqual({ ...sockets[0].sentJson[0] }, { type: "client.voice_mode", enabled: true, wake_agent: true });

  // Speaking state updates propagate to voice subscribers.
  engines[0].opts.onSpeakingChange(true);
  assert.equal(mgr.voiceSnapshot().speaking, true);

  // Mounting AssistantChat shares the exact same socket & voice state, and unmounting preserves background voice.
  const surfaceToken = {};
  const detach = mgr.attachSurface(surfaceToken, { engine: null, setChat: null });
  assert.equal(sockets.length, 1);
  assert.equal(mgr.snapshot().voice.active, true);
  assert.equal(mgr.snapshot().voice.speaking, true);
  detach();
  assert.equal(sockets[0].closed, false);
  assert.equal(engines[0].stopped, false);
  assert.equal(mgr.voiceSnapshot().active, true);

  // Stopping voice mode stops engine, notifies server, and closes background WS when server confirms.
  await mgr.toggleVoiceMode();
  assert.equal(engines[0].stopped, true);
  assert.equal(mgr.voiceSnapshot().active, false);
  assert.deepEqual({ ...sockets[0].sentJson[1] }, { type: "client.voice_mode", enabled: false, wake_agent: false });
  sockets[0].emitFrame({ type: "voice.mode.changed", enabled: false, state: "idle" });
  assert.equal(sockets[0].closed, true);
  assert.equal(mgr.hasSocket(), false);

  // Disabling duplex plugin hides readiness and prevents starting.
  pluginEnabled = false;
  assert.equal(mgr.voiceSnapshot().ready, false);
  assert.equal(mgr.canToggleVoice(), false);
  assert.equal(await mgr.toggleVoiceMode(), false);
  assert.equal(sockets.length, 1);
  assert.equal(errors.length, 0);
  unsubVoice();
});

test("shared assistant duplex manager stops mic engine when backend reports voice_duplex=false or settings revert to local", async () => {
  const voiceListeners = new Set();
  let voiceStatus = { asr_provider: "deepseek", asr_ready: true, tts_provider: "minimax", tts_ready: true };
  const fakeVoiceService = {
    subscribe(fn) {
      voiceListeners.add(fn);
      fn({ status: voiceStatus });
      return () => voiceListeners.delete(fn);
    },
    stop() {},
    refresh: async () => voiceStatus,
  };
  let serverVoiceDuplex = false;
  const sockets = [];
  const createSocket = (sessionId, onFrame, onConnectionChange) => {
    const sock = {
      closed: false,
      sentJson: [],
      sendJson(payload) { this.sentJson.push(payload); return !this.closed; },
      sendBinary() { return !this.closed; },
      close() { this.closed = true; },
      emitFrame: onFrame,
    };
    sockets.push(sock);
    queueMicrotask(() => {
      if (sock.closed) return;
      onConnectionChange(true);
      onFrame({
        type: "session.hello",
        session_generation: 1,
        voice_mode: false,
        capabilities: { text_duplex: true, voice_duplex: serverVoiceDuplex, voice_policy: "api_only" },
      });
    });
    return sock;
  };
  const engines = [];
  const startVoiceEngine = async () => {
    const eng = { stopped: false, stop() { this.stopped = true; }, onRecognitionSettled() {} };
    engines.push(eng);
    return eng;
  };

  const h = harness("./assistant-duplex.jsx", {
    WbcVoice: fakeVoiceService,
    WBC_ICONS: {},
    wbcFormatTime: () => "",
    wbcRenderMarkdown: (t) => String(t || ""),
    AssistantDuplexVoiceButton: () => null,
    DuplexWaveIcon: () => null,
    startDuplexVoiceEngine: startVoiceEngine,
    workbenchServices: {},
    buildDuplexWsUrl,
    deriveDuplexActivityHint,
    dropOptimisticGuidanceMessages,
    initialDuplexState,
    isApiVoiceDuplexReady,
    mergeOptimisticGuidanceMessage,
    optimisticRequestIdsToDropForFrame,
    reduceDuplexFrame,
  });
  h.context.setTimeout = setTimeout;
  h.context.clearTimeout = clearTimeout;
  const duplexMod = h.run((m) => m);

  const errors = [];
  const mgr = duplexMod.createAssistantDuplexManager({
    createSocket,
    startVoiceEngine,
    voiceService: fakeVoiceService,
    isPluginEnabled: () => true,
    onError: (err) => errors.push(err),
    bgCloseDelayMs: 0,
  });

  // 1. Server session.hello reports voice_duplex=false -> newly started engine must be stopped immediately.
  const ok1 = await mgr.startVoiceMode();
  assert.equal(ok1, false);
  assert.equal(engines.length, 1);
  assert.equal(engines[0].stopped, true);
  assert.equal(mgr.hasSocket(), false);
  assert.equal(errors.length, 1);

  // 2. When active and voice settings switch back to local TTS, active voice stops automatically.
  serverVoiceDuplex = true;
  const ok2 = await mgr.startVoiceMode();
  assert.equal(ok2, true);
  assert.equal(mgr.voiceSnapshot().active, true);
  voiceStatus = { asr_provider: "deepseek", asr_ready: true, tts_provider: "local", tts_ready: true };
  voiceListeners.forEach((fn) => fn({ status: voiceStatus }));
  assert.equal(engines[1].stopped, true);
  assert.equal(mgr.voiceSnapshot().ready, false);
  assert.equal(mgr.voiceSnapshot().active, false);
});

test("voice transcript immediately activates pendingMainTurn processing and triggers run sync without 2s poll", async () => {
  let state = initialDuplexState();
  assert.equal(shouldShowDuplexPendingProcessing(true, state, null, null), false);

  // 1. Non-empty final voice transcript immediately activates pending processing indicator!
  state = reduceDuplexFrame(state, { type: "voice.transcript", seq: 1, client_request_id: "v1", text: "查一下天气", is_final: true });
  assert.equal(state.pendingMainTurn, true);
  assert.equal(deriveDuplexActivityHint(state), "thinking");
  assert.equal(shouldShowDuplexPendingProcessing(true, state, null, null), true);
  assert.equal(shouldShowDuplexPendingProcessing(true, state, { reconnecting: true }, null), true);
  assert.equal(shouldShowDuplexPendingProcessing(true, state, { reconnecting: false, startedAt: Date.now() }, null), false);

  // 2. Non-main decisions (SIDE_REPLY / IGNORE / PREEMPT_STOP) clear pendingMainTurn immediately.
  state = reduceDuplexFrame(state, { type: "arbitration.decided", seq: 2, decision: "SIDE_REPLY" });
  assert.equal(state.pendingMainTurn, false);
  assert.equal(duplexFrameRunHintMode({ type: "arbitration.decided", decision: "SIDE_REPLY" }), "");

  // 3. Main-thread decisions and direct admission trigger immediate run sync hints!
  assert.equal(duplexFrameRunHintMode({ type: "input.admitted", state: "direct" }), "immediate");
  assert.equal(duplexFrameRunHintMode({ type: "arbitration.decided", decision: "COALESCED_FOLLOWUP" }), "retry");
  assert.equal(duplexFrameRunHintMode({ type: "assistant.delta", delta: "hi" }), "immediate");

  // 4. Manager forwards run hints to attached AssistantChat surface target immediately.
  const sockets = [];
  const createSocket = (_sid, onFrame, onConn) => {
    const sock = { sendJson: () => true, sendBinary: () => true, close() {}, emitFrame: onFrame, emitConn: onConn };
    sockets.push(sock);
    return sock;
  };
  const h = harness("./assistant-duplex.jsx", {
    WbcVoice: { subscribe: () => () => {} },
    WBC_ICONS: {},
    wbcFormatTime: () => "",
    wbcRenderMarkdown: (t) => String(t || ""),
    AssistantDuplexVoiceButton: () => null,
    DuplexWaveIcon: () => null,
    startDuplexVoiceEngine: async () => ({ stop() {} }),
    workbenchServices: {},
    buildDuplexWsUrl,
    deriveDuplexActivityHint,
    dropOptimisticGuidanceMessages,
    duplexFrameRunHintMode,
    initialDuplexState,
    isApiVoiceDuplexReady,
    mergeOptimisticGuidanceMessage,
    optimisticRequestIdsToDropForFrame,
    reduceDuplexFrame,
  });
  h.context.setTimeout = setTimeout;
  h.context.clearTimeout = clearTimeout;
  const duplexMod = h.run((m) => m);
  const mgr = duplexMod.createAssistantDuplexManager({ createSocket, isPluginEnabled: () => true, bgCloseDelayMs: 0 });
  const hints = [];
  const detach = mgr.attachSurface({}, { engine: null, setChat: null, onRunHint: (mode, frame) => hints.push([mode, frame.type]) });
  sockets[0].emitFrame({ type: "input.admitted", seq: 1, state: "direct" });
  sockets[0].emitFrame({ type: "arbitration.decided", seq: 2, decision: "PREEMPT_PIVOT" });
  assert.deepEqual(hints, [["immediate", "input.admitted"], ["retry", "arbitration.decided"]]);
  mgr.clearPendingMainTurn();
  assert.equal(mgr.snapshot().state.pendingMainTurn, false);
  detach();
});

test("downlink player preserves strict FIFO decode order and schedules same-utterance chunks back-to-back", async () => {
  const voiceMod = harness("./assistant-duplex-voice.jsx", {
    wbLiveStatus: { acquire: () => () => {} },
    BINARY_FRAME_AUDIO_DOWN,
    BINARY_FRAME_AUDIO_UP,
    hashUtteranceId,
    packDuplexBinaryFrame,
    unpackDuplexBinaryFrame,
  }).run((m) => m);

  const createdSources = [];
  const resolvers = [];
  const fakeContext = {
    currentTime: 10.0,
    state: "running",
    destination: {},
    createGain: () => ({
      gain: { value: 1, setTargetAtTime() {}, cancelScheduledValues() {}, setValueAtTime() {}, exponentialRampToValueAtTime() {} },
      connect() {},
    }),
    createBufferSource: () => {
      const src = {
        buffer: null,
        startedAt: null,
        stopped: false,
        onended: null,
        connect() {},
        start(when) { this.startedAt = when; },
        stop() { this.stopped = true; },
      };
      createdSources.push(src);
      return src;
    },
    decodeAudioData: () => new Promise((resolve) => { resolvers.push(resolve); }),
    resume: async () => {},
  };

  const player = voiceMod.createDownlinkAudioPlayer(fakeContext, { sendJson: () => {}, onSpeakingChange: () => {} });
  player.onAudioMeta({ generation: 1, seq: 1, audio_epoch: 1, utterance_id: "utt_stream", segment_id: 0, chunk_seq: 0 });
  player.onBinaryAudio(packDuplexBinaryFrame({
    kind: BINARY_FRAME_AUDIO_DOWN, generation: 1, utteranceHash: 55, seq: 1, payload: new Uint8Array([1, 2]),
  }).buffer);
  player.onAudioMeta({ generation: 1, seq: 2, audio_epoch: 1, utterance_id: "utt_stream", segment_id: 0, chunk_seq: 1 });
  player.onBinaryAudio(packDuplexBinaryFrame({
    kind: BINARY_FRAME_AUDIO_DOWN, generation: 1, utteranceHash: 55, seq: 2, payload: new Uint8Array([3, 4]),
  }).buffer);

  // Chunk 2 decodes BEFORE Chunk 1 -> strict FIFO chain MUST still play Chunk 1 first!
  resolvers[1]({ duration: 0.25, tag: "chunk2" });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(createdSources.length, 0);

  resolvers[0]({ duration: 0.25, tag: "chunk1" });
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(createdSources.length, 2);
  assert.equal(createdSources[0].buffer.tag, "chunk1");
  assert.equal(createdSources[1].buffer.tag, "chunk2");
  assert.equal(createdSources[0].startedAt, 10.0);
  assert.equal(createdSources[1].startedAt, 10.25); // exact sample-accurate boundary, zero gap!

  // Barge-in stops EVERY scheduled source cleanly.
  player.interruptSpeaking();
  assert.equal(createdSources[0].stopped, true);
  assert.equal(createdSources[1].stopped, true);
  assert.equal(player.isPlaying(), false);
});

test("mic meter pauses while modal scrim is open and topbar sizer uses static equalizer", async () => {
  const fs = await import("node:fs");
  const path = await import("node:path");
  const vm = await import("node:vm");
  const { fileURLToPath } = await import("node:url");
  const { transformSync } = await import("esbuild");
  const dir = path.dirname(fileURLToPath(import.meta.url));
  const topbarStatus = fs.readFileSync(path.join(dir, "../shell/topbar-status.jsx"), "utf8");
  const css = fs.readFileSync(path.join(dir, "../../workbench.css"), "utf8");

  assert.match(topbarStatus, /<WorkbenchStatusDropletIcons[^>]*isSizer=\{true\}/);
  assert.match(topbarStatus, /WorkbenchMicEqualizerPlaceholder/);
  assert.match(css, /\.workbench-status-mic-eq\.is-sizer i\s*\{[^}]*animation:\s*none;/);
  assert.match(css, /html\[data-wb-modal-open="true"\]\s+\.workbench-voice-command-btn\.is-active \.wbc-duplex-bar/);

  const dispatched = [];
  const doc = { hidden: false, documentElement: { dataset: {} } };
  const win = {
    __cyreneMicLevels: null,
    dispatchEvent: (ev) => dispatched.push(ev),
  };
  const vadCtx = { module: { exports: {} }, window: win, document: doc };
  vm.runInNewContext(
    transformSync(fs.readFileSync(path.join(dir, "./assistant-duplex-vad.mjs"), "utf8"), { loader: "js", format: "cjs" }).code,
    vadCtx
  );
  const deps = {
    wbLiveStatus: { acquire: () => () => {} },
    wbcT: (_k, fallback) => fallback,
    BINARY_FRAME_AUDIO_DOWN,
    BINARY_FRAME_AUDIO_UP,
    hashUtteranceId,
    packDuplexBinaryFrame,
    unpackDuplexBinaryFrame,
    ...vadCtx.module.exports,
  };
  const voiceCtx = {
    module: { exports: {} },
    require: () => deps,
    window: win,
    document: doc,
    CustomEvent: function CustomEvent(type, init) { this.type = type; this.detail = init && init.detail; },
  };
  vm.runInNewContext(
    transformSync(fs.readFileSync(path.join(dir, "./assistant-duplex-voice.jsx"), "utf8"), { loader: "jsx", format: "cjs" }).code,
    voiceCtx
  );
  const voiceMod = voiceCtx.module.exports;

  let now = 1000;
  const vad = voiceMod.createUplinkVadProcessor({
    sourceRate: 16000,
    getGeneration: () => 1,
    isSpeaking: () => false,
    sendBinary: () => {},
    sendJson: () => {},
    setDucked: () => {},
    getLatestWatermark: () => null,
    nowFn: () => now,
  });

  const chunk = new Float32Array(1600);
  chunk.fill(0.001);
  vad.onAudioChunk(chunk);
  assert.equal(dispatched.length, 1);

  // When a full-screen confirm modal is open, mic meter events are paused.
  doc.documentElement.dataset.wbModalOpen = "true";
  now += 120;
  vad.onAudioChunk(chunk);
  assert.equal(dispatched.length, 1);

  delete doc.documentElement.dataset.wbModalOpen;
  now += 120;
  vad.onAudioChunk(chunk);
  assert.equal(dispatched.length, 2);
});

test("WbcVoice.stop skips subscriber notifications when idle", async () => {
  const fs = await import("node:fs");
  const path = await import("node:path");
  const vm = await import("node:vm");
  const { fileURLToPath } = await import("node:url");
  const { transformSync } = await import("esbuild");
  const dir = path.dirname(fileURLToPath(import.meta.url));
  const deps = {
    workbenchServices: {},
    wbcT: (_k, fallback) => fallback || "",
  };
  const ctx = {
    module: { exports: {} },
    require: () => deps,
    window: { addEventListener: () => {} },
    fetch: () => new Promise(() => {}),
    URL: { revokeObjectURL: () => {} },
    Date,
    Set,
    Map,
    Promise,
  };
  vm.runInNewContext(
    transformSync(fs.readFileSync(path.join(dir, "./voice-playback.jsx"), "utf8"), { loader: "jsx", format: "cjs" }).code,
    ctx
  );
  const voiceMod = ctx.module.exports;

  let notifications = 0;
  const unsub = voiceMod.WbcVoice.subscribe(() => { notifications += 1; });
  assert.equal(notifications, 1); // initial subscribe emit

  // Stopping while idle must not broadcast redundant updates to all messages.
  voiceMod.WbcVoice.stop();
  assert.equal(notifications, 1);
  unsub();
});
