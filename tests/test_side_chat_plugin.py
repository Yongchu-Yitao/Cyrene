"""Tests for the pluginized branched side-chat feature."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from cyrene.core.context import ContextStoreRouter
from cyrene.core.hook import HookEvent, TURN_START
from cyrene.core.plugin import PluginActivationState, PluginRegistry, PluginSetupContext
from cyrene.plugins.application import PluginApplicationHost, resolve_plugin_registry
from cyrene.plugins.builtin.cyrene_side_chat import plugin_pack as side_chat_pack
from cyrene.plugins.builtin.cyrene_side_chat.context import setup_side_chat_context
from cyrene.plugins.builtin.cyrene_side_chat.routes import register_side_chat_routes
from cyrene.plugins.builtin.cyrene_side_chat.service import SideChatService
from cyrene.plugins.contributions import (
    WORKBENCH_SLASH_COMMAND,
    serialize_workbench_slash_command,
)
from cyrene.workbench.chat.chat_repository import (
    ChatRepository,
    list_side_chat_ids,
    read_side_chat_summaries,
)
from cyrene.workbench.chat.slash_commands import local_slash_command_catalog
from cyrene.workbench.core_adapter.context_branch import branch_context_tree
from cyrene.workbench.http.workbench.chat_routes.send_input import (
    SendInput,
    resolve_send_command,
)


def _fake_runtime(state_root: Path):
    return SimpleNamespace(
        _state_root=lambda: state_root,
        _active_lock=None,
        _active={},
        _close_idle_bridge_sync=lambda _chat_id: None,
        delete_context=lambda chat_id: _delete_tree(state_root, chat_id),
    )


def _delete_tree(state_root: Path, chat_id: str) -> None:
    router = ContextStoreRouter(state_root / "context")
    try:
        router.delete_tree(chat_id)
    finally:
        router.close()


def _seed_parent_tree(state_root: Path, chat_id: str) -> list[str]:
    router = ContextStoreRouter(state_root / "context")
    try:
        tree = router.create_tree({"role": "root", "session_id": chat_id}, tree_id=chat_id)
        u1 = router.mount(chat_id, tree.root_id, {"role": "user", "content": "First question"})
        a1 = router.mount(chat_id, u1.id, {"role": "assistant", "content": "First answer"})
        u2 = router.mount(chat_id, a1.id, {"role": "user", "content": "Second question"})
        a2 = router.mount(chat_id, u2.id, {"role": "assistant", "content": "Second answer"})
        return [u1.id, a1.id, u2.id, a2.id]
    finally:
        router.close()


def _make_side_chat_service(tmp_path: Path):
    db_path = str(tmp_path / "app.db")
    repo = ChatRepository(db_path)
    runtime = _fake_runtime(tmp_path)
    counter = {"n": 0}

    def create_chat(project_id: str, title: str, model: str, project_memory_snapshot=None):
        counter["n"] += 1
        return {
            "id": f"wbchat_side_{counter['n']}",
            "projectId": project_id,
            "title": title,
            "model": model,
            "status": "idle",
            "kind": "chat",
            "createdAt": f"2026-12-24T00:00:0{counter['n']}Z",
            "updatedAt": f"2026-12-24T00:00:0{counter['n']}Z",
            "messages": [],
            "projectMemorySnapshot": project_memory_snapshot,
        }

    service = SimpleNamespace(
        db_path=db_path,
        repository=repo,
        run_manager=SimpleNamespace(conversation_runtime=runtime),
        create_chat=create_chat,
        public_chat_full=lambda chat: dict(chat),
        public_chat_light=lambda chat: {
            k: v for k, v in chat.items() if k != "messages"
        },
        chat_soul_active=lambda chat: bool(chat.get("soulActive", True)),
        chat_workspace_active=lambda chat: bool(chat.get("workspaceActive", True)),
        chat_short_term_memory_active=lambda chat: bool(chat.get("shortTermMemoryActive", True)),
        chat_project_memory_active=lambda chat: bool(chat.get("projectMemoryActive", True)),
        terminate_chat_agents=AsyncMock(),
    )
    return repo, runtime, service, SideChatService(lambda: SimpleNamespace(service=service))


class _FakeHooks:
    def __init__(self) -> None:
        self._hooks: dict[str, SimpleNamespace] = {}
        self._plugins: dict[str, object] = {}

    def list(self):
        return list(self._hooks.values())

    def register(self, event, callback, *, plugin_id="", hook_id="", root_only=False, failure_policy="open"):
        self._plugins[plugin_id] = callback
        self._hooks[hook_id] = SimpleNamespace(
            id=hook_id,
            event=event,
            plugin_id=plugin_id,
            callback=callback,
            root_only=root_only,
            failure_policy=failure_policy,
        )

    def bind_plugin(self, plugin_id, callback, *, replace=True):
        self._plugins[plugin_id] = callback
        for hook in self._hooks.values():
            if hook.plugin_id == plugin_id:
                hook.callback = callback

    def unregister(self, hook_id):
        self._hooks.pop(hook_id, None)


def _setup_ctx(tmp_path: Path, tree_id: str, tree, hooks, side_service) -> PluginSetupContext:
    return PluginSetupContext(
        data_directory=tmp_path,
        plugin_directory=tmp_path / "plugins",
        workspace=tmp_path,
        tree=tree,
        tree_id=tree_id,
        root_id=tree_id,
        hooks=hooks,
        data={},
        services={"side_chat": side_service},
        agent_id="main",
    )


@pytest.mark.asyncio
async def test_side_chat_plugin_pack_registers_client_slash_command_and_disables_cleanly(tmp_path, monkeypatch):
    plugin_root = tmp_path / "plugins_seed"
    registry, should_load = resolve_plugin_registry(plugin_root)
    if should_load:
        registry.load_directory(plugin_root)
    packs = {pack.id: pack for pack in registry.list_packs()}
    assert "cyrene_side_chat" in packs

    contribs = [
        c.value for c in side_chat_pack.contributions if c.point == WORKBENCH_SLASH_COMMAND
    ]
    assert len(contribs) == 1
    serialized = serialize_workbench_slash_command(side_chat_pack, contribs[0])
    assert serialized["id"] == "side"
    assert serialized["execution"] == "client"
    assert serialized["client_action"] == "open_side_chat"
    assert serialized["source"] == "plugin_client"
    assert serialized["activation"] is None
    assert serialized["workflow"] is None

    # Enabled host exposes frontend module "side_chat" and omits redundant plugin:cyrene_side_chat.
    enabled_registry = PluginRegistry(include_core=False)
    enabled_registry.register_pack(side_chat_pack, source="builtin")
    enabled_app = FastAPI()
    enabled_router = APIRouter()
    enabled_host = PluginApplicationHost(
        app=enabled_app,
        registry=enabled_registry,
        bot=None,
        db_path=str(tmp_path / "enabled.db"),
        data_directory=tmp_path,
        plugin_directory=tmp_path / "plugins",
    )
    enabled_host.attach(enabled_router)
    enabled_app.include_router(enabled_router)
    await enabled_host.startup()
    assert "side_chat" in enabled_host.frontend_modules

    fake_composer_context = SimpleNamespace(
        catalog=lambda *, project_id=None: {
            "mcpServers": [],
            "skills": [],
            "pluginPacks": [
                {"id": "cyrene_side_chat", "name": "Side chat", "enabled": True},
            ],
        }
    )
    monkeypatch.setattr(
        "cyrene.core.plugin.application_plugin_scope",
        lambda: enabled_host,
    )
    monkeypatch.setattr(
        "cyrene.core.plugin.application_plugin_service",
        lambda name: fake_composer_context if name == "composer_context" else None,
    )
    commands = local_slash_command_catalog()
    command_ids = [item["id"] for item in commands]
    assert "side" in command_ids
    assert "plugin:cyrene_side_chat" not in command_ids
    await enabled_host.shutdown()

    # Disabled host hides frontend module, slash command, and side-chat routes.
    disabled_registry = PluginRegistry(
        include_core=False,
        activation=PluginActivationState(packs={"cyrene_side_chat": False}),
    )
    disabled_registry.register_pack(side_chat_pack, source="builtin")
    disabled_app = FastAPI()
    disabled_router = APIRouter()
    disabled_host = PluginApplicationHost(
        app=disabled_app,
        registry=disabled_registry,
        bot=None,
        db_path=str(tmp_path / "disabled.db"),
        data_directory=tmp_path,
        plugin_directory=tmp_path / "plugins",
    )
    disabled_host.attach(disabled_router)
    disabled_app.include_router(disabled_router)
    await disabled_host.startup()
    assert "side_chat" not in disabled_host.frontend_modules
    monkeypatch.setattr(
        "cyrene.core.plugin.application_plugin_scope",
        lambda: disabled_host,
    )
    disabled_commands = local_slash_command_catalog()
    assert "side" not in [item["id"] for item in disabled_commands]
    router_paths = {
        route.path for route in disabled_app.routes if hasattr(route, "path")
    }
    assert "/api/workbench/chats/{chat_id}/side-chats" not in router_paths
    await disabled_host.shutdown()


def test_create_and_list_side_chats_are_o1_and_publish_dedicated_event(tmp_path, monkeypatch):
    repo, runtime, service, side_service = _make_side_chat_service(tmp_path)
    repo.insert({
        "id": "parent_1",
        "projectId": "proj_1",
        "title": "Main",
        "model": "gpt-test",
        "status": "idle",
        "messages": [{"id": "m1", "role": "user", "content": "hi"}],
    })
    _seed_parent_tree(tmp_path, "parent_1")

    repo.read = Mock(side_effect=AssertionError("Full store read forbidden"))
    events: list[dict] = []

    async def capture_event(payload, session_id=""):
        events.append({"payload": payload, "session_id": session_id})

    monkeypatch.setattr(
        "cyrene.plugins.builtin.cyrene_side_chat.service.publish_event",
        capture_event,
    )

    router = APIRouter()
    register_side_chat_routes(router, side_service)
    app = FastAPI()
    app.include_router(router)

    with TestClient(app) as client:
        with_quote = client.post(
            "/api/workbench/chats/parent_1/side-chats",
            json={"quote": "First answer", "sourceMessageId": "m1", "anchorUserTurns": 1},
        )
        assert with_quote.status_code == 200
        created_q = with_quote.json()["sideChat"]
        assert created_q["kind"] == "side-chat"
        assert created_q["parentChatId"] == "parent_1"
        assert created_q["sourceQuote"] == "First answer"
        assert created_q["sourceMessageId"] == "m1"
        assert created_q["contextBranched"] is True

        without_quote = client.post(
            "/api/workbench/chats/parent_1/side-chats",
            json={"quote": ""},
        )
        assert without_quote.status_code == 200
        created_empty = without_quote.json()["sideChat"]
        assert created_empty["kind"] == "side-chat"
        assert created_empty["sourceQuote"] == ""
        assert created_empty["contextBranched"] is True

        listing = client.get("/api/workbench/chats/parent_1/side-chats")
        assert listing.status_code == 200
        listed_ids = [item["id"] for item in listing.json()["sideChats"]]
        assert listed_ids == [created_q["id"], created_empty["id"]]
        assert all("messages" not in item for item in listing.json()["sideChats"])

    repo.read.assert_not_called()
    assert len(events) == 2
    assert all(e["payload"]["type"] == "workbench_side_chat_changed" for e in events)
    assert all(e["payload"]["change"] == "created" for e in events)
    assert all(e["payload"]["type"] != "workbench_chat_changed" for e in events)


def test_branch_context_tree_respects_user_turn_cutoff_and_trims_incomplete_turns(tmp_path):
    runtime = _fake_runtime(tmp_path)
    _seed_parent_tree(tmp_path, "parent_ctx")

    # Add an incomplete trailing turn (user + assistant with pending tool_calls).
    router = ContextStoreRouter(tmp_path / "context")
    try:
        nodes = router.get_subtree("parent_ctx", router.get_tree("parent_ctx").root_id)
        leaf = nodes[-1]
        u3 = router.mount("parent_ctx", leaf.id, {"role": "user", "content": "In flight"})
        router.mount(
            "parent_ctx",
            u3.id,
            {"role": "assistant", "content": "Calling tool", "tool_calls": [{"id": "tc1"}]},
        )
    finally:
        router.close()

    # Branch capped at 1 completed user turn isolates against turn 2 and in-flight turn 3.
    res_one = branch_context_tree(runtime, "parent_ctx", "side_one", max_user_turns=1)
    assert res_one["branched"] is True
    res_full = branch_context_tree(runtime, "parent_ctx", "side_full")
    assert res_full["branched"] is True
    res_missing = branch_context_tree(runtime, "missing_parent", "side_missing")
    assert res_missing == {"branched": False, "reason": "no_source_tree"}

    router = ContextStoreRouter(tmp_path / "context")
    try:
        one_path = router.get_path("side_one", res_one["leaf_id"])
        one_contents = [n.value.get("content") for n in one_path if n.value.get("role") in {"user", "assistant"}]
        assert one_contents == ["First question", "First answer"]

        full_path = router.get_path("side_full", res_full["leaf_id"])
        full_contents = [n.value.get("content") for n in full_path if n.value.get("role") in {"user", "assistant"}]
        assert full_contents == ["First question", "First answer", "Second question", "Second answer"]
    finally:
        router.close()


@pytest.mark.asyncio
async def test_turn_start_hook_mounts_branch_context_once_and_skips_normal_chats(tmp_path):
    repo, _runtime, _service, side_service = _make_side_chat_service(tmp_path)
    repo.insert({"id": "normal_chat", "kind": "chat", "messages": []})
    repo.insert({
        "id": "parent_fb",
        "kind": "chat",
        "messages": [{"id": "pm1", "role": "user", "content": "Parent context line"}],
    })
    repo.insert({
        "id": "side_branched",
        "kind": "side-chat",
        "parentChatId": "parent_fb",
        "sourceQuote": "Quoted passage",
        "contextBranched": True,
        "messages": [],
    })
    repo.insert({
        "id": "side_fallback",
        "kind": "side-chat",
        "parentChatId": "parent_fb",
        "sourceQuote": "Fallback passage",
        "contextBranched": False,
        "messages": [],
    })

    # Normal chat does not keep the hook registered.
    normal_hooks = _FakeHooks()
    setup_side_chat_context(_setup_ctx(tmp_path, "normal_chat", None, normal_hooks, side_service))
    assert not [h for h in normal_hooks.list() if h.id == "cyrene-side-chat-branch-context"]

    now = datetime.now(timezone.utc)
    # Branched side chat mounts once on Turn 1, then returns {} on Turn 2+.
    router = ContextStoreRouter(tmp_path / "context")
    try:
        tree = router.create_tree({"role": "root"}, tree_id="side_branched")
        u1 = router.mount("side_branched", tree.root_id, {"role": "user", "content": "Q1"})
        hooks = _FakeHooks()
        setup_side_chat_context(_setup_ctx(tmp_path, "side_branched", router, hooks, side_service))
        hook_fn = [h for h in hooks.list() if h.id == "cyrene-side-chat-branch-context"][0].callback
        first = await hook_fn(HookEvent(TURN_START, "side_branched", now, payload={"user_node_id": u1.id}, is_root=True))
        assert first["context_kind"] == "side_chat_branch"
        assert "<selected_quote>" in first["context"]
        assert "Quoted passage" in first["context"]
        assert "<main_conversation>" not in first["context"]

        ctx_node = router.mount(
            "side_branched",
            u1.id,
            {"role": "context", "context_kind": "side_chat_branch", "content": first["context"]},
        )
        u2 = router.mount("side_branched", ctx_node.id, {"role": "user", "content": "Q2"})
        second = await hook_fn(HookEvent(TURN_START, "side_branched", now, payload={"user_node_id": u2.id}, is_root=True))
        assert second == {}

        # Unbranched fallback includes <main_conversation>.
        fb_tree = router.create_tree({"role": "root"}, tree_id="side_fallback")
        fb_u1 = router.mount("side_fallback", fb_tree.root_id, {"role": "user", "content": "Q1"})
        fb_hooks = _FakeHooks()
        setup_side_chat_context(_setup_ctx(tmp_path, "side_fallback", router, fb_hooks, side_service))
        fb_fn = [h for h in fb_hooks.list() if h.id == "cyrene-side-chat-branch-context"][0].callback
        fb_result = await fb_fn(HookEvent(TURN_START, "side_fallback", now, payload={"user_node_id": fb_u1.id}, is_root=True))
        assert "<main_conversation>" in fb_result["context"]
        assert "Parent context line" in fb_result["context"]
        assert "<selected_quote>" in fb_result["context"]
    finally:
        router.close()


@pytest.mark.asyncio
async def test_client_slash_command_is_rejected_in_normal_turn(monkeypatch):
    monkeypatch.setattr(
        "cyrene.workbench.chat.slash_commands.resolve_slash_command",
        AsyncMock(return_value={
            "id": "side",
            "execution": "client",
            "client_action": "open_side_chat",
            "source": "plugin_client",
        }),
    )
    resolved, error = await resolve_send_command(
        SendInput("/side question", "/side question", "side", [], []),
        {"projectId": "proj_1"},
        False,
        "en",
    )
    assert resolved is None
    assert error is not None
    assert error.status_code == 400
    assert b"client_command_unsupported_in_turn" in error.body


@pytest.mark.asyncio
async def test_parent_deletion_cascades_side_chats_and_trees(tmp_path, monkeypatch):
    repo, runtime, service, side_service = _make_side_chat_service(tmp_path)
    repo.insert({"id": "parent_del", "projectId": "p1", "title": "P", "messages": []})
    _seed_parent_tree(tmp_path, "parent_del")
    created = side_service.create("parent_del", quote="q1")
    assert created is not None
    child_id = created[0]["id"]
    assert list_side_chat_ids(service.db_path, "parent_del") == [child_id]
    assert len(read_side_chat_summaries(service.db_path, "parent_del")) == 1

    events: list[dict] = []

    async def capture_event(payload, session_id=""):
        events.append({"payload": payload, "session_id": session_id})

    monkeypatch.setattr(
        "cyrene.plugins.builtin.cyrene_side_chat.service.publish_event",
        capture_event,
    )
    await side_service.on_conversation_deleted("parent_del")

    assert list_side_chat_ids(service.db_path, "parent_del") == []
    assert repo.get(child_id) is None
    service.terminate_chat_agents.assert_awaited_once_with({child_id})
    router = ContextStoreRouter(tmp_path / "context")
    try:
        with pytest.raises(Exception):
            router.get_tree(child_id)
    finally:
        router.close()
    assert any(
        e["payload"]["type"] == "workbench_side_chat_changed"
        and e["payload"]["change"] == "parent_deleted"
        and e["payload"]["parent_chat_id"] == "parent_del"
        for e in events
    )


@pytest.mark.asyncio
async def test_publish_chat_changed_routes_side_chats_away_from_main_list(monkeypatch):
    from cyrene.workbench.chat.chat_events import publish_chat_changed

    events: list[dict] = []

    async def capture(payload, session_id=""):
        events.append({"payload": payload, "session_id": session_id})

    monkeypatch.setattr("cyrene.workbench.chat.chat_events.publish_event", capture)

    await publish_chat_changed(
        "side_1",
        "proj_1",
        "running",
        chatSummary={"id": "side_1", "kind": "side-chat", "parentChatId": "parent_1"},
    )
    await publish_chat_changed(
        "side_2",
        "proj_1",
        "renamed",
        chat_kind="side-chat",
        parent_chat_id="parent_1",
    )
    await publish_chat_changed(
        "main_1",
        "proj_1",
        "running",
        chatSummary={"id": "main_1", "kind": "chat"},
    )

    assert events[0]["payload"]["type"] == "workbench_side_chat_changed"
    assert events[0]["payload"]["parent_chat_id"] == "parent_1"
    assert events[0]["payload"]["side_chat_id"] == "side_1"
    assert events[0]["session_id"] == "parent_1"
    assert events[1]["payload"]["type"] == "workbench_side_chat_changed"
    assert events[1]["payload"]["change"] == "renamed"
    assert events[1]["payload"]["side_chat_id"] == "side_2"
    assert events[2]["payload"]["type"] == "workbench_chat_changed"
    assert events[2]["payload"]["chat_id"] == "main_1"


def test_branch_context_tree_preserves_boost_history_with_timestamp_anchor(tmp_path):
    from datetime import timedelta
    from cyrene.core.context.paths import select_context_leaf

    runtime = _fake_runtime(tmp_path)
    t0 = datetime(2026, 12, 12, 5, 0, 0, tzinfo=timezone.utc)
    clock_state = {"i": 0}

    def tick():
        clock_state["i"] += 1
        return t0 + timedelta(seconds=clock_state["i"])

    router = ContextStoreRouter(tmp_path / "context", clock=tick)
    try:
        tree = router.create_tree({"role": "system", "content": ""}, tree_id="boost_parent")
        u1 = router.mount("boost_parent", tree.root_id, {"role": "user", "content": "Build snake", "run_id": "r1"})
        u_task = router.mount("boost_parent", u1.id, {"role": "user", "content": "[Task status update]", "run_id": "r1"})
        a_tc = router.mount("boost_parent", u_task.id, {"role": "assistant", "content": "", "tool_calls": [{"id": "t1"}], "run_id": "r1"})
        tr = router.mount("boost_parent", a_tc.id, {"role": "tool_results", "content": "ok", "run_id": "r1"})
        final_a = router.mount("boost_parent", tr.id, {"role": "assistant", "content": "Done!", "run_id": "r1"})
        router.commit_state("boost_parent", final_a.id, "r1")

        # Add a newer turn strictly after the anchor timestamp.
        u_later = router.mount("boost_parent", final_a.id, {"role": "user", "content": "Future turn", "run_id": "r2"})
        # Backdate only? Our tick() already advances past t0+30? Let's use u_later.created_at directly for boundary check.
        before_later = (u_later.created_at - timedelta(microseconds=500)).isoformat()
        after_later = (u_later.created_at + timedelta(seconds=1)).isoformat()
        a_later = router.mount("boost_parent", u_later.id, {"role": "assistant", "content": "Future reply", "run_id": "r2"})
        router.commit_state("boost_parent", a_later.id, "r2")
    finally:
        router.close()

    # Anchor before u_later keeps 100% of completed Boost run r1 and excludes r2.
    res_before = branch_context_tree(runtime, "boost_parent", "side_at_r1", anchor_created_at=before_later)
    assert res_before["branched"] is True
    # Anchor after a_later keeps 100% of both r1 and r2 and commits leaf immediately.
    res_after = branch_context_tree(runtime, "boost_parent", "side_at_r2", anchor_created_at=after_later)
    assert res_after["branched"] is True

    router = ContextStoreRouter(tmp_path / "context")
    try:
        before_nodes = router.get_subtree("side_at_r1", router.get_tree("side_at_r1").root_id)
        before_committed = router.committed_state("side_at_r1")
        assert before_committed == (final_a.id, "r1")
        assert select_context_leaf(before_nodes, before_committed[0]).id == final_a.id
        before_contents = [n.value.get("content") for n in router.get_path("side_at_r1", final_a.id) if n.value.get("role") in {"user", "assistant"}]
        assert "Future turn" not in before_contents
        assert "Done!" in before_contents

        after_nodes = router.get_subtree("side_at_r2", router.get_tree("side_at_r2").root_id)
        after_committed = router.committed_state("side_at_r2")
        assert after_committed == (a_later.id, "r2")
        assert select_context_leaf(after_nodes, after_committed[0]).id == a_later.id
    finally:
        router.close()
