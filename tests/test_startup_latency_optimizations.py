"""Regression tests for startup latency fixes (snapshot, context prep, bridge open)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from cyrene.core.context.graph_reads import latest_path_value, model_read_scope, path_nodes
from cyrene.core.context.projection import project_model_messages
from cyrene.core.context.task_storage import read_transaction, working_path, working_root
from cyrene.core.hook import MODEL_START
from cyrene.core.plugin import Plugin, PluginRegistry
from cyrene.core.session import AgentSession
from cyrene.plugins.builtin.cyrene_subagent.manager import SubagentManager
from cyrene.workbench.chat.chat_runs import ChatRun
from cyrene.workbench.core_adapter.bridge import WorkbenchChatResult, WorkbenchSessionBridge
from cyrene.workbench.core_adapter.conversation_runtime import ConversationConfig, ConversationRuntime
from cyrene.workbench.http.workbench.chat_routes.run_send_routes import _SendOperation


@pytest.mark.asyncio
async def test_run_builtin_does_not_block_turn_on_slow_workspace_baseline():
    baseline_gate = asyncio.Event()
    turn_started = asyncio.Event()
    baseline_waited_in_tool = False

    async def slow_baseline(workspace_dir, run_id):
        await baseline_gate.wait()
        return {"snapshot": "baseline", "run_id": run_id}

    async def run_turn(run):
        nonlocal baseline_waited_in_tool
        turn_started.set()
        barrier = getattr(operation, "_workspace_baseline_ready", None)
        assert callable(barrier)
        # Turn must start even though the baseline snapshot has not completed yet.
        assert not barrier.is_ready()
        baseline_gate.set()
        await barrier()
        assert barrier.is_ready()
        baseline_waited_in_tool = True
        return SimpleNamespace(status="completed", run_id=run.run_id)

    run = ChatRun("chat-1", {"type": "ack", "chatId": "chat-1"})
    finalized = []
    operation = SimpleNamespace(
        chat_id=run.chat_id,
        environment=SimpleNamespace(workspace_dir="/tmp"),
        options=SimpleNamespace(lang="en"),
        service=SimpleNamespace(
            capture_workspace_changes_baseline=slow_baseline,
            finalize_workspace_changes=AsyncMock(),
            settle_chat_running_status=Mock(),
            chat_error_metadata=Mock(return_value={}),
            chat_run_error_message=lambda exc, lang: str(exc),
            run_manager=SimpleNamespace(
                conversation_runtime=SimpleNamespace(kick_commit_outbox=Mock())
            ),
        ),
        controller=SimpleNamespace(
            _schedule_workspace_finalize=lambda **kwargs: finalized.append(kwargs)
        ),
        _run_turn=run_turn,
        _persist_builtin_result=lambda result, timeline: {"saved": True},
        _publish_builtin_outcome=AsyncMock(),
    )

    await _SendOperation._run_builtin(operation, run)

    assert turn_started.is_set()
    assert baseline_waited_in_tool is True
    assert len(finalized) == 1
    assert finalized[0]["before"] == {"snapshot": "baseline", "run_id": run.run_id}
    assert not hasattr(operation, "_workspace_baseline_ready")


@pytest.mark.asyncio
async def test_run_builtin_cancels_pending_baseline_on_turn_cancellation():
    baseline_started = asyncio.Event()
    baseline_cancelled = asyncio.Event()
    turn_started = asyncio.Event()

    async def hanging_baseline(workspace_dir, run_id):
        baseline_started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            baseline_cancelled.set()
            raise

    async def hanging_turn(run):
        turn_started.set()
        await asyncio.Future()

    run = ChatRun("chat-cancel", {"type": "ack", "chatId": "chat-cancel"})
    finalize_mock = AsyncMock()
    operation = SimpleNamespace(
        chat_id=run.chat_id,
        environment=SimpleNamespace(workspace_dir="/tmp"),
        options=SimpleNamespace(lang="en"),
        service=SimpleNamespace(
            capture_workspace_changes_baseline=hanging_baseline,
            finalize_workspace_changes=finalize_mock,
            settle_chat_running_status=Mock(),
            chat_error_metadata=Mock(return_value={}),
            chat_run_error_message=lambda exc, lang: str(exc),
            run_manager=SimpleNamespace(
                conversation_runtime=SimpleNamespace(
                    kick_commit_outbox=Mock(),
                    release_idle_bridge=AsyncMock(),
                )
            ),
        ),
        controller=SimpleNamespace(_schedule_workspace_finalize=Mock()),
        _run_turn=hanging_turn,
        _persist_builtin_result=Mock(),
        _publish_builtin_outcome=AsyncMock(),
    )

    task = asyncio.create_task(_SendOperation._run_builtin(operation, run))
    await asyncio.wait_for(
        asyncio.gather(baseline_started.wait(), turn_started.wait()),
        timeout=2.0,
    )
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert baseline_cancelled.is_set()
    finalize_mock.assert_awaited_once()
    assert finalize_mock.await_args.kwargs["before"] is None
    assert finalize_mock.await_args.kwargs["status"] == "cancelled"


@pytest.mark.asyncio
async def test_session_tool_execution_awaits_workspace_baseline_barrier(tmp_path):
    order: list[str] = []
    baseline_released = False
    model_calls = 0

    async def model(arguments, context):
        nonlocal model_calls
        model_calls += 1
        if model_calls == 1:
            return {
                "content": "",
                "tool_calls": [{"id": "c1", "name": "touch", "arguments": {}}],
            }
        return {"content": "done", "tool_calls": []}

    async def touch(arguments, context):
        order.append(f"tool:baseline={baseline_released}")
        return {"ok": True}

    async def baseline_ready():
        nonlocal baseline_released
        await asyncio.sleep(0.02)
        baseline_released = True
        order.append("baseline_done")

    reg = PluginRegistry()
    reg.register_plugin(
        Plugin(name="Model", description="m", input_schema={"type": "object"}, handler=model, kind="model"),
        source="test:model",
    )
    reg.register_plugin(
        Plugin(name="touch", description="t", input_schema={"type": "object"}, handler=touch),
        source="test:touch",
    )
    session = AgentSession(
        tmp_path / "data",
        tmp_path / "ws",
        tmp_path / "plugins",
        registry=reg,
        load_plugins=False,
        model_plugin="Model",
        extra_direct_tool_names=("touch",),
        plugin_services={"workspace_baseline_ready": baseline_ready},
    )
    try:
        session.submit("run tool", run_id="r1")
        await session.drain()
        assert order == ["baseline_done", "tool:baseline=True"]
    finally:
        session.close()


def test_projected_working_path_matches_full_path_above_special_limit(tmp_path):
    async def model(arguments, context):
        return {"content": "ok", "tool_calls": []}

    reg = PluginRegistry()
    reg.register_plugin(
        Plugin(name="Model", description="m", input_schema={"type": "object"}, handler=model, kind="model"),
        source="test:model",
    )
    session = AgentSession(
        tmp_path / "data",
        tmp_path / "ws",
        tmp_path / "plugins",
        registry=reg,
        load_plugins=False,
        model_plugin="Model",
        resume_on_restore=False,
    )
    try:
        task_a = session.task_contexts.ensure("Task A")
        parent = session.tree.root_id
        # Exceed task_path._LIMIT (256) with inactive task nodes, old session
        # contexts, model observations, and reference mounts (140 * 2 = 280 > 256).
        for i in range(140):
            rid = f"old_run_{i}"
            u = session.store.mount(
                session.tree.id, parent, {"role": "user", "content": f"old q {i}", "run_id": rid}
            )
            ctx_s = session.store.mount(
                session.tree.id,
                u.id,
                {
                    "role": "context",
                    "content": f"old session prompt {i}",
                    "context_kind": "system_prompt",
                    "context_source": "SessionStart",
                    "context_lifecycle": "session",
                    "run_id": rid,
                },
            )
            a = session.store.mount(
                session.tree.id,
                ctx_s.id,
                {
                    "role": "assistant",
                    "content": f"old answer {i}",
                    "task_context_id": task_a,
                    "run_id": rid,
                    "tool_calls": [{"id": f"tc_{i}", "name": "noop", "arguments": {}}],
                },
            )
            tr = session.store.mount(
                session.tree.id,
                a.id,
                {
                    "role": "tool_results",
                    "task_context_id": task_a,
                    "run_id": rid,
                    "results": [{"call_id": f"tc_{i}", "name": "noop", "success": True, "value": "x"}],
                },
            )
            parent = tr.id

        ref = session.store.mount(
            session.tree.id,
            parent,
            {
                "role": "context",
                "content": "<current_time><sampled_at>2026-12-10T22:00:00+08:00</sampled_at></current_time>",
                "context_kind": "current_time",
                "context_source": "cyrene_time_context",
                "context_lifecycle": "reference",
                "run_id": "old_run_94",
            },
        )
        session._leaf_id = ref.id

        # Switch to a fresh Task B and add one active turn + current session context.
        state = session.task_contexts.read()
        task_b = "ctx_task_b"
        state["documents"][task_b] = {"id": task_b, "title": "Task B", "summary": "", "body": []}
        state["active"] = task_b
        session.task_contexts.write(state)

        u_cur = session.store.mount(
            session.tree.id,
            ref.id,
            {"role": "user", "content": "active question", "run_id": "cur_run"},
        )
        ctx_cur = session.store.mount(
            session.tree.id,
            u_cur.id,
            {
                "role": "context",
                "content": "current session prompt",
                "context_kind": "system_prompt",
                "context_source": "SessionStart",
                "context_lifecycle": "session",
                "run_id": "cur_run",
            },
        )
        a_cur = session.store.mount(
            session.tree.id,
            ctx_cur.id,
            {"role": "assistant", "content": "working on B", "task_context_id": task_b, "run_id": "cur_run"},
        )

        with model_read_scope(session.store, session.tree.id):
            fast = working_path(session.store, session.tree.id, a_cur.id)
            cached_time = latest_path_value(
                session.store,
                session.tree.id,
                a_cur.id,
                role="context",
                context_source="cyrene_time_context",
            )
            assert cached_time is not None
            assert "2026-12-10" in cached_time["content"]

        with session.store._lease(session.tree.id) as store, store._lock, read_transaction(store._connection):
            root = working_root(store, readonly=True)
            full = path_nodes(store, a_cur.id, cached_root=root, clone_values=False)

        assert len(fast) < len(full) // 2
        assert project_model_messages(fast) == project_model_messages(full)
    finally:
        session.close()


@pytest.mark.asyncio
async def test_run_read_scope_persists_across_model_start_mount_and_releases_on_idle(tmp_path):
    async def model(arguments, context):
        return {"content": "hello", "tool_calls": []}

    reg = PluginRegistry()
    reg.register_plugin(
        Plugin(name="Model", description="m", input_schema={"type": "object"}, handler=model, kind="model"),
        source="test:model",
    )
    session = AgentSession(
        tmp_path / "data",
        tmp_path / "ws",
        tmp_path / "plugins",
        registry=reg,
        load_plugins=False,
        model_plugin="Model",
    )
    mounted_once = False

    async def model_start_hook(event):
        nonlocal mounted_once
        if mounted_once:
            return {}
        mounted_once = True
        return {
            "context": "<current_time/>",
            "context_kind": "current_time",
            "context_source": "cyrene_time_context",
            "context_lifecycle": "reference",
        }

    session.hooks.register(
        MODEL_START,
        model_start_hook,
        plugin_id="test.model_start",
        hook_id="test-model-start",
        root_only=True,
    )
    try:
        session.submit("hi", run_id="r_scope")
        await session.drain()
        assert mounted_once is True
        # Scope must be released once the run reaches idle.
        assert session._run_read_scope is None
        with session.store._lease(session.tree.id) as store, store._lock:
            assert store._model_path is None or store._model_path.users == 0
    finally:
        session.close()


def test_subagent_manager_init_avoids_full_root_decode(tmp_path, monkeypatch):
    async def model(arguments, context):
        return {"content": "ok", "tool_calls": []}

    reg = PluginRegistry()
    reg.register_plugin(
        Plugin(name="Model", description="m", input_schema={"type": "object"}, handler=model, kind="model"),
        source="test:model",
    )
    session = AgentSession(
        tmp_path / "data",
        tmp_path / "ws",
        tmp_path / "plugins",
        registry=reg,
        load_plugins=False,
        model_plugin="Model",
        resume_on_restore=False,
    )
    try:
        orig_get_node = session.store.get_node

        def fail_on_root(tree_id, node_id):
            if node_id == session.tree.root_id:
                pytest.fail("SubagentManager.__init__ should read working_node instead of full root")
            return orig_get_node(tree_id, node_id)

        monkeypatch.setattr(session.store, "get_node", fail_on_root)
        manager = SubagentManager(session)
        assert manager.session_id == session.tree.id
    finally:
        session.close()


@pytest.mark.asyncio
async def test_conversation_runtime_reuses_idle_bridge_across_awaiting_user(tmp_path, monkeypatch):
    runtime = ConversationRuntime(str(tmp_path / "wb.sqlite"))
    opened = 0

    class FakeSession:
        def __init__(self):
            self._transitions = SimpleNamespace(
                closed=False,
                thread=SimpleNamespace(is_alive=lambda: True),
            )
            self._plugin_context_data = {}
            self._plugin_service_values = {}

        def has_pending_drain_work(self):
            return False

    class FakeBridge(WorkbenchSessionBridge):
        def __init__(self):
            self.session = FakeSession()
            self.router = object()
            self._reusable_across_turns = True
            self._on_idle_handoff = lambda: None
            self._rebind_for_turn = lambda cfg, loop, pub: None
            self.closed = False

        def snapshot(self, *, include_history=True):
            return {"status": "idle", "run_id": ""}

        async def submit_result(self, text, *, run_id=None, metadata=None, publish=None, cancel_on_caller_cancel=True):
            return WorkbenchChatResult(
                run_id=str(run_id),
                status="awaiting_user",
                text="allow?",
                node_id="n1",
                usage={},
                latest_request_usage={},
                model="test-model",
                model_identity={},
                generation_duration_ms=0.0,
                output_tokens_per_second=None,
                activity_messages=[],
                snapshot={},
            )

        async def answer_result(self, question_id, answer, *, publish=None, cancel_on_caller_cancel=True):
            return WorkbenchChatResult(
                run_id="r1",
                status="completed",
                text="done",
                node_id="n2",
                usage={},
                latest_request_usage={},
                model="test-model",
                model_identity={},
                generation_duration_ms=0.0,
                output_tokens_per_second=None,
                activity_messages=[],
                snapshot={},
            )

        def close(self):
            self.closed = True

    def open_bridge(config, **kwargs):
        nonlocal opened
        opened += 1
        return FakeBridge()

    monkeypatch.setattr(runtime, "_open_bridge", open_bridge)
    monkeypatch.setattr(runtime, "context_checkpoint", lambda chat_id, config=None: None)
    monkeypatch.setattr(runtime, "kick_commit_outbox", lambda chat_id: None)

    config = ConversationConfig(
        session_id="chat-await",
        workspace_dir=str(tmp_path / "ws"),
        db_path=str(tmp_path / "wb.sqlite"),
        keep_warm_for_commit=True,
    )
    try:
        res1 = await runtime.send(config, "do something", run_id="r1")
        assert res1.status == "awaiting_user"
        assert opened == 1

        res2 = await runtime.answer(config, "q1", "allow")
        assert res2.status == "completed"
        # Warm bridge from awaiting_user must be reused on answer without reopening.
        assert opened == 1
    finally:
        await runtime.shutdown()


def test_latest_context_mount_does_not_return_stale_turn_mount_when_pruned(tmp_path):
    async def model(arguments, context):
        return {"content": "ok", "tool_calls": []}

    reg = PluginRegistry()
    reg.register_plugin(
        Plugin(name="Model", description="m", input_schema={"type": "object"}, handler=model, kind="model"),
        source="test:model",
    )
    session = AgentSession(
        tmp_path / "data",
        tmp_path / "ws",
        tmp_path / "plugins",
        registry=reg,
        load_plugins=False,
        model_plugin="Model",
        resume_on_restore=False,
    )
    try:
        task_a = session.task_contexts.ensure("Task A")
        state = session.task_contexts.read()
        task_b = "ctx_task_b"
        state["documents"][task_b] = {"id": task_b, "title": "Task B", "summary": "", "body": []}
        state["active"] = task_b
        session.task_contexts.write(state)

        parent = session.tree.root_id
        # Turn 1 belongs to active Task B and has turn mount "old-active".
        u1 = session.store.mount(
            session.tree.id, parent, {"role": "user", "content": "active q", "run_id": "r_b"}
        )
        t1 = session.store.mount(
            session.tree.id,
            u1.id,
            {
                "role": "context",
                "content": "old-active",
                "context_kind": "composer_context",
                "context_source": "cyrene_composer_context",
                "context_lifecycle": "turn",
                "source_node_id": u1.id,
                "run_id": "r_b",
            },
        )
        a1 = session.store.mount(
            session.tree.id,
            t1.id,
            {"role": "assistant", "content": "b reply", "task_context_id": task_b, "run_id": "r_b"},
        )
        parent = a1.id

        # >256 special nodes in inactive Task A, including a MORE RECENT composer_context
        # and a legacy TurnStart mount with no context_lifecycle.
        for i in range(140):
            rid = f"r_a_{i}"
            u = session.store.mount(
                session.tree.id, parent, {"role": "user", "content": f"a q {i}", "run_id": rid}
            )
            c = session.store.mount(
                session.tree.id,
                u.id,
                {
                    "role": "context",
                    "content": f"newer-inactive-{i}",
                    "context_kind": "composer_context",
                    "context_source": "cyrene_composer_context",
                    "context_lifecycle": "turn",
                    "source_node_id": u.id,
                    "run_id": rid,
                },
            )
            legacy_turn = session.store.mount(
                session.tree.id,
                c.id,
                {
                    "role": "context",
                    "content": f"legacy-turn-{i}",
                    "context_kind": "turn_context",
                    "context_source": "TurnStart",
                },
            )
            a = session.store.mount(
                session.tree.id,
                legacy_turn.id,
                {"role": "assistant", "content": f"a {i}", "task_context_id": task_a, "run_id": rid},
            )
            parent = a.id

        u_cur = session.store.mount(
            session.tree.id, parent, {"role": "user", "content": "latest q", "run_id": "r_cur"}
        )

        with model_read_scope(session.store, session.tree.id):
            fast = working_path(session.store, session.tree.id, u_cur.id)
            # Pruned working path must NOT cause latest_path_value to return the older "old-active" turn mount.
            latest_composer = latest_path_value(
                session.store,
                session.tree.id,
                u_cur.id,
                role="context",
                context_kind="composer_context",
            )
            assert latest_composer is not None
            assert latest_composer["content"] == "newer-inactive-139"

        with session.store._lease(session.tree.id) as store, store._lock, read_transaction(store._connection):
            root = working_root(store, readonly=True)
            full = path_nodes(store, u_cur.id, cached_root=root, clone_values=False)

        # Legacy TurnStart mounts from inactive turns must NOT attach to u1.
        assert project_model_messages(fast) == project_model_messages(full)
    finally:
        session.close()


@pytest.mark.asyncio
async def test_wait_baseline_propagates_cancellation_and_blocks_tool(tmp_path):
    tool_ran = False
    barrier_entered = asyncio.Event()

    async def model(arguments, context):
        return {
            "content": "",
            "tool_calls": [{"id": "c1", "name": "touch", "arguments": {}}],
        }

    async def touch(arguments, context):
        nonlocal tool_ran
        tool_ran = True
        return {"ok": True}

    async def hanging_baseline_ready():
        barrier_entered.set()
        await asyncio.Future()

    reg = PluginRegistry()
    reg.register_plugin(
        Plugin(name="Model", description="m", input_schema={"type": "object"}, handler=model, kind="model"),
        source="test:model",
    )
    reg.register_plugin(
        Plugin(name="touch", description="t", input_schema={"type": "object"}, handler=touch),
        source="test:touch",
    )
    session = AgentSession(
        tmp_path / "data",
        tmp_path / "ws",
        tmp_path / "plugins",
        registry=reg,
        load_plugins=False,
        model_plugin="Model",
        extra_direct_tool_names=("touch",),
        plugin_services={"workspace_baseline_ready": hanging_baseline_ready},
    )
    try:
        session.submit("run tool", run_id="r_cancel_barrier")
        # Wait until _continue_tools enters the baseline barrier (on worker loop)
        for _ in range(100):
            if barrier_entered.is_set():
                break
            await asyncio.sleep(0.01)
        assert barrier_entered.is_set()
        await session.cancel("user_cancelled")
        assert tool_ran is False
        assert session._run_read_scope is None
    finally:
        session.close()


@pytest.mark.asyncio
async def test_warm_bridge_checkpoint_uses_session_store_and_closes_on_error(tmp_path, monkeypatch):
    """Turn 2 bridge reuse must read checkpoints via session.store (not bridge.router) and close idle bridge on error."""
    from types import SimpleNamespace
    from cyrene.core.context import ContextStoreRouter
    from cyrene.workbench.core_adapter.bridge import WorkbenchChatResult, WorkbenchSessionBridge
    from cyrene.workbench.core_adapter.conversation_runtime import ConversationConfig, ConversationRuntime

    runtime = ConversationRuntime(db_path=str(tmp_path / "wb.sqlite"))
    store_router = ContextStoreRouter(tmp_path / "agent-state" / "context")
    tree = store_router.create_tree({"role": "system", "content": "root"}, tree_id="chat-warm")
    u1 = store_router.mount(tree.id, tree.root_id, {"role": "user", "content": "turn 1", "run_id": "r1"})
    store_router.mount(
        tree.id,
        u1.id,
        {"role": "assistant", "content": "ok", "run_id": "r1", "answer_complete": True},
    )
    opened = 0
    created_bridges = []
    checkpoint_routers = []
    real_checkpoint_with_router = runtime._checkpoint_with_router

    def spy_checkpoint_with_router(router, chat_id):
        checkpoint_routers.append((router, chat_id))
        return real_checkpoint_with_router(router, chat_id)

    class FakeSession:
        def __init__(self):
            self.store = store_router
            self._transitions = SimpleNamespace(
                closed=False,
                thread=SimpleNamespace(is_alive=lambda: True),
            )
            self._plugin_context_data = {}
            self._plugin_service_values = {}

        def has_pending_drain_work(self):
            return False

        async def drain(self):
            return None

        def snapshot(self, *, include_history=True):
            return {"status": "idle", "run_id": ""}

    class RealShapeBridge(WorkbenchSessionBridge):
        """Matches real WorkbenchSessionBridge: has session.store, intentionally has NO .router attribute."""

        def __init__(self, *, fail_rebind=False):
            self.session = FakeSession()
            self._reusable_across_turns = True
            self._on_idle_handoff = lambda: None
            self._fail_rebind = fail_rebind
            self.closed = False

        def _rebind_for_turn(self, cfg, loop, pub):
            if self._fail_rebind:
                raise RuntimeError("rebind boom")

        async def submit_result(self, text, *, run_id=None, metadata=None, publish=None, cancel_on_caller_cancel=True):
            return WorkbenchChatResult(
                run_id=str(run_id),
                status="completed",
                text="ok",
                node_id=f"n_{run_id}",
                usage={},
                latest_request_usage={},
                model="test-model",
                model_identity={},
                generation_duration_ms=0.0,
                output_tokens_per_second=None,
                activity_messages=[],
                snapshot={},
            )

        def close(self):
            self.closed = True

    def open_bridge(config, **kwargs):
        nonlocal opened
        opened += 1
        bridge = RealShapeBridge()
        created_bridges.append(bridge)
        return bridge

    monkeypatch.setattr(runtime, "_open_bridge", open_bridge)
    monkeypatch.setattr(runtime, "_checkpoint_with_router", spy_checkpoint_with_router)
    monkeypatch.setattr(runtime, "kick_commit_outbox", lambda chat_id: None)
    # Note: intentionally do NOT monkeypatch runtime.context_checkpoint so the idle-router path executes.

    config = ConversationConfig(
        session_id="chat-warm",
        workspace_dir=str(tmp_path / "ws"),
        db_path=str(tmp_path / "wb.sqlite"),
        keep_warm_for_commit=True,
    )
    try:
        res1 = await runtime.send(config, "turn 1", run_id="r1")
        assert res1.status == "completed"
        assert opened == 1

        # Turn 2 must reuse the idle bridge and query checkpoint via idle.bridge.session.store.
        res2 = await runtime.send(config, "turn 2", run_id="r2")
        assert res2.status == "completed"
        assert opened == 1
        assert checkpoint_routers == [(store_router, "chat-warm")]
        assert not created_bridges[0].closed

        # If rebinding fails after popping the idle bridge, the popped bridge must be closed (not leaked),
        # and the retry opens a fresh bridge cleanly.
        created_bridges[0]._fail_rebind = True
        res3 = await runtime.send(config, "turn 3", run_id="r3")
        assert res3.status == "completed"
        assert created_bridges[0].closed is True
        assert opened == 2
    finally:
        await runtime.shutdown()
        store_router.close()
