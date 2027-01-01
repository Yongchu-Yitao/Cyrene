"""Comprehensive tests for M1–M3 Deep UI & Unified Notification plugin capabilities."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from cyrene.core.plugin import ExtensionContribution, PluginPack, PluginRegistry
from cyrene.platform import config_store, settings_service, settings_store
from cyrene.plugins import (
    NOTIFICATION_INTERCEPTOR,
    NotificationHub,
    NotificationInterceptorContribution,
    PluginApplicationHost,
    PluginNotificationHandle,
    WorkbenchThemeContribution,
    WorkbenchUiSlotContribution,
    set_application_plugin_scope,
    set_pack_trusted_capabilities,
    validate_network_origin,
)
from cyrene.plugins.validation import validate_pack_directory
from cyrene.workbench.application import notifications as wb_notifications
from cyrene.workbench.http.plugins import plugin_registry_status, register_plugin_routes
from cyrene.workbench.http.workbench.project_routes.notifications import register_project_notification_routes


class _FakeProjectServices:
    def notifications(self, *, tab="all", limit=80, visible_chat_id="", visible_session_id=""):
        return wb_notifications.list_notifications(
            tab=tab,
            limit=limit,
            visible_chat_id=visible_chat_id,
            visible_session_id=visible_session_id,
        )

    def mark_notifications_read(self, ids, *, mark_all=False):
        return wb_notifications.mark_notifications_read(ids, mark_all=mark_all)


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(config_store, "_cache", {})
    monkeypatch.setattr(config_store, "_ENCRYPTED_PATH", tmp_path / "config.enc")
    monkeypatch.setattr(config_store, "_KEY_PATH", tmp_path / ".config_key")
    monkeypatch.setattr(config_store, "_fernet", None)
    settings_store.set_("trusted_plugin_capabilities", {})
    db_path = tmp_path / "wb.sqlite3"
    wb_notifications.configure_store(str(db_path))
    yield tmp_path
    set_application_plugin_scope(None)


def test_ui_contribution_security_validation():
    # Unsafe CSS token values must be rejected
    with pytest.raises(ValueError):
        WorkbenchThemeContribution(id="bad", title="Bad", tokens={"dark": {"--accent": "url(https://evil.example/x.png)"}})
    with pytest.raises(ValueError):
        WorkbenchThemeContribution(id="bad2", title="Bad2", tokens={"dark": {"--not-allowed-var": "#fff"}})

    # Network origins validation
    assert validate_network_origin("https://api.example.com") == "https://api.example.com"
    assert validate_network_origin("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
    with pytest.raises(ValueError):
        validate_network_origin("https://*.example.com")
    with pytest.raises(ValueError):
        validate_network_origin("http://example.com")
    with pytest.raises(ValueError):
        validate_network_origin("https://api.example.com/path")

    # Unknown UI slot name rejected; dynamic prefixes allowed
    assert WorkbenchUiSlotContribution(id="s1", entry="ui/slots.mjs", slots=("page.demo", "topbar.left")).slots == ("page.demo", "topbar.left")
    with pytest.raises(ValueError):
        WorkbenchUiSlotContribution(id="s2", entry="ui/slots.mjs", slots=("nonexistent.slot",))
    with pytest.raises(ValueError):
        WorkbenchUiSlotContribution(id="s3", entry="../escape.mjs", slots=("topbar.left",))


def test_example_deep_ui_pack_validates_and_runs_end_to_end(isolated_env: Path):
    import shutil

    example_dir = Path(__file__).resolve().parents[1] / "examples" / "plugins" / "deep_ui_notifications"
    validation = validate_pack_directory(example_dir)
    assert validation["ok"], validation

    plugins_root = isolated_env / "plugins"
    plugins_root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(example_dir, plugins_root / example_dir.name)

    app = FastAPI()
    router = APIRouter()
    registry = PluginRegistry()
    failures = registry.load_directory(plugins_root)
    assert not failures

    host = PluginApplicationHost(
        app=app,
        registry=registry,
        bot=None,
        db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env,
        plugin_directory=plugins_root,
    )
    host.attach(router)
    register_plugin_routes(router, host)
    register_project_notification_routes(router, _FakeProjectServices())
    app.include_router(router)
    set_application_plugin_scope(host)
    asyncio.run(host.startup())

    try:
        client = TestClient(app)
        pack_id = "deep_ui_notifications"

        # Registry status exposes all M1-M3 contributions and elevated capabilities
        status = plugin_registry_status(host)
        assert any(t["id"] == f"{pack_id}/aurora" for t in status["workbench_themes"])
        assert any(p["id"] == f"plugin:{pack_id}/preferences" for p in status["workbench_settings_pages"])
        assert any(p["id"] == f"plugin:{pack_id}/hub" for p in status["workbench_pages"])
        assert any(c["id"] == f"{pack_id}/deployments" for c in status["notification_categories"])
        assert any(c["id"] == f"{pack_id}/demo_sink" for c in status["notification_channels"])
        assert any(s["id"] == f"plugin:{pack_id}/open-hub" for s in status["workbench_shortcuts"])
        assert any(m["location"] == "message_actions" for m in status["workbench_menu_items"])
        assert any(ci["kind"] == "toggle" for ci in status["workbench_composer_items"])
        assert any(sp["result_type"] == "aurora_note" for sp in status["workbench_search_presenters"])
        assert any("aurora-card" in mr["fence_languages"] for mr in status["markdown_renderers"])
        assert any("AuroraStatus" in tr["tool_names"] for tr in status["tool_result_renderers"])
        assert any(md["meta_key"] == "aurora_verified" for md in status["message_decorators"])

        pack_row = next(p for p in status["packs"] if p["id"] == pack_id)
        assert set(pack_row["elevated_capabilities"]) == {"notification_interceptor", "theme_stylesheet", "ui_slots"}
        assert pack_row["trusted_capabilities"] == []

        # Dynamic settings tab & plugin shortcut registered in settings_service.describe()
        described = settings_service.describe()
        assert f"plugin:{pack_id}/preferences" in described["covered_tabs"]
        assert f"plugin:{pack_id}/open-hub" in described["shortcut_defaults"]
        assert any(s["key"] == "aurora_threshold" and s["ui"]["widget"] == "slider" for s in described["settings"])

        # Dynamic CSP connect-src reflects declared network_origins
        asset_resp = client.get(f"/api/plugins/packs/{pack_id}/assets/ui/dashboard.html")
        assert asset_resp.status_code == 200
        assert "connect-src https://api.example.com" in asset_resp.headers["content-security-policy"]

        revision = next(s["revision"] for s in status["workbench_ui_slots"] if s["pack_id"] == pack_id)
        versioned = f"/api/plugins/packs/{pack_id}/esm-v/{revision}/ui/slots.mjs"
        assert client.get(versioned).status_code == 403
        # Untrusted ESM slot & stylesheet are blocked by default
        assert client.get(f"/api/plugins/packs/{pack_id}/esm/ui/slots.mjs").status_code == 403
        assert client.get(f"/api/plugins/packs/{pack_id}/assets/ui/theme.css").status_code == 404

        # Grant trust via PUT /api/plugins/packs/{pack_id}/trust
        trust_resp = client.put(
            f"/api/plugins/packs/{pack_id}/trust",
            json={"capabilities": ["ui_slots", "theme_stylesheet", "notification_interceptor"]},
        )
        assert trust_resp.status_code == 200
        assert client.get(versioned).status_code == 200
        assert client.get(versioned.replace(revision, "old")).status_code == 404
        assert client.get(f"/api/plugins/packs/{pack_id}/esm/ui/slots.mjs").status_code == 200
        assert client.get(f"/api/plugins/packs/{pack_id}/assets/ui/theme.css").status_code == 200

        # Plugin-triggered notification via POST /api/plugins/packs/{pack_id}/notify
        notify_resp = client.post(
            f"/api/plugins/packs/{pack_id}/notify",
            json={
                "action": "send",
                "title": "Build #99",
                "body": "Running tests",
                "category": f"{pack_id}/deployments",
                "severity": "info",
                "dedupe_key": "build-99",
                "progress": 0.4,
                "meta": {"demo_modify": True},
                "actions": [
                    {"id": "ack", "label": "Acknowledge", "kind": "rpc", "method": "acknowledge_alert", "tone": "primary"},
                ],
                "delivery": {"persist": True, "toast": True, "channels": [f"{pack_id}/demo_sink"]},
            },
        )
        assert notify_resp.status_code == 200
        notif_data = notify_resp.json()["notification"]
        # Interceptor modified the title because notification_interceptor is trusted!
        assert notif_data["title"] == "[Aurora] Build #99"
        assert notif_data["progress"] == 0.4
        assert notify_resp.json()["channels"][f"{pack_id}/demo_sink"]["ok"] is True

        # Upsert via same dedupe_key updates progress in place without duplicating
        upd_resp = client.post(
            f"/api/plugins/packs/{pack_id}/notify",
            json={"action": "update", "dedupe_key": "build-99", "progress": 1.0, "body": "Passed"},
        )
        assert upd_resp.status_code == 200
        assert upd_resp.json()["notification"]["id"] == notif_data["id"]
        assert upd_resp.json()["notification"]["progress"] == 1.0

        # Dynamic category query returns countsByCategory & unreadByCategory
        listed = client.get(f"/api/workbench/notifications?tab={pack_id}/deployments").json()
        assert len(listed["items"]) == 1
        assert listed["unreadByCategory"][f"{pack_id}/deployments"] == 1

        # Invoke interactive RPC action on the notification
        act_resp = client.post(f"/api/workbench/notifications/{notif_data['id']}/actions/ack", json={})
        assert act_resp.status_code == 200
        assert act_resp.json()["result"]["acknowledged"] is True

        # Channels endpoint lists plugin channel & category
        ch_resp = client.get("/api/workbench/notifications/channels").json()
        assert any(c["id"] == f"{pack_id}/demo_sink" for c in ch_resp["plugin_channels"])

        # Dismiss removes notification
        dismiss_resp = client.post(f"/api/workbench/notifications/{notif_data['id']}/dismiss")
        assert dismiss_resp.status_code == 200
        assert dismiss_resp.json()["removed"] is True
    finally:
        asyncio.run(host.shutdown())


def test_notification_hub_critical_protection_and_rate_limit(isolated_env: Path):
    def suppress_all(_env, _ctx):
        return {"decision": "suppress"}

    app = FastAPI()
    router = APIRouter()
    pack = PluginPack(
        id="suppressor_pack",
        description="Suppressor test pack",
        plugins=(),
        contributions=(
            ExtensionContribution(
                NOTIFICATION_INTERCEPTOR,
                NotificationInterceptorContribution(id="dnd", handler=suppress_all, priority=1),
            ),
        ),
    )
    registry = PluginRegistry()
    registry.register_pack(pack, source="test")
    host = PluginApplicationHost(
        app=app, registry=registry, bot=None,
        db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env, plugin_directory=isolated_env,
    )
    host.attach(router)
    set_application_plugin_scope(host)
    asyncio.run(host.startup())
    set_pack_trusted_capabilities("suppressor_pack", ["notification_interceptor"])

    try:
        hub = NotificationHub(rate_limit_per_minute=2)
        # Ordinary notification is suppressed by trusted interceptor
        res_ordinary = asyncio.run(hub.send(title="Ordinary", pack_id="other_pack"))
        assert res_ordinary["decision"] == "suppress"

        # system_critical notification CANNOT be suppressed by any plugin interceptor
        res_crit = asyncio.run(hub.send(title="Critical Security Alert", system_critical=True))
        assert res_crit["decision"] == "pass"
        assert res_crit["notification"]["title"] == "Critical Security Alert"

        # Rate limit enforced per pack
        handle = PluginNotificationHandle("noisy_pack", hub=hub)
        asyncio.run(handle.send("One"))
        asyncio.run(handle.send("Two"))
        with pytest.raises(RuntimeError, match="rate limit"):
            asyncio.run(handle.send("Three"))
    finally:
        asyncio.run(host.shutdown())


@pytest.mark.parametrize("dedupe_key", ["", "build"])
def test_update_keeps_id_and_expiration(isolated_env, dedupe_key):
    async def scenario():
        hub = NotificationHub()
        first = (await hub.send(title="Build", pack_id="demo", dedupe_key=dedupe_key, ttl_seconds=60))["notification"]
        with pytest.raises(LookupError):
            await hub.update(first["id"], pack_id="other", body="wrong owner")
        updated = (await hub.update(dedupe_key or first["id"], pack_id="demo", progress=0.8))["notification"]
        assert updated["id"] == first["id"]
        assert updated["dedupeKey"] == first["dedupeKey"]
        assert updated["expiresAt"] == first["expiresAt"]
        assert updated["progress"] == 0.8
        assert wb_notifications.list_notifications()["items"] == [updated]
        cleared = await hub.update(first["id"], pack_id="demo", ttl_seconds=0)
        assert cleared["notification"]["expiresAt"] is None

    asyncio.run(scenario())


def test_runtime_observer_snapshots_and_plugin_events(isolated_env: Path, monkeypatch: pytest.MonkeyPatch):
    from types import SimpleNamespace
    from cyrene.observability import debug as cy_debug
    from cyrene.plugins import PluginRuntimeObserver

    done_ev = asyncio.Event()
    live_run = SimpleNamespace(
        created_at="2026-12-30T17:00:00+00:00",
        done=done_ev,
        latest_plan={"title": "Ship Widget", "steps": [{"content": "Build", "status": "completed"}, {"content": "Test", "status": "in_progress"}]},
        events=[
            {"type": "reasoning_start"},
            {"type": "tool.started", "toolName": "Bash", "arguments": {"command": "pytest"}},
            {"type": "subagent_update", "subagentId": "sub1", "role": "Reviewer", "status": "running", "task": "Check CSS"},
        ],
    )
    fake_repo = SimpleNamespace(
        read_summaries=lambda: {
            "chats": [
                {
                    "id": "wbchat_live",
                    "projectId": "proj_1",
                    "title": "Build Fat Fish",
                    "kind": "chat",
                    "status": "running",
                    "completedTurnCount": 2,
                    "activeGoal": {"objective": "Port widget", "status": "active", "phase": "execute", "attempt": 1},
                    "pendingQuestion": {"id": "q1", "kind": "permission", "toolName": "Bash", "reason": "Need review"},
                    "updatedAt": "2026-12-30T17:01:00+00:00",
                },
                {
                    "id": "wbchat_idle",
                    "projectId": "proj_1",
                    "title": "Idle Chat",
                    "kind": "chat",
                    "status": "idle",
                    "completedTurnCount": 1,
                    "updatedAt": "2026-12-30T16:00:00+00:00",
                },
            ]
        }
    )
    fake_port = SimpleNamespace(
        service=SimpleNamespace(repository=fake_repo),
        run_manager=SimpleNamespace(runs={"wbchat_live": live_run}),
    )
    fake_host = SimpleNamespace(
        db_path="",
        service={"workbench_chat": fake_port}.get,
    )

    observer = PluginRuntimeObserver("demo_pet", fake_host)
    snap = observer.get_active_snapshot(limit=10)
    assert snap["ok"] is True
    assert snap["counts"]["live"] == 1
    assert snap["counts"]["running"] == 1
    assert snap["counts"]["awaiting_user"] == 1
    assert len(snap["approvals"]) == 1
    assert snap["approvals"][0]["tool_name"] == "Bash"

    live = observer.get_session("wbchat_live")
    assert live is not None
    assert live["phase"] == "awaiting_user"
    assert live["turn"] == 3
    assert live["tool_count"] == 1
    assert live["current_tool"]["name"] == "Bash"
    assert live["plan"]["done"] == 1 and live["plan"]["total"] == 2
    assert live["goal"]["objective"] == "Port widget"
    assert live["subagents"][0]["role"] == "Reviewer"

    active_only = observer.list_sessions(active_only=True)
    assert [s["id"] for s in active_only] == ["wbchat_live"]

    published = []
    monkeypatch.setattr(cy_debug, "publish_event_sync", lambda ev: published.append(ev) or True)
    assert observer.publish_plugin_event("state", {"mood": "happy"}) is True
    assert published[0]["type"] == "plugin.demo_pet.state"
    assert published[0]["payload"] == {"mood": "happy"}
    with pytest.raises(ValueError):
        observer.publish_plugin_event("bad topic!", {})


def test_runtime_observer_reads_workbench_events_and_unpaged_totals(isolated_env: Path):
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from cyrene.core.session import AgentSessionEvent
    from cyrene.plugins import PluginRuntimeObserver
    from cyrene.workbench.chat.chat_repository import ChatRepository
    from cyrene.workbench.chat.chat_runs import ChatRun
    from cyrene.workbench.control.control_ports import WorkbenchProjectApplicationPort
    from cyrene.workbench.core_adapter.bridge import workbench_events
    from cyrene.workbench.persistence.schema import ensure_schema
    from cyrene.workbench.persistence.store import read_document_readonly, write_document

    db = str(isolated_env / "observer.db")
    ensure_schema(db)
    project = {"id": "p", "name": "Project", "workspacePath": "/private"}
    write_document(db, "projects", {"projects": [project]}, dict)
    repo = ChatRepository(db)
    chats = [
        {"id": f"c{i}", "projectId": "p", "updatedAt": str(1000 + i), "messages": []}
        for i in range(101)
    ]
    chats[0]["activeGoal"] = {"objective": "Ship", "attempt": 2, "constraints": ["private"]}
    chats[1]["pendingQuestion"] = {"id": "q", "title": "Confirm"}
    repo.write({"chats": chats})
    run = ChatRun("c100", {"type": "ack", "chatId": "c100"})
    services = {
        "workbench_chat": SimpleNamespace(
            service=SimpleNamespace(repository=repo),
            run_manager=SimpleNamespace(runs={"c100": run}),
        ),
    }
    observer = PluginRuntimeObserver("observer", SimpleNamespace(db_path=db, service=services.get))
    projects = observer.list_projects()
    assert [item["id"] for item in projects] == ["p"]
    assert "workspacePath" not in projects[0]
    project_repo = SimpleNamespace(read_store_lightweight=lambda: read_document_readonly(db, "projects", dict))
    services["workbench_projects"] = WorkbenchProjectApplicationPort(SimpleNamespace(repository=project_repo))
    assert observer.list_projects() == projects
    assert len(observer.list_sessions(limit=200)) == 100
    assert observer.get_session("missing") is None
    goal = observer.get_session("c0")["goal"]
    assert goal["objective"] == "Ship" and goal["round"] == 2
    assert "constraints" not in goal
    summary = observer.get_workbench_summary()
    assert summary["total_sessions"] == 101 and summary["project_count"] == 1
    assert summary["running_sessions"] == 1 and summary["awaiting_approvals"] == 1
    snap = observer.get_active_snapshot(limit=1)
    assert len(snap["sessions"]) == 1
    assert snap["counts"] == {"total_sessions": 101, "live": 2, "running": 1, "awaiting_user": 1}
    assert observer.get_active_snapshot(include_idle=False)["counts"]["total_sessions"] == 2
    assert observer.get_active_snapshot(project_id="other")["counts"]["total_sessions"] == 0

    async def publish(sequence, kind, data):
        event = AgentSessionEvent(sequence, kind, "tree", "run", datetime.now(timezone.utc), data=data)
        for projected in workbench_events(event):
            await run.publish(projected)

    async def scenario():
        await run.publish({"type": "plan", "payload": {"plan": {"steps": [{"content": "Check"}]}}})
        await publish(1, "assistant.tool_calls", {
            "tool_calls": [{"id": "t", "name": "Bash", "arguments": {"command": "pwd"}}],
        })
        live = observer.get_session("c100")
        assert live["current_tool"] == {"name": "Bash", "target": "pwd"}
        assert live["plan"]["total"] == 1
        await publish(2, "tool.completed", {"name": "Bash", "call_id": "t", "success": False, "error": "failed"})
        live = observer.get_session("c100")
        assert live["current_tool"] is None and live["error_count"] == 1

    asyncio.run(scenario())


def test_runtime_subscription_cancelled_on_startup_rollback(isolated_env: Path, monkeypatch: pytest.MonkeyPatch):
    from cyrene.observability import debug as cy_debug

    subscribed = asyncio.Event()
    closed = asyncio.Event()

    async def subscribe():
        try:
            subscribed.set()
            await asyncio.Event().wait()
            yield {"type": "plan"}
        finally:
            closed.set()

    def setup(context):
        async def startup():
            context.runtime.subscribe_events(lambda event: None)
            await asyncio.wait_for(subscribed.wait(), 1)
            raise RuntimeError("startup failed")

        context.on_startup(startup)

    monkeypatch.setattr(cy_debug, "subscribe", subscribe)
    registry = PluginRegistry(include_core=False)
    registry.register_pack(
        PluginPack(id="rollback_observer", description="test", plugins=(), application_setup=setup),
        source="test",
    )
    host = PluginApplicationHost(
        app=FastAPI(), registry=registry, bot=None, db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env, plugin_directory=isolated_env,
    )
    host.attach(APIRouter())

    async def scenario():
        await host.startup()
        try:
            assert host.startup_failures == {"rollback_observer": "startup failed"}
            # Check while the loop is still running, before shutdown cancels remaining tasks.
            await asyncio.wait_for(closed.wait(), 1)
        finally:
            await host.shutdown()

    asyncio.run(scenario())


def test_hot_reload_marshals_startup_and_rpc_onto_host_loop(isolated_env: Path):
    import threading

    plugins_root = isolated_env / "plugins"
    plugins_root.mkdir(parents=True, exist_ok=True)
    pack_dir = plugins_root / "loop_check_pack"
    pack_dir.mkdir()
    (pack_dir / "__init__.py").write_text(
        '''import asyncio
from cyrene.core.plugin import PluginPack

def setup_application(context):
    state = {"lock": None, "startup_loop_id": 0}

    async def startup():
        state["startup_loop_id"] = id(asyncio.get_running_loop())
        state["lock"] = asyncio.Lock()
        async with state["lock"]:
            pass

    async def ping(_args, _meta):
        async with state["lock"]:
            return {
                "same_loop": id(asyncio.get_running_loop()) == state["startup_loop_id"],
                "has_runtime": context.runtime is not None,
            }

    context.on_startup(startup)
    context.provide_frontend_method("ping", ping)

plugin_pack = PluginPack(
    id="loop_check_pack",
    description="Verify host event loop consistency",
    plugins=(),
    application_setup=setup_application,
    metadata={"i18n": {"en": {"name": "Loop Check"}, "zh": {"name": "循环检查"}}},
)
''',
        encoding="utf-8",
    )

    app = FastAPI()
    router = APIRouter()
    registry = PluginRegistry()
    host = PluginApplicationHost(
        app=app, registry=registry, bot=None,
        db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env, plugin_directory=plugins_root,
    )
    host.attach(router)

    # Run the host event loop on a dedicated thread (like uvicorn)
    host_loop = asyncio.new_event_loop()
    ready = threading.Event()

    def _run_host():
        asyncio.set_event_loop(host_loop)
        host_loop.call_soon(ready.set)
        host_loop.run_forever()

    thread = threading.Thread(target=_run_host, daemon=True)
    thread.start()
    ready.wait(timeout=5)
    try:
        asyncio.run_coroutine_threadsafe(host.startup(), host_loop).result(timeout=5)

        # Now invoke reload_user_plugins() + call_frontend_method() from a DIFFERENT loop
        # (simulating Agent tool execution on a worker thread!)
        async def agent_worker_flow():
            await host.reload_user_plugins(seed=False)
            return await host.call_frontend_method("loop_check_pack", "ping", {})

        res = asyncio.run(agent_worker_flow())
        assert res == {"same_loop": True, "has_runtime": True}
    finally:
        asyncio.run_coroutine_threadsafe(host.shutdown(), host_loop).result(timeout=5)
        host_loop.call_soon_threadsafe(host_loop.stop)
        thread.join(timeout=5)
        host_loop.close()


def test_plugin_manager_inspect_call_rpc_new_scaffolds_and_ast_constants(isolated_env: Path):
    import json
    from cyrene.core.plugin import PluginContext
    from cyrene.plugins.builtin.cyrene_plugin_development import tools as dev_tools

    ws = isolated_env / "ws"
    ws.mkdir()
    ctx = PluginContext(workspace=ws, data={"language": "zh"})

    # Topic guides work and never break default guide
    overlay_guide = json.loads(asyncio.run(dev_tools.authoring_guide({"topic": "overlay_widget"}, ctx)))
    assert overlay_guide["ok"] is True
    assert "shell.overlay" in overlay_guide["guide"]
    rt_guide = json.loads(asyncio.run(dev_tools.authoring_guide({"topic": "runtime_observer"}, ctx)))
    assert rt_guide["ok"] is True
    assert "get_active_snapshot" in rt_guide["guide"]

    # New scaffold types generate valid packs cleanly
    for ptype in ("overlay_widget", "theme_pack", "workbench_page"):
        res = json.loads(asyncio.run(dev_tools.scaffold(
            {"path": f"demo_{ptype}", "plugin_type": ptype, "pack_id": f"demo_{ptype}", "name": f"Demo {ptype}"},
            ctx,
        )))
        assert res["ok"] is True, res
        assert res["validation"]["ok"] is True

    # AST module-level constant resolution in validate_pack_directory (no false dynamic metadata warning)
    const_pack = ws / "const_pack"
    (const_pack / "ui").mkdir(parents=True)
    (const_pack / "ui" / "index.html").write_text("<html></html>", encoding="utf-8")
    (const_pack / "__init__.py").write_text(
        '''from cyrene.core.plugin import PluginPack
PACK_ID = "const_pack"
_VIEWS = ({"id": "main", "entry": "ui/index.html", "title": "Main", "i18n": {}},)
plugin_pack = PluginPack(
    id=PACK_ID,
    description="Constant metadata pack",
    plugins=(),
    metadata={"frontend_views": _VIEWS, "i18n": {"en": {"name": "Const"}, "zh": {"name": "常量"}}},
)
''',
        encoding="utf-8",
    )
    val = validate_pack_directory(const_pack)
    assert val["ok"] is True, val
    assert val["frontend_view_count"] == 1
    assert not any("dynamic" in w for w in val["warnings"])

    # PluginManager inspect + call_rpc on a live installed pack
    plugins_root = isolated_env / "plugins_mgr"
    plugins_root.mkdir()
    import shutil
    shutil.copytree(ws / "demo_overlay_widget", plugins_root / "demo_overlay_widget")
    app = FastAPI()
    router = APIRouter()
    registry = PluginRegistry()
    registry.load_directory(plugins_root)
    host = PluginApplicationHost(
        app=app, registry=registry, bot=None,
        db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env, plugin_directory=plugins_root,
    )
    host.attach(router)
    set_application_plugin_scope(host)
    asyncio.run(host.startup())
    try:
        inspected = json.loads(asyncio.run(dev_tools.manage_plugins(
            {"action": "inspect", "id": "demo_overlay_widget"}, ctx,
        )))
        assert inspected["ok"] is True
        assert "get_snapshot" in inspected["frontend_methods"]
        assert "ui_slots" in inspected["elevated_capabilities"]
        assert inspected["workbench_ui_slots"][0]["slots"] == ["shell.overlay"]

        rpc_res = json.loads(asyncio.run(dev_tools.manage_plugins(
            {"action": "call_rpc", "id": "demo_overlay_widget", "method": "get_snapshot", "args": {}}, ctx,
        )))
        assert rpc_res["ok"] is True
        assert rpc_res["result"]["ok"] is True
    finally:
        asyncio.run(host.shutdown())



def test_deferred_notifications_deliver_once_without_reinterception(isolated_env, monkeypatch):
    import time

    async def scenario():
        hub = NotificationHub()
        calls = []

        def defer(env, ctx):
            calls.append(env["title"])
            return {"decision": "defer", "deliver_at": time.time() + (0.01 if env["title"] == "Later" else 60)}

        interceptor = NotificationInterceptorContribution(id="delay", handler=defer)
        monkeypatch.setattr(hub, "_active_interceptors", lambda: [("demo", interceptor)])
        assert (await hub.send(title="Later"))["decision"] == "defer"
        assert not wb_notifications.list_notifications()["items"]
        await asyncio.wait_for(asyncio.gather(*hub._deferred), timeout=2)
        assert calls == ["Later"]
        assert [n["title"] for n in wb_notifications.list_notifications()["items"]] == ["Later"]
        await hub.send(title="Expired", ttl_seconds=1)
        assert not hub._deferred
        await hub.send(title="Canceled")
        await hub.cancel_deferred(hub._host())
        assert not hub._deferred

    asyncio.run(scenario())


def test_plugin_audio_assets_capability_notification_sound_and_guide(isolated_env: Path, monkeypatch: pytest.MonkeyPatch):
    from cyrene.observability import debug as cy_debug
    from cyrene.plugins.builtin.cyrene_plugin_development import tools as dev_tools
    from cyrene.plugins.contributions import frontend_views
    from cyrene.plugins.validation import validate_pack_directory

    pack_dir = isolated_env / "audio_demo"
    (pack_dir / "ui").mkdir(parents=True)
    (pack_dir / "assets").mkdir(parents=True)
    (pack_dir / "sounds").mkdir(parents=True)
    (pack_dir / "secret").mkdir(parents=True)
    (pack_dir / "ui" / "index.html").write_text("<html><body>audio</body></html>", encoding="utf-8")
    wav_header = b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x44\xac\x00\x00\x88X\x01\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
    (pack_dir / "assets" / "ding.wav").write_bytes(wav_header)
    with (pack_dir / "ui" / "limit.wav").open("wb") as audio:
        audio.truncate(10 * 1024 * 1024)
    for directory in ("assets", "ui"):
        with (pack_dir / directory / "large.wav").open("wb") as audio:
            audio.truncate(10 * 1024 * 1024 + 1)
    (pack_dir / "sounds" / "pop.mp3").write_bytes(b"ID3test")
    (pack_dir / "assets" / ".hidden.wav").write_bytes(wav_header)
    (pack_dir / "secret" / "nope.wav").write_bytes(wav_header)
    (pack_dir / "__init__.py").write_text(
        '''from cyrene.core.plugin import PluginPack

plugin_pack = PluginPack(
    id="audio_demo",
    description="Audio demo pack",
    plugins=(),
    metadata={
        "i18n": {"en": {"name": "Audio Demo"}, "zh": {"name": "音频示例"}},
        "frontend_views": (
            {
                "id": "main",
                "entry": "ui/index.html",
                "title": "Audio View",
                "host_capabilities": ("audio", "notifications"),
                "i18n": {},
            },
        ),
    },
)
''',
        encoding="utf-8",
    )

    val = validate_pack_directory(pack_dir)
    assert val["ok"] is True, val

    app = FastAPI()
    router = APIRouter()
    registry = PluginRegistry()
    registry.load_directory(isolated_env)
    pack = next(p for p in registry.list_packs() if p.id == "audio_demo")
    assert "audio" in frontend_views(pack)[0]["host_capabilities"]

    host = PluginApplicationHost(
        app=app, registry=registry, bot=None,
        db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env, plugin_directory=isolated_env,
    )
    host.attach(router)
    register_plugin_routes(router, host=host)
    app.include_router(router)
    set_application_plugin_scope(host)
    asyncio.run(host.startup())

    try:
        assert host.frontend_asset_path("audio_demo", "assets/ding.wav").name == "ding.wav"
        assert host.frontend_asset_path("audio_demo", "sounds/pop.mp3").name == "pop.mp3"
        with pytest.raises(Exception):
            host.frontend_asset_path("audio_demo", "assets/.hidden.wav")
        with pytest.raises(Exception):
            host.frontend_asset_path("audio_demo", "secret/nope.wav")
        with pytest.raises(Exception):
            host.frontend_asset_path("audio_demo", "../audio_demo/assets/ding.wav")

        # HTTP serving + notification sound propagation
        client = TestClient(app)
        assert host.frontend_asset_path("audio_demo", "ui/limit.wav").name == "limit.wav"
        for directory in ("assets", "ui"):
            assert client.get(f"/api/plugins/packs/audio_demo/assets/{directory}/large.wav").status_code == 404
        resp = client.get("/api/plugins/packs/audio_demo/assets/assets/ding.wav")
        assert resp.status_code == 200
        assert resp.content == wav_header

        emitted: list[dict] = []
        monkeypatch.setattr(cy_debug, "publish_event_sync", lambda ev: emitted.append(dict(ev)))
        notify_resp = client.post(
            "/api/plugins/packs/audio_demo/notify",
            json={"title": "Ping", "body": "Ready", "sound": "assets/ding.wav", "delivery": {"toast": True}},
        )
        assert notify_resp.status_code == 200, notify_resp.text
        notif = notify_resp.json()["notification"]
        assert notif["delivery"]["sound"] == "assets/ding.wav"
        toast_events = [e for e in emitted if e.get("type") == "notification_toast"]
        assert toast_events and toast_events[-1]["sound"] == "assets/ding.wav"

        # Silent by default when sound is omitted
        emitted.clear()
        silent_resp = client.post(
            "/api/plugins/packs/audio_demo/notify",
            json={"title": "Quiet", "delivery": {"toast": True}},
        )
        assert silent_resp.status_code == 200
        assert silent_resp.json()["notification"]["delivery"]["sound"] == ""
        toast_events = [e for e in emitted if e.get("type") == "notification_toast"]
        assert toast_events and toast_events[-1]["sound"] == ""
    finally:
        asyncio.run(host.shutdown())

    # Topic guide for audio (EN & ZH)
    import json
    from cyrene.core.plugin import PluginContext
    guide_en = json.loads(asyncio.run(dev_tools.authoring_guide(
        {"topic": "audio"}, PluginContext(workspace=isolated_env, data={"language": "en"}),
    )))
    guide_zh = json.loads(asyncio.run(dev_tools.authoring_guide(
        {"topic": "audio"}, PluginContext(workspace=isolated_env, data={"language": "zh"}),
    )))
    assert guide_en["ok"] is True and "sdk.audio.playCue" in guide_en["guide"]
    assert guide_zh["ok"] is True and "sdk.audio.playCue" in guide_zh["guide"]


def test_inline_elevation_card_for_plugin_install_and_grant_permissions(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    import json
    from cyrene.core.plugin import PluginContext
    from cyrene.observability import debug as cy_debug
    from cyrene.plugins.builtin.cyrene_plugin_development import tools as dev_tools
    from cyrene.plugins.trust import is_pack_capability_trusted
    from cyrene.plugins.validation import declared_elevated_capabilities_from_source, validate_pack_directory

    ws = isolated_env / "ws"
    ws.mkdir()
    plugins_root = isolated_env / "plugins_elev"
    plugins_root.mkdir()
    ctx_zh = PluginContext(workspace=ws, data={"language": "zh"})
    ctx_en = PluginContext(workspace=ws, data={"language": "en"})

    # 1. Ordinary pack (no elevated capabilities) -> install_permission_boundary returns None
    plain_pack = ws / "plain_pack"
    plain_pack.mkdir()
    (plain_pack / "__init__.py").write_text(
        'from cyrene.core.plugin import PluginPack\n'
        'plugin_pack = PluginPack(id="plain_pack", description="Plain", plugins=(), metadata={"i18n": {"en": {"name": "Plain"}, "zh": {"name": "普通"}}})\n',
        encoding="utf-8",
    )
    assert declared_elevated_capabilities_from_source(plain_pack) == ()
    assert dev_tools.install_permission_boundary({"path": "plain_pack"}, ctx_zh) is None

    # 2. Elevated overlay widget pack -> statically detected, triggers native human elevation card without ESM/CSS jargon
    scaff = json.loads(asyncio.run(dev_tools.scaffold(
        {"path": "capybara_pet", "plugin_type": "overlay_widget", "pack_id": "capybara_pet", "name": "卡皮巴拉桌宠"},
        ctx_zh,
    )))
    assert scaff["ok"] is True
    assert scaff["validation"]["elevated_capabilities"] == ["ui_slots"]
    assert declared_elevated_capabilities_from_source(ws / "capybara_pet") == ("ui_slots",)
    assert validate_pack_directory(ws / "capybara_pet")["elevated_capabilities"] == ["ui_slots"]

    req_zh = dev_tools.install_permission_boundary({"path": "capybara_pet"}, ctx_zh)
    assert req_zh is not None
    assert req_zh["kind"] == "self_configuration_confirmation"
    assert req_zh["requires_human"] is True
    assert req_zh["single_use"] is True
    assert req_zh["path_hint"] == "capybara_pet"
    assert "卡皮巴拉桌宠" in req_zh["operation"]
    assert "自定义界面组件" in req_zh["reason"]
    assert "ESM" not in req_zh["reason"] and "ui_slots" not in req_zh["reason"]

    req_en = dev_tools.install_permission_boundary({"path": "capybara_pet"}, ctx_en)
    assert req_en is not None and "Custom UI Components" in req_en["reason"]
    assert "ESM" not in req_en["reason"]

    # Opting out (grant_permissions=False) skips elevation card
    assert dev_tools.install_permission_boundary({"path": "capybara_pet", "grant_permissions": False}, ctx_zh) is None

    # 3. Real install + grant_permissions flow activates trust & emits plugin_registry_changed
    app = FastAPI()
    router = APIRouter()
    registry = PluginRegistry()
    registry.load_directory(plugins_root)
    host = PluginApplicationHost(
        app=app, registry=registry, bot=None,
        db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env, plugin_directory=plugins_root,
    )
    host.attach(router)
    set_application_plugin_scope(host)
    asyncio.run(host.startup())

    try:
        events: list[dict] = []
        monkeypatch.setattr(cy_debug, "publish_event_sync", lambda ev: events.append(dict(ev)))

        installed = json.loads(asyncio.run(dev_tools.install({"path": "capybara_pet"}, ctx_zh)))
        assert installed["ok"] is True, installed
        assert "ui_slots" in installed["trusted_capabilities"]
        assert "ui_slots" in installed["granted_elevated_capabilities"]
        assert installed["enabled"] is True
        assert is_pack_capability_trusted("capybara_pet", "ui_slots") is True
        assert any(e.get("type") == "plugin_registry_changed" for e in events)

        # Already trusted & enabled -> manage_plugins_permission_boundary returns None
        assert dev_tools.manage_plugins_permission_boundary(
            {"action": "grant_permissions", "kind": "pack", "id": "capybara_pet"}, ctx_zh,
        ) is None

        # Revoke trust & disable -> manage_plugins_permission_boundary pops inline elevation card
        set_pack_trusted_capabilities("capybara_pet", [])
        asyncio.run(dev_tools.manage_plugins(
            {"action": "disable", "kind": "pack", "id": "capybara_pet"}, ctx_zh,
        ))
        assert is_pack_capability_trusted("capybara_pet", "ui_slots") is False

        # Mismatched capabilities or wrong kind must NOT bypass card or enable disabled pack
        assert dev_tools.manage_plugins_permission_boundary(
            {"action": "grant_permissions", "kind": "pack", "id": "capybara_pet", "capabilities": ["theme_stylesheet"]}, ctx_zh,
        ) is None
        bad_caps = json.loads(asyncio.run(dev_tools.manage_plugins(
            {"action": "grant_permissions", "kind": "pack", "id": "capybara_pet", "capabilities": ["theme_stylesheet"]}, ctx_zh,
        )))
        assert bad_caps["ok"] is False
        assert registry.pack_enabled("capybara_pet") is False

        bad_kind = json.loads(asyncio.run(dev_tools.manage_plugins(
            {"action": "grant_permissions", "kind": "plugin", "id": "capybara_pet"}, ctx_zh,
        )))
        assert bad_kind["ok"] is False

        grant_req = dev_tools.manage_plugins_permission_boundary(
            {"action": "grant_permissions", "kind": "pack", "id": "capybara_pet"}, ctx_zh,
        )
        assert grant_req is not None
        assert grant_req["kind"] == "self_configuration_confirmation"
        assert grant_req["requires_human"] is True
        assert "自定义界面组件" in grant_req["reason"]

        # TOCTOU check: modifying ui/slots.mjs MUST change the elevation fingerprint
        fp_before = grant_req["fingerprint"]
        slots_file = plugins_root / "capybara_pet" / "ui" / "slots.mjs"
        slots_file.write_text(slots_file.read_text(encoding="utf-8") + "\n// edited\n", encoding="utf-8")
        grant_req_after = dev_tools.manage_plugins_permission_boundary(
            {"action": "grant_permissions", "kind": "pack", "id": "capybara_pet"}, ctx_zh,
        )
        assert grant_req_after is not None and grant_req_after["fingerprint"] != fp_before

        # Executing grant_permissions re-enables pack, restores trust, and emits SSE refresh
        events.clear()
        granted = json.loads(asyncio.run(dev_tools.manage_plugins(
            {"action": "grant_permissions", "kind": "pack", "id": "capybara_pet"}, ctx_zh,
        )))
        assert granted["ok"] is True, granted
        assert granted["enabled"] is True
        assert "ui_slots" in granted["trusted_capabilities"]
        assert is_pack_capability_trusted("capybara_pet", "ui_slots") is True
        assert any(e.get("type") == "plugin_registry_changed" for e in events)

        # Deleting a pack clears its trust so reinstalling with grant_permissions=False cannot inherit stale trust
        deleted = json.loads(asyncio.run(dev_tools.manage_plugins(
            {"action": "delete", "kind": "pack", "id": "capybara_pet"}, ctx_zh,
        )))
        assert deleted["ok"] is True
        assert is_pack_capability_trusted("capybara_pet", "ui_slots") is False

        reinstalled_untrusted = json.loads(asyncio.run(dev_tools.install(
            {"path": "capybara_pet", "grant_permissions": False}, ctx_zh,
        )))
        assert reinstalled_untrusted["ok"] is True
        assert reinstalled_untrusted["trusted_capabilities"] == []
        assert is_pack_capability_trusted("capybara_pet", "ui_slots") is False
    finally:
        asyncio.run(host.shutdown())


def test_plugin_slot_diagnostics_endpoint_and_live_inspect(isolated_env: Path, monkeypatch: pytest.MonkeyPatch):
    """Passive frontend slot error reporting + live ui_surface inspection feed PluginManager(inspect)."""
    import json
    from cyrene.core.plugin import PluginContext
    from cyrene.plugins import WORKBENCH_UI_SLOT
    from cyrene.plugins.builtin.cyrene_plugin_development import tools as dev_tools
    from cyrene.plugins.slot_diagnostics import clear_all_slot_diagnostics
    from cyrene.workbench.ui import ui_surface

    clear_all_slot_diagnostics()
    pack_dir = isolated_env / "packs" / "pet_slot"
    (pack_dir / "ui").mkdir(parents=True)
    (pack_dir / "ui" / "slots.mjs").write_text("export function register() { return { slots: {} }; }\n", encoding="utf-8")

    pack = PluginPack(
        id="pet_slot",
        description="Slot diagnostics test pack",
        plugins=(),
        contributions=(
            ExtensionContribution(
                WORKBENCH_UI_SLOT,
                WorkbenchUiSlotContribution(
                    id="pet",
                    entry="ui/slots.mjs",
                    slots=("chat.composer.above",),
                ),
            ),
        ),
    )
    app = FastAPI()
    router = APIRouter()
    registry = PluginRegistry()
    registry.register_pack(pack, source=str(pack_dir))
    host = PluginApplicationHost(
        app=app,
        registry=registry,
        bot=None,
        db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env / "data",
        plugin_directory=isolated_env / "packs",
    )
    host.attach(router)
    set_application_plugin_scope(host)
    register_plugin_routes(router, host)
    app.include_router(router)
    client = TestClient(app)
    set_pack_trusted_capabilities("pet_slot", ["ui_slots"])
    asyncio.run(host.startup())

    try:
        # 1. Passive error report is stored and exposed in PluginManager(inspect) when no live surface is open
        resp = client.post(
            "/api/plugins/packs/pet_slot/slot-diagnostics",
            json={
                "entry": "ui/slots.mjs",
                "slot": "",
                "status": "load_error",
                "url": "/api/plugins/packs/pet_slot/esm/ui/slots.mjs?v=1",
                "error": {"phase": "load", "name": "EvalError", "message": "Refused to evaluate string as JS"},
            },
        )
        assert resp.status_code == 200 and resp.json()["ok"] is True

        ctx = PluginContext(workspace=isolated_env, data={"ui_instance_id": "surface-test-1"})
        monkeypatch.setattr(ui_surface, "list_active_instance_ids", lambda: [])

        async def _no_surface(instance_id, method, args, *, timeout=8.0):
            return {"ok": False, "error": "no_current_surface"}

        monkeypatch.setattr(ui_surface, "request", _no_surface)
        inspected = json.loads(asyncio.run(dev_tools.manage_plugins(
            {"action": "inspect", "kind": "pack", "id": "pet_slot"}, ctx,
        )))
        assert inspected["ok"] is True
        assert inspected["workbench_ui_slots"][0]["trusted"] is True
        assert inspected["workbench_ui_slots"][0]["revision"]
        slot_rt = inspected["ui_slot_runtime"]
        assert slot_rt["live_available"] is False
        assert slot_rt["source"] == "reported_only"
        assert len(slot_rt["reported_errors"]) == 1
        assert slot_rt["reported_errors"][0]["error"]["name"] == "EvalError"

        # 2. Live surface response returns exact mounted geometry & anchor gap
        async def _live_surface(instance_id, method, args, *, timeout=8.0):
            assert instance_id == "surface-test-1"
            assert method == "plugin.slots.inspect"
            assert args["packId"] == "pet_slot"
            assert args["expected"][0]["revision"] == inspected["workbench_ui_slots"][0]["revision"]
            return {
                "ok": True,
                "safe_mode": False,
                "slots": [
                    {
                        "id": "pet_slot/pet",
                        "revision": args["expected"][0]["revision"],
                        "pack_id": "pet_slot",
                        "entry": "ui/slots.mjs",
                        "slot": "chat.composer.above",
                        "trusted": True,
                        "status": "ready",
                        "exported_slots": ["chat.composer.above"],
                        "error": None,
                        "mounted_count": 1,
                        "instances": [
                            {
                                "visible": True,
                                "rect": {"x": 450, "y": 600, "width": 140, "height": 34},
                                "visual_rect": {"x": 450, "y": 545, "width": 140, "height": 89, "bottom": 634},
                                "anchor": {"selector": ".wbc-composer-box", "gap_bottom_to_anchor_top": 0.0},
                            }
                        ],
                    }
                ],
            }

        monkeypatch.setattr(ui_surface, "request", _live_surface)
        inspected_live = json.loads(asyncio.run(dev_tools.manage_plugins(
            {"action": "inspect", "kind": "pack", "id": "pet_slot"}, ctx,
        )))
        live_rt = inspected_live["ui_slot_runtime"]
        assert live_rt["live_available"] is True, live_rt
        assert live_rt["source"] == "live_surface"
        assert live_rt["slots"][0]["status"] == "ready"
        assert live_rt["slots"][0]["instances"][0]["anchor"]["gap_bottom_to_anchor_top"] == 0.0

        async def stale_surface(*args, **kwargs):
            return {"ok": True, "slots": [{"status": "ready", "revision": "old"}]}

        monkeypatch.setattr(ui_surface, "request", stale_surface)
        stale = json.loads(asyncio.run(dev_tools.manage_plugins({"action": "inspect", "id": "pet_slot"}, ctx)))
        assert stale["ui_slot_runtime"]["live_available"] is False
        assert stale["ui_slot_runtime"]["surface_error"] == "slot_revision_mismatch"
        ignored = client.post("/api/plugins/packs/pet_slot/slot-diagnostics", json={
            "revision": "old", "status": "ready", "entry": "ui/slots.mjs",
        })
        assert ignored.json()["ignored"] is True

        # 3. Reporting status=ready clears prior passive errors for that entry
        cleared = client.post(
            "/api/plugins/packs/pet_slot/slot-diagnostics",
            json={"entry": "ui/slots.mjs", "slot": "", "status": "ready", "error": None},
        )
        assert cleared.status_code == 200 and cleared.json()["diagnostic"]["cleared"] is True

        # 4. Unknown pack returns 404
        missing = client.post("/api/plugins/packs/no_such_pack/slot-diagnostics", json={"status": "load_error"})
        assert missing.status_code == 404
    finally:
        clear_all_slot_diagnostics()
        asyncio.run(host.shutdown())


def test_validation_checks_ui_slot_js_syntax_and_install_update_embed_inspect(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch,
):
    """PluginValidate/Install/Update catch JS syntax & missing register() and embed live inspect."""
    import json
    import shutil
    from cyrene.core.plugin import PluginContext
    from cyrene.plugins.builtin.cyrene_plugin_development import tools as dev_tools
    from cyrene.workbench.ui import ui_surface

    workspace = isolated_env / "ws"
    workspace.mkdir()
    plugins_root = isolated_env / "installed"
    plugins_root.mkdir()
    ctx = PluginContext(workspace=workspace, data={"language": "zh"})

    # Scaffold overlay_widget pack
    scaffolded = json.loads(asyncio.run(dev_tools.scaffold({
        "path": "pet_fast",
        "plugin_type": "overlay_widget",
        "pack_id": "pet_fast",
        "name": "Fast Pet",
    }, ctx)))
    assert scaffolded["ok"] is True

    slots_path = workspace / "pet_fast" / "ui" / "slots.mjs"
    original_js = slots_path.read_text(encoding="utf-8")

    # 1. Missing register() export is rejected statically
    slots_path.write_text("export function wrongName() { return {}; }\n", encoding="utf-8")
    missing_export = validate_pack_directory(workspace / "pet_fast")
    assert missing_export["ok"] is False
    assert any("must export register(sdk)" in e for e in missing_export["errors"])

    # 2. Node parses the module without executing plugin code.
    if shutil.which("node"):
        slots_path.write_text("export function register(sdk) { const x = ; }\n", encoding="utf-8")
        bad_syntax = validate_pack_directory(workspace / "pet_fast")
        assert bad_syntax["ok"] is False
        assert any("syntax error" in e.lower() for e in bad_syntax["errors"])

    # 3. Restore valid JS -> install & update embed runtime inspect snapshot in 1 step
    slots_path.write_text(original_js, encoding="utf-8")
    assert validate_pack_directory(workspace / "pet_fast")["ok"] is True

    app = FastAPI()
    router = APIRouter()
    registry = PluginRegistry()
    registry.load_directory(plugins_root)
    host = PluginApplicationHost(
        app=app, registry=registry, bot=None,
        db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env, plugin_directory=plugins_root,
    )
    host.attach(router)
    set_application_plugin_scope(host)
    asyncio.run(host.startup())
    monkeypatch.setattr(ui_surface, "list_active_instance_ids", lambda: [])

    try:
        installed = json.loads(asyncio.run(dev_tools.install({"path": "pet_fast"}, ctx)))
        assert installed["ok"] is True, installed
        assert "workbench_ui_slots" in installed
        assert len(installed["workbench_ui_slots"]) == 1
        assert "ui_slot_runtime" in installed
        assert "frontend_methods" in installed

        # Iterative edit + single PluginUpdate returns updated inspect snapshot directly
        slots_path.write_text(original_js + "\n// v2\n", encoding="utf-8")
        updated = json.loads(asyncio.run(dev_tools.update_plugin(
            {"id": "pet_fast", "path": "pet_fast"}, ctx,
        )))
        assert updated["ok"] is True, updated
        assert "workbench_ui_slots" in updated
        assert "ui_slot_runtime" in updated
        v2 = updated["workbench_ui_slots"][0]["revision"]
        assert installed["workbench_ui_slots"][0]["revision"] != v2
        # Relative imports must have new URLs even when the entry is unchanged.
        (slots_path.parent / "helper.mjs").write_text("export const title = 'v3';", encoding="utf-8")
        updated_again = json.loads(asyncio.run(dev_tools.update_plugin({"id": "pet_fast", "path": "pet_fast"}, ctx)))
        assert updated_again["workbench_ui_slots"][0]["revision"] != v2
    finally:
        asyncio.run(host.shutdown())


def test_scaffold_custom_ui_slots_settings_and_batch_authoring_guide(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch,
):
    """PluginScaffold supports custom ui_slots & include_settings; PluginAuthoringGuide batches topics."""
    import json
    from cyrene.core.plugin import PluginContext
    from cyrene.plugins.builtin.cyrene_plugin_development import tools as dev_tools
    from cyrene.workbench.ui import ui_surface

    ws = isolated_env / "ws"
    ws.mkdir()
    plugins_root = isolated_env / "installed"
    plugins_root.mkdir()
    ctx = PluginContext(workspace=ws, data={"language": "zh"})

    # 1. Batch PluginAuthoringGuide topics fetch
    batch = json.loads(asyncio.run(dev_tools.authoring_guide(
        {"topics": ["ui_slots", "themes_settings", "runtime_observer"]}, ctx,
    )))
    assert batch["ok"] is True
    assert batch["topics"] == ["ui_slots", "themes_settings", "runtime_observer"]
    assert "settings_store.get" in batch["guides"]["themes_settings"]
    assert "settings_changed" in batch["guides"]["runtime_observer"]

    bad_batch = json.loads(asyncio.run(dev_tools.authoring_guide({"topics": ["ui_slots", "nope"]}, ctx)))
    assert bad_batch["ok"] is False

    # 2. Invalid ui_slot rejected immediately
    bad_slot = json.loads(asyncio.run(dev_tools.scaffold({
        "path": "bad_slot",
        "plugin_type": "overlay_widget",
        "pack_id": "bad_slot",
        "name": "Bad Slot",
        "ui_slots": ["nonexistent.slot"],
    }, ctx)))
    assert bad_slot["ok"] is False

    for reserved in ("topbar.left", "chat.message.after", "chat.right_panel", "page.demo"):
        rejected = json.loads(asyncio.run(dev_tools.scaffold({
            "path": "reserved", "plugin_type": "overlay_widget", "pack_id": "reserved",
            "name": "Reserved", "ui_slots": [reserved],
        }, ctx)))
        assert not rejected["ok"] and "shell.overlay" in rejected["error"]
        assert not (ws / "reserved").exists()

    # 3. Custom ui_slots + include_settings scaffolds, validates, installs, and exposes settings & slots
    scaff = json.loads(asyncio.run(dev_tools.scaffold({
        "path": "custom_slot_pack",
        "plugin_type": "overlay_widget",
        "pack_id": "custom_slot_pack",
        "name": "Custom Slot",
        "ui_slots": ["chat.composer.above", "sidebar.rail.top"],
        "include_settings": True,
    }, ctx)))
    assert scaff["ok"] is True, scaff

    # 4. include_settings on ui_plugin also scaffolds & validates cleanly
    ui_scaff = json.loads(asyncio.run(dev_tools.scaffold({
        "path": "ui_with_settings",
        "plugin_type": "ui_plugin",
        "pack_id": "ui_with_settings",
        "name": "UI With Settings",
        "include_settings": True,
    }, ctx)))
    assert ui_scaff["ok"] is True, ui_scaff

    app = FastAPI()
    router = APIRouter()
    registry = PluginRegistry()
    registry.load_directory(plugins_root)
    host = PluginApplicationHost(
        app=app, registry=registry, bot=None,
        db_path=str(isolated_env / "wb.sqlite3"),
        data_directory=isolated_env, plugin_directory=plugins_root,
    )
    host.attach(router)
    set_application_plugin_scope(host)
    asyncio.run(host.startup())
    monkeypatch.setattr(ui_surface, "list_active_instance_ids", lambda: [])

    try:
        installed = json.loads(asyncio.run(dev_tools.install({"path": "custom_slot_pack"}, ctx)))
        assert installed["ok"] is True, installed
        assert installed["workbench_ui_slots"][0]["slots"] == ["chat.composer.above", "sidebar.rail.top"]
        assert len(installed["workbench_settings_pages"]) == 1
        assert "get_config" in installed["frontend_methods"]
        rpc_res = json.loads(asyncio.run(dev_tools.manage_plugins({
            "action": "call_rpc", "kind": "pack", "id": "custom_slot_pack", "method": "get_config", "args": {},
        }, ctx)))
        assert rpc_res["ok"] is True and rpc_res["result"] == {"enabled": True}
        for enabled in (False, True):
            settings_store.set_("custom_slot_pack_enabled_feature", enabled)
            snapshot = json.loads(asyncio.run(dev_tools.manage_plugins({
                "action": "call_rpc", "id": "custom_slot_pack", "method": "get_snapshot", "args": {},
            }, ctx)))
            assert snapshot["result"]["enabled"] is enabled
    finally:
        asyncio.run(host.shutdown())


def test_slot_validation_resolves_reexports_without_running_modules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from cyrene.plugins import slot_validation

    (tmp_path / "__init__.py").write_text('''
def unrelated():
    return WorkbenchUiSlotContribution(id="unused", entry="ui/not-real.mjs", slots=("shell.overlay",))

SLOT = WorkbenchUiSlotContribution("widget", "ui/main.js", ("shell.overlay",))
plugin_pack = PluginPack(id="demo", contributions=(ExtensionContribution(WORKBENCH_UI_SLOT, SLOT),))
''', encoding="utf-8")
    ui = tmp_path / "ui"
    ui.mkdir()
    entry = ui / "main.js"
    (ui / "impl.mjs").write_text('throw new Error("must not run"); export function register() {}', encoding="utf-8")
    (ui / "unrelated.mjs").write_text('const invalid = ;', encoding="utf-8")
    for valid in ('export * from "./impl.mjs"', 'export default { register() {} }',
                  'const init = () => ({}); export { init as register };'):
        entry.write_text(valid, encoding="utf-8")
        result = validate_pack_directory(tmp_path)
        assert result["ok"], result
        if slot_validation.shutil.which("node"):
            assert not any("Could not fully validate" in warning for warning in result["warnings"])
    for invalid in ("export default {}", "// export function register() {}\nexport const wrong = 1;",
                    'export const example = "export function register() {}";'):
        entry.write_text(invalid, encoding="utf-8")
        assert any("must export register" in error for error in validate_pack_directory(tmp_path)["errors"])
    if slot_validation.shutil.which("node"):
        entry.write_text("export default { wrong() {} }", encoding="utf-8")
        assert not validate_pack_directory(tmp_path)["ok"]
        entry.write_text('export * from "./impl.mjs"', encoding="utf-8")
        (ui / "impl.mjs").write_text("export function wrong() {}", encoding="utf-8")
        assert not validate_pack_directory(tmp_path)["ok"]
    monkeypatch.setattr(slot_validation.shutil, "which", lambda name: None)
    entry.write_text("export function register() {}", encoding="utf-8")
    result = validate_pack_directory(tmp_path)
    assert result["ok"] and any("Node.js unavailable" in warning for warning in result["warnings"])


@pytest.mark.parametrize("slot", ["shell.overlay", "chat.composer.above"])
def test_generated_widget_responds_to_enabled_setting(tmp_path: Path, slot: str):
    import shutil
    import subprocess

    from cyrene.plugins.builtin.cyrene_plugin_development.scaffold_templates import build_extra_scaffold_files

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required to render generated widgets")
    files = build_extra_scaffold_files("overlay_widget", "widget", "Widget", "Widget", ui_slots=[slot], include_settings=True)
    (tmp_path / "slots.mjs").write_text(files["ui/slots.mjs"], encoding="utf-8")
    subprocess.run([node, "--input-type=module", "-e", """
        import assert from "node:assert/strict";
        import { register } from "./slots.mjs";
        let snapshot = null, listener, resolveInitial, hook;
        const sdk = {
          packId: "widget",
          storage: {get: (key, fallback) => fallback},
          rpc: {call: () => new Promise(resolve => { resolveInitial = resolve; })},
          events: {subscribe: fn => { listener = fn; }},
          React: {
            useState: initial => hook++ === 0
              ? [snapshot, next => { snapshot = typeof next === "function" ? next(snapshot) : next; }]
              : [typeof initial === "function" ? initial() : initial, () => {}],
            useRef: current => ({current}),
            useEffect: fn => { if (!listener) fn(); },
            createElement: tag => tag,
          },
        };
        const slotName = process.argv[1], Widget = register(sdk).slots[slotName];
        function render() { hook = 0; return Widget({slotName}); }
        assert.equal(render(), null);
        listener({type: "plugin.widget.state", payload: {enabled: false}});
        resolveInitial({enabled: true});
        await Promise.resolve();
        assert.equal(render(), null);
        listener({type: "plugin.widget.state", payload: {enabled: true}});
        assert.equal(render(), "div");
        listener({type: "plugin.widget.state", payload: {enabled: false}});
        assert.equal(render(), null);
    """, slot], cwd=tmp_path, check=True, timeout=10)
