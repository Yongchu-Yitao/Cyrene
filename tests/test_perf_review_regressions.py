"""Regression tests covering concurrency, projection, and lifecycle edge cases from performance review."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import subprocess
import threading
from types import SimpleNamespace

import pytest

from cyrene.agents.process_manager import AcpProcessManager
from cyrene.core.context.errors import ContextError
from cyrene.core.context.router import ContextStoreRouter, ContextTreeStore, release_tree
from cyrene.core.hook import with_hook_prefilter
from cyrene.core.plugin import Plugin, PluginRegistry
from cyrene.core.session import AgentSession
from cyrene.platform import settings_store
from cyrene.plugins.builtin.cyrene_boost.service import BoostGroupService
from cyrene.plugins.builtin.cyrene_duplex import _build_recall_registry
from cyrene.plugins.builtin.cyrene_duplex.workbench_host import search_assistant_context_read_only
from cyrene.workbench.core_adapter.conversation_runtime import ConversationRuntime
from cyrene.workbench.workspaces.git_worktree_changes import (
    capture_git_worktree_baseline,
    finalize_git_worktree_snapshots,
)


def _make_minimal_session(
    tmp_path,
    *,
    store: ContextStoreRouter | None = None,
    plugin_context_data: dict | None = None,
) -> AgentSession:
    async def model(arguments, context):
        return {"content": "ok", "tool_calls": []}

    reg = PluginRegistry()
    reg.register_plugin(
        Plugin(name="Model", description="m", input_schema={"type": "object"}, handler=model, kind="model"),
        source="test:model",
    )
    return AgentSession(
        tmp_path / "data",
        tmp_path / "ws",
        tmp_path / "plugins",
        registry=reg,
        load_plugins=False,
        model_plugin="Model",
        resume_on_restore=False,
        store=store,
        plugin_context_data=plugin_context_data,
    )


def test_concurrent_same_id_create_tree_preserves_winner_database(tmp_path, monkeypatch):
    with ContextStoreRouter(tmp_path) as router:
        original_create = ContextTreeStore.create
        entered_create = threading.Event()
        allow_finish = threading.Event()

        def controlled_create(*args, **kwargs):
            entered_create.set()
            allow_finish.wait(timeout=3)
            return original_create(*args, **kwargs)

        monkeypatch.setattr(ContextTreeStore, "create", staticmethod(controlled_create))

        results: list[tuple[str, str]] = []

        def worker(idx: int) -> tuple[str, str]:
            if idx == 1:
                assert entered_create.wait(timeout=3)
                # Let the winner finish shortly after the contender blocks on the same tree_id.
                threading.Timer(0.03, allow_finish.set).start()
            try:
                tree = router.create_tree({}, tree_id="shared-tree")
                return ("ok", tree.id)
            except ContextError as exc:
                return ("err", str(exc))

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, [0, 1]))

        oks = [val for kind, val in results if kind == "ok"]
        errs = [val for kind, val in results if kind == "err"]
        assert oks == ["shared-tree"], results
        assert len(errs) == 1 and "already exists" in errs[0], results
        assert router.tree_database_path("shared-tree").is_file()
        assert router.get_tree("shared-tree").id == "shared-tree"


def test_cross_router_same_id_create_tree_never_deletes_winner_database(tmp_path, monkeypatch):
    with ContextStoreRouter(tmp_path) as r1, ContextStoreRouter(tmp_path) as r2:
        original_create = ContextTreeStore.create
        winner_created = threading.Event()

        def ordered_create(database, *args, **kwargs):
            store = original_create(database, *args, **kwargs)
            winner_created.set()
            return store

        monkeypatch.setattr(ContextTreeStore, "create", staticmethod(ordered_create))

        # r1 creates the tree; r2 races on the same directory for the same tree_id.
        t = r1.create_tree({}, tree_id="cross-tree")
        assert t.id == "cross-tree"
        assert winner_created.is_set()
        with pytest.raises(ContextError):
            r2.create_tree({}, tree_id="cross-tree")
        assert r1.tree_database_path("cross-tree").is_file()
        assert r1.get_tree("cross-tree").id == "cross-tree"


@pytest.mark.asyncio
async def test_shared_router_release_tree_rebinds_plugin_active_for_cached_store(tmp_path):
    calls: list[str] = []

    async def old_handler(event):
        return None

    async def new_handler(event):
        calls.append(str(event.node_id))

    with ContextStoreRouter(tmp_path) as router:
        tree = router.create_tree({})
        router.hooks_for(tree.id).register(
            "ContextChange",
            with_hook_prefilter(old_handler, lambda _e: False),
            plugin_id="p",
            hook_id="h",
        )
        release_tree(router, tree.id)
        # Store remains cached in router._cache after release_tree.
        assert tree.id in router._cache

        hooks = router.hooks_for(tree.id)
        hooks.bind_plugin("p", with_hook_prefilter(new_handler, lambda _e: True), replace=True)
        node = router.mount(tree.id, tree.root_id, {"role": "user", "content": "hello"})
        await hooks.drain()
        assert node.id in calls


@pytest.mark.asyncio
async def test_boost_partial_concurrent_launch_persists_succeeded_worker(tmp_path, monkeypatch):
    chats = {
        "owner": {
            "id": "owner",
            "kind": "chat",
            "projectId": "p",
            "workspaceOverride": str(tmp_path),
        }
    }

    class FakeSM:
        def __init__(self):
            self.chats = chats
            self.count = 0
            self.host = SimpleNamespace(
                chat=lambda sid: dict(self.chats[sid]) if sid in self.chats else None,
                chat_metadata=lambda sid: dict(self.chats[sid]) if sid in self.chats else None,
                version=lambda c: f"v:{c.get('id')}",
                port=lambda: SimpleNamespace(
                    dispatch_agent_message=lambda *a, **kw: None,
                    service=SimpleNamespace(projects={}),
                ),
            )

        async def command(self, owner, operation, args, effect, workspace):
            if operation == "session_create":
                if args.get("boost_task_key") == "b":
                    await asyncio.sleep(0.01)
                    raise ValueError("b failed")
                self.count += 1
                sid = f"worker_{self.count}_{args.get('boost_task_key')}"
                self.chats[sid] = {
                    "id": sid,
                    "kind": "assistant-task",
                    "assistantOwnerSessionId": owner,
                    "title": args["title"],
                    "boostGroupId": args.get("boost_group_id", ""),
                    "boostTaskKey": args.get("boost_task_key", ""),
                    "workspaceOverride": args.get("workspace_path", workspace),
                }
                return {"session_id": sid, "status": "running"}
            return {"ok": True}

    monkeypatch.setattr(
        settings_store,
        "get",
        lambda key, default=None: 2 if key == "boost_max_concurrency" else default,
    )
    sm = FakeSM()
    service = BoostGroupService(tmp_path / "boost", lambda: sm)
    with pytest.raises(ValueError, match="b failed"):
        await service.dispatch(
            "owner",
            {
                "title": "tasks",
                "concurrency": 2,
                "tasks": [
                    {"key": "a", "name": "a", "role": "general", "goal": "do a"},
                    {"key": "b", "name": "b", "role": "general", "goal": "do b"},
                ],
            },
            effect="e",
            workspace=str(tmp_path),
        )
    worker_sids = [k for k in sm.chats if k != "owner"]
    assert len(worker_sids) == 1
    found = service.store.find_task_by_session(worker_sids[0])
    assert found is not None
    assert found["task_key"] == "a"
    task_b = service.store.get_task(found["group_id"], "b")
    assert task_b is not None and task_b["status"] == "failed"


@pytest.mark.asyncio
async def test_acp_process_manager_contended_lock_eviction_preserves_exclusive_lease():
    class StubTransport:
        def __init__(self, *args, **kwargs):
            self.is_closed = False

        async def start(self):
            return None

        async def close(self):
            self.is_closed = True

    manager = AcpProcessManager(transport_factory=StubTransport)

    async def lease():
        return await manager.acquire_transport({"installation_id": "a", "command": "acp"}, validated=True)

    _first, release_a = await lease()
    pending_b = asyncio.create_task(lease())
    await asyncio.sleep(0)
    await release_a(force_close=True)
    second, release_b = await pending_b

    pending_c = asyncio.create_task(lease())
    await asyncio.sleep(0)
    concurrent = pending_c.done()
    await release_b()
    third, release_c = await pending_c
    await release_c(force_close=True)

    assert not concurrent, ("same transport leased concurrently", second is third)
    assert manager._locks == {}
    assert manager._lock_refs == {}


@pytest.mark.asyncio
async def test_inline_model_start_respects_projection_overrides_and_reference_dedup(tmp_path):
    # 1. context_projection.sources=[] must exclude ModelStart mounts even on inline path.
    s_filtered = _make_minimal_session(
        tmp_path / "filtered",
        plugin_context_data={"context_projection": {"sources": []}},
    )
    try:
        async def contribute_excluded(_event):
            return {"context": "FILTER_ME", "context_source": "excluded"}

        s_filtered.hooks.register("ModelStart", contribute_excluded, plugin_id="custom", hook_id="custom")
        trigger = s_filtered.store.mount(
            s_filtered.tree.id, s_filtered._leaf_id, {"role": "user", "content": "hello", "run_id": "r1"}
        )
        s_filtered._leaf_id = trigger.id
        leaf, prepared, _ = await s_filtered._prepare_advance_input(trigger, "r1")
        assert "FILTER_ME" not in str(s_filtered._messages(leaf.id))
        assert "FILTER_ME" not in str(prepared.messages)
    finally:
        s_filtered.close()

    # 2. Non-append-only reference mounts must replace historical snapshots of the same kind.
    s_ref = _make_minimal_session(tmp_path / "ref_dedup")
    try:
        u1 = s_ref.store.mount(s_ref.tree.id, s_ref._leaf_id, {"role": "user", "content": "t1", "run_id": "r1"})
        old_ref = s_ref.store.mount(
            s_ref.tree.id,
            u1.id,
            {
                "role": "context",
                "content": "OLD_SNAPSHOT_V1",
                "context_kind": "custom_replaceable_ref",
                "context_source": "ModelStart",
                "context_lifecycle": "reference",
                "run_id": "r1",
            },
        )
        a1 = s_ref.store.mount(
            s_ref.tree.id, old_ref.id, {"role": "assistant", "content": "ack", "run_id": "r1"}
        )
        u2 = s_ref.store.mount(s_ref.tree.id, a1.id, {"role": "user", "content": "t2", "run_id": "r2"})
        s_ref._leaf_id = u2.id

        async def contribute_ref(_event):
            return {
                "context": "NEW_SNAPSHOT_V2",
                "context_kind": "custom_replaceable_ref",
                "context_lifecycle": "reference",
            }

        s_ref.hooks.register("ModelStart", contribute_ref, plugin_id="refp", hook_id="refh")
        leaf2, prepared2, _ = await s_ref._prepare_advance_input(u2, "r2")
        assert prepared2.messages == s_ref._messages(leaf2.id)
        assert "OLD_SNAPSHOT_V1" not in str(prepared2.messages)
        assert "NEW_SNAPSHOT_V2" in str(prepared2.messages)
    finally:
        s_ref.close()


@pytest.mark.asyncio
async def test_duplex_recall_context_resolves_conversation_runtime_state_root(tmp_path):
    rt = ConversationRuntime(str(tmp_path / "db.sqlite3"))
    root = rt.state_root
    root.mkdir(parents=True, exist_ok=True)
    router = ContextStoreRouter(root / "context")
    session = _make_minimal_session(tmp_path, store=router)
    try:
        active = session.task_contexts.ensure("task")
        await session.task_contexts.execute(
            "append_context",
            {"context_id": active, "content": "check-needle"},
            "test",
        )
        sid = session.tree.id
        direct = search_assistant_context_read_only(lambda: rt.state_root, sid, "check-needle")
        assert direct["contexts"], direct

        registry = _build_recall_registry(
            None,
            lambda: SimpleNamespace(run_manager=SimpleNamespace(conversation_runtime=rt)),
            lambda: None,
        )
        result = await registry.execute("recall_context", "check-needle", session_id=sid)
        assert result.data["contexts"], result
    finally:
        session.close()
        router.close()


def test_git_worktree_snapshots_capture_committed_rename_old_and_new_paths(tmp_path):
    def git(*args: str) -> None:
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=test",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "diff.renames=true",
                *args,
            ],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init")
    (tmp_path / "old.txt").write_text("renamed-content", encoding="utf-8")
    git("add", "old.txt")
    git("commit", "-m", "base")

    baseline = capture_git_worktree_baseline(tmp_path)
    assert baseline is not None

    git("mv", "old.txt", "new.txt")
    git("commit", "-m", "renamed")

    before, after = finalize_git_worktree_snapshots(baseline)
    assert "old.txt" in before.files
    assert "old.txt" not in after.files
    assert "new.txt" in after.files
    assert "new.txt" not in before.files
