"""M5 tests: API-only voice capabilities, instant agent wakeup, binary WS audio & TTS abort."""

from __future__ import annotations

import asyncio
from pathlib import Path
import struct
import sys

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from cyrene.plugins.builtin.cyrene_duplex.coordinator import DuplexCoordinator
from cyrene.plugins.builtin.cyrene_duplex.protocol import (
    BINARY_FRAME_AUDIO_DOWN,
    BINARY_FRAME_AUDIO_UP,
    pack_binary_audio_frame,
    unpack_binary_audio_frame,
)
from cyrene.plugins.builtin.cyrene_duplex.routes import register_duplex_routes
from cyrene.plugins.builtin.cyrene_duplex.side_responder import SideResponder
from cyrene.plugins.builtin.cyrene_duplex.store import DuplexStore
from cyrene.plugins.builtin.cyrene_duplex.voice_adapters import (
    ApiVoiceCapabilities,
    CyreneApiVoiceEgress,
    CyreneApiVoiceIngress,
    VoiceSentenceBuffer,
    pcm16_to_wav_bytes,
    resolve_api_voice_capabilities,
)
from cyrene.workbench.projects.assistant import ASSISTANT_ID

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from duplex_sim.clock import VirtualClock  # noqa: E402
from duplex_sim.doubles import SimAuditLog, SimDuplexHostPort  # noqa: E402


def _fake_pcm16(samples: int = 1600) -> bytes:
    return struct.pack(f"<{samples}h", *([1200] * samples))


def _fake_wav(samples: int = 800) -> bytes:
    return pcm16_to_wav_bytes(_fake_pcm16(samples), sample_rate=16000, channels=1)


def test_api_voice_capabilities_strictly_rejects_local_onnx() -> None:
    # Local ASR + local TTS -> strictly blocked.
    local_both = resolve_api_voice_capabilities({
        "asr_provider": "local",
        "asr_ready": True,
        "tts_provider": "local",
        "tts_ready": True,
    })
    assert local_both.voice_duplex is False
    assert local_both.voice_policy == "api_only"

    # Cloud ASR + local TTS -> still blocked.
    mixed = resolve_api_voice_capabilities({
        "asr_provider": "deepseek",
        "asr_ready": True,
        "tts_provider": "local",
        "tts_ready": True,
    })
    assert mixed.voice_duplex is False

    # DeepSeek API ASR + MiniMax API TTS -> ready!
    cloud_ready = resolve_api_voice_capabilities({
        "asr_provider": "deepseek",
        "asr_ready": True,
        "tts_provider": "minimax",
        "tts_ready": True,
        "tts_model": "speech-2.8-turbo",
    })
    assert cloud_ready.voice_duplex is True
    assert cloud_ready.asr_provider == "deepseek"
    assert cloud_ready.tts_provider == "minimax"
    assert cloud_ready.tts_model == "speech-2.8-turbo"


def test_voice_sentence_buffer_incremental_and_code_fence_safe() -> None:
    buf = VoiceSentenceBuffer(max_clause_chars=48)
    assert buf.push_delta("你好，我现在帮你查") == []
    segs = buf.push_delta("北京到上海的高铁。")
    assert len(segs) == 1
    spoken, start, end = segs[0]
    assert "北京到上海的高铁" in spoken
    assert start == 0
    assert end > start

    # Does not emit mid-code-block until fence closes.
    assert buf.push_delta("```python\nprint(1)") == []
    flushed = buf.push_delta("\n```\n已经完成了。")
    assert any("已经完成了" in item[0] for item in flushed)


def test_voice_mode_wakes_idle_agent_and_streams_binary_tts_over_ws(tmp_path: Path) -> None:
    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    caps = ApiVoiceCapabilities(
        voice_duplex=True,
        voice_policy="api_only",
        asr_ready=True,
        tts_ready=True,
        asr_provider="deepseek",
        tts_provider="minimax",
        tts_model="speech-2.8-turbo",
    )
    synthesized_texts: list[str] = []
    transcribed_wavs: list[int] = []

    def fake_asr(wav_bytes: bytes) -> dict:
        transcribed_wavs.append(len(wav_bytes))
        return {"text": "不对，改成查高铁", "silence_only": False, "model": "deepseek"}

    def fake_tts(text: str) -> bytes:
        synthesized_texts.append(text)
        return _fake_wav(800)

    coord = DuplexCoordinator(
        store,
        host,
        side_responder=SideResponder(),
        voice_ingress=CyreneApiVoiceIngress(transcribe_fn=fake_asr, capabilities_fn=lambda: caps),
        voice_egress=CyreneApiVoiceEgress(synthesize_fn=fake_tts, capabilities_fn=lambda: caps),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
        voice_wake_delay_ms=0,
    )
    host.bind(coord)

    app = FastAPI()
    router = APIRouter()
    register_duplex_routes(router, coord)
    app.include_router(router)
    client = TestClient(app)

    with client.websocket_connect(f"/api/workbench/chats/{ASSISTANT_ID}/duplex") as ws:
        hello = ws.receive_json()
        assert hello["capabilities"]["voice_duplex"] is True
        assert hello["capabilities"]["voice_policy"] == "api_only"
        assert hello["capabilities"]["voice_asr_provider"] == "deepseek"
        assert hello["capabilities"]["voice_tts_provider"] == "minimax"

        # 1. Clicking the voice button sends client.voice_mode(enabled=True, wake_agent=True).
        ws.send_json({"type": "client.voice_mode", "enabled": True, "wake_agent": True})
        mode_evt = ws.receive_json()
        assert mode_evt["type"] == "voice.mode.changed"
        assert mode_evt["enabled"] is True
        assert mode_evt["state"] == "listening"
        wake_evt = ws.receive_json()
        assert wake_evt["type"] == "voice.mode.changed"
        assert wake_evt["state"] == "waking"
        # Agent is woken when wake_delay_ms=0!
        assert len(audit.started_main_turns) == 1

        # 2. Assistant replies -> incremental TTS synthesizes WAV and streams binary downlink audio.
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_wake_1", run_id="run_wake_1")
        coord.on_main_stream_delta(ASSISTANT_ID, "你好，我在，有什么需要我帮忙？")
        coord.on_main_stream_finished(ASSISTANT_ID, run_id="run_wake_1")

        seen_meta = None
        seen_audio = None
        for _ in range(8):
            msg = ws.receive()
            if msg.get("bytes") is not None:
                seen_audio = msg["bytes"]
                break
            if msg.get("text"):
                import json

                parsed = json.loads(msg["text"])
                if parsed.get("type") == "voice.audio.meta":
                    seen_meta = parsed

        assert seen_meta is not None
        assert "你好" in seen_meta["spoken_text"]
        assert seen_audio is not None
        header, wav_payload = unpack_binary_audio_frame(seen_audio)
        assert header["kind"] == BINARY_FRAME_AUDIO_DOWN
        assert wav_payload[:4] == b"RIFF"
        assert len(synthesized_texts) == 1

        # 3. Simulate user speaking while assistant is streaming -> binary uplink PCM -> API ASR -> PREEMPT_PIVOT!
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_flight_2", run_id="run_flight_2")
        coord.on_main_stream_delta(ASSISTANT_ID, "正在为你查询航班信息，请稍等")
        ws.send_bytes(
            pack_binary_audio_frame(
                kind=BINARY_FRAME_AUDIO_UP,
                generation=1,
                utterance_hash=0,
                seq=1,
                payload=_fake_pcm16(1600),
            )
        )
        ws.send_json({"type": "client.voice_utterance_end"})

        seen_transcript = None
        seen_flush = None
        for _ in range(16):
            msg = ws.receive()
            if msg.get("bytes") is not None:
                continue
            if msg.get("text"):
                import json

                parsed = json.loads(msg["text"])
                if parsed.get("type") == "voice.transcript":
                    seen_transcript = parsed
                elif parsed.get("type") == "output.flush" and int(parsed.get("min_generation") or 0) >= 2:
                    seen_flush = parsed
                    if seen_transcript is not None:
                        break

        assert len(transcribed_wavs) == 1
        assert seen_transcript is not None
        assert seen_transcript["text"] == "不对，改成查高铁"
        assert seen_flush is not None
        assert seen_flush["min_generation"] >= 2


def test_voice_mode_rejected_cleanly_when_api_voice_not_configured(tmp_path: Path) -> None:
    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    coord = DuplexCoordinator(
        store,
        host,
        voice_capabilities_fn=lambda: ApiVoiceCapabilities(voice_duplex=False),
        now_ms_fn=lambda: clock.now_ms,
    )
    host.bind(coord)

    result = asyncio.run(coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=True))
    assert result["ok"] is False
    assert result["code"] == "api_voice_not_configured"
    assert audit.started_main_turns == []


def test_binary_header_is_exact_16_bytes_and_preemption_and_dedupe_work() -> None:
    from cyrene.plugins.builtin.cyrene_duplex.arbitrator import ArbitrationContext, ParallelArbitrator
    from cyrene.plugins.builtin.cyrene_duplex.models import ArbitrationUnit, SteeringDecision
    from cyrene.plugins.builtin.cyrene_duplex.protocol import BINARY_HEADER_STRUCT
    from cyrene.workbench.chat.chat_application import deduplicate_projected_messages

    # 1. Exact 16-byte CYDX header aligns with JS BINARY_HEADER_BYTES = 16 (no RIFF truncation!).
    assert BINARY_HEADER_STRUCT.size == 16
    wav = _fake_wav(400)
    packed = pack_binary_audio_frame(
        kind=BINARY_FRAME_AUDIO_DOWN,
        generation=3,
        utterance_hash=123,
        seq=4,
        payload=wav,
    )
    assert packed[:4] == b"CYDX"
    assert packed[16:20] == b"RIFF"

    # 2. Multi-clause stop cue interrupts immediately in Tier-0; voice barge-in pivots.
    arb = ParallelArbitrator()
    stop_dec = arb.classify_tier0(
        ArbitrationUnit(unit_id="u1", session_id=ASSISTANT_ID, client_request_ids=("r1",), merged_text="算了，停下吧，不用看了。", modality="voice_transcript"),
        ArbitrationContext(session_status="running", active_utterance_tail="正在查询天气"),
    )
    assert stop_dec is not None
    assert stop_dec.decision == SteeringDecision.PREEMPT_STOP
    assert stop_dec.interrupt_main_turn is True

    voice_barge = arb.classify_heuristic(
        ArbitrationUnit(unit_id="u2", session_id=ASSISTANT_ID, client_request_ids=("r2",), merged_text="介绍一下你自己吧。", modality="voice_transcript"),
        ArbitrationContext(session_status="running", active_utterance_tail="嗨，我又在啦。"),
    )
    assert voice_barge.decision == SteeringDecision.PREEMPT_PIVOT
    assert voice_barge.interrupt_main_turn is True

    # 3. Duplicate persisted user messages sharing id or clientRequestId collapse cleanly.
    deduped = deduplicate_projected_messages([
        {"id": "msg_1", "role": "user", "content": "看看明天深圳的天气吧。", "clientRequestId": "voice_1", "createdAt": "2026-12-28T02:59:33Z"},
        {"id": "msg_1", "role": "user", "content": "看看明天深圳的天气吧。", "clientRequestId": "voice_1", "createdAt": "2026-12-28T02:59:33Z"},
    ])
    assert len(deduped) == 1


def test_voice_ingress_isolates_utterance_hashes_and_deduplicates_utterance_end(tmp_path: Path) -> None:
    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    caps = ApiVoiceCapabilities(
        voice_duplex=True,
        voice_policy="api_only",
        asr_ready=True,
        tts_ready=True,
        asr_provider="deepseek",
        tts_provider="minimax",
    )
    calls: list[int] = []

    def fake_asr(wav_bytes: bytes) -> dict:
        calls.append(len(wav_bytes))
        return {"text": f"utt_{len(calls)}", "silence_only": False, "model": "deepseek"}

    ingress = CyreneApiVoiceIngress(transcribe_fn=fake_asr, capabilities_fn=lambda: caps)
    coord = DuplexCoordinator(
        store,
        host,
        voice_ingress=ingress,
        voice_egress=CyreneApiVoiceEgress(synthesize_fn=lambda _: _fake_wav(200), capabilities_fn=lambda: caps),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
    )
    host.bind(coord)

    async def scenario() -> None:
        # Interleave two distinct utterance hashes: their PCM buffers must stay isolated!
        await coord.on_voice_audio_frame(ASSISTANT_ID, _fake_pcm16(800), utterance_hash=101)
        await coord.on_voice_audio_frame(ASSISTANT_ID, _fake_pcm16(1600), utterance_hash=202)

        r1 = await coord.on_voice_utterance_end(ASSISTANT_ID, client_request_id="req_101", utterance_hash=101)
        assert r1["ok"] is True
        assert r1["transcript"] == "utt_1"

        # Duplicate utterance_end with the same client_request_id must be ignored without invoking ASR again.
        r1_dup = await coord.on_voice_utterance_end(ASSISTANT_ID, client_request_id="req_101", utterance_hash=101)
        assert r1_dup["ok"] is True
        assert r1_dup["duplicate"] is True
        assert len(calls) == 1

        # Second utterance buffer remained intact and produces a larger WAV than the first.
        r2 = await coord.on_voice_utterance_end(ASSISTANT_ID, client_request_id="req_202", utterance_hash=202)
        assert r2["ok"] is True
        assert r2["transcript"] == "utt_2"
        assert len(calls) == 2
        assert calls[1] > calls[0]

    asyncio.run(scenario())


def test_delayed_5s_voice_wakeup_and_cancel_on_user_input(tmp_path: Path) -> None:
    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    caps = ApiVoiceCapabilities(
        voice_duplex=True, voice_policy="api_only", asr_ready=True, tts_ready=True,
        asr_provider="deepseek", tts_provider="minimax",
    )
    coord = DuplexCoordinator(
        store,
        host,
        voice_ingress=CyreneApiVoiceIngress(transcribe_fn=lambda _: {"text": ""}, capabilities_fn=lambda: caps),
        voice_egress=CyreneApiVoiceEgress(synthesize_fn=lambda _: _fake_wav(200), capabilities_fn=lambda: caps),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        schedule_fn=clock.schedule,
        voice_wake_delay_ms=5000,
    )
    host.bind(coord)

    async def scenario() -> None:
        # Case A: stays silent for 5s -> agent wakes only after 5000ms.
        res = await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=True)
        assert res["ok"] is True
        assert res["woke_agent"] is False
        assert res["wake_scheduled"] is True
        assert len(audit.started_main_turns) == 0

        await clock.run_until(clock.now_ms + 4999)
        assert len(audit.started_main_turns) == 0

        await clock.run_until(clock.now_ms + 1)
        assert len(audit.started_main_turns) == 1

        # Case B: user speaks within 5s -> delayed idle wakeup is cancelled.
        await coord.set_voice_mode(ASSISTANT_ID, enabled=False, wake_agent=False)
        audit.started_main_turns.clear()
        await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=True)
        await clock.run_until(clock.now_ms + 2000)
        coord.on_input_activity(ASSISTANT_ID, active=True, modality="vad")
        await clock.run_until(clock.now_ms + 4000)
        assert len(audit.started_main_turns) == 0

    asyncio.run(scenario())


def test_semantic_stop_speaking_without_keyword_matching_and_new_reply_preempts_old_audio(tmp_path: Path) -> None:
    from cyrene.plugins.builtin.cyrene_duplex.arbitrator import ParallelArbitrator

    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    caps = ApiVoiceCapabilities(
        voice_duplex=True, voice_policy="api_only", asr_ready=True, tts_ready=True,
        asr_provider="deepseek", tts_provider="minimax",
    )
    seen_contexts: list[dict] = []
    emitted_frames: list[dict] = []
    recorded_interruptions: list[dict] = []

    async def record_interruption(session_id: str, text: str, *, client_request_id: str, attachments=None):
        msg = {
            "id": f"msg_interrupt_{client_request_id}",
            "role": "user",
            "content": text,
            "clientRequestId": client_request_id,
            "createdAt": "2026-12-28T03:40:00+00:00",
        }
        recorded_interruptions.append(msg)
        return msg

    host.record_user_interruption = record_interruption  # type: ignore[attr-defined]

    async def fake_tier1_llm(unit, context):
        seen_contexts.append({
            "text": unit.merged_text,
            "assistant_speaking_audio": context.assistant_speaking_audio,
            "session_status": context.session_status,
        })
        # Pure semantic classification (NOT keyword matching): user tells assistant to shut up.
        return {
            "decision": "PREEMPT_STOP",
            "interrupt_main_turn": True,
            "cancel_target_tasks": False,
            "confidence": 0.96,
            "brief_ack": "",
            "reason_code": "semantic_stop_speaking",
        }

    coord = DuplexCoordinator(
        store,
        host,
        arbitrator=ParallelArbitrator(tier1_classifier=fake_tier1_llm, tier1_timeout_s=2.0),
        voice_ingress=CyreneApiVoiceIngress(
            transcribe_fn=lambda _: {"text": "哎呀！你闭嘴吧。", "silence_only": False, "model": "deepseek"},
            capabilities_fn=lambda: caps,
        ),
        voice_egress=CyreneApiVoiceEgress(synthesize_fn=lambda _: _fake_wav(200), capabilities_fn=lambda: caps),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
        voice_wake_delay_ms=5000,
    )
    host.bind(coord)
    coord.add_trace_listener(emitted_frames.append)

    async def scenario() -> None:
        await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=False)
        # 1. Text stream finished (session_status == "idle"), but client TTS is STILL playing!
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_1", run_id="run_1")
        coord.on_main_stream_delta(ASSISTANT_ID, "这里是一段很长的语音回复。")
        coord.on_main_stream_finished(ASSISTANT_ID, run_id="run_1")
        coord.on_client_playback_state(ASSISTANT_ID, speaking=True, utterance_id="utt_1")
        assert host.session_status(ASSISTANT_ID) == "idle"

        # 2. User starts talking -> client sends barge_in -> backend immediately flushes remaining TTS!
        coord.on_client_barge_in(ASSISTANT_ID, reason="user_speaking")
        barge_flushes = [f for f in emitted_frames if f["type"] == "output.flush" and f["reason"] == "user_speaking"]
        assert len(barge_flushes) == 1

        # 3. User finishes saying "哎呀！你闭嘴吧。" -> routed to semantic Tier-1 LLM (NOT DIRECT!),
        #    which returns PREEMPT_STOP -> ZERO new reply started!
        await coord.on_voice_audio_frame(ASSISTANT_ID, _fake_pcm16(1600), utterance_hash=77)
        res = await coord.on_voice_utterance_end(
            ASSISTANT_ID,
            client_request_id="req_shutup",
            utterance_hash=77,
            assistant_speaking=True,
        )
        assert res["ok"] is True
        assert len(seen_contexts) == 1
        assert seen_contexts[0]["assistant_speaking_audio"] is True
        assert seen_contexts[0]["text"] == "哎呀！你闭嘴吧。"
        assert audit.started_main_turns == []
        assert len(recorded_interruptions) == 1
        assert recorded_interruptions[0]["content"] == "哎呀！你闭嘴吧。"
        assert any(f["type"] == "user.message.saved" and f["client_request_id"] == "req_shutup" for f in emitted_frames)

        # 4. A new agent reply starting while an older reply is speaking MUST emit output.flush with a higher audio_epoch!
        coord.on_client_playback_state(ASSISTANT_ID, speaking=True, utterance_id="utt_old")
        emitted_frames.clear()
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_new", run_id="run_new")
        new_flushes = [f for f in emitted_frames if f["type"] == "output.flush" and f["reason"] == "new_agent_reply"]
        assert len(new_flushes) == 1
        assert new_flushes[0]["active_utterance_id"] == "utt_new"
        assert new_flushes[0]["min_audio_epoch"] >= 1

    asyncio.run(scenario())


def test_exit_voice_mode_tool_exposed_to_assistant_and_stops_voice_mode(tmp_path: Path) -> None:
    from cyrene.core.plugin.plugin import PluginContext
    from cyrene.plugins.builtin.cyrene_duplex import TOOL_NAMES, plugin_pack
    from cyrene.workbench.core_adapter.assistant_profile import ASSISTANT_DIRECT_TOOL_NAMES

    assert "exit_voice_mode" in TOOL_NAMES
    assert "exit_voice_mode" in ASSISTANT_DIRECT_TOOL_NAMES
    tool = next(p for p in plugin_pack.plugins if p.name == "exit_voice_mode")
    assert tool.metadata["model_visible"] == "assistant"
    assert tool.metadata["main_only"] is True

    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    caps = ApiVoiceCapabilities(
        voice_duplex=True, voice_policy="api_only", asr_ready=True, tts_ready=True,
        asr_provider="deepseek", tts_provider="minimax",
    )
    coord = DuplexCoordinator(
        store,
        host,
        voice_ingress=CyreneApiVoiceIngress(transcribe_fn=lambda _: {"text": ""}, capabilities_fn=lambda: caps),
        voice_egress=CyreneApiVoiceEgress(synthesize_fn=lambda _: _fake_wav(200), capabilities_fn=lambda: caps),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        voice_wake_delay_ms=5000,
    )
    host.bind(coord)
    emitted: list[dict] = []
    coord.add_trace_listener(emitted.append)

    async def scenario() -> None:
        await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=False)
        assert coord.is_voice_mode_active(ASSISTANT_ID) is True

        ctx = PluginContext(
            data={"run_context": {"session_id": ASSISTANT_ID}},
            services={"duplex": coord},
            tree_id=ASSISTANT_ID,
        )
        out = await tool.handler({"reason": "user_requested"}, ctx)
        assert out["exited"] is True
        assert out["voice_mode"] is False
        assert coord.is_voice_mode_active(ASSISTANT_ID) is False
        assert any(f["type"] == "voice.mode.changed" and f["enabled"] is False for f in emitted)

        # Calling again when already inactive is safe and idempotent.
        out2 = await tool.handler({}, ctx)
        assert out2["exited"] is False
        assert out2["already_inactive"] is True

    asyncio.run(scenario())


def test_barge_in_continue_speaking_is_never_silently_ignored_and_reaches_agent(tmp_path: Path) -> None:
    from cyrene.plugins.builtin.cyrene_duplex.arbitrator import ParallelArbitrator

    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    caps = ApiVoiceCapabilities(
        voice_duplex=True, voice_policy="api_only", asr_ready=True, tts_ready=True,
        asr_provider="deepseek", tts_provider="minimax",
    )

    # Even if Tier-1 LLM mistakenly returns IGNORE for "继续说，你继续说。" after audio already stopped,
    # the safety guard upgrades it to PREEMPT_PIVOT so the agent actually receives it and keeps talking!
    async def ignore_tier1(_unit, _context):
        return {
            "decision": "IGNORE",
            "interrupt_main_turn": False,
            "confidence": 0.92,
            "reason_code": "backchannel",
        }

    coord = DuplexCoordinator(
        store,
        host,
        arbitrator=ParallelArbitrator(tier1_classifier=ignore_tier1, tier1_timeout_s=2.0),
        voice_ingress=CyreneApiVoiceIngress(
            transcribe_fn=lambda _: {"text": "继续说，你继续说。", "silence_only": False, "model": "deepseek"},
            capabilities_fn=lambda: caps,
        ),
        voice_egress=CyreneApiVoiceEgress(synthesize_fn=lambda _: _fake_wav(200), capabilities_fn=lambda: caps),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
        voice_wake_delay_ms=5000,
    )
    host.bind(coord)

    async def scenario() -> None:
        await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=False)
        coord.on_client_playback_state(ASSISTANT_ID, speaking=True, utterance_id="utt_1")
        coord.on_client_barge_in(ASSISTANT_ID, reason="user_speaking")
        await coord.on_voice_audio_frame(ASSISTANT_ID, _fake_pcm16(1600), utterance_hash=55)
        res = await coord.on_voice_utterance_end(
            ASSISTANT_ID,
            client_request_id="req_continue",
            utterance_hash=55,
            assistant_speaking=True,
        )
        assert res["ok"] is True
        # Agent MUST receive "继续说，你继续说。" as a main turn (and it shows in message list),
        # and rt.client_speaking MUST NOT stay stuck True!
        assert len(audit.started_main_turns) == 1
        assert audit.started_main_turns[0]["text"] == "继续说，你继续说。"
        assert coord._runtime(ASSISTANT_ID).client_speaking is False

    asyncio.run(scenario())


def test_chat_run_visible_interrupted_messages_preserves_partial_reply_and_drops_empty_placeholders() -> None:
    from cyrene.workbench.chat.chat_runs import ChatRun

    run = ChatRun(ASSISTANT_ID, {"type": "ack", "runId": "run_partial_test"})
    run.timeline.apply({"type": "reply_start", "source": "s1"})
    run.timeline.apply({"type": "reply_delta", "source": "s1", "delta": "澳大利亚旅游签 600 一般需要"})
    # Also simulate an empty placeholder record that should be skipped.
    run.timeline.apply({"type": "reply_start", "source": "s2"})

    preserved = run.visible_interrupted_messages()
    assert len(preserved) == 1
    assert preserved[0]["role"] == "assistant"
    assert preserved[0]["content"] == "澳大利亚旅游签 600 一般需要"
    assert preserved[0]["status"] == "cancelled"
    assert preserved[0]["interrupted"] is True


def test_interrupt_and_persist_commits_partial_reply_before_publishing_interrupted() -> None:
    from cyrene.workbench.chat.chat_runs import ChatRun, ChatRunManager

    order: list[str] = []
    persisted_chats: dict[str, dict] = {ASSISTANT_ID: {"id": ASSISTANT_ID, "status": "running", "messages": []}}

    class FakeRepo:
        def mutate_one(self, chat_id: str, mutation):
            order.append("persist")
            mutation(persisted_chats[chat_id])
            return persisted_chats[chat_id]

    class FakeRuntime:
        def request_cancel(self, chat_id: str, reason: str) -> None:
            order.append(f"cancel:{reason}")

    class FakeCoord:
        def interrupt(self, kind: str, chat_id: str, *, reason: str) -> None:
            order.append(f"coord:{reason}")

    mgr = ChatRunManager.__new__(ChatRunManager)
    mgr.conversation_runtime = FakeRuntime()
    mgr._coordinator = FakeCoord()
    mgr._repository = FakeRepo()
    run = ChatRun(ASSISTANT_ID, {"type": "ack", "runId": "run_order_test"})
    run.timeline.apply({"type": "reply_start", "source": "s1"})
    run.timeline.apply({"type": "reply_delta", "source": "s1", "delta": "这是说到一半的话"})
    orig_publish = run.publish

    async def tracked_publish(event: dict) -> None:
        order.append(f"publish:{event.get('type')}")
        await orig_publish(event)

    run.publish = tracked_publish  # type: ignore[method-assign]
    mgr.runs = {ASSISTANT_ID: run}

    ok = asyncio.run(mgr.interrupt_and_persist(ASSISTANT_ID))
    assert ok is True
    # Durable SQLite commit MUST happen strictly BEFORE publishing the interrupted SSE event
    # so the frontend's post-clear sync poll can never overwrite and flash away the partial message!
    assert order.index("persist") < order.index("publish:interrupted")
    assert len(persisted_chats[ASSISTANT_ID]["messages"]) == 1
    assert persisted_chats[ASSISTANT_ID]["messages"][0]["content"] == "这是说到一半的话"


def test_mute_speech_only_stops_tts_but_keeps_agent_working_and_tools_unblocked(tmp_path: Path) -> None:
    from cyrene.plugins.builtin.cyrene_duplex.arbitrator import ParallelArbitrator

    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    caps = ApiVoiceCapabilities(
        voice_duplex=True, voice_policy="api_only", asr_ready=True, tts_ready=True,
        asr_provider="deepseek", tts_provider="minimax",
    )
    tts_calls: list[str] = []

    async def mute_only_tier1(_unit, _context):
        return {
            "decision": "PREEMPT_STOP",
            "interrupt_main_turn": False,
            "cancel_target_tasks": False,
            "confidence": 0.96,
            "brief_ack": "",
            "reason_code": "mute_speech_keep_working",
        }

    coord = DuplexCoordinator(
        store,
        host,
        arbitrator=ParallelArbitrator(tier1_classifier=mute_only_tier1, tier1_timeout_s=2.0),
        voice_ingress=CyreneApiVoiceIngress(
            transcribe_fn=lambda _: {"text": "别说了，你别说了。", "silence_only": False, "model": "deepseek"},
            capabilities_fn=lambda: caps,
        ),
        voice_egress=CyreneApiVoiceEgress(
            synthesize_fn=lambda text: (tts_calls.append(text), _fake_wav(200))[1],
            capabilities_fn=lambda: caps,
        ),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
        voice_wake_delay_ms=5000,
    )
    host.bind(coord)

    async def scenario() -> None:
        await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=False)
        # Main turn is actively running and speaking.
        await host.start_main_turn(ASSISTANT_ID, "整理任务", client_request_id="req_init", attachments=[], generation=1)
        assert host.session_status(ASSISTANT_ID) == "running"
        gen_before = coord.current_generation(ASSISTANT_ID)
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_work", run_id="run_work")
        coord.on_main_stream_delta(ASSISTANT_ID, "我先帮你整理一下之前的任务。")
        coord.on_client_playback_state(ASSISTANT_ID, speaking=True, utterance_id="utt_work")

        # User says "别说了" -> mute_speech_keep_working!
        await coord.on_voice_audio_frame(ASSISTANT_ID, _fake_pcm16(1600), utterance_hash=88)
        res = await coord.on_voice_utterance_end(
            ASSISTANT_ID,
            client_request_id="req_mute",
            utterance_hash=88,
            assistant_speaking=True,
        )
        assert res["ok"] is True

        # 1. Main turn MUST NOT be interrupted, and generation MUST NOT be bumped (tools stay unblocked!).
        assert audit.model_cancel_count == 0
        assert audit.task_cancel_count == 0
        assert host.session_status(ASSISTANT_ID) == "running"
        assert coord.current_generation(ASSISTANT_ID) == gen_before
        gate = await coord.barrier.gate_tool(ASSISTANT_ID, "task_start", observed_generation=gen_before)
        assert gate.get("decision") == "allow"

        # 2. Further deltas in the SAME running turn MUST stay muted (no new TTS queued),
        #    while text still flows cleanly until run_work finishes.
        tts_before = len(tts_calls)
        coord.on_main_stream_delta(ASSISTANT_ID, "我已经默默把任务更新好了。")
        coord.on_main_stream_finished(ASSISTANT_ID, run_id="run_work")
        await asyncio.sleep(0.05)
        assert len(tts_calls) == tts_before
        assert coord._runtime(ASSISTANT_ID).mute_current_turn_tts is False

    asyncio.run(scenario())


def test_minimax_sse_stream_async_chunks_cancel_and_dedupes_status2(monkeypatch) -> None:
    import io
    import json
    import wave
    import httpx
    from cyrene.plugins.builtin.cyrene_voice import minimax

    monkeypatch.setattr(
        minimax,
        "configured_connection",
        lambda _model=None: {"id": "minimax", "api_key": "k_test", "base_url": "https://api.minimax.io/v1"},
    )
    chunk_a = _fake_pcm16(8000)  # 16,000 bytes (250ms @ 32kHz 16-bit mono)
    chunk_b = _fake_pcm16(8000)
    agg = chunk_a + chunk_b
    sse_payload = (
        f'data: {{"data":{{"audio":"{chunk_a.hex()}","status":1}},"base_resp":{{"status_code":0}}}}\n\n'
        f'data: {{"data":{{"audio":"{chunk_b.hex()}","status":1}},"base_resp":{{"status_code":0}}}}\n\n'
        f'data: {{"data":{{"audio":"{agg.hex()}","status":2}},"base_resp":{{"status_code":0}}}}\n\n'
    ).encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/v1/t2a_v2")
        body = json.loads(request.content.decode("utf-8"))
        assert body["stream"] is True
        assert body["audio_setting"]["format"] == "pcm"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse_payload)

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            # 1. Full stream yields valid self-contained WAV chunks and suppresses status=2 aggregate.
            chunks = [
                c async for c in minimax.synthesize_stream_async(
                    "测试流式语音",
                    model=minimax.TURBO_MODEL_ID,
                    client=client,
                )
            ]
            assert len(chunks) == 2
            for wav_bytes in chunks:
                assert wav_bytes[:4] == b"RIFF" and wav_bytes[8:12] == b"WAVE"
                with wave.open(io.BytesIO(wav_bytes), "rb") as w:
                    assert w.getframerate() == minimax.DEFAULT_SAMPLE_RATE
                    assert w.getnchannels() == 1
                    assert w.getsampwidth() == 2
                    assert w.getnframes() == 8000

            # 2. Setting cancel_event after chunk 1 halts stream immediately.
            cancel_ev = asyncio.Event()
            partial: list[bytes] = []
            async for chunk in minimax.synthesize_stream_async(
                "测试打断",
                model=minimax.TURBO_MODEL_ID,
                client=client,
                cancel_event=cancel_ev,
            ):
                partial.append(chunk)
                cancel_ev.set()
            assert len(partial) == 1

    asyncio.run(scenario())


def test_side_reply_tts_is_not_preempted_by_deferred_work_and_timeouts_and_inspector(tmp_path: Path) -> None:
    from cyrene.plugins.builtin.cyrene_duplex.arbitrator import ArbitrationContext, ParallelArbitrator
    from cyrene.plugins.builtin.cyrene_duplex.models import ArbitrationUnit, DuplexInput
    from cyrene.plugins.builtin.cyrene_duplex.runtime_state import TalkPrefixSnapshot
    from cyrene.plugins.builtin.cyrene_duplex.talk_engine import CascadedStreamingTalkEngine
    from cyrene.plugins.builtin.cyrene_duplex.workbench_host import inspect_assistant_task_read_only

    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    caps = ApiVoiceCapabilities(
        voice_duplex=True, voice_policy="api_only", asr_ready=True, tts_ready=True,
        asr_provider="deepseek", tts_provider="minimax",
    )
    emitted: list[dict] = []
    side_started = asyncio.Event()
    release_side = asyncio.Event()

    async def slow_side(_msgs, *, on_delta=None, **_kw):
        if callable(on_delta):
            on_delta("侧聊正在回复你。")
        side_started.set()
        await release_side.wait()
        return "侧聊正在回复你。"

    coord = DuplexCoordinator(
        store,
        host,
        side_responder=SideResponder(model_call=slow_side),
        voice_egress=CyreneApiVoiceEgress(synthesize_fn=lambda _: _fake_wav(400), capabilities_fn=lambda: caps),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
    )
    host.bind(coord)
    coord.add_trace_listener(emitted.append)

    async def scenario() -> None:
        # 1. Deferred work TTS emitted after side reply carries queue_mode='append' at same audio_epoch!
        await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=False)
        await coord.admit_input(DuplexInput("w1", ASSISTANT_ID, "整理资料", received_at_ms=1000))
        coord.on_main_tool_started(ASSISTANT_ID, "WebSearch", run_id="run_w1")
        side_task = asyncio.create_task(
            coord.admit_input(DuplexInput("s1", ASSISTANT_ID, "先聊两句", modality="voice_transcript", received_at_ms=1100))
        )
        await asyncio.wait_for(side_started.wait(), timeout=2.0)
        coord.on_main_stream_finished(ASSISTANT_ID, run_id="run_w1", final_text="主任务整理完了。", intermediate=False, run_terminal=True)
        release_side.set()
        await side_task
        await asyncio.sleep(0.05)

        metas = [f for f in emitted if f["type"] == "voice.audio.meta"]
        side_meta = next(m for m in metas if "侧聊正在回复你" in m["spoken_text"])
        work_meta = next(m for m in metas if "主任务整理完了" in m["spoken_text"])
        assert side_meta["queue_mode"] == "preempt"
        assert work_meta["queue_mode"] == "append"
        assert work_meta["audio_epoch"] == side_meta["audio_epoch"]

        # 2. Unified Talk-Arbiter allows slow body (> header_timeout_s) once Line-1 header settles quickly!
        async def fast_header_slow_body(_msgs, *, on_delta=None, **_kw):
            header = '{"decision":"SIDE_REPLY","interrupt_main_turn":false,"confidence":0.95,"reason_code":"ok"}\n'
            if callable(on_delta):
                maybe = on_delta(header)
                if asyncio.iscoroutine(maybe):
                    await maybe
            await asyncio.sleep(0.18)
            body = "长正文也能完整流完。"
            if callable(on_delta):
                maybe = on_delta(body)
                if asyncio.iscoroutine(maybe):
                    await maybe
            return header + body

        engine = CascadedStreamingTalkEngine(
            ParallelArbitrator(),
            unified_stream_call=fast_header_slow_body,
            header_timeout_s=0.1,
            unified_timeout_s=2.0,
        )
        settled = []
        res = await engine.process_unit(
            unit=ArbitrationUnit("u_t", ASSISTANT_ID, ("r_t",), "顺便聊一下"),
            context=ArbitrationContext(session_status="running", main_doing_work=True),
            context_snapshot={},
            side_history=(),
            ongoing_work={},
            prefix_snapshot=TalkPrefixSnapshot(work_epoch=1, frozen_snapshot_json="{}", frozen_at_ms=0),
            voice_mode=True,
            on_decision_settled=lambda d: asyncio.sleep(0, result=settled.append(d)),
        )
        assert res.single_pass is True
        assert res.side_reply_text == "长正文也能完整流完。"

        # 3. inspect_assistant_task_read_only uses real sm.list(owner) API cleanly.
        class FakeSM:
            async def list(self, owner):
                assert owner == ASSISTANT_ID
                return {
                    "sessions": [
                        {"session_id": "task_a", "title": "周报整理", "status": "running", "presentation": {"summary": "50%"}},
                    ]
                }

        inspected = await inspect_assistant_task_read_only(lambda: FakeSM(), ASSISTANT_ID, "周报")
        assert inspected == {
            "managed_tasks": [
                {"task_id": "task_a", "title": "周报整理", "status": "running", "summary": "50%"},
            ]
        }

        # 4. Cloud ASR transient error is caught cleanly without crashing WS or getting stuck!
        coord.audio_floor.voice_ingress = CyreneApiVoiceIngress(
            transcribe_fn=lambda _wav: (_ for _ in ()).throw(RuntimeError("DeepSeek asr connection failed")),
            capabilities_fn=lambda: caps,
        )
        await coord.on_voice_audio_frame(ASSISTANT_ID, _fake_pcm16(1600), utterance_hash=99)
        err_res = await coord.on_voice_utterance_end(ASSISTANT_ID, client_request_id="req_asr_err", utterance_hash=99)
        assert err_res["ok"] is False
        assert err_res["code"] == "asr_failed"
        assert any(
            f["type"] == "voice.transcript" and f.get("client_request_id") == "req_asr_err" and f.get("silence_only") is True
            for f in emitted
        )
        await coord.shutdown()

    asyncio.run(scenario())


def test_deepseek_async_keepalive_asr_and_tts(monkeypatch) -> None:
    import httpx
    from cyrene.plugins.builtin.cyrene_voice import deepseek

    monkeypatch.setattr(
        deepseek,
        "configured_connection",
        lambda: {"id": "ds", "api_key": "ds_key", "base_url": "https://api.deepseek.com", "use_proxy": False},
    )
    monkeypatch.setattr(deepseek, "configured_proxy_url", lambda **_kw: None)
    wav_sample = _fake_wav(400)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v1/tools/asr"):
            return httpx.Response(200, json={"text": "你好世界", "duration_ms": 1200})
        if request.url.path.endswith("/v1/tools/tts"):
            return httpx.Response(200, content=wav_sample)
        return httpx.Response(404)

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            asr = await deepseek.transcribe_async(wav_sample, client=client)
            assert asr["text"] == "你好世界"
            assert asr["duration_seconds"] == 1.2
            tts = await deepseek.synthesize_async("你好世界", "stella", client=client)
            assert tts == wav_sample

    asyncio.run(scenario())


def test_api_voice_egress_cancels_inflight_async_stream_immediately(monkeypatch) -> None:
    from cyrene.plugins.builtin.cyrene_duplex import voice_adapters
    from cyrene.plugins.builtin.cyrene_duplex.models import SpokenSegment

    caps = ApiVoiceCapabilities(
        voice_duplex=True,
        voice_policy="api_only",
        asr_ready=True,
        tts_ready=True,
        asr_provider="deepseek",
        tts_provider="minimax",
    )
    stream_closed = False

    class FakeAsyncVoiceService:
        async def synthesize_api_stream_async(self, _text, *, client=None, cancel_event=None):
            nonlocal stream_closed
            try:
                yield _fake_wav(200), 32000
                await asyncio.sleep(5.0)
                yield _fake_wav(200), 32000
            finally:
                stream_closed = True

    monkeypatch.setattr(voice_adapters, "application_plugin_service", lambda name: FakeAsyncVoiceService() if name == "voice" else None)

    async def scenario() -> None:
        egress = CyreneApiVoiceEgress(capabilities_fn=lambda: caps)
        cancel_ev = asyncio.Event()
        seg = SpokenSegment(segment_id=0, spoken_text="流式中断测试", display_start=0, display_end=6)
        emitted = []
        async for chunk in egress.synthesize_stream(seg, generation=1, utterance_id="u1", cancel_event=cancel_ev):
            emitted.append(chunk)
            cancel_ev.set()
        assert len(emitted) == 1
        assert stream_closed is True
        await egress.close()

    asyncio.run(scenario())


def test_unified_talk_arbiter_timeout_degrades_directly_without_double_tier1_retry() -> None:
    from cyrene.plugins.builtin.cyrene_duplex.arbitrator import ArbitrationContext, ParallelArbitrator
    from cyrene.plugins.builtin.cyrene_duplex.models import ArbitrationUnit, SteeringDecision
    from cyrene.plugins.builtin.cyrene_duplex.runtime_state import TalkPrefixSnapshot
    from cyrene.plugins.builtin.cyrene_duplex.talk_engine import CascadedStreamingTalkEngine

    tier1_calls = 0

    async def forbidden_tier1(_unit, _ctx):
        nonlocal tier1_calls
        tier1_calls += 1
        return {"decision": "DIRECT", "confidence": 1.0}

    async def hanging_unified(_msgs, *, on_delta=None, **_kw):
        await asyncio.sleep(5.0)
        return ""

    default_engine = CascadedStreamingTalkEngine(ParallelArbitrator())
    assert default_engine._header_timeout_s == 2.5

    engine = CascadedStreamingTalkEngine(
        ParallelArbitrator(tier1_classifier=forbidden_tier1, tier1_timeout_s=2.0),
        unified_stream_call=hanging_unified,
        header_timeout_s=0.05,
        unified_timeout_s=1.0,
    )

    async def scenario() -> None:
        settled = []
        res = await engine.process_unit(
            unit=ArbitrationUnit("u_to", ASSISTANT_ID, ("r_to",), "可以继续来完成它。"),
            context=ArbitrationContext(session_status="idle"),
            context_snapshot={},
            side_history=(),
            ongoing_work={},
            prefix_snapshot=TalkPrefixSnapshot(work_epoch=1, frozen_snapshot_json="{}", frozen_at_ms=0),
            voice_mode=True,
            on_decision_settled=lambda d: asyncio.sleep(0, result=settled.append(d)),
        )
        assert tier1_calls == 0
        assert res.single_pass is False
        assert res.decision.tier == "fallback"
        assert res.decision.decision == SteeringDecision.COALESCED_FOLLOWUP
        assert len(settled) == 1

    asyncio.run(scenario())


def test_deepseek_ws_utterance_stream_single_session_cancel_and_http_fallback(monkeypatch, tmp_path: Path) -> None:
    import io
    import json
    import wave
    from cyrene.plugins.builtin.cyrene_duplex import voice_adapters
    from cyrene.plugins.builtin.cyrene_voice import deepseek
    from cyrene.plugins.builtin.cyrene_voice import engine as voice_engine
    from cyrene.plugins.builtin.cyrene_voice.service import VoiceService

    monkeypatch.setattr(
        deepseek,
        "configured_connection",
        lambda: {"id": "ds", "api_key": "ds_key", "base_url": "https://api.deepseek.com", "use_proxy": False},
    )
    monkeypatch.setattr(deepseek, "configured_proxy_url", lambda **_kw: None)
    monkeypatch.setattr(
        voice_engine,
        "_settings",
        lambda: {
            "asr_provider": "deepseek",
            "tts_model": "deepseek",
            "deepseek_voice_id": "stella",
            "voice_mode": "preset",
            "voice_preset": voice_engine.DEFAULT_PRESET_ID,
            "minimax_voice_id": "male-qn-qingse",
        },
    )
    monkeypatch.setattr(voice_engine, "_resolved_tts_model", lambda _s: ("deepseek", "deepseek"))

    opened_ws: list[dict] = []
    pcm_chunk = _fake_pcm16(6000)  # 12,000 bytes (250ms @ 24kHz 16-bit mono)

    class FakeDeepSeekWs:
        def __init__(self, voice: str, api_key: str, *, proxy: str | None) -> None:
            self.voice = voice
            self.api_key = api_key
            self.proxy = proxy
            self.sent: list[dict] = []
            self._inbox: asyncio.Queue[bytes | str] = asyncio.Queue()

        async def __aenter__(self):
            opened_ws.append({"voice": self.voice, "api_key": self.api_key, "sent": self.sent})
            return self

        async def __aexit__(self, *_exc):
            return False

        async def send(self, raw: str) -> None:
            msg = json.loads(raw)
            self.sent.append(msg)
            if msg.get("event") == "text":
                await self._inbox.put(pcm_chunk)
            elif msg.get("event") == "finish_text":
                await self._inbox.put(json.dumps({"event": "finish", "code": "success"}))

        async def recv(self):
            return await self._inbox.get()

    monkeypatch.setattr(deepseek, "_open_tts_ws", lambda voice, api_key, *, proxy: FakeDeepSeekWs(voice, api_key, proxy=proxy))
    svc = VoiceService()
    monkeypatch.setattr(voice_adapters, "application_plugin_service", lambda name: svc if name == "voice" else None)

    caps = ApiVoiceCapabilities(
        voice_duplex=True,
        voice_policy="api_only",
        asr_ready=True,
        tts_ready=True,
        asr_provider="deepseek",
        tts_provider="deepseek",
        tts_model="deepseek",
    )

    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    coord = DuplexCoordinator(
        store,
        host,
        voice_ingress=CyreneApiVoiceIngress(transcribe_fn=lambda _: {"text": ""}, capabilities_fn=lambda: caps),
        voice_egress=CyreneApiVoiceEgress(capabilities_fn=lambda: caps),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
    )
    host.bind(coord)

    async def scenario() -> None:
        sub_id, queue, _ = coord.subscribe(ASSISTANT_ID)
        await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=False)
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_ds_1", run_id="run_ds_1")
        coord.on_main_stream_delta(ASSISTANT_ID, "你好！今天天气怎么样？")
        await asyncio.sleep(0.02)
        coord.on_main_stream_delta(ASSISTANT_ID, "需要我顺便查一下「深圳」吗？")
        coord.on_main_stream_finished(ASSISTANT_ID, run_id="run_ds_1")
        await asyncio.sleep(0.08)

        binary_frames: list[bytes] = []
        while not queue.empty():
            item = queue.get_nowait()
            if isinstance(item, bytes):
                binary_frames.append(item)

        # Entire multi-sentence utterance streamed through ONE stateful DeepSeek WS session!
        assert len(opened_ws) == 1
        assert opened_ws[0]["voice"] == "stella"
        sent = opened_ws[0]["sent"]
        text_events = [m["text"] for m in sent if m.get("event") == "text"]
        assert len(text_events) >= 2
        assert any("！" in t or "？" in t for t in text_events)
        assert sent[-1] == {"event": "finish_text"}
        assert len(binary_frames) >= 2
        for raw_frame in binary_frames:
            _hdr, wav_bytes = unpack_binary_audio_frame(raw_frame)
            with wave.open(io.BytesIO(wav_bytes), "rb") as w:
                assert w.getframerate() == 24_000
                assert w.getnchannels() == 1
                assert w.getsampwidth() == 2

        # HTTP POST fallback works transparently if WS connection fails before emitting audio.
        fallback_calls: list[tuple[str, str]] = []

        class BrokenWs:
            async def __aenter__(self):
                raise OSError("ws blocked")

            async def __aexit__(self, *_exc):
                return False

        async def fake_http_tts(text: str, voice: str, *, client=None) -> bytes:
            fallback_calls.append((text, voice))
            return pcm16_to_wav_bytes(_fake_pcm16(600), sample_rate=24_000)

        monkeypatch.setattr(deepseek, "_open_tts_ws", lambda *_a, **_kw: BrokenWs())
        monkeypatch.setattr(deepseek, "synthesize_async", fake_http_tts)

        async def _parts():
            yield "第一句。"
            yield "第二句？"

        fallback_chunks = [c async for c in deepseek.stream_tts_async("stella", _parts())]
        assert len(fallback_chunks) == 1
        assert fallback_calls == [("第一句。第二句？", "stella")]

        coord.unsubscribe(ASSISTANT_ID, sub_id)
        await coord.shutdown()

    asyncio.run(scenario())


def test_duplex_store_generation_cache_and_voice_capabilities_ttl(tmp_path: Path, monkeypatch) -> None:
    import cyrene.plugins.builtin.cyrene_duplex.audio_floor as audio_floor_mod
    from cyrene.plugins.builtin.cyrene_duplex.audio_floor import AudioFloorManager

    store = DuplexStore(tmp_path / "duplex.sqlite3")
    assert store.get_generation(ASSISTANT_ID) == 1

    # Subsequent get_generation calls use the in-memory cache without re-opening SQLite.
    connect_calls = 0
    orig_connect = store.connect

    def counting_connect():
        nonlocal connect_calls
        connect_calls += 1
        return orig_connect()

    monkeypatch.setattr(store, "connect", counting_connect)
    assert store.get_generation(ASSISTANT_ID) == 1
    assert connect_calls == 0

    bumped = store.bump_generation(ASSISTANT_ID)
    assert bumped == 2
    assert connect_calls == 1
    assert store.get_generation(ASSISTANT_ID) == 2
    assert connect_calls == 1

    # AudioFloorManager caches default voice_capabilities() within the TTL window
    # and forces a fresh lookup on force_refresh=True.
    resolve_calls = 0
    caps = ApiVoiceCapabilities(
        voice_duplex=True,
        voice_policy="api_only",
        asr_ready=True,
        tts_ready=True,
        asr_provider="deepseek",
        tts_provider="deepseek",
    )

    def fake_resolve():
        nonlocal resolve_calls
        resolve_calls += 1
        return caps

    monkeypatch.setattr(audio_floor_mod, "resolve_api_voice_capabilities", fake_resolve)
    clock = VirtualClock(1000)
    host = SimDuplexHostPort(clock, SimAuditLog())
    floor = AudioFloorManager(
        store,
        host,
        emit_frame=lambda *_a, **_kw: {},
        emit_binary=lambda *_a, **_kw: None,
        now_ms_fn=lambda: clock.now_ms,
        voice_ingress=CyreneApiVoiceIngress(transcribe_fn=lambda _: {"text": ""}),
        voice_egress=CyreneApiVoiceEgress(synthesize_fn=lambda _: _fake_wav(400)),
    )
    assert floor.voice_capabilities().voice_duplex is True
    assert floor.voice_capabilities().voice_duplex is True
    assert resolve_calls == 1
    assert floor.voice_capabilities(force_refresh=True).voice_duplex is True
    assert resolve_calls == 2


def test_workbench_duplex_host_uses_metadata_and_offloads_async_reads() -> None:
    import threading
    from types import SimpleNamespace
    from cyrene.plugins.builtin.cyrene_duplex.workbench_host import WorkbenchDuplexHostPort

    call_threads: dict[str, int] = {}
    main_thread_id = threading.get_ident()

    class FakeRepo:
        def get(self, _cid: str):
            raise AssertionError("live_pending_question must not hydrate full chat messages via repository.get")

        def get_metadata(self, cid: str):
            call_threads["get_metadata"] = threading.get_ident()
            return {"id": cid, "pendingQuestion": {"id": "q1", "text": "确认吗？"}}

    class FakeRuntime:
        def context_checkpoint(self, _cid: str):
            call_threads["context_checkpoint"] = threading.get_ident()
            return {"status": "idle"}

        def read_only_context_snapshot(self, cid: str, *, max_messages: int = 10):
            call_threads["snapshot"] = threading.get_ident()
            return {"chat_id": cid, "active_context_id": "ctx_1", "max_messages": max_messages}

    fake_port = SimpleNamespace(
        service=SimpleNamespace(repository=FakeRepo()),
        run_manager=SimpleNamespace(get=lambda _cid: None, conversation_runtime=FakeRuntime()),
    )
    host = WorkbenchDuplexHostPort(lambda: fake_port, lambda: None)

    async def scenario() -> None:
        status = await host.session_status_async(ASSISTANT_ID)
        pending = await host.live_pending_question_async(ASSISTANT_ID)
        snap = await host.read_only_context_snapshot_async(ASSISTANT_ID)
        assert status == "awaiting_user"
        assert pending == {"id": "q1", "text": "确认吗？"}
        assert snap["active_context_id"] == "ctx_1"
        assert call_threads["get_metadata"] != main_thread_id
        assert call_threads["snapshot"] != main_thread_id

    asyncio.run(scenario())



def test_disable_supersedes_in_flight_voice_enable(tmp_path):
    from types import SimpleNamespace

    from cyrene.plugins.builtin.cyrene_duplex.audio_floor import AudioFloorManager
    from cyrene.plugins.builtin.cyrene_duplex.runtime_state import SessionRuntime

    async def scenario():
        entered = asyncio.Event()
        resume = asyncio.Event()
        frames = []

        async def status(session_id):
            entered.set()
            await resume.wait()
            return "idle"

        def emit(session_id, kind, payload, **kwargs):
            if kind == "voice.mode.changed":
                frames.append(payload["enabled"])

        rt = SessionRuntime("test", SimpleNamespace(input_active=False, has_pending=False))
        mgr = AudioFloorManager(
            DuplexStore(tmp_path / "voice.db"), SimpleNamespace(session_status_async=status),
            emit_frame=emit, emit_binary=lambda *args: None, now_ms_fn=lambda: 0,
            voice_capabilities_fn=lambda: ApiVoiceCapabilities(voice_duplex=True),
        )
        start = asyncio.create_task(mgr.set_voice_mode(rt, enabled=True))
        await asyncio.wait_for(entered.wait(), timeout=2)
        stopped = await mgr.set_voice_mode(rt, enabled=False)
        resume.set()
        response = await start
        assert response["enabled"] is rt.voice_mode is False
        assert response["generation"] == stopped["generation"]
        assert frames == [False]
        assert rt.voice_wake_timer is None

    asyncio.run(scenario())
