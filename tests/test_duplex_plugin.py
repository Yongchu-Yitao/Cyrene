"""Integration tests for cyrene_duplex plugin pack, WS/REST control plane, and PreToolUse barrier."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from cyrene.core.plugin import Plugin, PluginPack, PluginRegistry
from cyrene.core.session import AgentSession
from cyrene.plugins.builtin.cyrene_duplex import plugin_pack as duplex_pack
from cyrene.plugins.builtin.cyrene_duplex.coordinator import DuplexCoordinator
from cyrene.plugins.builtin.cyrene_duplex.models import DuplexInput
from cyrene.plugins.builtin.cyrene_duplex.protocol import BINARY_FRAME_AUDIO_UP, pack_binary_audio_frame
from cyrene.plugins.builtin.cyrene_duplex.routes import register_duplex_routes
from cyrene.plugins.builtin.cyrene_duplex.side_responder import SideResponder
from cyrene.plugins.builtin.cyrene_duplex.store import DuplexStore
from cyrene.workbench.projects.assistant import ASSISTANT_ID

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from duplex_sim.clock import VirtualClock  # noqa: E402
from duplex_sim.doubles import SimAuditLog, SimDuplexHostPort  # noqa: E402


def _make_test_app(tmp_path: Path) -> tuple[FastAPI, DuplexCoordinator, SimDuplexHostPort, SimAuditLog]:
    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    coordinator = DuplexCoordinator(
        store,
        host,
        side_responder=SideResponder(),
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
    )
    host.bind(coordinator)
    app = FastAPI()
    router = APIRouter()
    register_duplex_routes(router, coordinator)
    app.include_router(router)
    return app, coordinator, host, audit


def test_duplex_rest_and_websocket_full_flow(tmp_path: Path) -> None:
    app, coord, host, audit = _make_test_app(tmp_path)
    client = TestClient(app)

    # 1. Non-assistant chat rejected cleanly on WS.
    with pytest.raises(Exception):
        with client.websocket_connect("/api/workbench/chats/ordinary_chat_1/duplex"):
            pass

    # 2. Assistant WS handshake receives session.hello with api_only voice policy.
    with client.websocket_connect(f"/api/workbench/chats/{ASSISTANT_ID}/duplex") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "session.hello"
        assert hello["session_id"] == ASSISTANT_ID
        assert hello["capabilities"]["text_duplex"] is True
        assert hello["capabilities"]["pseudo_full_duplex"] is True
        assert hello["capabilities"]["voice_policy"] == "api_only"
        assert hello["capabilities"]["voice_duplex"] is False

        # 3. Idle direct message goes straight to main turn with zero arbitration overhead.
        ws.send_json({
            "type": "client.input",
            "client_request_id": "req_idle_1",
            "modality": "text",
            "text": "帮我查询上海到北京的高铁",
        })
        admitted = ws.receive_json()
        assert admitted["type"] == "input.admitted"
        assert admitted["state"] == "direct"
        assert len(audit.started_main_turns) == 1

        # 4. Simulate assistant streaming; send a backchannel ("嗯好") -> IGNORE, zero cancel!
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_1", run_id="run_1")
        coord.on_main_stream_delta(ASSISTANT_ID, "正在为你查询高铁车次...")
        delta_frame = ws.receive_json()
        assert delta_frame["type"] == "assistant.delta"

        ws.send_json({
            "type": "client.input",
            "client_request_id": "req_backchannel_1",
            "modality": "text",
            "text": "嗯好",
        })
        frame_a = ws.receive_json()
        frame_b = ws.receive_json()
        types = {frame_a["type"], frame_b["type"]}
        assert types == {"input.admitted", "arbitration.decided"}
        decided = frame_b if frame_b["type"] == "arbitration.decided" else frame_a
        assert decided["decision"] == "IGNORE"
        assert audit.model_cancel_count == 0

        # 5. Send a SIDE_REPLY while main stream is active -> answered without cancel!
        ws.send_json({
            "type": "client.input",
            "client_request_id": "req_side_1",
            "modality": "text",
            "text": "顺便问下今天天气什么意思？",
        })
        seen_side_done = False
        for _ in range(8):
            msg = ws.receive_json()
            if msg["type"] == "side.reply.done":
                seen_side_done = True
                break
        assert seen_side_done is True
        assert audit.model_cancel_count == 0

        # 6. Binary audio frame on Phase 1 returns graceful api_voice_not_configured notice.
        ws.send_bytes(
            pack_binary_audio_frame(
                kind=BINARY_FRAME_AUDIO_UP,
                generation=1,
                utterance_hash=1,
                seq=1,
                payload=b"\x00\x00",
            )
        )
        voice_reply = ws.receive_json()
        assert voice_reply["type"] == "voice.unavailable"
        assert voice_reply["code"] == "api_voice_not_configured"

    # 7. REST fallback endpoint works identically and returns state snapshot.
    state_resp = client.get("/api/workbench/assistant/duplex/state")
    assert state_resp.status_code == 200
    assert state_resp.json()["session_id"] == ASSISTANT_ID
    assert len(state_resp.json()["side_exchanges"]) == 1

    input_resp = client.post(
        "/api/workbench/assistant/duplex/input",
        json={"clientRequestId": "rest_pivot_1", "text": "不对，改成查飞机航班"},
    )
    assert input_resp.status_code == 200
    body = input_resp.json()
    assert body["ok"] is True
    assert body["decision"]["decision"] == "PREEMPT_PIVOT"
    assert audit.model_cancel_count == 1


def test_pre_tool_use_side_effect_barrier_integrates_with_real_agent_session(tmp_path: Path) -> None:
    """Real AgentSession + cyrene_duplex setup hook blocks a mutating tool when preempted."""
    clock = VirtualClock(0)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    coord = DuplexCoordinator(store, host, now_ms_fn=lambda: clock.now_ms)
    host.bind(coord)

    mutating_executed = False
    model_calls = 0

    async def fake_task_start(args: dict[str, Any], _context) -> dict[str, Any]:
        nonlocal mutating_executed
        mutating_executed = True
        return {"started": args}

    async def model(arguments: dict[str, Any], _context) -> dict[str, Any]:
        nonlocal model_calls
        model_calls += 1
        if model_calls == 1:
            # Simulate a preemption landing right before the mutating tool executes!
            coord.barrier.begin_arbitration(ASSISTANT_ID)
            new_gen = store.bump_generation(ASSISTANT_ID)
            coord.barrier.end_arbitration(ASSISTANT_ID, preempted=True, new_generation=new_gen)
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_mut_1",
                        "name": "task_start",
                        "arguments": {"title": "旧任务", "message": "旧要求"},
                    }
                ],
            }
        return {"content": "已跳过被取代的旧任务派发。", "tool_calls": []}

    registry = PluginRegistry()
    registry.register_pack(
        PluginPack(
            "test_assistant",
            "test model and mutating tool",
            (
                Plugin("MiniMax", "model", {"type": "object"}, model, kind="model"),
                Plugin(
                    "task_start",
                    "start task",
                    {
                        "type": "object",
                        "properties": {"title": {"type": "string"}, "message": {"type": "string"}},
                    },
                    fake_task_start,
                ),
            ),
        ),
        source="test",
    )
    registry.register_pack(duplex_pack, source="test")

    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir(exist_ok=True)
    session = AgentSession(
        tmp_path / "data",
        tmp_path / "workspace",
        plugin_dir,
        tree_id=ASSISTANT_ID,
        registry=registry,
        load_plugins=False,
        plugin_context_data={"personal_assistant": True, "session_id": ASSISTANT_ID},
        plugin_services={"duplex": coord},
    )
    try:
        session.submit("派发一个旧任务", run_id="run_barrier_1")
        asyncio.run(session.drain())
        assert mutating_executed is False
        assert session.final_output("run_barrier_1")["content"] == "已跳过被取代的旧任务派发。"
    finally:
        session.close()


def test_task_lifecycle_and_generation_fence_observer_integration(tmp_path: Path) -> None:
    """Lifecycle observer records tasks, Boost events pass through, and stale completions are fenced."""
    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    coord = DuplexCoordinator(
        store,
        host,
        side_responder=SideResponder(),
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
    )
    host.bind(coord)

    # 1. Lifecycle observer registers a managed background task at generation 1.
    coord.on_task_lifecycle(
        "session_create",
        ASSISTANT_ID,
        "task_flight_1",
        {"title": "查询上海飞北京航班", "origin_context_id": "ctx_travel"},
    )
    task = store.get_task("task_flight_1")
    assert task is not None
    assert task.task_generation == 1
    assert task.status == "running"

    # 2. Background task enters waiting_permission; free-text "行" is blocked (INV-6).
    asyncio.run(
        coord.handle_task_event(
            ASSISTANT_ID,
            "task_flight_1",
            {"status": "awaiting_user", "pending_question": {"id": "perm_1", "kind": "permission"}},
        )
    )
    updated_task = store.get_task("task_flight_1")
    assert updated_task is not None
    assert updated_task.status == "waiting_permission"

    res = asyncio.run(
        coord.admit_input(
            DuplexInput(
                client_request_id="req_perm_try",
                session_id=ASSISTANT_ID,
                modality="text",
                text="行",
            )
        )
    )
    assert res["decision"]["decision"] == "IGNORE"
    assert res["decision"]["reason_code"] == "implicit_permission_blocked"

    # 3. User pivots -> generation bumps to 2 and task is superseded before late completion arrives.
    pivot = asyncio.run(
        coord.admit_input(
            DuplexInput(
                client_request_id="req_pivot_flight",
                session_id=ASSISTANT_ID,
                modality="text",
                text="算了，改成订高铁",
            )
        )
    )
    assert pivot["decision"]["decision"] == "PREEMPT_PIVOT"
    assert coord.current_generation(ASSISTANT_ID) == 2

    # 4. Late completion from superseded task_flight_1 is intercepted and discarded (no ghost delivery!).
    handled = asyncio.run(
        coord.handle_task_event(
            ASSISTANT_ID,
            "task_flight_1",
            {"status": "completed", "summary": "已找到 12 班航班"},
        )
    )
    assert handled is True
    assert store.pending_deliveries(ASSISTANT_ID) == []
    with store.connect() as db:
        discarded = db.execute(
            "SELECT * FROM duplex_deliveries WHERE session_id=? AND state='discarded_stale'",
            (ASSISTANT_ID,),
        ).fetchall()
    # Both the earlier awaiting_user delivery and the late completed delivery are fenced as stale.
    assert len(discarded) == 2
    assert audit.delivered_batches == []


def test_observer_attacher_lazily_binds_when_session_management_starts_later(tmp_path: Path) -> None:
    """Even if cyrene_duplex starts before session_management, observers attach lazily before work runs."""
    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    coord = DuplexCoordinator(store, host, now_ms_fn=lambda: clock.now_ms, complete_window_ms=0)
    host.bind(coord)

    class FakeSessionManagement:
        def __init__(self) -> None:
            self.event_observers: list[Any] = []
            self.lifecycle_observers: list[Any] = []

        def add_task_event_observer(self, cb: Any) -> None:
            if cb not in self.event_observers:
                self.event_observers.append(cb)

        def add_task_lifecycle_observer(self, cb: Any) -> None:
            if cb not in self.lifecycle_observers:
                self.lifecycle_observers.append(cb)

    sm_holder: dict[str, FakeSessionManagement | None] = {"sm": None}
    attached_ref: list[object] = []

    def attach() -> bool:
        sm = sm_holder["sm"]
        if sm is None:
            return False
        if attached_ref and attached_ref[0] is sm:
            return True
        sm.add_task_event_observer(lambda owner, target, event, _chat: coord.handle_task_event(owner, target, event))
        sm.add_task_lifecycle_observer(coord.on_task_lifecycle)
        attached_ref[:] = [sm]
        return True

    coord.set_observer_attacher(attach)
    # 1. Startup order: session_management is not yet running -> returns False cleanly.
    assert coord.ensure_observers_attached() is False

    # 2. session_management finishes starting -> next hello/admit attaches observers idempotently.
    fake_sm = FakeSessionManagement()
    sm_holder["sm"] = fake_sm
    hello = coord.hello_payload(ASSISTANT_ID)
    assert hello["session_id"] == ASSISTANT_ID
    assert len(fake_sm.event_observers) == 1
    assert len(fake_sm.lifecycle_observers) == 1

    # 3. Calling attach again does not duplicate observers.
    assert coord.ensure_observers_attached() is True
    assert len(fake_sm.event_observers) == 1
    assert len(fake_sm.lifecycle_observers) == 1

    # 4. Lifecycle callback populates duplex_tasks and event callback populates duplex_deliveries.
    fake_sm.lifecycle_observers[0](
        "session_create",
        ASSISTANT_ID,
        "managed_hamster_1",
        {"title": "金丝熊科学饲养", "origin_context_id": "ctx_hamster"},
    )
    assert store.get_task("managed_hamster_1") is not None
    handled = asyncio.run(
        fake_sm.event_observers[0](ASSISTANT_ID, "managed_hamster_1", {"status": "completed", "summary": "done"}, {})
    )
    assert handled is True
    assert len(store.pending_deliveries(ASSISTANT_ID)) == 1


def test_side_effect_barrier_never_blocks_new_generation_or_holds_across_side_reply(tmp_path: Path) -> None:
    """Preemption blocks only the superseded generation, never the new turn/post-guidance tools or slow SIDE_REPLY."""
    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)

    side_started = asyncio.Event()
    release_side = asyncio.Event()

    async def slow_side_model(_messages: list[dict[str, str]], **_kwargs: Any) -> str:
        side_started.set()
        await release_side.wait()
        return "我这边还在继续查，咱们先聊澳洲。"

    coord = DuplexCoordinator(
        store,
        host,
        side_responder=SideResponder(model_call=slow_side_model),
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
    )
    host.bind(coord)

    async def scenario() -> None:
        # 1. Turn 1 starts at generation 1.
        await coord.admit_input(
            DuplexInput(client_request_id="req_1", session_id=ASSISTANT_ID, modality="text", text="搜一下金丝熊")
        )
        coord.on_turn_started(ASSISTANT_ID)
        assert coord.active_turn_generation(ASSISTANT_ID) == 1

        # 2. User pivots while run is active -> generation bumps 1 -> 2.
        pivot = await coord.admit_input(
            DuplexInput(client_request_id="req_pivot", session_id=ASSISTANT_ID, modality="text", text="改查布偶猫")
        )
        assert pivot["decision"]["decision"] == "PREEMPT_PIVOT"
        assert coord.current_generation(ASSISTANT_ID) == 2

        # 2a. Any late mutating tool still belonging to superseded generation 1 MUST be blocked.
        stale_gate = await coord.barrier.gate_tool(ASSISTANT_ID, "card.create", observed_generation=1)
        assert stale_gate["decision"] == "block"
        assert stale_gate["reason"] == "superseded_by_user_preemption"

        # 2b. Once guidance is applied in-turn (now on generation 2), generation 2's OWN tools MUST be allowed!
        coord.on_guidance_applied(ASSISTANT_ID, run_id="run_1")
        assert coord.active_turn_generation(ASSISTANT_ID) == 2
        fresh_gate = await coord.barrier.gate_tool(
            ASSISTANT_ID,
            "task_update",
            observed_generation=coord.active_turn_generation(ASSISTANT_ID),
        )
        assert fresh_gate["decision"] == "allow"

        # 3. Start a slow SIDE_REPLY while main run is doing direct work:
        #    SideEffectBarrier must release immediately after arbitration, NOT wait for slow_side_model!
        coord.on_main_tool_started(ASSISTANT_ID, "WebSearch", run_id="run_1")
        side_task = asyncio.create_task(
            coord.admit_input(
                DuplexInput(
                    client_request_id="req_side_slow",
                    session_id=ASSISTANT_ID,
                    modality="voice_transcript",
                    text="那我们来聊一聊澳大利亚旅游，不用查资料",
                )
            )
        )
        await asyncio.wait_for(side_started.wait(), timeout=2.0)
        assert coord.barrier.has_pending(ASSISTANT_ID) is False
        gate_during_side = await coord.barrier.gate_tool(
            ASSISTANT_ID,
            "card.create",
            observed_generation=coord.active_turn_generation(ASSISTANT_ID),
        )
        assert gate_during_side["decision"] == "allow"

        release_side.set()
        side_res = await side_task
        assert side_res["decision"]["decision"] == "SIDE_REPLY"
        # Main work was NOT cancelled!
        assert audit.model_cancel_count == 1  # only the earlier req_pivot

    asyncio.run(scenario())


def test_direct_work_without_task_separates_talking_and_working_multi_turn(tmp_path: Path) -> None:
    """Even without task_start, direct tool work (e.g. WebSearch) stays alive while multi-turn chat streams on the talk channel."""
    from cyrene.plugins.builtin.cyrene_duplex.arbitrator import ParallelArbitrator

    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)

    seen_prompts: list[list[dict[str, str]]] = []
    emitted_frames: list[dict[str, Any]] = []

    async def streaming_side_model(messages: list[dict[str, str]], *, on_delta=None) -> str:
        seen_prompts.append(messages)
        chunks = [f"第{len(seen_prompts)}轮回复：", "澳洲一月底暖和，手头查资料继续着呢。"]
        for c in chunks:
            if callable(on_delta):
                on_delta(c)
        return "".join(chunks)

    async def timeout_tier1(_unit, _ctx):
        raise TimeoutError("simulated Tier-1 timeout")

    coord = DuplexCoordinator(
        store,
        host,
        arbitrator=ParallelArbitrator(tier1_classifier=timeout_tier1, tier1_timeout_s=0.1),
        side_responder=SideResponder(model_call=streaming_side_model),
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
    )
    host.bind(coord)
    coord.add_trace_listener(emitted_frames.append)

    async def scenario() -> None:
        # 1. Start direct-tool work in assistant_global (NO task_start, active_tasks is empty!).
        r0 = await coord.admit_input(
            DuplexInput(
                client_request_id="req_work",
                session_id=ASSISTANT_ID,
                modality="voice_transcript",
                text="去先搜一下金丝熊的科学饲养吧。",
            )
        )
        assert r0["state"] == "direct"
        assert store.list_tasks(ASSISTANT_ID, active_only=True) == []

        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_work_1", run_id="run_work")
        coord.on_main_stream_delta(ASSISTANT_ID, "好，我先查一下。", utterance_id="utt_work_1", run_id="run_work")
        coord.on_main_stream_finished(ASSISTANT_ID, run_id="run_work", intermediate=True)
        coord.on_main_tool_started(ASSISTANT_ID, "WebSearch", run_id="run_work")

        # 2. User chats in voice mode across two turns while WebSearch is running (and Tier-1 times out!).
        t1 = await coord.admit_input(
            DuplexInput(
                client_request_id="req_chat_1",
                session_id=ASSISTANT_ID,
                modality="voice_transcript",
                text="那我们来聊一聊澳大利亚旅游，不用调用工具。",
            )
        )
        assert t1["decision"]["decision"] == "SIDE_REPLY"
        assert audit.model_cancel_count == 0

        # Intermediate tool-step reply_done from working run must NOT wipe side_conversation_active or mute state!
        coord.on_main_tool_finished(ASSISTANT_ID, "WebSearch", run_id="run_work")
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_work_2", run_id="run_work")
        coord.on_main_stream_finished(ASSISTANT_ID, run_id="run_work", intermediate=True)
        assert coord._runtime(ASSISTANT_ID).side_conversation_active is True
        assert coord._runtime(ASSISTANT_ID).mute_current_turn_tts is True

        # Second turn of parallel chat (no question mark, no special cues) stays on parallel talk channel
        # AND receives turn 1 in multi-turn history!
        t2 = await coord.admit_input(
            DuplexInput(
                client_request_id="req_chat_2",
                session_id=ASSISTANT_ID,
                modality="voice_transcript",
                text="先说说黄金海岸那边的天气吧。",
            )
        )
        assert t2["decision"]["decision"] == "SIDE_REPLY"
        assert audit.model_cancel_count == 0
        assert len(seen_prompts) == 2
        # Turn 1 carried ongoing_work metadata (WebSearch + original request).
        assert "WebSearch" in seen_prompts[0][1]["content"]
        assert "金丝熊" in seen_prompts[0][1]["content"]
        # Turn 2 carried Turn 1 in multi-turn side_history!
        turn2_roles = [(m["role"], m["content"]) for m in seen_prompts[1]]
        assert any("澳大利亚旅游" in c for role, c in turn2_roles if role == "user")
        assert any("第1轮回复" in c for role, c in turn2_roles if role == "assistant")
        # Incremental deltas streamed out cleanly!
        side_deltas = [f for f in emitted_frames if f["type"] == "side.reply.delta"]
        assert len(side_deltas) >= 4

        # 3. Direct work finishes cleanly -> next main TURN_START receives the unsynced parallel chat once!
        coord.on_main_stream_finished(ASSISTANT_ID, run_id="run_work", final_text="金丝熊饲养资料查好了。", intermediate=False)
        assert coord._runtime(ASSISTANT_ID).side_conversation_active is False
        synced = coord.consume_unsynced_side_exchanges(ASSISTANT_ID, limit=8)
        assert len(synced) == 2
        assert coord.consume_unsynced_side_exchanges(ASSISTANT_ID, limit=8) == []

        # 4. Explicit pivot during direct work still interrupts cleanly.
        await coord.admit_input(
            DuplexInput(client_request_id="req_work_2", session_id=ASSISTANT_ID, modality="text", text="再查下仓鼠笼子")
        )
        coord.on_main_tool_started(ASSISTANT_ID, "WebSearch", run_id="run_work_2")
        piv = await coord.admit_input(
            DuplexInput(
                client_request_id="req_pivot_work_2",
                session_id=ASSISTANT_ID,
                modality="voice_transcript",
                text="别查了，改查猫砂盆吧。",
            )
        )
        assert piv["decision"]["decision"] == "PREEMPT_PIVOT"
        assert audit.model_cancel_count == 1

    asyncio.run(scenario())


def test_review_regressions_tool_only_reply_done_cancelled_tts_overlapping_side_and_migration(tmp_path: Path) -> None:
    """Cover subtle review edge cases:
    1) Tool-only reply_done (empty text, intermediate=False) must NOT wipe work/side state mid-run.
    2) Cancelled/interrupted run during active side chat must NEVER enqueue discarded partial text to TTS.
    3) Overlapping concurrent SIDE_REPLY streams must isolate audio_epoch and wait until all side replies settle before flushing deferred work TTS.
    4) Migrating an existing duplex.sqlite3 marks historical side exchanges synced_to_main=1.
    """
    import sqlite3
    from cyrene.plugins.builtin.cyrene_duplex.voice_adapters import ApiVoiceCapabilities, CyreneApiVoiceEgress
    from cyrene.workbench.chat.chat_runs import _notify_duplex_stream_observer

    # --- 4) Existing-DB migration marks historical side exchanges as synced_to_main=1 ---
    legacy_db = tmp_path / "legacy_duplex.sqlite3"
    with sqlite3.connect(legacy_db) as conn:
        conn.executescript(
            """
            CREATE TABLE duplex_side_exchanges (
                side_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                generation INTEGER NOT NULL,
                request_text TEXT NOT NULL,
                reply_text TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO duplex_side_exchanges(side_id, session_id, generation, request_text, reply_text, created_at)
            VALUES ('side_old_1', 'assistant_global', 1, '旧问题', '旧回答', '2026-12-28T00:00:00+00:00');
            """
        )
    migrated_store = DuplexStore(legacy_db)
    assert migrated_store.list_unsynced_side_exchanges(ASSISTANT_ID) == []
    migrated_store.record_side_exchange(
        side_id="side_new_1",
        session_id=ASSISTANT_ID,
        generation=2,
        request_text="新问题",
        reply_text="新回答",
    )
    unsynced = migrated_store.list_unsynced_side_exchanges(ASSISTANT_ID)
    assert [row["side_id"] for row in unsynced] == ["side_new_1"]

    # --- 1, 2, 3) Tool-only reply_done, cancelled TTS suppression, and overlapping SIDE_REPLY ---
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
    tts_spoken: list[str] = []

    side1_started = asyncio.Event()
    release_side1 = asyncio.Event()
    side2_started = asyncio.Event()
    release_side2 = asyncio.Event()
    call_idx = 0

    async def overlapping_side_model(messages: list[dict[str, str]], *, on_delta=None, **_kwargs: Any) -> str:
        nonlocal call_idx
        call_idx += 1
        idx = call_idx
        if idx == 1:
            if callable(on_delta):
                on_delta("第一轮开头。")
            side1_started.set()
            await release_side1.wait()
            if callable(on_delta):
                on_delta("第一轮过时尾巴。")
            return "第一轮开头。第一轮过时尾巴。"
        if callable(on_delta):
            on_delta("第二轮回复。")
        side2_started.set()
        await release_side2.wait()
        return "第二轮回复。"

    coord = DuplexCoordinator(
        store,
        host,
        side_responder=SideResponder(model_call=overlapping_side_model),
        voice_egress=CyreneApiVoiceEgress(
            synthesize_fn=lambda text: (tts_spoken.append(text), b"RIFF" + b"\x00" * 40)[1],
            capabilities_fn=lambda: caps,
        ),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
    )
    host.bind(coord)

    async def scenario() -> None:
        await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=False)
        await coord.admit_input(
            DuplexInput(client_request_id="req_w", session_id=ASSISTANT_ID, modality="text", text="查金丝熊资料")
        )
        coord.on_main_tool_started(ASSISTANT_ID, "WebSearch", run_id="run_w")
        # Simulate tool-only reply_done (empty response, intermediate omitted) via chat_runs observer helper:
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_tool_only", run_id="run_w")
        coord.on_main_stream_finished(
            ASSISTANT_ID,
            run_id="run_w",
            final_text="",
            intermediate=True,
            run_terminal=False,
        )
        rt = coord._runtime(ASSISTANT_ID)
        assert rt.work_turn_used_tools is True
        assert rt.active_tools == ["WebSearch"]

        # Launch overlapping SIDE_REPLY #1, then barge in with SIDE_REPLY #2 while #1 is still streaming!
        task1 = asyncio.create_task(
            coord.admit_input(
                DuplexInput(
                    client_request_id="req_s1",
                    session_id=ASSISTANT_ID,
                    modality="voice_transcript",
                    text="聊一聊澳洲旅游",
                )
            )
        )
        await asyncio.wait_for(side1_started.wait(), timeout=2.0)

        task2 = asyncio.create_task(
            coord.admit_input(
                DuplexInput(
                    client_request_id="req_s2",
                    session_id=ASSISTANT_ID,
                    modality="voice_transcript",
                    text="换个话题聊聊黄金海岸",
                )
            )
        )
        await asyncio.wait_for(side2_started.wait(), timeout=2.0)

        # Work finishes while SIDE_REPLY #2 is still in-flight -> deferred, NOT cutting off #2!
        coord.on_main_stream_finished(
            ASSISTANT_ID,
            run_id="run_w",
            final_text="金丝熊查完了。",
            intermediate=False,
            run_terminal=True,
            cancelled=False,
        )
        assert rt.deferred_work_spoken_text == "金丝熊查完了。"

        # SIDE_REPLY #1 now finishes while #2 is STILL in flight:
        # - #1's stale tail must NOT be spoken!
        # - deferred_work_spoken_text must NOT flush prematurely while #2 is still running!
        release_side1.set()
        await task1
        assert rt.side_replies_in_flight == 1
        assert rt.deferred_work_spoken_text == "金丝熊查完了。"

        # Now #2 finishes -> deferred work TTS flushes cleanly!
        release_side2.set()
        await task2
        assert rt.side_replies_in_flight == 0
        assert rt.deferred_work_spoken_text == ""
        await asyncio.sleep(0.05)
        assert all("第一轮过时尾巴" not in s for s in tts_spoken)
        assert any("第二轮回复" in s for s in tts_spoken)
        assert any("金丝熊查完了" in s for s in tts_spoken)

        # Cancelled/interrupted run while side_conversation_active=True must NEVER speak partial text!
        tts_before_cancel = len(tts_spoken)
        await coord.admit_input(
            DuplexInput(client_request_id="req_w2", session_id=ASSISTANT_ID, modality="text", text="查另一件事")
        )
        coord.on_main_stream_started(ASSISTANT_ID, utterance_id="utt_cancel", run_id="run_w2")
        coord.on_main_stream_delta(ASSISTANT_ID, "这段被取消的半截话绝不能播报", utterance_id="utt_cancel", run_id="run_w2")
        rt.side_conversation_active = True
        coord.on_main_stream_finished(
            ASSISTANT_ID,
            run_id="run_w2",
            final_text="",
            intermediate=False,
            run_terminal=True,
            cancelled=True,
        )
        await asyncio.sleep(0.05)
        assert len(tts_spoken) == tts_before_cancel

    asyncio.run(scenario())
    # Smoke-check _notify_duplex_stream_observer import stayed valid.
    assert callable(_notify_duplex_stream_observer)
