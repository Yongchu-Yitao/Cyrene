"""Tests for Plugin Topbar Islands contract, registry, validation, and HTTP API."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from cyrene.core.plugin import PluginPack, PluginRegistry
from cyrene.plugins.application import PluginApplicationHost
from cyrene.plugins.builtin.cyrene_remote_desktop import plugin_pack as remote_desktop_pack
from cyrene.plugins.contributions import topbar_islands, validate_workbench_contributions
from cyrene.plugins.topbar_islands import (
    PluginTopbarIslandHandle,
    TopbarIslandRegistry,
    get_topbar_island_registry,
)
from cyrene.plugins.validation import validate_pack_directory
from cyrene.workbench.http.plugins import plugin_registry_status, register_plugin_routes


def _make_pack(
    pack_id: str = "demo_island",
    islands: tuple[dict[str, Any], ...] = (),
    views: tuple[dict[str, Any], ...] = (
        {"id": "main", "entry": "ui/index.html", "title": "Main"},
    ),
    application_setup: Any = None,
) -> PluginPack:
    return PluginPack(
        id=pack_id,
        description="Demo pack with topbar island",
        plugins=(),
        application_setup=application_setup,
        metadata={
            "frontend_views": views,
            "topbar_islands": islands,
        },
    )


def test_topbar_islands_contribution_validation_accepts_dot_and_full() -> None:
    pack = _make_pack(
        islands=(
            {
                "id": "status_dot",
                "title": "Build",
                "width": "dot",
                "compact_fallback": "menu",
                "mode": "persistent",
                "priority": 80,
                "accent": "blue",
                "popover": {"mode": "native"},
            },
            {
                "id": "live_pill",
                "title": "Live Session",
                "width": "full",
                "compact_fallback": "dot",
                "mode": "ephemeral",
                "priority": 60,
                "accent": "green",
                "popover": {"mode": "view", "view": "main", "width": 380, "height": 300},
                "actions": (
                    {"id": "stop", "label": "Stop", "method": "demo.stop", "tone": "danger"},
                ),
            },
        )
    )
    validate_workbench_contributions(pack)
    items = topbar_islands(pack)
    assert len(items) == 2
    assert items[0]["id"] == "status_dot"
    assert items[0]["width"] == "dot"
    assert items[1]["width"] == "full"
    assert items[1]["popover"]["mode"] == "view"
    assert items[1]["popover"]["view"] == "main"


@pytest.mark.parametrize(
    "bad_island,expected",
    [
        ({"id": "bad width", "title": "X", "width": "full"}, "invalid Plugin topbar island id"),
        ({"id": "a", "title": "X", "width": "wide"}, "width must be"),
        ({"id": "a", "title": "X", "compact_fallback": "hide"}, "compact_fallback"),
        ({"id": "a", "title": "X", "mode": "always"}, "mode must be"),
        ({"id": "a", "title": "X", "accent": "rainbow"}, "accent"),
        ({"id": "a", "title": "X", "priority": 999}, "priority"),
        (
            {"id": "a", "title": "X", "popover": {"mode": "view", "view": "missing"}},
            "references missing view",
        ),
    ],
)
def test_topbar_islands_validation_rejects_invalid_configs(
    bad_island: dict[str, Any],
    expected: str,
) -> None:
    pack = _make_pack(islands=(bad_island,))
    with pytest.raises(ValueError, match=expected):
        validate_workbench_contributions(pack)


def test_static_ast_validation_catches_invalid_topbar_island_width(tmp_path: Path) -> None:
    pack_dir = tmp_path / "bad_island_pack"
    pack_dir.mkdir()
    (pack_dir / "__init__.py").write_text(
        """from cyrene.core.plugin import PluginPack
plugin_pack = PluginPack(
    id="bad_island_pack",
    description="Invalid width test",
    metadata={
        "topbar_islands": (
            {"id": "x", "title": "X", "width": "giant"},
        ),
    },
)
""",
        encoding="utf-8",
    )
    report = validate_pack_directory(pack_dir)
    assert report["ok"] is False
    assert any("width" in err for err in report["errors"])


def test_registry_sanitizes_expires_and_emits_events(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "cyrene.plugins.topbar_islands._publish_island_event",
        lambda pack_id, island_id, state: events.append(
            {"pack_id": pack_id, "island_id": island_id, "state": state}
        ),
    )
    registry = TopbarIslandRegistry()
    handle = PluginTopbarIslandHandle("pack_a", registry=registry)
    saved = handle.update(
        "build",
        label="A" * 100,
        badge="B" * 40,
        tone="invalid_tone",
        indicator="pulse",
        progress=1.8,
        ttl_ms=1000,
        popover_data={"subtitle": "sub", "metrics": [{"label": "CPU", "value": "12%"}]},
    )
    assert saved is not None
    assert len(saved["label"]) == 48
    assert len(saved["badge"]) == 20
    assert saved["tone"] == ""
    assert saved["progress"] == 1.0
    assert saved["key"] == "pack_a/build"
    assert len(events) == 1 and events[0]["state"] is not None

    snap = registry.snapshot(["pack_a"])
    assert "pack_a/build" in snap
    assert registry.snapshot(["other_pack"]) == {}

    # Simulate expiry
    registry._states["pack_a/build"]["expires_at"] = int(time.time() * 1000) - 5
    assert registry.snapshot(["pack_a"]) == {}

    handle.update("build", label="Live")
    assert handle.dismiss("build") is True
    assert events[-1]["state"] is None


def test_registry_clear_pack_and_prune_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("cyrene.plugins.topbar_islands._publish_island_event", lambda *a, **k: None)
    registry = TopbarIslandRegistry()
    registry.update("pack_a", "i1", {"label": "A"})
    registry.update("pack_b", "i2", {"label": "B"})
    assert registry.prune_unavailable(["pack_a"]) == 1
    assert list(registry.snapshot().keys()) == ["pack_a/i1"]
    assert registry.clear_pack("pack_a") == 1
    assert registry.snapshot() == {}


@pytest.mark.asyncio
async def test_application_host_wires_topbar_island_handle_and_http_routes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("cyrene.plugins.topbar_islands._publish_island_event", lambda *a, **k: None)
    global_reg = get_topbar_island_registry()
    global_reg.clear()
    captured_handles: list[Any] = []

    def setup(ctx: Any) -> None:
        captured_handles.append(ctx.topbar_island)
        ctx.topbar_island.update("status", label="Connected", badge="18ms", tone="green", indicator="pulse")

    pack = _make_pack(
        pack_id="live_demo",
        islands=(
            {
                "id": "status",
                "title": "Demo",
                "width": "full",
                "compact_fallback": "dot",
                "mode": "ephemeral",
                "priority": 70,
                "accent": "green",
                "popover": {"mode": "native", "view": "main"},
            },
        ),
        application_setup=setup,
    )
    registry = PluginRegistry()
    registry.register_pack(pack, source=str(tmp_path))
    app = FastAPI()
    router = APIRouter()
    host = PluginApplicationHost(
        app=app,
        registry=registry,
        bot=None,
        db_path=str(tmp_path / "db.sqlite"),
        data_directory=tmp_path,
        plugin_directory=tmp_path,
        _router_ensured=True,
    )
    host.attach(router)
    register_plugin_routes(router, host)
    app.include_router(router)
    await host.startup()

    assert len(captured_handles) == 1
    shell_payload = plugin_registry_status(host, view="shell")
    assert any(item["key"] == "live_demo/status" for item in shell_payload["topbar_islands"])
    assert shell_payload["topbar_island_states"]["live_demo/status"]["label"] == "Connected"

    # Update live state after status cache is populated; must NOT serve stale cached state
    captured_handles[0].update("status", label="Updated", badge="9ms")
    fresh_payload = plugin_registry_status(host, view="shell")
    assert fresh_payload["topbar_island_states"]["live_demo/status"]["label"] == "Updated"

    client = TestClient(app)
    resp = client.get("/api/plugins/topbar-islands")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["states"]["live_demo/status"]["badge"] == "9ms"

    # Stopping pack clears its live topbar island state
    await host.shutdown()
    assert global_reg.snapshot() == {}


@pytest.mark.asyncio
async def test_custom_icon_asset_show_icon_dot_label_and_hot_reload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[dict[str, Any]] = []
    monkeypatch.setattr("cyrene.plugins.topbar_islands._publish_island_event", lambda *a, **k: None)
    monkeypatch.setattr("cyrene.plugins.application._publish_plugin_registry_changed", lambda rev: events.append({"rev": rev}))
    monkeypatch.setattr("cyrene.plugins.application.seed_builtin_plugin_directory", lambda _d: object())
    global_reg = get_topbar_island_registry()
    global_reg.clear()

    pack_dir = tmp_path / "plugin_impl" / "quota_demo"
    (pack_dir / "assets").mkdir(parents=True)
    (pack_dir / "assets" / "logo.svg").write_text("<svg viewBox='0 0 24 24'></svg>", encoding="utf-8")

    def write_version(pct: int, show_icon: bool) -> None:
        (pack_dir / "__init__.py").write_text(
            f'''\
from cyrene.core.plugin import PluginPack

def setup(ctx):
    def start():
        ctx.topbar_island.update(
            "quota",
            label="{pct}%",
            dot_label="{pct}%",
            tone="green",
            show_icon={show_icon!r},
        )
    ctx.on_startup(start)

plugin_pack = PluginPack(
    id="quota_demo",
    description="Quota demo",
    plugins=(),
    application_setup=setup,
    metadata={{
        "topbar_islands": (
            {{
                "id": "quota",
                "title": "Quota",
                "width": "full",
                "compact_fallback": "dot",
                "mode": "persistent",
                "priority": 70,
                "accent": "green",
                "icon_asset": "assets/logo.svg",
                "show_icon": {{"dot": False, "full": True}},
                "dot_label": "{pct}%",
            }},
        ),
    }},
)
''',
            encoding="utf-8",
        )

    write_version(99, True)
    registry = PluginRegistry(include_core=False)
    assert registry.load_directory(pack_dir.parent) == ()
    app = FastAPI()
    router = APIRouter()
    host = PluginApplicationHost(
        app=app,
        registry=registry,
        bot=None,
        db_path=str(tmp_path / "db.sqlite"),
        data_directory=tmp_path,
        plugin_directory=pack_dir.parent,
        _router_ensured=True,
    )
    host.attach(router)
    register_plugin_routes(router, host)
    app.include_router(router)
    await host.startup()

    client = TestClient(app)
    icon_resp = client.get("/api/plugins/packs/quota_demo/assets/assets/logo.svg")
    assert icon_resp.status_code == 200
    assert "<svg" in icon_resp.text
    assert client.get("/api/plugins/packs/quota_demo/assets/__init__.py").status_code == 404
    assert global_reg.snapshot()["quota_demo/quota"]["label"] == "99%"
    assert global_reg.snapshot()["quota_demo/quota"]["dot_label"] == "99%"
    assert global_reg.snapshot()["quota_demo/quota"]["show_icon"] is True

    # Hot-reload without restart
    write_version(88, False)
    _, failures = await host.reload_user_plugins()
    assert failures == ()
    assert host.restart_required_packs == ()
    assert host.pack_operational("quota_demo") is True
    state = global_reg.snapshot()["quota_demo/quota"]
    assert state["label"] == "88%"
    assert state["dot_label"] == "88%"
    assert state["show_icon"] is False
    assert len(events) >= 1
    await host.shutdown()



def test_remote_desktop_pilot_declares_valid_topbar_island() -> None:
    validate_workbench_contributions(remote_desktop_pack)
    items = topbar_islands(remote_desktop_pack)
    assert len(items) == 1
    assert items[0]["id"] == "remote_session"
    assert items[0]["width"] == "full"
    assert items[0]["compact_fallback"] == "dot"
    assert items[0]["mode"] == "ephemeral"
