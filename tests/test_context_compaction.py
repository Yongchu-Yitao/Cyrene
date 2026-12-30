"""Tests for the Agent package, kept outside the shipped source tree."""

from __future__ import annotations

import asyncio

from cyrene.core import AgentSession
from cyrene.core.context.compaction import (
    COMPACT_BLOCK_PREFIX,
    compact_messages,
    messages_token_estimate,
)
from cyrene.core.plugin import Plugin, PluginPack, PluginRegistry


def run(coroutine):
    return asyncio.run(coroutine)


def _model_registry(handler) -> PluginRegistry:
    registry = PluginRegistry()
    registry.register_pack(
        PluginPack(
            "model",
            "test model",
            (
                Plugin(
                    "MiniMax",
                    "fake model",
                    {"type": "object"},
                    handler,
                    kind="model",
                ),
            ),
        ),
        source="test",
    )
    return registry


class _DistillingGateway:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def complete(self, messages, **kwargs):
        self.calls.append({"messages": messages, **kwargs})
        return {
            "content": (
                "The user requested the retained task; earlier tool output was "
                "processed successfully."
            )
        }


def test_force_compaction_without_limit_folds_everything_before_exact_episode():
    latest_episode = [
        {
            "role": "assistant",
            "content": "checking",
            "tool_calls": [
                {
                    "id": "latest-call",
                    "type": "function",
                    "function": {
                        "name": "Read",
                        "arguments": '{"path":"latest.txt"}',
                    },
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "latest-call",
            "name": "Read",
            "content": "latest result",
        },
        {"role": "user", "content": "continue from that result"},
    ]
    messages = [
        {"role": "system", "content": "system contract"},
        {"role": "user", "content": "old request"},
        {"role": "assistant", "content": "old answer"},
        {"role": "tool", "content": "x" * 20_000},
        *latest_episode,
    ]

    result = compact_messages(messages, context_limit=0, force=True)

    assert result.compacted is True
    assert result.context_limit == 0
    assert list(result.messages[-len(latest_episode) :]) == latest_episode
    compacted_block = next(
        item for item in result.messages if item.get("compacted_block") is True
    )
    assert compacted_block["content"].startswith(COMPACT_BLOCK_PREFIX)
    assert "x" * 1_000 not in compacted_block["content"]
    assert result.after_tokens < result.before_tokens


def test_automatic_compaction_keeps_recent_thirty_percent_and_latest_episode():
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "old " * 2_000},
        {"role": "assistant", "content": "old response"},
        {"role": "tool", "content": "bulky " * 4_000},
        {
            "role": "assistant",
            "content": "latest tool call",
            "tool_calls": [
                {
                    "id": "call-2",
                    "type": "function",
                    "function": {"name": "Read", "arguments": "{}"},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call-2",
            "name": "Read",
            "content": "exact latest result",
        },
        {"role": "user", "content": "use the exact latest result"},
    ]
    before = messages_token_estimate(messages)
    context_limit = max(1, int(before / 0.7))

    result = compact_messages(
        messages,
        context_limit=context_limit,
        force=False,
    )

    assert result.compacted is True
    assert list(result.messages[-3:]) == messages[-3:]
    assert "bulky " * 100 not in str(result.messages)


def test_shared_prose_is_not_compacted_as_task_content(tmp_path):
    async def model(arguments, _context):
        return {"content": "shared evidence " * 3000, "tool_calls": []}

    plugin_directory = tmp_path / "plugins"
    plugin_directory.mkdir()
    session = AgentSession(tmp_path / "data", tmp_path, plugin_directory,
                           registry=_model_registry(model))
    session._configured_compaction_limit = lambda: 0
    try:
        session.submit("exact shared request", run_id="r")
        run(session.drain())
        outcome = run(session.compact_context(context_limit=0))
        assert not outcome["compacted"]
        messages = session._messages(session.snapshot()["leaf_id"])
        assert "shared evidence " * 3000 in str(messages)
        assert "exact shared request" in str(messages)
    finally:
        session.close()


def test_distillation_inherits_chat_route_and_identity(tmp_path):
    from cyrene.plugins.model_router import _route_call_inputs

    for index, inherited in enumerate(({}, {"model_route": "secondary"}, {
        "model_identity": {"candidateId": "selected-deepseek", "model": "deepseek-flash"},
    })):
        calls = []

        async def model(arguments, context):
            _, _, session_id, route, _ = _route_call_inputs(arguments, context)
            calls.append((session_id, route, context.data))
            return {"content": "Retained task checkpoint.", "tool_calls": []}

        directory = tmp_path / str(index)
        plugins = directory / "plugins"
        plugins.mkdir(parents=True)
        session = AgentSession(directory / "data", directory, plugins,
                               registry=_model_registry(model), plugin_context_data=inherited)
        messages = [{"role": "system", "compacted_block": True,
                     "content": COMPACT_BLOCK_PREFIX + "\n" + "earlier evidence " * 300}]
        try:
            result, distilled, error = run(session._distill_compacted_messages(
                messages, context_limit=1_000_000, reserved_tokens=0,
                run_id="compaction-run", node_id=session.tree.root_id,
            ))
            assert distilled and not error
            assert result[0]["content"].endswith("Retained task checkpoint.")
            session_id, route, data = calls[0]
            assert session_id == session.tree.id
            assert route == inherited.get("model_route", "primary")
            assert data.get("model_identity") == inherited.get("model_identity")
            assert data["caller"] == "context_compactor"
            assert data["model_call_kind"] == "compaction"
        finally:
            session.close()


def test_distillation_failure_preserves_mechanical_record(tmp_path):
    async def model(arguments, context):
        raise RuntimeError("model unavailable")

    plugins = tmp_path / "plugins"
    plugins.mkdir()
    session = AgentSession(tmp_path / "data", tmp_path, plugins, registry=_model_registry(model))
    messages = [{"role": "system", "compacted_block": True,
                 "content": COMPACT_BLOCK_PREFIX + "\nExact checkpoint evidence"}]
    try:
        result, distilled, error = run(session._distill_compacted_messages(
            messages, context_limit=1_000_000, reserved_tokens=0,
            run_id="compaction-run", node_id=session.tree.root_id,
        ))
        assert result == messages
        assert not distilled
        assert error
    finally:
        session.close()


def test_distillation_uses_generous_budget_and_preserves_plugin_failure_message(tmp_path):
    from cyrene.core.plugin import PluginExecutionError, PluginFailure

    seen_kwargs = []

    async def model(arguments, context):
        seen_kwargs.append(dict(arguments))
        raise PluginExecutionError(PluginFailure(
            error_code="model_output_truncated",
            message="The model reached its output limit before completing the response.",
            retryable=True,
        ))

    plugins = tmp_path / "plugins"
    plugins.mkdir()
    session = AgentSession(tmp_path / "data", tmp_path, plugins, registry=_model_registry(model))
    messages = [{"role": "system", "compacted_block": True,
                 "content": COMPACT_BLOCK_PREFIX + "\nEarlier evidence " * 200}]
    try:
        result, distilled, error = run(session._distill_compacted_messages(
            messages, context_limit=1_000_000, reserved_tokens=0,
            run_id="compaction-run", node_id=session.tree.root_id,
        ))
        assert result == messages
        assert not distilled
        assert seen_kwargs[0]["max_tokens"] == 8_192
        assert "output limit" in error
    finally:
        session.close()


def test_compact_messages_bounds_oversized_recent_tool_result():
    giant = "x" * 200_000
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "old request"},
        {"role": "assistant", "content": "old reply"},
        {"role": "user", "content": "new request"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c-big", "type": "function", "function": {"name": "Bash", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "c-big", "name": "Bash", "content": giant},
    ]
    result = compact_messages(messages, context_limit=20_000, force=False)
    assert result.compacted is True
    assert result.after_tokens <= int(20_000 * 0.6)
    tail_tool = result.messages[-1]
    assert tail_tool["role"] == "tool"
    assert len(tail_tool["content"]) < len(giant)
    assert "compacted" in tail_tool["content"]


def test_shrunk_giant_tool_result_does_not_falsely_trigger_compaction(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.cyrene_content import tool_result_store as storage

    monkeypatch.setattr(storage, "_RESULT_ROOT", tmp_path / "results")
    received = []

    async def model(arguments, context):
        received.append(arguments["messages"])
        if len(received) == 1:
            return {
                "content": "",
                "tool_calls": [{"id": "big-1", "name": "Dump", "arguments": {}}],
            }
        return {"content": "done", "tool_calls": []}

    async def dump(arguments, context):
        return {"stdout": "item_value_" * 80_000}

    registry = PluginRegistry()
    registry.register_pack(
        PluginPack(
            "test",
            "test",
            (
                Plugin("MiniMax", "model", {"type": "object"}, model, kind="model"),
                Plugin("Dump", "dump", {"type": "object"}, dump),
            ),
        ),
        source="test",
    )
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    session = AgentSession(
        tmp_path / "data",
        tmp_path,
        plugins,
        registry=registry,
        load_plugins=False,
        inherit_application_scope=False,
        plugin_services={"tool_results": storage.ToolResultStore()},
    )
    session._configured_compaction_limit = lambda: 100_000
    try:
        session.submit("dump everything", run_id="r1")
        run(session.drain())
        leaf = session.snapshot()["leaf_id"]
        path = session.store.get_path(session.tree.id, leaf)
        assert not any(
            isinstance(n.value, dict) and n.value.get("role") == "context_compaction"
            for n in path
        )
        # Also verify user node does not duplicate context_mounts blob.
        user_node = next(n for n in path if isinstance(n.value, dict) and n.value.get("role") == "user")
        assert "context_mounts" not in user_node.value
    finally:
        session.close()


def test_duplex_high_water_compaction_ratio_and_recall_anchor(monkeypatch):
    from cyrene.core.context.compaction import (
        COMPACT_TRIGGER_RATIO,
        DUPLEX_COMPACT_TRIGGER_RATIO,
        resolve_compaction_trigger_ratio,
    )
    from cyrene.workbench.core_adapter.assistant_profile import assistant_context_data
    from cyrene.workbench.core_adapter.conversation_runtime import ConversationConfig
    import cyrene.core.plugin as core_plugin

    assert resolve_compaction_trigger_ratio(None) == COMPACT_TRIGGER_RATIO
    assert resolve_compaction_trigger_ratio({"compaction_trigger_ratio": 0.82}) == DUPLEX_COMPACT_TRIGGER_RATIO
    assert resolve_compaction_trigger_ratio({"compaction_trigger_ratio": 0.99}) == 0.92
    assert resolve_compaction_trigger_ratio({"compaction_trigger_ratio": 0.1}) == 0.3

    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "old " * 2_000},
        {"role": "assistant", "content": "old response"},
        {"role": "tool", "content": "bulky " * 4_000},
        {"role": "user", "content": "latest question"},
    ]
    before = messages_token_estimate(messages)
    # 72% utilization: compacts under default 60%, stays uncompacted under duplex 82% (preserving KV cache!).
    limit_72 = max(1, int(before / 0.72))
    assert compact_messages(messages, context_limit=limit_72).compacted is True
    assert compact_messages(messages, context_limit=limit_72, trigger_ratio=DUPLEX_COMPACT_TRIGGER_RATIO).compacted is False
    # Provider usage governs the trigger, while savings use the original estimate.
    assert not compact_messages(messages, context_limit=limit_72, trigger_tokens=limit_72 // 2).compacted
    metered = compact_messages(
        messages, context_limit=limit_72, trigger_tokens=int(limit_72 * 0.86),
        trigger_ratio=DUPLEX_COMPACT_TRIGGER_RATIO,
    )
    assert metered.compacted and metered.before_tokens == before

    # 86% utilization: triggers under duplex 82% and embeds the search_context recall anchor.
    limit_86 = max(1, int(before / 0.86))
    high_result = compact_messages(messages, context_limit=limit_86, trigger_ratio=DUPLEX_COMPACT_TRIGGER_RATIO)
    assert high_result.compacted is True
    compacted_block = next(m for m in high_result.messages if m.get("compacted_block") is True)
    assert "search_context" in compacted_block["content"]

    cfg = ConversationConfig(session_id="assistant_global", workspace_dir=".", db_path="test.db")
    monkeypatch.setattr(core_plugin, "application_plugin_service", lambda name: object() if name == "duplex" else None)
    assert assistant_context_data(cfg, True)["compaction_trigger_ratio"] == DUPLEX_COMPACT_TRIGGER_RATIO
    assert "compaction_trigger_ratio" not in assistant_context_data(cfg, False)
