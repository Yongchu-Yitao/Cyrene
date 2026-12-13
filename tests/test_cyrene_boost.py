"""Tests for Cyrene Boost: DAG scheduler, concurrency cap, command group routing, guard, and per-turn effort."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
import pytest

from cyrene.core.plugin import Plugin, PluginPack, PluginRegistry, PluginUnavailableError
from cyrene.core.plugin.tool_scope import PluginToolScope, ScopedPluginRegistry
from cyrene.platform import settings_store
from cyrene.plugins.builtin.cyrene_boost import (
    BOOST_COMMANDER_TOOL_NAMES,
    BOOST_WORKER_TOOL_NAMES,
    plugin_pack as boost_plugin_pack,
)
from cyrene.plugins.builtin.cyrene_boost.guard import review_worker_tool
from cyrene.plugins.builtin.cyrene_boost.service import BoostGroupService


class _FakeSM:
    """Minimal in-memory fake for SessionManagementService + WorkbenchHost."""

    def __init__(self, chats: dict[str, dict], workspace: str):
        self.chats = chats
        self.workspace = workspace
        self.commands: list[tuple] = []
        self.owner_wakeups: list[dict] = []
        self.answers: list[dict] = []

        async def dispatch_agent_message(owner, message, **kwargs):
            self.owner_wakeups.append({"owner": owner, "message": message, **kwargs})

        async def answer(target, body):
            self.answers.append({"target": target, "body": body})
            return {"ok": True}

        self._port = SimpleNamespace(
            dispatch_agent_message=dispatch_agent_message,
            answer=answer,
            service=SimpleNamespace(projects={}),
        )
        self.host = SimpleNamespace(
            chat=lambda sid: deepcopy(self.chats.get(sid)),
            chat_metadata=lambda sid: deepcopy(self.chats.get(sid)),
            version=lambda c: f"v:{c.get('id')}",
            port=lambda: self._port,
        )

    async def command(self, owner, operation, args, effect, workspace):
        self.commands.append((owner, operation, deepcopy(args), effect, workspace))
        if operation == "session_create":
            sid = f"managed_{len(self.commands)}_{args.get('boost_task_key', 't')}"
            self.chats[sid] = {
                "id": sid,
                "kind": "assistant-task",
                "assistantOwnerSessionId": owner,
                "title": args["title"],
                "permissionMode": args.get("permission_mode", "auto"),
                "reasoningEffort": args.get("reasoning_effort", ""),
                "boostGroupId": args.get("boost_group_id", ""),
                "boostTaskKey": args.get("boost_task_key", ""),
                "workspaceOverride": args.get("workspace_path", workspace),
            }
            return {"session_id": sid, "status": "queued"}
        if operation == "session_send_message":
            return {"session_id": args["session_id"], "status": "delivered"}
        if operation == "session_stop":
            return {"session_id": args["session_id"], "status": "stopped"}
        return {"ok": True}

    async def blocks(self, owner, args):
        return {"session_id": args["session_id"], "status": "completed", "content": "latest result"}


@pytest.mark.asyncio
async def test_dispatch_concurrency_clamped_by_user_setting_and_dag_progression(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_store, "get", lambda key, default=None: 2 if key == "boost_max_concurrency" else default)
    owner_chat = {
        "id": "chat_proj_1",
        "kind": "chat",
        "projectId": "proj_1",
        "permissionMode": "default",
        "reasoningEffort": "medium",
        "workspaceOverride": str(tmp_path),
    }
    sm = _FakeSM({"chat_proj_1": owner_chat}, str(tmp_path))
    svc = BoostGroupService(tmp_path / "boost", lambda: sm)

    # Agent requests concurrency=5, user setting caps at 2
    res = await svc.dispatch(
        "chat_proj_1",
        {
            "title": "统计页",
            "contract": "{ empty_state, series }",
            "concurrency": 5,
            "self_work": {"key": "api", "name": "数据接口", "role": "api", "files": ["src/api/stats.py"]},
            "tasks": [
                {"key": "ui", "name": "版面 UI", "role": "ui", "goal": "做桌面和手机版面", "files": ["src/ui/Stats.jsx"]},
                {"key": "metrics", "name": "指标口径", "role": "metrics", "goal": "核对指标", "files": ["docs/metrics.md"]},
                {"key": "docs", "name": "文档", "role": "general", "goal": "写说明", "files": ["docs/readme.md"]},
                {"key": "verify", "name": "联调验证", "role": "verify", "goal": "跑双端回归", "depends_on": ["ui", "metrics"]},
            ],
        },
        effect="call_1",
        workspace=str(tmp_path),
    )

    assert res["effective_concurrency"] == 2
    assert res["user_max_concurrency"] == 2
    # Only 2 non-self-work tasks start immediately; docs is queued; verify waits on deps
    assert res["started_tasks"] == ["ui", "metrics"]
    snap = svc.store.get_group_snapshot(res["group_id"])
    by_key = {t["task_key"]: t for t in snap["tasks"]}
    assert by_key["api"]["is_self_work"] is True
    assert by_key["ui"]["status"] == "running"
    assert by_key["metrics"]["status"] == "running"
    assert by_key["docs"]["status"] == "queued"
    assert by_key["verify"]["status"] == "waiting_deps"
    # Project chat child tasks inherit permissionMode="default" and highest effort
    ui_chat = sm.chats[by_key["ui"]["session_id"]]
    assert ui_chat["permissionMode"] == "default"
    assert ui_chat["reasoningEffort"] == "high"
    # Commander kickoff dispatch turn recorded in command group
    assert any(m["msg_kind"] == "dispatch" and m["sender_kind"] == "commander" for m in snap["messages"])

    # Idempotent replay returns exact same result without creating extra sessions
    cmd_count_before = len(sm.commands)
    replay = await svc.dispatch(
        "chat_proj_1",
        {
            "title": "统计页",
            "contract": "{ empty_state, series }",
            "concurrency": 5,
            "self_work": {"key": "api", "name": "数据接口", "role": "api", "files": ["src/api/stats.py"]},
            "tasks": [
                {"key": "ui", "name": "版面 UI", "role": "ui", "goal": "做桌面和手机版面", "files": ["src/ui/Stats.jsx"]},
                {"key": "metrics", "name": "指标口径", "role": "metrics", "goal": "核对指标", "files": ["docs/metrics.md"]},
                {"key": "docs", "name": "文档", "role": "general", "goal": "写说明", "files": ["docs/readme.md"]},
                {"key": "verify", "name": "联调验证", "role": "verify", "goal": "跑双端回归", "depends_on": ["ui", "metrics"]},
            ],
        },
        effect="call_1",
        workspace=str(tmp_path),
    )
    assert replay["group_id"] == res["group_id"]
    assert len(sm.commands) == cmd_count_before

    # Complete ui -> docs starts (fills freed concurrency slot); commander not woken yet
    handled = await svc.handle_task_event(
        "chat_proj_1",
        by_key["ui"]["session_id"],
        {"status": "completed", "node_id": "n1", "final_reply": "Delivered previews/desktop.png and previews/mobile_390.png"},
        sm.chats[by_key["ui"]["session_id"]],
    )
    assert handled is True
    assert len(sm.owner_wakeups) == 0
    snap = svc.store.get_group_snapshot(res["group_id"])
    by_key = {t["task_key"]: t for t in snap["tasks"]}
    assert by_key["ui"]["preview"]["latest"] == "v1"
    assert by_key["docs"]["status"] == "running"
    assert by_key["verify"]["status"] == "waiting_deps"

    # Complete metrics -> verify becomes ready and starts (slot freed)
    await svc.handle_task_event(
        "chat_proj_1",
        by_key["metrics"]["session_id"],
        {"status": "completed", "node_id": "n2", "final_reply": "Metrics confirmed."},
        sm.chats[by_key["metrics"]["session_id"]],
    )
    snap = svc.store.get_group_snapshot(res["group_id"])
    by_key = {t["task_key"]: t for t in snap["tasks"]}
    assert by_key["verify"]["status"] == "running"
    assert any(m["msg_kind"] == "handoff" and "verify" in m["target_keys"] for m in snap["messages"])
    assert len(sm.owner_wakeups) == 0

    # Complete docs & verify -> group converges and wakes commander once!
    await svc.handle_task_event("chat_proj_1", by_key["docs"]["session_id"], {"status": "completed", "node_id": "n3", "final_reply": "Docs done"}, sm.chats[by_key["docs"]["session_id"]])
    assert len(sm.owner_wakeups) == 0
    await svc.handle_task_event("chat_proj_1", by_key["verify"]["session_id"], {"status": "completed", "node_id": "n4", "final_reply": "All E2E green"}, sm.chats[by_key["verify"]["session_id"]])
    assert len(sm.owner_wakeups) == 1
    assert "ready for review" in sm.owner_wakeups[0]["message"]


@pytest.mark.asyncio
async def test_personal_assistant_forbids_self_work_and_uses_auto_permission(tmp_path):
    pa_chat = {"id": "assistant_main", "kind": "personal-assistant", "projectId": "pa", "workspaceOverride": str(tmp_path)}
    sm = _FakeSM({"assistant_main": pa_chat}, str(tmp_path))
    svc = BoostGroupService(tmp_path / "boost", lambda: sm)

    with pytest.raises(ValueError, match="self_work"):
        await svc.dispatch(
            "assistant_main",
            {"title": "T", "self_work": {"name": "API"}, "tasks": [{"name": "UI", "goal": "UI"}]},
            effect="e1",
            workspace=str(tmp_path),
        )

    res = await svc.dispatch(
        "assistant_main",
        {"title": "统计页", "tasks": [{"key": "api", "name": "数据接口", "goal": "接口"}]},
        effect="e2",
        workspace=str(tmp_path),
    )
    snap = svc.store.get_group_snapshot(res["group_id"])
    api_sid = snap["tasks"][0]["session_id"]
    assert sm.chats[api_sid]["permissionMode"] == "auto"


@pytest.mark.asyncio
async def test_boost_ask_routing_user_mentions_constraints_and_partial_retry(tmp_path):
    owner_chat = {"id": "chat_1", "kind": "chat", "projectId": "p1", "workspaceOverride": str(tmp_path)}
    sm = _FakeSM({"chat_1": owner_chat}, str(tmp_path))
    svc = BoostGroupService(tmp_path / "boost", lambda: sm)

    res = await svc.dispatch(
        "chat_1",
        {
            "title": "统计页",
            "self_work": {"key": "api", "name": "数据接口", "role": "api"},
            "tasks": [
                {"key": "ui", "name": "版面 UI", "role": "ui", "goal": "页面"},
                {"key": "verify", "name": "联调验证", "role": "verify", "goal": "验证"},
            ],
        },
        effect="e1",
        workspace=str(tmp_path),
    )
    gid = res["group_id"]
    snap = svc.store.get_group_snapshot(gid)
    by_key = {t["task_key"]: t for t in snap["tasks"]}

    # 1. Worker asks self_work track ('api') -> routes to commander!
    ask_res = await svc.ask(by_key["ui"]["session_id"], "api", "空列表会返回哪些字段？", effect="ask1")
    assert ask_res["routed_to"] == "commander"
    assert len(sm.owner_wakeups) == 1

    # 2. User targets @版面 UI -> only wakes ui session, NOT commander!
    wake_before = len(sm.owner_wakeups)
    umsg = await svc.user_message(gid, "@版面 UI 手机上把趋势图放第一屏", client_request_id="req_u1")
    assert "版面 UI" in umsg["message"]["receipt_text"]
    assert len(sm.owner_wakeups) == wake_before
    assert any(op == "session_send_message" and a["session_id"] == by_key["ui"]["session_id"] for _, op, a, _, _ in sm.commands)

    # 3. User posts @全体 constraint -> updates pinned constraint & wakes running tasks
    await svc.user_message(gid, "@全体 日期统一按本地时区", client_request_id="req_all1")
    snap = svc.store.get_group_snapshot(gid)
    assert snap["active_constraint"]["text"] == "日期统一按本地时区"
    assert snap["active_constraint"]["version"] == 1

    # 4. Complete ui, fail verify -> partial retry keeps ui completed!
    await svc.handle_task_event("chat_1", by_key["ui"]["session_id"], {"status": "completed", "node_id": "n_ui", "final_reply": "UI done"}, sm.chats[by_key["ui"]["session_id"]])
    await svc.handle_task_event("chat_1", by_key["verify"]["session_id"], {"status": "failed", "node_id": "n_v", "error": "timeout"}, sm.chats[by_key["verify"]["session_id"]])
    snap = svc.store.get_group_snapshot(gid)
    assert {t["task_key"]: t["status"] for t in snap["tasks"]}["verify"] == "failed"

    retry_res = await svc.control("chat_1", {"group_id": gid, "action": "retry", "task_key": "verify"}, effect="retry1", workspace=str(tmp_path))
    assert retry_res["retry_count"] == 1
    assert "verify" in retry_res["started_tasks"]
    snap = svc.store.get_group_snapshot(gid)
    statuses = {t["task_key"]: t["status"] for t in snap["tasks"]}
    assert statuses["ui"] == "completed"
    assert statuses["verify"] == "running"

    # 5. Stop group cancels running & marks group cancelled
    stop_res = await svc.control("chat_1", {"group_id": gid, "action": "stop_group"}, effect="stop1", workspace=str(tmp_path))
    assert stop_res["status"] == "cancelled"
    assert svc.store.get_group(gid)["status"] == "cancelled"


def test_file_ownership_soft_guard(tmp_path):
    group = {
        "tasks": [
            {"task_key": "api", "name": "数据接口", "files": ["src/api/"]},
            {"task_key": "ui", "name": "版面 UI", "files": ["src/ui/Stats.jsx"]},
        ]
    }
    ui_task = group["tasks"][1]
    assert review_worker_tool(group, ui_task, "Write", {"file_path": "src/ui/Stats.jsx"}, tmp_path)["decision"] == "allow"
    assert review_worker_tool(group, ui_task, "Write", {"file_path": ".cyrene/scratch/preview.html"}, tmp_path)["decision"] == "allow"
    blocked = review_worker_tool(group, ui_task, "Edit", {"file_path": "src/api/stats.py"}, tmp_path)
    assert blocked["decision"] == "block"
    assert "boost_ask" in blocked["reason"]
    assert review_worker_tool(group, ui_task, "Read", {"file_path": "src/api/stats.py"}, tmp_path)["decision"] == "allow"


def test_tool_scope_isolates_boost_tools_and_blocks_subagents():
    reg = PluginRegistry()
    reg.register_pack(boost_plugin_pack, source="builtin")
    sub_pack = PluginPack(
        id="cyrene_subagent",
        description="sub",
        plugins=(Plugin(name="spawn_subagent", description="sub", input_schema={"type": "object"}, handler=lambda a, c: {}),),
    )
    reg.register_pack(sub_pack, source="builtin")

    # Normal session: boost tools hidden
    normal_defs = {d["function"]["name"] for d in reg.tool_definitions()}
    assert not (normal_defs & set(BOOST_COMMANDER_TOOL_NAMES))
    assert "boost_ask" not in normal_defs

    # Boost commander scope: 5 commander tools visible, boost_ask hidden, spawn_subagent excluded
    cmd_scope = PluginToolScope(
        include_all_tools=True,
        visible_tool_names=frozenset(BOOST_COMMANDER_TOOL_NAMES),
        excluded_tool_names=frozenset({"spawn_subagent"}),
    )
    cmd_reg = ScopedPluginRegistry(reg, cmd_scope)
    cmd_defs = {d["function"]["name"] for d in cmd_reg.tool_definitions()}
    assert set(BOOST_COMMANDER_TOOL_NAMES).issubset(cmd_defs)
    assert "boost_ask" not in cmd_defs
    assert "spawn_subagent" not in cmd_defs
    with pytest.raises(PluginUnavailableError):
        cmd_reg.resolve("spawn_subagent")

    # Boost worker scope: only boost_ask visible
    worker_scope = PluginToolScope(
        include_all_tools=True,
        visible_tool_names=frozenset(BOOST_WORKER_TOOL_NAMES),
    )
    worker_reg = ScopedPluginRegistry(reg, worker_scope)
    worker_defs = {d["function"]["name"] for d in worker_reg.tool_definitions()}
    assert "boost_ask" in worker_defs
    assert not (worker_defs & set(BOOST_COMMANDER_TOOL_NAMES))


@pytest.mark.asyncio
async def test_per_turn_boost_clamps_effort_preserves_preference_and_rejects_external_agent(monkeypatch):
    from cyrene.plugins import model_catalog
    from cyrene.workbench.http.workbench.chat_routes.run_send_routes import _SendOperation
    from cyrene.workbench.http.workbench.chat_routes.send_request import SendOptions

    recorded = {}
    monkeypatch.setattr(
        model_catalog,
        "set_session_model_preference",
        lambda sid, cand, effort: recorded.update({"sid": sid, "effort": effort}),
    )

    # 1. Built-in Cyrene agent with Boost: sends highest effort ('xhigh'), preserves persisted 'medium'
    op = object.__new__(_SendOperation)
    op.chat_id = "c1"
    op.chat = {"id": "c1", "reasoningEffort": "medium"}
    op.is_external_agent = False
    op.options = SendOptions.parse({"message": "hi", "boost": True})
    cand = {"id": "gpt5", "model": "gpt-5.4", "supportedReasoningEfforts": ["low", "medium", "high", "xhigh"]}
    op._persist_model_selection(cand, "gpt5", False)
    assert recorded["effort"] == "xhigh"
    assert op.chat["reasoningEffort"] == "medium"

    # 2. External agent with Boost -> rejected 400
    op_ext = object.__new__(_SendOperation)
    op_ext.chat_id = "c2"
    op_ext.chat = {"id": "c2"}
    op_ext.is_external_agent = True
    op_ext.options = SendOptions.parse({"message": "hi", "boost": True, "lang": "zh"})
    op_ext.service = SimpleNamespace(run_manager=SimpleNamespace(get=lambda _: None))
    selected, err = await op_ext._select_model()
    assert selected is None
    assert err.status_code == 400


@pytest.mark.asyncio
async def test_boost_http_routes_and_builtin_discovery(tmp_path):
    from pathlib import Path
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    from cyrene.plugins.builtin.cyrene_boost.routes import register_routes

    reg = PluginRegistry()
    builtin_dir = Path(__file__).parents[1] / "src" / "cyrene" / "plugins" / "builtin"
    reg.load_directory(builtin_dir)
    assert reg.get_pack("cyrene_boost") is not None

    # Verify application_setup attaches cleanly via PluginApplicationHost
    from cyrene.plugins.application import PluginApplicationHost
    from cyrene.plugins.builtin.cyrene_boost import application_setup as boost_app_setup

    provided = {}
    exposed = []
    fake_ctx = SimpleNamespace(
        router=APIRouter(),
        data_directory=tmp_path / "app_data",
        expose_frontend=lambda name: exposed.append(name),
        provide=lambda key, val: provided.__setitem__(key, val),
        on_startup=lambda fn: None,
        on_shutdown=lambda fn: None,
    )
    boost_app_setup(fake_ctx)
    assert "boost" in exposed
    assert "boost" in provided
    assert "boost_settings" in provided
    assert any(s.key == "boost_max_concurrency" for s in provided["boost_settings"].specs)
    assert PluginApplicationHost is not None

    owner_chat = {"id": "chat_http", "kind": "chat", "projectId": "p_http", "workspaceOverride": str(tmp_path)}
    sm = _FakeSM({"chat_http": owner_chat}, str(tmp_path))
    svc = BoostGroupService(tmp_path / "boost_http", lambda: sm)
    res = await svc.dispatch(
        "chat_http",
        {"title": "HTTP 统计页", "tasks": [{"key": "ui", "name": "版面 UI", "role": "ui", "goal": "界面"}]},
        effect="http_e1",
        workspace=str(tmp_path),
    )
    gid = res["group_id"]

    app = FastAPI()
    router = APIRouter()
    register_routes(SimpleNamespace(router=router), svc)
    app.include_router(router)
    client = TestClient(app)

    listed = client.get("/api/workbench/boost/groups", params={"owner_session_id": "chat_http"})
    assert listed.status_code == 200
    assert listed.json()["groups"][0]["group_id"] == gid

    fetched = client.get(f"/api/workbench/boost/groups/{gid}")
    assert fetched.status_code == 200
    assert fetched.json()["group"]["title"] == "HTTP 统计页"

    posted = client.post(
        f"/api/workbench/boost/groups/{gid}/messages",
        json={"content": "@版面 UI 手机先看趋势图", "client_request_id": "req_http_1"},
    )
    assert posted.status_code == 200
    assert "版面 UI" in posted.json()["message"]["receipt_text"]

    stopped = client.post(f"/api/workbench/boost/groups/{gid}/stop", json={})
    assert stopped.status_code == 200
    assert stopped.json()["group"]["status"] == "cancelled"


def test_idle_bridge_key_separates_boost_and_non_boost_turns(tmp_path):
    from cyrene.workbench.core_adapter.conversation_runtime import ConversationConfig, ConversationRuntime
    from cyrene.workbench.http import schemas as api_models

    parsed = api_models.body_dict(api_models.ChatMessageBody(message="hi", boost=True))
    assert parsed["boost"] is True

    runtime = ConversationRuntime(str(tmp_path / "workbench.sqlite3"))
    base = ConversationConfig(
        session_id="assistant_global",
        workspace_dir=str(tmp_path),
        db_path=str(tmp_path / "workbench.sqlite3"),
        boost_active=False,
    )
    boosted = ConversationConfig(
        session_id="assistant_global",
        workspace_dir=str(tmp_path),
        db_path=str(tmp_path / "workbench.sqlite3"),
        boost_active=True,
    )
    assert runtime._idle_bridge_key(base) != runtime._idle_bridge_key(boosted)


@pytest.mark.asyncio
async def test_boost_observer_lazy_attach_and_reconcile_advances_dag(tmp_path):
    owner_chat = {"id": "chat_rec", "kind": "chat", "projectId": "p_rec", "workspaceOverride": str(tmp_path)}
    sm = _FakeSM({"chat_rec": owner_chat}, str(tmp_path))
    attached = []
    sm.add_task_event_observer = lambda fn: attached.append(fn) if fn not in attached else None
    svc = BoostGroupService(tmp_path / "boost_rec", lambda: sm)

    res = await svc.dispatch(
        "chat_rec",
        {
            "title": "自动同步",
            "tasks": [
                {"key": "core", "name": "核心", "role": "api", "goal": "写核心"},
                {"key": "verify", "name": "验收", "role": "verify", "goal": "验收", "depends_on": ["core"]},
            ],
        },
        effect="rec_e1",
        workspace=str(tmp_path),
    )
    gid = res["group_id"]
    assert svc.handle_task_event in attached

    snap = svc.store.get_group_snapshot(gid)
    core_sid = next(t["session_id"] for t in snap["tasks"] if t["task_key"] == "core")
    assert core_sid

    # Simulate core session completing while observer missed the live event
    sm.host.status = lambda sid: "idle" if sid == core_sid else "running"
    sm.host.checkpoint = lambda sid: {"status": "completed", "run_id": "run_rec", "node_id": "node_rec_1"} if sid == core_sid else {}
    sm.host.notification = lambda sid, nid: {
        "status": "completed",
        "run_id": "run_rec",
        "node_id": nid,
        "final_reply": "核心模块与单测均已通过。",
    }

    reconciled = await svc.reconcile_group(gid)
    by_key = {t["task_key"]: t for t in reconciled["tasks"]}
    assert by_key["core"]["status"] == "completed"
    assert "单测均已通过" in by_key["core"]["latest_summary"]
    assert by_key["verify"]["status"] == "running"
    assert by_key["verify"]["session_id"]


@pytest.mark.asyncio
async def test_boost_cross_event_loop_marshaling_prevents_loop_mismatch(tmp_path):
    """Worker hooks & tool calls execute on transient worker loops; Boost must marshal onto its owner loop."""
    import asyncio
    import threading

    main_loop = asyncio.get_running_loop()
    wake_loops = []
    owner_chat = {"id": "chat_loop", "kind": "chat", "projectId": "p_loop", "workspaceOverride": str(tmp_path)}
    sm = _FakeSM({"chat_loop": owner_chat}, str(tmp_path))

    port_obj = sm.host.port()
    orig_dispatch = port_obj.dispatch_agent_message

    async def recording_dispatch(owner, message, **kwargs):
        wake_loops.append(asyncio.get_running_loop())
        return await orig_dispatch(owner, message, **kwargs)

    port_obj.dispatch_agent_message = recording_dispatch

    svc = BoostGroupService(tmp_path / "boost_loop", lambda: sm)
    await svc.start()
    try:
        res = await svc.dispatch(
            "chat_loop",
            {"title": "跨事件循环测试", "tasks": [{"key": "ui", "name": "版面 UI", "role": "ui", "goal": "做页面"}]},
            effect="loop_e1",
            workspace=str(tmp_path),
        )
        gid = res["group_id"]
        ui_sid = svc.store.get_task(gid, "ui")["session_id"]

        # Invoke handle_task_event from a separate worker thread with its own transient event loop
        errors = []

        def worker_thread():
            transient_loop = asyncio.new_event_loop()
            try:
                asyncio.set_event_loop(transient_loop)
                transient_loop.run_until_complete(
                    svc.handle_task_event(
                        "chat_loop",
                        ui_sid,
                        {"status": "completed", "node_id": "node_cross_1", "final_reply": "页面已完成"},
                        {"id": ui_sid},
                    )
                )
            except Exception as exc:
                errors.append(exc)
            finally:
                transient_loop.close()

        t = threading.Thread(target=worker_thread)
        t.start()
        # Yield control so main_loop processes run_coroutine_threadsafe callbacks while thread waits
        while t.is_alive():
            await asyncio.sleep(0.01)
        t.join()

        assert not errors, f"Unexpected cross-loop error: {errors}"
        assert svc.store.get_task(gid, "ui")["status"] == "completed"
        assert wake_loops == [main_loop]
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_boost_review_fixes_dotfile_guard_deliver_gate_and_durable_peer_ask(tmp_path):
    from cyrene.plugins.builtin.cyrene_boost.guard import review_worker_tool
    from cyrene.plugins.builtin.cyrene_boost.prompts import commander_prompt

    # 1. Dotfile ownership must not be stripped by .strip("./")
    group_mock = {
        "tasks": [
            {"task_key": "ci", "name": "CI", "files": [".github/workflows/ci.yml"]},
            {"task_key": "app", "name": "App", "files": ["src/app.py"]},
        ]
    }
    res = review_worker_tool(
        group_mock,
        group_mock["tasks"][1],
        "Write",
        {"file_path": ".github/workflows/ci.yml"},
        tmp_path,
    )
    assert res["decision"] == "block"

    # 2. Commander prompt switches away from forcing boost_dispatch when active group exists
    fresh_prompt = commander_prompt(is_personal_assistant=False, active_groups=[])
    assert "call `boost_dispatch` to launch" in fresh_prompt
    assert "Event-driven waiting" in fresh_prompt
    active_prompt = commander_prompt(
        is_personal_assistant=False,
        active_groups=[{"group_id": "g1", "title": "T", "status": "running", "tasks": []}],
    )
    assert "do NOT call `boost_dispatch` again" in active_prompt

    from cyrene.plugins.builtin.cyrene_boost.prompts import worker_prompt
    w_prompt = worker_prompt(
        {"group_id": "g1", "title": "T", "tasks": [{"task_key": "ui", "name": "UI", "role": "ui", "files": ["ui.js"]}]},
        {"task_key": "ui", "name": "UI", "role": "ui", "goal": "G", "files": ["ui.js"], "deliverable": "D", "criteria": "C"},
    )
    assert "Keep shared files valid at all times" in w_prompt
    assert "Do not busy-wait for siblings" in w_prompt

    # 3. Durable peer ask survives restart, deliver blocks while active, steer reopens completed group
    owner_chat = {"id": "chat_rev", "kind": "chat", "projectId": "p_rev", "workspaceOverride": str(tmp_path)}
    sm = _FakeSM({"chat_rev": owner_chat}, str(tmp_path))
    data_dir = tmp_path / "boost_rev"
    svc1 = BoostGroupService(data_dir, lambda: sm)

    dispatched = await svc1.dispatch(
        "chat_rev",
        {
            "title": "Review 验证",
            "tasks": [
                {"key": "api", "name": "接口", "role": "api", "goal": "接口"},
                {"key": "ui", "name": "界面", "role": "ui", "goal": "界面"},
            ],
        },
        effect="rev_e1",
        workspace=str(tmp_path),
    )
    gid = dispatched["group_id"]
    api_sid = svc1.store.get_task(gid, "api")["session_id"]
    ui_sid = svc1.store.get_task(gid, "ui")["session_id"]

    # Premature deliver must fail while delegated tasks are running
    with pytest.raises(ValueError, match="still active"):
        await svc1.deliver("chat_rev", {"group_id": gid, "summary": "过早交付"}, effect="del_early")

    # Peer ask persisted to SQLite
    await svc1.ask(ui_sid, "api", "字段是什么？", effect="ask_rev_1")

    # Simulate server restart with a brand-new BoostGroupService reading the same SQLite store
    svc2 = BoostGroupService(data_dir, lambda: sm)
    await svc2.handle_task_event(
        "chat_rev",
        api_sid,
        {"status": "completed", "run_id": "run_api_1", "node_id": "n1", "final_reply": "返回 { items: [] }"},
        {"id": api_sid},
    )
    # Answer was forwarded back to ui even after restart!
    assert any(
        op == "session_send_message" and args["session_id"] == ui_sid and "{ items: [] }" in args["message"]
        for _, op, args, *_ in sm.commands
    )

    # Complete ui, deliver succeeds, then boost_steer reopens group to running
    await svc2.handle_task_event(
        "chat_rev",
        ui_sid,
        {"status": "completed", "run_id": "run_ui_1", "node_id": "n2", "final_reply": "界面已完成"},
        {"id": ui_sid},
    )
    delivered = await svc2.deliver("chat_rev", {"group_id": gid, "summary": "全部交付"}, effect="del_ok")
    assert delivered["status"] == "completed"

    await svc2.steer(
        "chat_rev",
        {"group_id": gid, "targets": ["ui"], "message": "调整移动端间距", "kind": "instruction"},
        effect="steer_reopen",
        workspace=str(tmp_path),
    )
    reopened = svc2.store.get_group_snapshot(gid)
    assert reopened["status"] == "running"
    assert next(t for t in reopened["tasks"] if t["task_key"] == "ui")["status"] == "running"


@pytest.mark.asyncio
async def test_boost_worker_messages_are_non_preemptive_and_queued_for_next_boundary(tmp_path):
    import asyncio
    from cyrene.plugins.builtin.cyrene_boost.service import BOOST_WORKER_MESSAGE_KIND
    from cyrene.plugins.builtin.session_management.host import KIND, OWNER, WorkbenchHost
    from cyrene.workbench.application.inbox import WorkbenchAgentInbox, WorkbenchGuidanceChannel

    owner_chat = {"id": "chat_np", "kind": "chat", "projectId": "p_np", "workspaceOverride": str(tmp_path)}
    sm = _FakeSM({"chat_np": owner_chat}, str(tmp_path))
    svc = BoostGroupService(tmp_path / "boost_np", lambda: sm)

    dispatched = await svc.dispatch(
        "chat_np",
        {
            "title": "非抢占验证",
            "tasks": [
                {"key": "api", "name": "接口", "role": "api", "goal": "接口"},
                {"key": "ui", "name": "界面", "role": "ui", "goal": "界面"},
            ],
        },
        effect="np_e1",
        workspace=str(tmp_path),
    )
    gid = dispatched["group_id"]
    api_sid = svc.store.get_task(gid, "api")["session_id"]
    ui_sid = svc.store.get_task(gid, "ui")["session_id"]

    # 1. Peer ask, commander steer (targeted & @all), user @all / @task, and peer answer forwarding
    # must all tag agent_message_kind="boost_worker_message".
    await svc.ask(ui_sid, "api", "返回结构是什么？", effect="np_ask_1")
    await svc.steer(
        "chat_np",
        {"group_id": gid, "targets": ["ui"], "message": "保持统一配色", "kind": "instruction"},
        effect="np_steer_1",
        workspace=str(tmp_path),
    )
    await svc.steer(
        "chat_np",
        {"group_id": gid, "targets": ["all"], "message": "禁止引入外部依赖", "kind": "constraint"},
        effect="np_steer_all",
        workspace=str(tmp_path),
    )
    await svc.user_message(gid, "@全体 保持 60fps", client_request_id="np_u_all")
    await svc.user_message(gid, "@界面 移动端按钮放大", client_request_id="np_u_ui")
    await svc.handle_task_event(
        "chat_np",
        api_sid,
        {"status": "completed", "run_id": "run_np_api", "node_id": "n_np_1", "final_reply": "结构为 { ok: true }"},
        {"id": api_sid},
    )

    send_cmds = [args for _, op, args, _, _ in sm.commands if op == "session_send_message"]
    assert len(send_cmds) >= 6
    assert all(args.get("agent_message_kind") == BOOST_WORKER_MESSAGE_KIND for args in send_cmds)

    # 2. Verify WorkbenchHost._deliver forwards agent_message_kind to a running worker's inbox,
    # and WorkbenchGuidanceChannel queues it WITHOUT waking channel.wait() (no LLM preemption).
    inbox = WorkbenchAgentInbox(ui_sid, run_id="run_ui_live", db_path=str(tmp_path / "inbox.sqlite"))
    channel = WorkbenchGuidanceChannel(inbox)
    channel.bind_owner_loop()
    waiter = asyncio.create_task(channel.wait())
    try:
        dispatched_calls: list[dict] = []
        ready = asyncio.Event()
        ready.set()
        fake_run = SimpleNamespace(status="running", ready=ready)
        target_chat = {
            "id": ui_sid,
            "kind": KIND,
            OWNER: "chat_np",
            "boostGroupId": gid,
            "updatedAt": "2026-12-12T00:00:00Z",
        }

        async def fake_dispatch(target, text, **kwargs):
            dispatched_calls.append({"target": target, "text": text, **kwargs})
            await inbox.put_guidance(
                text,
                client_request_id=kwargs["client_request_id"],
                agent_originated=True,
                origin_session_id=kwargs["origin_session_id"],
                agent_message_kind=kwargs.get("agent_message_kind", ""),
            )

        async def fake_admitted(_target, _mid):
            return False

        fake_port = SimpleNamespace(
            service=SimpleNamespace(repository=SimpleNamespace(_database=lambda: str(tmp_path / "app.db"))),
            run_manager=SimpleNamespace(get=lambda sid: fake_run if sid == ui_sid else None),
            agent_message_admitted=fake_admitted,
            _dispatch_agent_message=fake_dispatch,
        )
        host = object.__new__(WorkbenchHost)
        host.port = lambda: fake_port
        host.chat = lambda sid: target_chat if sid == ui_sid else owner_chat
        host.version = lambda _c: "v1"
        host.status = lambda _sid: "running"

        accepted = await host._deliver(
            "chat_np",
            ui_sid,
            "managed_msg_np_1",
            {
                "version": "v1",
                "content": "[Boost peer question]\n返回结构是什么？",
                "attachments": [],
                "agent_message_kind": BOOST_WORKER_MESSAGE_KIND,
            },
        )
        assert accepted is True
        assert dispatched_calls[-1]["agent_message_kind"] == BOOST_WORKER_MESSAGE_KIND

        await asyncio.sleep(0)
        # Must NOT interrupt an in-flight model call, yet MUST be pending for the next boundary.
        assert channel.has_pending is True
        assert not waiter.done()
        assert not inbox._guidance_signal.is_set()

        events = await channel.collect()
        assert len(events) == 1
        assert events[0]["payload"]["agent_message_kind"] == BOOST_WORKER_MESSAGE_KIND
        assert "返回结构是什么" in events[0]["payload"]["text"]
        await channel.acknowledge(events)
        assert channel.has_pending is False
    finally:
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        channel.close()
        await inbox.close(termination_reason="completed")


@pytest.mark.asyncio
async def test_single_active_boost_group_rule_and_new_group_after_completion(tmp_path):
    from cyrene.plugins.builtin.cyrene_boost.prompts import commander_prompt

    owner_chat = {"id": "chat_single", "kind": "chat", "projectId": "p_s", "workspaceOverride": str(tmp_path)}
    sm = _FakeSM({"chat_single": owner_chat}, str(tmp_path))
    svc = BoostGroupService(tmp_path / "boost_single", lambda: sm)

    first = await svc.dispatch(
        "chat_single",
        {"title": "第一组", "tasks": [{"key": "ui", "name": "界面", "role": "ui", "goal": "做界面"}]},
        effect="s_e1",
        workspace=str(tmp_path),
    )
    gid1 = first["group_id"]
    ui1_sid = svc.store.get_task(gid1, "ui")["session_id"]

    # While first group is unfinished, dispatching a second group must be rejected
    with pytest.raises(ValueError, match="Only one active Boost task group is allowed"):
        await svc.dispatch(
            "chat_single",
            {"title": "第二组", "tasks": [{"key": "api", "name": "接口", "role": "api", "goal": "写接口"}]},
            effect="s_e2",
            workspace=str(tmp_path),
        )

    # Complete and deliver first group
    await svc.handle_task_event(
        "chat_single",
        ui1_sid,
        {"status": "completed", "run_id": "r1", "node_id": "n1", "final_reply": "完成"},
        {"id": ui1_sid},
    )
    await svc.deliver("chat_single", {"group_id": gid1, "summary": "第一组交付"}, effect="s_del1")

    # Prompt with only completed groups must instruct calling boost_dispatch for a NEW group
    after_done_prompt = commander_prompt(
        is_personal_assistant=False,
        active_groups=[svc.store.get_group_snapshot(gid1)],
    )
    assert "call `boost_dispatch` to launch a NEW Boost task group" in after_done_prompt
    assert "Dispatch-first before implementing `self_work`" in after_done_prompt
    assert gid1 not in after_done_prompt

    # Now dispatching a second group succeeds
    second = await svc.dispatch(
        "chat_single",
        {"title": "第二组", "tasks": [{"key": "api", "name": "接口", "role": "api", "goal": "写接口"}]},
        effect="s_e2",
        workspace=str(tmp_path),
    )
    gid2 = second["group_id"]
    assert gid2 != gid1

    # While group 2 is active, reopening completed group 1 via steer/control/user_message is blocked
    with pytest.raises(ValueError, match="Only one active Boost task group is allowed"):
        await svc.steer(
            "chat_single",
            {"group_id": gid1, "targets": ["ui"], "message": "顺便改下第一组", "kind": "instruction"},
            effect="s_reopen_1",
            workspace=str(tmp_path),
        )
    with pytest.raises(ValueError, match="Only one active Boost task group is allowed"):
        await svc.control(
            "chat_single",
            {"group_id": gid1, "action": "retry", "task_key": "ui"},
            effect="s_retry_1",
            workspace=str(tmp_path),
        )
    with pytest.raises(ValueError, match="Only one active Boost task group is allowed"):
        await svc.user_message(gid1, "@界面 改一下", client_request_id="s_umsg_1")


@pytest.mark.asyncio
async def test_persistent_boost_switch_and_awaiting_user_resume_preserves_boost(monkeypatch):
    from cyrene.plugins import model_catalog
    from cyrene.workbench.core_adapter.bridge import WorkbenchPendingQuestion
    from cyrene.workbench.core_adapter.conversation_runtime import ConversationConfig, _apply_turn_context
    from cyrene.workbench.http import schemas as api_models
    from cyrene.workbench.http.workbench.chat_routes.run_answer_routes import _AnswerOperation
    from cyrene.workbench.http.workbench.chat_routes.run_send_routes import _SendOperation
    from cyrene.workbench.http.workbench.chat_routes.send_request import SendOptions

    # 1. Persistent boost on SendOperation: persisted on chat, inherited on retry/omitted boost, disabled on explicit false
    recorded = {}
    monkeypatch.setattr(
        model_catalog,
        "set_session_model_preference",
        lambda sid, cand, effort: recorded.update({"sid": sid, "effort": effort}),
    )
    cand = {"id": "gpt5", "model": "gpt-5.4", "supportedReasoningEfforts": ["low", "medium", "high", "xhigh"]}
    op = object.__new__(_SendOperation)
    op.chat_id = "c_persist"
    op.chat = {"id": "c_persist", "reasoningEffort": "medium"}
    op.is_external_agent = False
    op.options = SendOptions.parse({"message": "first", "boost": True})
    op._persist_model_selection(cand, "gpt5", False)
    assert op.chat["boostActive"] is True
    assert op.chat["reasoningEffort"] == "medium"
    assert recorded["effort"] == "xhigh"

    # Follow-up retry without explicit boost inherits chat.boostActive=True
    retry_body = api_models.body_dict(api_models.ChatMessageBody(message="", retry=True))
    assert "boost" not in retry_body
    op.options = SendOptions.parse(retry_body)
    assert op._effective_boost() is True
    recorded.clear()
    op._persist_model_selection(cand, "gpt5", False)
    assert recorded["effort"] == "xhigh"
    assert op.chat["boostActive"] is True

    # Explicit boost=False turns off persistent boost and restores underlying effort
    op.options = SendOptions.parse({"message": "off", "boost": False})
    assert op._effective_boost() is False
    recorded.clear()
    op._persist_model_selection(cand, "gpt5", False)
    assert op.chat["boostActive"] is False
    assert recorded["effort"] == "medium"

    # 2. _apply_turn_context + WorkbenchPendingQuestion + _AnswerOperation preserve boost_active across awaiting_user
    meta = {}
    _apply_turn_context(meta, ConversationConfig(session_id="c_ans", workspace_dir="/tmp", db_path="/tmp/db", boost_active=True))
    assert meta["boost_active"] is True

    pq = WorkbenchPendingQuestion.from_mapping({
        "id": "perm_1",
        "text": "Allow bash?",
        "kind": "permission",
        "turn_id": "turn_1",
        "boost_active": True,
    })
    assert pq.boost_active is True
    assert pq.as_dict()["boostActive"] is True

    captured_configs = []

    async def fake_answer(cfg, qid, text, publish=None):
        captured_configs.append(cfg)
        return SimpleNamespace(active_plan=None)

    ans_op = object.__new__(_AnswerOperation)
    ans_op.chat_id = "c_ans"
    ans_op.chat = {"id": "c_ans", "boostActive": False, "title": "t"}
    ans_op.workspace_dir = "/tmp"
    ans_op.context = SimpleNamespace(db_path="/tmp/db", bot=None)
    ans_op.routes = SimpleNamespace(chat_id=-1)
    ans_op.mode = "auto"
    ans_op.project_id = "p1"
    ans_op.is_side_agent = False
    ans_op.ui_instance_id = ""
    ans_op.conversation_source = "desktop_local"
    ans_op.question_id = "perm_1"
    ans_op.answer_text = "本次会话内总是允许"
    ans_op._apply_pending_context(pq.as_dict(), {"run_id": "r1"})
    assert ans_op.boost_active is True
    ans_op.service = SimpleNamespace(
        ensure_chat_memory_snapshot=lambda c: {},
        resolve_composer_input_context=lambda c, w, strict=True: {
            "remoteDeviceIds": [],
            "soulActive": True,
            "workspaceActive": True,
            "contextActivations": {},
            "resolvedContextActivations": {},
        },
        chat_short_term_memory_active=lambda c: True,
        chat_project_memory_active=lambda c: True,
        next_completed_turn_count=lambda *a, **kw: 0,
        run_manager=SimpleNamespace(conversation_runtime=SimpleNamespace(answer=fake_answer)),
    )
    await ans_op._resume_agent(SimpleNamespace(guidance_channel=None, publish=None, latest_plan=None, events=[]))
    assert len(captured_configs) == 1
    assert captured_configs[0].boost_active is True


@pytest.mark.asyncio
async def test_boost_retry_does_not_replay_stale_failure_and_reconcile_heals_live_running(tmp_path):
    """Retrying a failed task must not get reverted by reconcile_group seeing the pre-retry failed checkpoint,
    and reconcile_group must heal stale 'failed' tasks whose live session is actively running."""
    owner_chat = {"id": "chat_retry_heal", "kind": "chat", "projectId": "p_rh", "workspaceOverride": str(tmp_path)}
    sm = _FakeSM({"chat_retry_heal": owner_chat}, str(tmp_path))
    svc = BoostGroupService(tmp_path / "boost_retry_heal", lambda: sm)

    dispatched = await svc.dispatch(
        "chat_retry_heal",
        {
            "title": "重试状态同步验证",
            "tasks": [
                {"key": "cat", "name": "猫骨架", "role": "general", "goal": "猫动作"},
                {"key": "interact", "name": "交互编排", "role": "api", "goal": "交互"},
            ],
        },
        effect="rh_e1",
        workspace=str(tmp_path),
    )
    gid = dispatched["group_id"]
    cat_sid = svc.store.get_task(gid, "cat")["session_id"]
    interact_sid = svc.store.get_task(gid, "interact")["session_id"]

    # 1. Both tasks fail with an old checkpoint
    statuses = {cat_sid: "failed", interact_sid: "running"}
    checkpoints = {cat_sid: {"status": "failed", "node_id": "node_cat_fail_1", "run_id": "run_cat_fail_1"}}
    notifications = {
        (cat_sid, "node_cat_fail_1"): {
            "status": "failed",
            "node_id": "node_cat_fail_1",
            "run_id": "run_cat_fail_1",
            "error": "Cyrene could not connect to the model service.",
        }
    }
    sm.host.status = lambda sid: statuses.get(sid, "idle")
    sm.host.checkpoint = lambda sid: checkpoints.get(sid, {})
    sm.host.notification = lambda sid, nid: notifications.get((sid, nid))

    await svc.handle_task_event(
        "chat_retry_heal",
        cat_sid,
        notifications[(cat_sid, "node_cat_fail_1")],
        {"id": cat_sid},
    )
    assert svc.store.get_task(gid, "cat")["status"] == "failed"

    # 2. Commander retries 'cat'; simulate the 200ms race window where run_manager has NOT yet
    #    registered the new run, so host.status(cat_sid) STILL falls back to the old 'failed' checkpoint!
    await svc.control(
        "chat_retry_heal",
        {"group_id": gid, "action": "retry", "task_key": "cat"},
        effect="rh_retry_cat",
        workspace=str(tmp_path),
    )
    assert svc.store.get_task(gid, "cat")["status"] == "running"

    # Reconcile right inside the race window — MUST NOT flip 'cat' back to failed!
    snap_after_race = await svc.reconcile_group(gid)
    by_key = {t["task_key"]: t for t in snap_after_race["tasks"]}
    assert by_key["cat"]["status"] == "running"
    assert snap_after_race["status"] == "running"

    # 3. Simulate a task that was stuck in 'failed' in DB while its live session is actually running
    svc.store.update_task(gid, "interact", status="failed", error="old connection error")
    svc.store.update_group(gid, status="blocked")
    statuses[interact_sid] = "running"

    healed = await svc.reconcile_group(gid)
    by_key = {t["task_key"]: t for t in healed["tasks"]}
    assert by_key["interact"]["status"] == "running"
    assert by_key["interact"]["error"] == ""
    assert healed["status"] == "running"

    # 4. When 'cat' genuinely finishes on a NEW checkpoint (node_cat_done_2), reconcile DOES apply it
    statuses[cat_sid] = "completed"
    checkpoints[cat_sid] = {"status": "completed", "node_id": "node_cat_done_2", "run_id": "run_cat_done_2"}
    notifications[(cat_sid, "node_cat_done_2")] = {
        "status": "completed",
        "node_id": "node_cat_done_2",
        "run_id": "run_cat_done_2",
        "final_reply": "猫骨架 12 个新动作已完成。",
    }
    finished = await svc.reconcile_group(gid)
    by_key = {t["task_key"]: t for t in finished["tasks"]}
    assert by_key["cat"]["status"] == "completed"
    assert "12 个新动作" in by_key["cat"]["latest_summary"]
