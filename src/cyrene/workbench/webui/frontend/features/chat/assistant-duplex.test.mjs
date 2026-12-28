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
  hashUtteranceId,
  initialDuplexState,
  isApiVoiceDuplexReady,
  mergeOptimisticGuidanceMessage,
  optimisticRequestIdsToDropForFrame,
  packDuplexBinaryFrame,
  reduceDuplexFrame,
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
  assert.equal(createdSources[1].stopped, true);
  assert.ok(createdSources[1].stopAt > fakeContext.currentTime); // scheduled after smooth fade-out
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
