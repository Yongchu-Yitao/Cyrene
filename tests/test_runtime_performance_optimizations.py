"""Focused regression tests for unified runtime performance optimizations."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient


@pytest.mark.asyncio
async def test_file_change_feed_skips_unchanged_revision_and_honors_notify(tmp_path):
    from cyrene.platform import file_change_feed as mod

    target = tmp_path / "media.sqlite3"
    target.write_bytes(b"v1")
    rev = [1]

    async def fake_awatch(*_args, **_kwargs):
        await asyncio.sleep(0.01)
        yield {("modified", str(target))}
        await asyncio.sleep(0.01)
        rev[0] = 2
        yield {("modified", str(target))}
        await asyncio.sleep(0.5)

    feed = mod.FileChangeFeed([target], revision=lambda: rev[0])
    orig_awatch = mod.awatch
    mod.awatch = fake_awatch
    try:
        async with feed.listen() as changed:
            await asyncio.wait_for(changed.wait(), timeout=1.0)
            assert rev[0] == 2
            changed.clear()
            feed.notify()
            await asyncio.wait_for(changed.wait(), timeout=0.5)
    finally:
        mod.awatch = orig_awatch


@pytest.mark.asyncio
async def test_hook_set_prefilter_noop_config_and_idle_drain(tmp_path):
    from datetime import datetime, timezone
    from cyrene.core.context import ContextStoreRouter
    from cyrene.core.hook import HookEvent, TURN_START, with_hook_prefilter

    checkpoints: list[str] = []
    calls: list[str] = []

    async def handler(event):
        calls.append(str(event.name))
        return None

    class _BoundHook:
        async def on_turn(self, event):
            calls.append(f"bound:{event.name}")
            return None

    bound_flag = [False]
    bound_plugin = with_hook_prefilter(_BoundHook().on_turn, lambda _event: bound_flag[0])

    active_flag = [False]
    plugin = with_hook_prefilter(handler, lambda _event: active_flag[0])
    def record_checkpoint(hid, stage):
        checkpoints.append((hid, stage))
        return True

    checkpoints_or_calls = record_checkpoint
    router = ContextStoreRouter(
        tmp_path / "ctx",
        plugins={"prefiltered_hook": plugin, "bound_hook": bound_plugin},
    )
    try:
        tree = router.create_tree(tree_id="t1", root_value={"role": "system", "content": "hi"})
        hooks = router.hooks_for(tree.id)
        hook_id = "hook_test_1"
        hooks.register(
            TURN_START,
            plugin,
            plugin_id="prefiltered_hook",
            hook_id=hook_id,
        )
        hooks.register(
            TURN_START,
            bound_plugin,
            plugin_id="bound_hook",
            hook_id="hook_test_bound",
        )

        # Idle hook set reports no pending work without spawning a worker thread.
        assert not hooks.has_pending_work()
        assert hooks._thread is None

        # No-op config & policy updates do not bump mutation_seq.
        seq_before = hooks._mutation_seq
        hooks.update_config(hook_id, {})
        hooks.update_failure_policy(hook_id, "open")
        assert hooks._mutation_seq == seq_before

        ev = HookEvent(
            name=TURN_START,
            tree_id=tree.id,
            time=datetime.now(timezone.utc),
            payload={"chat_id": "t1"},
        )
        # Inactive prefilter skips checkpoint & handler execution completely.
        await hooks.dispatch(
            ev,
            checkpoint=checkpoints_or_calls,
        )
        assert checkpoints == []
        assert calls == []

        # Turning prefilter active allows normal checkpoint & handler execution.
        active_flag[0] = True
        bound_flag[0] = True
        await hooks.dispatch(
            ev,
            checkpoint=checkpoints_or_calls,
        )
        assert (hook_id, "started") in checkpoints
        assert ("hook_test_bound", "started") in checkpoints
        assert calls == ["TurnStart", "bound:TurnStart"]
    finally:
        router.close()


@pytest.mark.asyncio
async def test_chat_run_stream_cursor_zero_replays_when_events_trimmed():
    from cyrene.workbench.chat.chat_runs import ChatRun, ChatRunManager

    mgr = ChatRunManager()
    run = ChatRun("c1", {"type": "ack", "runId": "r1"})
    run.seq = 505
    run.events.append({"type": "delta", "_seq": 100, "delta": "tail"})
    run.events.append({"type": "saved", "_seq": 505, "chatId": "c1"})
    run.done.set()

    lines = [json.loads(chunk) async for chunk in mgr.stream(run, cursor=0)]
    types = [item["type"] for item in lines]
    assert types == ["ack", "timeline_snapshot", "saved"]


@pytest.mark.asyncio
async def test_web_search_service_startup_is_lazy_and_ensure_started_singleflight(monkeypatch):
    from cyrene.platform import settings_store
    from cyrene.plugins.builtin.cyrene_content import search_service as mod

    svc = mod.WebSearchService()
    monkeypatch.setenv("SEARXNG_URL", "")
    monkeypatch.setattr(settings_store, "get", lambda key, default=None: "auto" if key == "web_search_backend" else default)

    start_calls = 0

    def fake_start(_port=None, _host=None):
        nonlocal start_calls
        start_calls += 1
        return "http://127.0.0.1:48999"

    monkeypatch.setattr(svc.manager, "start", fake_start)

    await svc.startup_best_effort()
    assert start_calls == 0

    url1, url2 = await asyncio.gather(svc.ensure_started(), svc.ensure_started())
    assert url1 == "http://127.0.0.1:48999"
    assert url2 == "http://127.0.0.1:48999"
    assert start_calls == 1


def test_plugins_shell_view_cache_invalidation_and_selective_gzip(tmp_path, monkeypatch):
    from cyrene.core.plugin import Plugin, PluginPack, PluginRegistry
    from cyrene.platform import settings_store
    from cyrene.plugins import PluginApplicationHost
    from cyrene.workbench.http.plugins import plugin_registry_status, register_plugin_routes
    from cyrene.workbench.webui.server import _SelectiveGZipMiddleware

    saved_visibility = {"demo/main": True}
    monkeypatch.setattr(
        settings_store,
        "get",
        lambda key, default=None: saved_visibility if key == "workbench_entry_visibility" else default,
    )

    registry = PluginRegistry(include_core=False)
    registry.register_pack(
        PluginPack(
            id="demo",
            description="demo pack",
            plugins=(
                Plugin(
                    name="demo.tool",
                    description="tool " + ("x" * 600),
                    input_schema={"type": "object", "properties": {}},
                    handler=lambda _a, _c: None,
                    kind="tool",
                ),
            ),
            metadata={"project_tools": ({"id": "main", "view": "main", "title": "Demo"},)},
        ),
        source=str(tmp_path / "plugins" / "demo"),
    )
    app = FastAPI()
    app.add_middleware(_SelectiveGZipMiddleware)
    host = PluginApplicationHost(
        app=app,
        registry=registry,
        bot=None,
        db_path=str(tmp_path / "app.db"),
        data_directory=tmp_path / "data",
        plugin_directory=tmp_path / "plugins",
    )
    register_plugin_routes(app, host)

    @app.get("/test-sse")
    async def _sse():
        async def gen():
            yield b"data: hello\n\n"
            await asyncio.sleep(0.01)
            yield b"data: world\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/test-ndjson")
    async def _ndjson():
        async def gen():
            yield b'{"ok":true}\n' * 60
        return StreamingResponse(gen(), media_type="application/x-ndjson")

    with TestClient(app) as client:
        shell = client.get("/api/plugins?view=shell")
        assert shell.status_code == 200
        shell_body = shell.json()
        assert shell_body["view"] == "shell"
        assert shell_body["packs"] == []
        assert shell_body["plugins"] == []
        assert len(shell_body["workbench_entries"]) == 1

        full = client.get("/api/plugins")
        assert full.status_code == 200
        assert full.headers.get("content-encoding") == "gzip"
        full_body = full.json()
        assert full_body["view"] == "full"
        assert len(full_body["packs"]) == 1
        assert "demo.tool" in {p["name"] for p in full_body["plugins"]}

        saved_visibility["demo/main"] = False
        refreshed = plugin_registry_status(host, view="shell")
        assert refreshed["workbench_entries"][0]["configured_visible"] is False

        sse = client.get("/test-sse")
        assert sse.headers.get("content-encoding") is None
        ndjson = client.get("/test-ndjson")
        assert ndjson.headers.get("content-encoding") is None


@pytest.mark.asyncio
async def test_ui_surface_split_snapshot_cache_returns_immediately():
    from cyrene.workbench.ui import ui_surface

    ws_calls: list[dict] = []

    class DummyWS:
        async def send_json(self, payload):
            ws_calls.append(payload)
            ui_surface.receive(
                conn,
                {
                    "type": "response",
                    "requestId": payload["requestId"],
                    "result": {"ok": True, "fresh": payload["args"]},
                },
            )

    conn = await ui_surface.register("ui-cache-test", DummyWS())
    try:
        ui_surface.update_split_snapshot(conn, {"ok": True, "panes": [{"id": "p1"}]})
        snap = await ui_surface.request(
            "ui-cache-test",
            "snapshot",
            {
                "parent_node_id": "pane_workspace",
                "include": ["interactive", "text"],
                "max_depth": 2,
                "page_size": 12,
            },
        )
        assert snap == {"ok": True, "panes": [{"id": "p1"}]}
        assert ws_calls == []

        custom = await ui_surface.request(
            "ui-cache-test",
            "snapshot",
            {"parent_node_id": "pane_workspace", "max_depth": 4},
        )
        assert custom == {"ok": True, "fresh": {"parent_node_id": "pane_workspace", "max_depth": 4}}
        assert len(ws_calls) == 1
    finally:
        await ui_surface.unregister("ui-cache-test", conn)


def test_native_tools_stat_cache_skips_unchanged_reads_and_detects_edits(tmp_path, monkeypatch):
    from cyrene.plugins import native_tools

    root = tmp_path / "plugin_impl"
    native_tools.seed_builtin_plugin_directory(root)
    cache_path = root / ".seed-stat-cache.json"
    assert cache_path.is_file()

    # Backdate file timestamps and wait >50ms so ctime_ns is also past _RACY_STAT_WINDOW_NS.
    past_ns = time.time_ns() - 5_000_000_000
    for item in root.rglob("*"):
        if item.is_file():
            os.utime(item, ns=(past_ns, past_ns))
    time.sleep(0.06)
    native_tools._USER_FILE_HASH_CACHE.clear()
    native_tools.seed_builtin_plugin_directory(root)
    native_tools._USER_FILE_HASH_CACHE.clear()

    user_reads = 0
    orig_read_bytes = Path.read_bytes

    def counting_read_bytes(self):
        nonlocal user_reads
        if root in self.parents and self.name not in {".upstream-hashes.json", ".seed-stat-cache.json"}:
            user_reads += 1
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", counting_read_bytes)
    native_tools.seed_builtin_plugin_directory(root)
    assert user_reads == 0

    # Simulate a user edit and confirm it is detected and preserved.
    sample = root / "edit.py"
    orig_text = sample.read_text(encoding="utf-8")
    sample.write_text(orig_text + "\n# user edit\n", encoding="utf-8")
    native_tools._USER_FILE_HASH_CACHE.clear()
    native_tools.seed_builtin_plugin_directory(root)
    assert "# user edit" in sample.read_text(encoding="utf-8")
