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

        # Untrusted ESM slot & stylesheet are blocked by default
        assert client.get(f"/api/plugins/packs/{pack_id}/esm/ui/slots.mjs").status_code == 403
        assert client.get(f"/api/plugins/packs/{pack_id}/assets/ui/theme.css").status_code == 404

        # Grant trust via PUT /api/plugins/packs/{pack_id}/trust
        trust_resp = client.put(
            f"/api/plugins/packs/{pack_id}/trust",
            json={"capabilities": ["ui_slots", "theme_stylesheet", "notification_interceptor"]},
        )
        assert trust_resp.status_code == 200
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
