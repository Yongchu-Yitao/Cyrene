"""Deep-reflection context rewriting and conversation-archive integration."""

from __future__ import annotations

from test_task_contexts import body_content

import asyncio
import json

import pytest
from datetime import datetime, timezone

from cyrene.core import AgentSession
from cyrene.core.context import ContextStoreRouter
from cyrene.core.hook import CONVERSATION_TURN_COMMITTED, HookEvent
from cyrene.core.plugin import Plugin, PluginContext, PluginPack, PluginRegistry
from cyrene.plugins.builtin.cyrene_control.deep_reflect import (
    DeepReflectionService,
    REFLECTION_SCHEMA,
    TOOL_METADATA,
)
from cyrene.plugins.builtin.cyrene_memory.archive import (
    archive_session_exchange,
    load_session_conversation_entries,
)
from cyrene.plugins.builtin.cyrene_memory.service import MemoryService
from cyrene.workbench.chat.chat_application import ContextTreeTranscript


def run(coroutine):
    return asyncio.run(coroutine)


def _valid_reflection() -> dict:
    return {
        "goal": "finish the actual task",
        "hard_constraints": ["preserve user wording"],
        "verified_facts": ["the old approach did not converge"],
        "completed_work": [],
        "failure_diagnosis": [
            {
                "claim": "the approach was aimed at the wrong layer",
                "evidence": "the supplied agent trace",
                "confidence": "high",
            }
        ],
        "assumptions_to_drop": ["the old layer is authoritative"],
        "chosen_direction": "edit the active ContextTree",
        "next_actions": ["continue from the replacement pack"],
        "success_check": "the next model call sees the Reflect Pack",
        "compressed_agent_trace": [
            {
                "attempt": "used the old approach",
                "result": "did not converge",
                "lesson": "switch layers",
            }
        ],
    }


class _RetryingReflectionGateway:
    def __init__(self, *, fail_once: bool = True) -> None:
        self.fail_once = fail_once
        self.calls: list[dict] = []

    async def complete(self, messages, **kwargs):
        self.calls.append({"messages": messages, **kwargs})
        assert kwargs["context"].tree is None
        assert kwargs["context"].node_id is None
        if self.fail_once and len(self.calls) == 1:
            return {"content": "not json"}
        return {
            "content": json.dumps(_valid_reflection(), ensure_ascii=False),
            "model": "reflection-model",
            "usage": {"total_tokens": 123},
        }


def test_reflection_uses_only_visible_conversation_messages_and_preserves_user_order(
    tmp_path,
):
    archive_session_exchange(
        "chat",
        "first original user message",
        "first answer",
        workspace_dir=tmp_path,
        round_id="run-1",
    )
    archive_session_exchange(
        "chat",
        "second original user message",
        "second answer",
        workspace_dir=tmp_path,
        round_id="run-2",
    )
    store = ContextStoreRouter(tmp_path / "context")
    tree = store.create_tree({"role": "system"}, tree_id="chat", root_id="root")
    long_user_text = "current exact user text " + ("用" * 20_000)
    user = store.mount(
        tree.id,
        tree.root_id,
        {
            "role": "user",
            "content": "internal decorated prompt",
            "run_id": "run-3",
            "metadata": {"public_user_message": long_user_text},
        },
        node_id="user-3",
    )
    assistant = store.mount(
        tree.id,
        user.id,
        {
            "role": "assistant",
            "content": "old response " + ("答" * 20_000),
            "reasoning": "private-reasoning-must-not-be-sent",
            "tool_calls": [
                {
                    "id": "tool-call",
                    "name": "SensitiveToolName",
                    "arguments": {"secret": "tool-arguments-must-not-be-sent"},
                }
            ],
            "run_id": "run-3",
        },
        node_id="assistant-3",
    )
    tool_results = store.mount(
        tree.id,
        assistant.id,
        {
            "role": "tool_results",
            "results": [
                {
                    "call_id": "tool-call",
                    "name": "SensitiveToolName",
                    "success": True,
                    "value": "tool-result-must-not-be-sent",
                }
            ],
            "run_id": "run-3",
        },
        node_id="tool-results-3",
    )
    final_assistant = store.mount(
        tree.id,
        tool_results.id,
        {
            "role": "assistant",
            "content": "visible follow-up response",
            "run_id": "run-3",
        },
        node_id="assistant-4",
    )
    gateway = _RetryingReflectionGateway()
    context = PluginContext(
        workspace=tmp_path,
        tree=store,
        tree_id=tree.id,
        node_id=final_assistant.id,
        services={"model": gateway},
    )

    pack = run(
        DeepReflectionService().reflect(
            store.get_path(tree.id, final_assistant.id),
            {"goal_gap": "the approach is wrong"},
            context,
        )
    )

    assert len(gateway.calls) == 2
    assert all(call["route"] == "primary" for call in gateway.calls)
    assert all(call["session_id"] == tree.id for call in gateway.calls)
    assert all("max_tokens" not in call for call in gateway.calls)
    submitted_messages = gateway.calls[-1]["messages"]
    assert [message["role"] for message in submitted_messages] == [
        "system",
        "user",
        "assistant",
        "assistant",
        "user",
    ]
    assert "previous attempt failed validation" in submitted_messages[-1]["content"]
    submitted_content = json.dumps(submitted_messages, ensure_ascii=False)
    assert long_user_text in submitted_content
    assert "答" * 20_000 in submitted_content
    assert "visible follow-up response" in submitted_content
    assert "private-reasoning-must-not-be-sent" not in submitted_content
    assert "SensitiveToolName" not in submitted_content
    assert "tool-arguments-must-not-be-sent" not in submitted_content
    assert "tool-result-must-not-be-sent" not in submitted_content
    assert "tool_trace" not in submitted_content
    assert "prior_reflections" not in submitted_content
    assert pack["reflection_attempts"] == 2
    assert "compressed_tool_trace" not in pack["model_context"]["reflection"]
    assert [
        message["content"]
        for message in pack["model_context"]["user_messages"]
    ] == [
        "first original user message",
        "second original user message",
        long_user_text,
    ]
    assert pack["schema"] == REFLECTION_SCHEMA
    assert [node.id for node in store.get_subtree(tree.id, tree.root_id)] == [
        "root",
        "user-3",
        "assistant-3",
        "tool-results-3",
        "assistant-4",
    ]
    store.close()


def test_deep_reflect_tool_rewrites_context_then_continues_without_changing_ui(
    tmp_path,
):
    model_inputs: list[list[dict]] = []

    async def model(arguments, _context):
        model_inputs.append(arguments["messages"])
        if "[Cyrene Reflect Pack]" in str(arguments["messages"]):
            return {"content": "final answer from better direction", "tool_calls": []}
        return {
            "content": "visible pre-reflection reply",
            "reasoning": "the first approach is not converging",
            "tool_calls": [
                {
                    "id": "reflect-call",
                    "name": "deep_reflect",
                    "arguments": {"goal_gap": "wrong approach"},
                }
            ],
        }

    async def forbidden_handler(_arguments, _context):
        raise AssertionError("deep_reflect must be handled as a session transition")

    gateway = _RetryingReflectionGateway()

    def setup(context):
        context.provide("deep_reflection", DeepReflectionService(), replace=True)

    registry = PluginRegistry()
    registry.register_pack(
        PluginPack(
            "model",
            "test model",
            (Plugin("MiniMax", "fake", {"type": "object"}, model, kind="model"),),
        ),
        source="test",
    )
    registry.register_pack(
        PluginPack(
            "reflection",
            "test reflection control",
            (
                Plugin(
                    "deep_reflect",
                    "rewrite context",
                    {"type": "object"},
                    forbidden_handler,
                    metadata={**TOOL_METADATA, "main_only": True},
                ),
            ),
            setup=setup,
        ),
        source="test",
    )
    data_directory = tmp_path / "agent-state"
    plugin_directory = tmp_path / "plugin_impl"
    plugin_directory.mkdir()
    session = AgentSession(
        data_directory,
        tmp_path,
        plugin_directory,
        tree_id="chat",
        registry=registry,
        plugin_services={"model": gateway},
    )
    session._configured_compaction_limit = lambda: 0
    shared = "Interface contract; source: spec.md; scope: all contexts"
    run(session.task_contexts.execute("replace_context", {"context_id": "shared", "content": shared}, "shared"))
    active = session.task_contexts.ensure("reflection-test")
    original = session.submit(
        "internal prompt",
        run_id="run-reflect",
        metadata={"public_user_message": "exact visible user message"},
    )
    run(session.drain())

    nodes = session.store.get_subtree(session.tree.id, session.tree.root_id)
    assert session.store.get_node(session.tree.id, original.id).value["role"] == "user"
    assert not any(n.value.get("role") == "context_reflection" for n in nodes)
    document = session.task_contexts.read()["documents"][active]
    assert "[Cyrene Reflect Pack]" in body_content(document["body"])
    assert "exact visible user message" in body_content(document["body"])
    assert nodes[-1].value["content"] == "final answer from better direction"
    assert len(model_inputs) == 2
    assert "[Cyrene Reflect Pack]" in str(model_inputs[-1])
    # Task-local prose was replaced by reflection; the UI transcript below stays exact.
    assert "visible pre-reflection reply" not in str(model_inputs[-1])
    assert len(gateway.calls) == 2
    assert body_content(session.task_contexts.read()["shared"]["body"]) == shared
    assert all(sum(shared in str(m.get("content", "")) for m in messages) == 1 for messages in model_inputs)

    transcript = ContextTreeTranscript(str(tmp_path / "workbench.sqlite3"))
    visible = [m for m in transcript.messages("chat") if m.get("role") != "tool_results"]
    assert [message.get("role") for message in visible] == [
        "user",
        "assistant",
        "assistant",
    ]
    assert visible[0]["content"] == "internal prompt"
    assert visible[0]["metadata"]["public_user_message"] == (
        "exact visible user message"
    )
    assert visible[1]["content"] == "visible pre-reflection reply"
    assert visible[-1]["content"] == "final answer from better direction"
    assert visible[0]["id"] == original.id
    session.close()


def test_memory_committed_turn_hook_keeps_workspace_conversation_archive(tmp_path):
    service = MemoryService(
        workspace=tmp_path,
        tree=None,
        tree_id="chat",
        data={
            "session_id": "chat",
            "memory_archive_enabled": True,
            "memory_write_enabled": False,
        },
    )
    event = HookEvent(
        CONVERSATION_TURN_COMMITTED,
        "chat",
        datetime.now(timezone.utc),
        payload={
            "status": "completed",
            "run_id": "run-archive",
            "turn_id": "turn-archive",
            "user_request": "decorated internal request",
            "assistant_text": "archived answer",
            "metadata": {"public_user_message": "original visible request"},
        },
        is_root=True,
    )

    run(service.on_conversation_turn_committed(event))

    entries = load_session_conversation_entries("chat", tmp_path)
    assert (tmp_path / ".cyrene" / "conversations" / "chat.md").is_file()
    assert [entry["round_id"] for entry in entries] == ["run-archive"]
    assert entries[0]["user_body"] == "original visible request"
    assert entries[0]["assistant_body"] == "archived answer"


@pytest.mark.parametrize("failure", [ConnectionError("offline"), ValueError("context too large")])
def test_reflection_does_not_repeat_failed_model_requests(tmp_path, failure):
    calls = []

    class OfflineGateway:
        async def complete(self, messages, **kwargs):
            calls.append(kwargs)
            raise failure

    context = PluginContext(workspace=tmp_path, tree_id="chat", services={"model": OfflineGateway()})
    with pytest.raises(type(failure)) as caught:
        run(DeepReflectionService().reflect([], {}, context))
    assert caught.value is failure
    assert len(calls) == 1
    assert calls[0]["route"] == "primary"
