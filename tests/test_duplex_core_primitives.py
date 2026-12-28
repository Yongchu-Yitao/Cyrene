"""Unit tests for M1 core full-duplex primitives."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from cyrene.core.context.projection import project_model_messages
from cyrene.core.plugin import Plugin, PluginPack, PluginRegistry
from cyrene.core.session import AgentSession
from cyrene.plugins.builtin.cyrene_guidance import plugin_pack as guidance_pack
from cyrene.workbench.application.guidance_payloads import interrupting_guidance
from cyrene.workbench.application.inbox import (
    WorkbenchAgentInbox,
    WorkbenchGuidanceChannel,
)
from cyrene.workbench.core_adapter.conversation_runtime import ConversationRuntime


def _registry(model) -> PluginRegistry:
    registry = PluginRegistry()
    registry.register_pack(
        PluginPack(
            "test_model",
            "test model",
            (Plugin("MiniMax", "test model", {"type": "object"}, model, kind="model"),),
        ),
        source="test",
    )
    registry.register_pack(guidance_pack, source="test")
    return registry


def _session(tmp_path, registry: PluginRegistry, channel: Any) -> AgentSession:
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir(exist_ok=True)
    return AgentSession(
        tmp_path / "data",
        tmp_path / "workspace",
        plugin_dir,
        registry=registry,
        load_plugins=False,
        plugin_services={"guidance_channel": channel},
    )


def test_delivery_mode_controls_preemption_semantics() -> None:
    assert interrupting_guidance({"agent_originated": False, "delivery_mode": "boundary"}) is False
    assert interrupting_guidance({"agent_originated": False, "delivery_mode": "preempt"}) is True
    assert interrupting_guidance({"agent_originated": True, "agent_message_kind": "duplex_task_amend"}) is False
    assert interrupting_guidance({"agent_originated": False}) is True


def test_boundary_guidance_does_not_preempt_but_promote_does_and_persists_partial_prefix(tmp_path) -> None:
    async def scenario() -> None:
        stream_started = threading.Event()
        allow_finish = threading.Event()
        captured: list[list[dict[str, Any]]] = []
        calls = 0

        async def model(arguments, context):
            nonlocal calls
            calls += 1
            captured.append(list(arguments["messages"]))
            if calls == 1:
                stream = context.services["model_stream"]
                await stream({"type": "reply_start"})
                await stream({"type": "reply_delta", "delta": "我先帮你查上海机票，然后再整理对比表"})
                stream_started.set()
                # Wait long enough for boundary check, then for promote_to_preempt
                await asyncio.sleep(30)
            return {"content": "好的，改查北京机票。", "tool_calls": [], "model": "test"}

        inbox = WorkbenchAgentInbox("assistant_global", run_id="run-duplex-1")
        channel = WorkbenchGuidanceChannel(inbox)
        channel.bind_owner_loop(asyncio.get_running_loop())
        session = _session(tmp_path, _registry(model), channel)
        try:
            session.submit("查飞上海的机票", run_id="run-duplex-1")
            draining = asyncio.create_task(session.drain())
            assert await asyncio.wait_for(asyncio.to_thread(stream_started.wait), timeout=3)

            # 1. Enqueue as boundary: must NOT interrupt in-flight model stream.
            ev = await inbox.put_guidance(
                "改查飞北京的机票",
                client_request_id="req-boundary-then-promote",
                delivery_mode="boundary",
                generation=2,
            )
            await asyncio.sleep(0.08)
            assert calls == 1, "boundary guidance must not preempt active model generation"

            # 2. Promote to preempt with exact spoken watermark (first 9 chars).
            promoted = await channel.promote_to_preempt(
                ev["event_id"],
                generation=2,
                spoken_watermark={"display_chars": 9, "generation": 2},
            )
            assert promoted is True
            await asyncio.wait_for(draining, timeout=5)

            assert calls == 2
            assert session.final_output("run-duplex-1")["content"] == "好的，改查北京机票。"

            # Verify exact partial assistant node was persisted and projected with marker.
            path = session.store.get_path(session.tree.id, session.snapshot(include_history=False)["leaf_id"])
            partial_nodes = [
                n for n in path
                if isinstance(n.value, dict)
                and n.value.get("role") == "assistant"
                and n.value.get("partial") is True
                and n.value.get("interrupted") is True
            ]
            assert len(partial_nodes) == 1
            assert partial_nodes[0].value["content"] == "我先帮你查上海机票"
            assert partial_nodes[0].value["spoken_chars"] == 9
            assert partial_nodes[0].value["generation"] == 2

            projected = project_model_messages(path)
            assistant_msgs = [m for m in projected if m.get("role") == "assistant"]
            assert any(
                "我先帮你查上海机票" in str(m.get("content") or "")
                and "[Interrupted by user before completion]" in str(m.get("content") or "")
                for m in assistant_msgs
            )
            # Second model call saw the interrupted partial assistant prefix before guidance!
            second_call_assistants = [m for m in captured[1] if m.get("role") == "assistant"]
            assert len(second_call_assistants) == 1
            assert "我先帮你查上海机票" in second_call_assistants[0]["content"]
        finally:
            allow_finish.set()
            session.close()

    asyncio.run(scenario())


def test_read_only_context_snapshot_reads_without_locking_or_mutating(tmp_path) -> None:
    async def model(arguments, _context):
        return {"content": "已收到你的请求。", "tool_calls": [], "model": "test"}

    data_root = tmp_path / "agent-state"
    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir(exist_ok=True)
    session = AgentSession(
        data_root,
        tmp_path / "workspace",
        plugin_dir,
        tree_id="assistant_global",
        registry=_registry(model),
        load_plugins=False,
    )
    try:
        session.submit("帮我准备周报", run_id="r1")
        asyncio.run(session.drain())
    finally:
        session.close()

    runtime = ConversationRuntime(str(tmp_path / "app.db"))
    # State root matches data_root because app.db parent / "agent-state" == data_root
    snap = runtime.read_only_context_snapshot("assistant_global", max_messages=6)
    assert snap["chat_id"] == "assistant_global"
    assert len(snap["recent_messages"]) == 2
    assert snap["recent_messages"][0]["role"] == "user"
    assert "帮我准备周报" in snap["recent_messages"][0]["content"]
    assert snap["recent_messages"][1]["role"] == "assistant"
    assert "已收到你的请求" in snap["recent_messages"][1]["content"]
