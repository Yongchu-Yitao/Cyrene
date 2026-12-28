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
