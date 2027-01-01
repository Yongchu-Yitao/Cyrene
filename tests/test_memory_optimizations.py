"""Regression tests for Cyrene zero-cost memory optimizations & 30-min idle ML unload."""

from __future__ import annotations

import asyncio
from collections import deque
import json
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path


def test_shared_context_router_reused_across_threads_and_trimmed(tmp_path: Path) -> None:
    from cyrene.core.context import ContextStoreRouter
    from cyrene.workbench.chat import conversation_context_service as svc

    context_dir = tmp_path / "context"
    with ContextStoreRouter(context_dir) as seed:
        tree_a = seed.create_tree({"title": "A"})
        tree_b = seed.create_tree({"title": "B"})

    svc.close_cached_routers()
    seen_routers: list[int] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker(tree_id: str, root_id: str) -> None:
        try:
            with svc.lease_context_router(context_dir) as router:
                node = router.get_node(tree_id, root_id)
                assert node.value["title"] in {"A", "B"}
                with lock:
                    seen_routers.append(id(router))
        except BaseException as exc:
            with lock:
                errors.append(exc)

    threads = [
        threading.Thread(
            target=worker,
            args=((tree_a.id, tree_a.root_id) if i % 2 == 0 else (tree_b.id, tree_b.root_id)),
        )
        for i in range(16)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
        assert not t.is_alive()

    assert not errors
    assert len(seen_routers) == 16
    # All 16 threads must share a single ContextStoreRouter instead of 16 copies.
    assert len(set(seen_routers)) == 1

    # Idle trim should close cached tree stores when idle threshold is reached.
    closed = svc.trim_cached_routers(idle_seconds=0.0)
    assert closed >= 0
    svc.close_cached_routers()
    assert len(svc._SHARED_ROUTERS) == 0


def test_platform_sqlite_pool_bounded_across_short_lived_threads(tmp_path: Path) -> None:
    from cyrene.platform.persistence import sqlite_pool

    db_path = tmp_path / "platform_pool.sqlite3"
    seed = sqlite3.connect(db_path)
    try:
        seed.execute("CREATE TABLE items (id INTEGER PRIMARY KEY)")
        seed.commit()
    finally:
        seed.close()

    sqlite_pool.close_all_pooled_connections()
    seen_conns: list[sqlite3.Connection] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            with sqlite_pool.pooled_connection(db_path) as conn:
                conn.execute("SELECT 1").fetchone()
                with lock:
                    seen_conns.append(conn)
        except BaseException as exc:
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
        assert not t.is_alive()

    assert not errors
    unique_conns = {id(c): c for c in seen_conns}
    open_before = 0
    for c in unique_conns.values():
        try:
            c.execute("SELECT 1")
            open_before += 1
        except sqlite3.ProgrammingError:
            pass
    assert open_before <= sqlite_pool._MAX_CONNS_PER_DB

    sqlite_pool.trim_pooled_connections(idle_seconds=0.0, keep_per_db=0)
    open_after = 0
    for c in unique_conns.values():
        try:
            c.execute("SELECT 1")
            open_after += 1
        except sqlite3.ProgrammingError:
            pass
    assert open_after == 0


def test_dynamic_thread_pool_bursts_and_shrinks_when_idle() -> None:
    from cyrene.platform.dynamic_executor import DynamicThreadPoolExecutor

    executor = DynamicThreadPoolExecutor(
        min_workers=2,
        max_workers=8,
        idle_timeout=0.08,
        thread_name_prefix="test-dyn",
    )
    try:
        barrier = threading.Barrier(6, timeout=5.0)
        futures = [executor.submit(barrier.wait) for _ in range(6)]
        for fut in futures:
            fut.result(timeout=5.0)
        assert executor.worker_count >= 6

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and executor.worker_count > 2:
            time.sleep(0.02)
        assert executor.worker_count == 2
    finally:
        executor.shutdown(wait=True)
    assert executor.worker_count == 0


def test_idle_unload_controller_waits_continuous_idle_and_protects_active_calls() -> None:
    from cyrene.platform.idle_model import (
        LOCAL_MODEL_IDLE_UNLOAD_SECONDS,
        IdleUnloadController,
    )

    assert LOCAL_MODEL_IDLE_UNLOAD_SECONDS == 1800.0

    unloaded = threading.Event()
    unload_calls = 0

    def unload() -> bool:
        nonlocal unload_calls
        unload_calls += 1
        unloaded.set()
        return True

    ctrl = IdleUnloadController("test-model", unload, idle_seconds=0.12)
    try:
        # Hold active use past idle_seconds: must NEVER unload while in flight.
        with ctrl.use():
            time.sleep(0.16)
            assert unload_calls == 0

        # Activity before 0.12s elapses resets the continuous idle window.
        time.sleep(0.06)
        with ctrl.use():
            pass
        time.sleep(0.06)
        assert unload_calls == 0

        # After continuous idle exceeds 0.12s, unload fires exactly once.
        assert unloaded.wait(timeout=1.0)
        assert unload_calls == 1
    finally:
        ctrl.cancel()


def test_local_ml_models_configured_for_30_minute_idle_unload() -> None:
    from cyrene.plugins.builtin.cyrene_knowledge import local_onnx, ocr
    from cyrene.plugins.builtin.cyrene_voice import engine as voice_engine

    assert local_onnx._IDLE_UNLOAD.idle_seconds == 1800.0
    assert ocr._IDLE_UNLOAD.idle_seconds == 1800.0
    assert voice_engine._ASR_IDLE_UNLOAD.idle_seconds == 1800.0
    assert voice_engine._KOKORO_IDLE_UNLOAD.idle_seconds == 1800.0
    assert voice_engine._ZIPVOICE_IDLE_UNLOAD.idle_seconds == 1800.0


def test_debug_full_events_compress_cold_entries_and_preserve_fidelity(monkeypatch) -> None:
    from cyrene.observability import debug
    from cyrene.observability.debug_event_repository import _context_summary

    monkeypatch.setattr(debug, "_full_events", {})
    monkeypatch.setattr(debug, "_recent_events", deque(maxlen=500))
    monkeypatch.setattr(debug, "_enqueue_telemetry", lambda event: None)
    monkeypatch.setattr(debug, "_event_subscribers", {})

    event_ids: list[str] = []
    for i in range(48):
        payload = {
            "type": "llm_call",
            "caller": "main_agent",
            "phase": "agent",
            "model": "test-model",
            "messages": [{"role": "user", "content": f"turn-{i} " + ("x" * 2048)}],
            "tools": [{"name": "Read", "description": "Read file" * 50}],
            "context_trace": {"total_tokens_est": 100 + i, "included": [{"type": "user"}]},
            "response": {"content": f"answer-{i}"},
            "duration_ms": 12.5,
        }
        debug._publish_event_now(payload)
        event_ids.append(debug._recent_events[-1]["event_id"])

    # Older entries beyond the hot uncompressed window must be compressed bytes.
    assert isinstance(debug._full_events[event_ids[0]], debug._CompressedEvent)
    assert isinstance(debug._full_events[event_ids[-1]], dict)

    # Every compressed event must transparently decompress with identical payload.
    oldest = debug.get_full_event(event_ids[0])
    assert oldest is not None
    assert oldest["messages"][0]["content"].startswith("turn-0 ")
    assert oldest["response"]["content"] == "answer-0"

    # Older _recent_events are compacted without losing _context_summary fields.
    oldest_recent = debug._recent_events[0]
    assert "messages" not in oldest_recent
    assert "tools" not in oldest_recent
    summary = _context_summary(oldest_recent)
    assert summary is not None
    assert summary["message_count"] == 1
    assert summary["total_tokens_est"] == 100


async def test_debug_subscriber_queue_bounded_against_slow_consumer(monkeypatch) -> None:
    from cyrene.observability import debug

    monkeypatch.setattr(debug, "_enqueue_telemetry", lambda event: None)
    gen = debug.subscribe("slow-chat")
    sub_task = asyncio.create_task(gen.__anext__())
    await asyncio.sleep(0)
    try:
        for i in range(debug._SUBSCRIBER_QUEUE_MAXSIZE + 100):
            debug._publish_event_now({"type": "heartbeat_test", "seq": i}, session_id="slow-chat")
        first = await asyncio.wait_for(sub_task, timeout=2.0)
        assert first["type"] == "heartbeat_test"
    finally:
        await gen.aclose()


def test_cold_imports_skip_pil_acp_pyte_and_onnxruntime() -> None:
    code = "\n".join([
        "import json, sys",
        "import cyrene.agents.events",
        "import cyrene.agents.builtin",
        "import cyrene.core.context.image_tokens",
        "import cyrene.plugins.builtin.cyrene_code.terminal",
        "from cyrene.plugins.builtin.cyrene_knowledge import local_models as lm",
        "lm.is_ready = lambda _mid: False",
        "st = lm.status()",
        "assert 'models' in st",
        "for mod in ('acp', 'PIL', 'pyte', 'onnxruntime'):",
        "    assert mod not in sys.modules, f'unexpectedly imported {mod}'",
        "print(json.dumps({'ok': True}))",
    ])
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    assert json.loads(completed.stdout.strip()) == {"ok": True}


def test_dynamic_executor_uses_spare_capacity_after_warmup():
    from cyrene.platform.dynamic_executor import DynamicThreadPoolExecutor

    with DynamicThreadPoolExecutor(min_workers=1, max_workers=2) as pool:
        pool.submit(lambda: None).result(timeout=2)
        # A second job must be able to unblock a first job in the same burst.
        ready = threading.Event()
        try:
            first = pool.submit(ready.wait, 3)
            pool.submit(ready.set).result(timeout=2)
            assert first.result(timeout=2)
        finally:
            ready.set()


def test_idle_executor_drops_last_job_and_result():
    import gc
    import weakref
    from cyrene.platform.dynamic_executor import DynamicThreadPoolExecutor

    class Payload:
        pass

    with DynamicThreadPoolExecutor(min_workers=1, max_workers=1) as pool:
        argument = Payload()
        future = pool.submit(lambda unused: Payload(), argument)
        refs = [weakref.ref(x) for x in (argument, future, future.result(timeout=2))]
        del argument, future
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with pool._condition:
                if pool._idle_workers:
                    break
            time.sleep(0.005)
        gc.collect()
        assert all(ref() is None for ref in refs)


def test_idle_unload_blocks_new_inference_until_callback_exits() -> None:
    from cyrene.platform.idle_model import IdleUnloadController

    for fail in (False, True):
        unloading = threading.Event()
        release = threading.Event()
        attempting = threading.Event()
        entered = threading.Event()

        def unload():
            unloading.set()
            release.wait(timeout=3)
            if fail:
                raise RuntimeError("simulated unload failure")
            return False

        ctrl = IdleUnloadController("race", unload, idle_seconds=0)

        def infer():
            attempting.set()
            with ctrl.use():
                entered.set()

        timer = threading.Thread(target=ctrl._on_timer, args=(0,))
        worker = threading.Thread(target=infer)
        timer.start()
        try:
            assert unloading.wait(timeout=2)
            worker.start()
            assert attempting.wait(timeout=2)
            assert not entered.wait(timeout=0.05)
        finally:
            release.set()
            timer.join(timeout=2)
            if worker.ident is not None:
                worker.join(timeout=2)
        assert entered.is_set()
        assert not worker.is_alive() and not timer.is_alive()
