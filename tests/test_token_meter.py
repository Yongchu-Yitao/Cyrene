"""Tests for the unified ContextTokenMeter across core session and workbench UI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from cyrene.core.context.compaction import message_token_estimate, messages_token_estimate
from cyrene.core.context.token_meter import (
    UsageAnchor,
    allocate_tool_call_tokens,
    build_token_meter_sample,
    estimate_context_segments,
    estimate_message_tokens,
    estimate_messages_tokens,
    estimate_tool_definitions_tokens,
    extract_latest_tool_tokens,
    extract_usage_anchor,
    measure_context_tokens,
    project_anchored_tokens,
    split_assistant_message_tokens,
)
from cyrene.core.plugin import Plugin, PluginPack, PluginRegistry
from cyrene.core.session import AgentSession
from cyrene.observability.context_trace import approx_token_count
from cyrene.workbench.chat.conversation_context_service import (
    AgentContextRepository,
    ConversationContextQueryService,
)


def _node(node_id: str, value: dict, *, parent_id: str | None = "prev", created_at=None, updated_at=None):
    now = created_at or datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
    return SimpleNamespace(
        id=node_id,
        parent_id=parent_id,
        value=value,
        created_at=now,
        updated_at=updated_at or now,
    )


def test_unified_surface_estimator_matches_compaction_and_segments_sum():
    messages = [
        {"role": "system", "content": "You are Cyrene."},
        {"role": "system", "content": "[Compacted earlier context]\nsummary", "compacted_block": True},
        {"role": "user", "content": [
            {"type": "text", "text": "Inspect this image"},
            {"type": "cyrene_local_image", "path": "/tmp/a.png", "width": 1024, "height": 1024},
        ]},
        {
            "role": "assistant",
            "content": "Checking files",
            "reasoning_details": [{"type": "text", "text": "need to read file"}],
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "Read", "arguments": '{"path":"a.py"}'}},
                {"id": "c2", "type": "function", "function": {"name": "Bash", "arguments": '{"command":"ls -la"}'}},
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "name": "Read", "content": "print('hello')"},
        {"role": "tool", "tool_call_id": "c2", "name": "Bash", "content": "a.py\nb.py"},
    ]
    tools = [
        {"type": "function", "function": {"name": "Read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}},
    ]

    tool_tokens = estimate_tool_definitions_tokens(tools)
    assert tool_tokens > 0
    assert estimate_messages_tokens(messages) == messages_token_estimate(messages)
    assert estimate_message_tokens(messages[2]) == message_token_estimate(messages[2])

    segments = estimate_context_segments(messages, tool_tokens=tool_tokens)
    assert sum(segments.values()) == estimate_messages_tokens(messages) + tool_tokens
    assert segments["compacted"] == estimate_message_tokens(messages[1])
    assert segments["user"] == estimate_message_tokens(messages[2])

    assistant_part, calls_part = split_assistant_message_tokens(messages[3])
    assert assistant_part + calls_part == estimate_message_tokens(messages[3])
    assert sum(allocate_tool_call_tokens(messages[3])) == calls_part


def test_usage_anchor_projects_steady_growth_and_reasoning_strip():
    anchor = UsageAnchor(
        prompt_tokens=352_048,
        surface_tokens=310_000,
        message_tokens=294_000,
        tool_tokens=16_000,
        model="deepseek-v4.1-flash",
        candidate_id="cand-1",
        task_context_id="ctx_a",
        node_id="assistant_1",
    )

    # Steady state: exact match with authoritative provider prompt_tokens.
    steady = project_anchored_tokens(
        message_tokens=294_000,
        tool_tokens=16_000,
        anchor=anchor,
        expected_model="deepseek-v4.1-flash",
        expected_candidate_id="cand-1",
        active_task_context_id="ctx_a",
    )
    assert steady.baseline == "usage"
    assert steady.tokens == 352_048
    assert steady.surface_delta_tokens == 0

    # Growth after new tool output before next provider call.
    grown = project_anchored_tokens(
        message_tokens=298_500,
        tool_tokens=16_000,
        anchor=anchor,
        expected_candidate_id="cand-1",
        active_task_context_id="ctx_a",
    )
    assert grown.baseline == "usage"
    assert grown.tokens == 352_048 + 4_500

    # Modest shrinkage (e.g. cross-turn reasoning_details strip ~15%).
    stripped = project_anchored_tokens(
        message_tokens=245_000,
        tool_tokens=16_000,
        anchor=anchor,
        expected_candidate_id="cand-1",
        active_task_context_id="ctx_a",
    )
    assert stripped.baseline == "usage"
    assert stripped.tokens == 352_048 - 49_000

    # Drastic shrinkage (>50% removed manually) falls back cleanly to estimated surface.
    shrunk = project_anchored_tokens(
        message_tokens=40_000,
        tool_tokens=16_000,
        anchor=anchor,
        expected_candidate_id="cand-1",
        active_task_context_id="ctx_a",
    )
    assert shrunk.baseline == "estimated"
    assert shrunk.tokens == 56_000


def test_usage_anchor_invalidates_on_model_or_task_context_switch():
    anchor = UsageAnchor(
        prompt_tokens=120_000,
        surface_tokens=100_000,
        message_tokens=85_000,
        tool_tokens=15_000,
        model="deepseek-v4.1-flash",
        candidate_id="cand-deepseek",
        task_context_id="ctx_old",
    )

    switched_model = project_anchored_tokens(
        message_tokens=85_000,
        tool_tokens=15_000,
        anchor=anchor,
        expected_candidate_id="cand-claude",
        active_task_context_id="ctx_old",
    )
    assert switched_model.baseline == "estimated"
    assert switched_model.tokens == 100_000

    switched_tc = project_anchored_tokens(
        message_tokens=10_000,
        tool_tokens=15_000,
        anchor=anchor,
        expected_candidate_id="cand-deepseek",
        active_task_context_id="ctx_new",
    )
    assert switched_tc.baseline == "estimated"
    assert switched_tc.tokens == 25_000


@pytest.mark.parametrize(
    "barrier_node",
    [
        {"role": "context_compaction", "messages": [{"role": "system", "content": "s"}]},
        {"role": "context_reflection", "messages": [{"role": "system", "content": "s"}]},
        {"role": "tool_results", "results": [{"name": "switch_context", "success": True}]},
        {"role": "tool_results", "results": [{"name": "unload_context", "success": True}]},
        {"role": "tool_results", "results": [{"name": "load_context", "success": True}]},
        {"role": "context", "context_graph_checkpoint": True, "content": ""},
    ],
)
def test_extract_usage_anchor_stops_at_reset_barriers_but_preserves_tool_tokens(barrier_node):
    sample = build_token_meter_sample(
        {"prompt_tokens": 50_000},
        message_tokens=30_000,
        tool_tokens=12_000,
        model="deepseek-v4.1-flash",
        candidate_id="cand-1",
        task_context_id="ctx_1",
    )
    path = [
        _node("root", {"role": "system", "content": "sys"}, parent_id=None),
        _node("u1", {"role": "user", "content": "hi"}),
        _node("a1", {"role": "assistant", "content": "ok", "token_meter_sample": sample, "task_context_id": "ctx_1"}),
        _node("barrier", barrier_node),
    ]
    assert extract_usage_anchor(path, active_task_context_id="ctx_1") is None
    assert extract_latest_tool_tokens(path) == 12_000
    empty_catalog = build_token_meter_sample({}, message_tokens=30_100, tool_tokens=0)
    path.append(_node("a2", {"role": "assistant", "token_meter_sample": empty_catalog}))
    assert extract_latest_tool_tokens(path) == 0


def test_legacy_anchor_reconstructs_delta_and_invalidates_when_ancestor_edited():
    t0 = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=5)
    t2 = t0 + timedelta(seconds=30)

    root = _node("root", {"role": "system", "content": "system"}, parent_id=None, created_at=t0, updated_at=t0)
    user = _node("u1", {"role": "user", "content": "hello world", "run_id": "r1"}, parent_id="root", created_at=t0, updated_at=t0)
    assistant = _node(
        "a1",
        {"role": "assistant", "content": "final reply", "usage": {"prompt_tokens": 25_000}, "model": "m1", "run_id": "r1"},
        parent_id="u1",
        created_at=t1,
        updated_at=t1,
    )
    path = [root, user, assistant]
    anchor = extract_usage_anchor(path)
    assert anchor is not None
    assert anchor.legacy is True
    assert anchor.prompt_tokens == 25_000

    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "hello world"},
        {"role": "assistant", "content": "final reply"},
    ]
    measured = measure_context_tokens(messages, path=path)
    assert measured.baseline == "usage"
    assert measured.tokens == 25_000 + estimate_message_tokens(messages[2])

    # If user edited an ancestor after the legacy assistant node, invalidate the legacy anchor.
    edited_user = _node("u1", {"role": "user", "content": "edited", "run_id": "r1"}, parent_id="root", created_at=t0, updated_at=t2)
    assert extract_usage_anchor([root, edited_user, assistant]) is None


@pytest.mark.asyncio
async def test_core_session_and_workbench_context_service_share_exact_metered_tokens(tmp_path):
    data_dir = tmp_path / "data"
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    registry = PluginRegistry()

    seen_prompt_tokens = [42_000, 42_500]
    call_index = {"i": 0}

    async def fake_model(args, ctx):
        idx = call_index["i"]
        call_index["i"] += 1
        prompt_tokens = seen_prompt_tokens[min(idx, len(seen_prompt_tokens) - 1)]
        if idx == 0:
            return {
                "content": "",
                "reasoning": "",
                "tool_calls": [{"id": "call_1", "name": "EchoTool", "arguments": {"text": "ping"}}],
                "model": "test-model",
                "model_identity": {"candidateId": "cand-test", "model": "test-model"},
                "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 20},
                "finish_reason": "tool_calls",
            }
        return {
            "content": "all done",
            "reasoning": "",
            "tool_calls": [],
            "model": "test-model",
            "model_identity": {"candidateId": "cand-test", "model": "test-model"},
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 10},
            "finish_reason": "stop",
        }

    async def fake_echo(args, ctx):
        return {"echo": str(args.get("text") or "")}

    registry.register_pack(
        PluginPack(
            "test_pack",
            "test pack",
            (
                Plugin(
                    "TestModel",
                    "fake model",
                    {"type": "object"},
                    fake_model,
                    kind="model",
                ),
                Plugin(
                    "EchoTool",
                    "echo tool for testing token schema metering",
                    {"type": "object", "properties": {"text": {"type": "string"}}},
                    fake_echo,
                    kind="tool",
                ),
            ),
        ),
        source="test",
    )
    session = AgentSession(
        data_dir,
        tmp_path,
        plugins_dir,
        registry=registry,
        tree_id="chat_parity",
        initial_root_value={"role": "system", "content": "You are Cyrene."},
        model_plugin="TestModel",
        extra_direct_tool_names=("EchoTool",),
        load_plugins=False,
        plugin_context_data={"model_identity": {"candidateId": "cand-test", "model": "test-model"}},
    )
    try:
        session.submit("say ping")
        await session.drain()

        # Verify the mounted assistant node persisted token_meter_sample with tool_tokens > 0.
        leaf = session.store.get_node("chat_parity", session._leaf_id)
        sample = leaf.value.get("token_meter_sample")
        assert isinstance(sample, dict)
        assert sample["prompt_tokens"] == 42_500
        assert sample["tool_tokens"] > 0
        assert sample["surface_tokens"] == sample["message_tokens"] + sample["tool_tokens"]

        # Core's next _prepare_model_input and Workbench's /context summary must agree identically!
        prepared_after = session._prepare_model_input(leaf)
    finally:
        session.close()

    class _ChatRepo:
        def get(self, cid):
            return {"id": cid, "model": "test-model", "modelSelectionId": "cand-test"}
        get_metadata = get

    service = ConversationContextQueryService(
        chats=_ChatRepo(),
        agent_states=AgentContextRepository(data_dir / "context"),
        default_model=lambda: "test-model",
        context_limit=lambda _m: 200_000,
        approx_token_count=approx_token_count,
    )
    summary = await service.summary("chat_parity")
    blocks = await service.blocks("chat_parity")

    assert prepared_after.token_baseline == "usage"
    assert summary["tokenBaseline"] == "usage"
    assert summary["providerPromptTokens"] == 42_500
    assert summary["toolDefinitionsTokens"] == prepared_after.tool_tokens
    assert summary["surfaceTokens"] == prepared_after.surface_tokens
    assert summary["ctxUsed"] == prepared_after.compaction_tokens
    assert blocks["contextUsed"] == summary["ctxUsed"]
    assert summary["dynamicContexts"]["totalCount"] == 1
    assert blocks["dynamicContexts"] == summary["dynamicContexts"]
    assert blocks["totalTokensEst"] == summary["surfaceTokens"]
    assert sum(item["tokens"] for item in summary["segments"]) == summary["surfaceTokens"]
    assert sum(layer["totalTokens"] for layer in blocks["layers"]) == summary["surfaceTokens"]
    tools_layer = next(layer for layer in blocks["layers"] if layer["id"] == "tools")
    assert any(block["id"] == "tool.definitions" and block["tokens_est"] == prepared_after.tool_tokens for block in tools_layer["blocks"])

    # A later response can have an empty catalog and no new usage reading.
    state = service.agent_states.read("chat_parity")
    state["toolDefinitionsTokens"] = 0
    without_tools = service._agent_summary(state, model_name="test-model", ctx_limit=200_000)
    assert without_tools["toolDefinitionsTokens"] == 0
    assert without_tools["surfaceTokens"] == prepared_after.message_tokens
    state["model"] = "next-model"
    assert service._agent_blocks({}, state)["tokenBaseline"] == "estimated"
