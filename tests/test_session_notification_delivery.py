"""Durable notifications must not wait behind unrelated device I/O."""

import asyncio
import sqlite3

import pytest

from cyrene.plugins.builtin.session_management.service import SessionManagementService
from test_session_management import Host, create


def test_notification_wake_observes_committed_rows(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.session_management import store as store_module

    store = store_module.Store(tmp_path / "queue.db")
    observed = []

    def on_commit(path):
        with sqlite3.connect(path) as db:
            observed.append(db.execute("SELECT id FROM notifications").fetchall())

    monkeypatch.setattr(store_module, "notify_database_commit", on_commit)
    store.notify("completion", "owner", "task", {"event": {"status": "completed"}})
    assert observed == [[("completion",)]]


def test_rolled_back_notification_does_not_wake_readers(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.session_management import store as store_module

    store = store_module.Store(tmp_path / "queue.db")
    wakes = []
    monkeypatch.setattr(store_module, "notify_database_commit", wakes.append)
    with pytest.raises(RuntimeError, match="rollback"):
        with store.connect() as db:
            store._insert_notification(db, "rolled-back", "owner", "task", {})
            raise RuntimeError("rollback")
    assert wakes == []
    assert store.notifications() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked_operation", ["refresh", "delivery"])
async def test_notice_arriving_during_remote_io_is_delivered_before_io_finishes(tmp_path, blocked_operation):
    host = Host(tmp_path)
    service = SessionManagementService(tmp_path / "plugin", host)
    host.create("a", "old-remote", "Old remote task", str(tmp_path))
    host.chats["old-remote"]["workDevice"] = {"device_id": "offline-peer"}
    service.store.register("old-remote", "a")
    host.create("a", "local-result", "Current task", str(tmp_path))
    service.store.register("local-result", "a")
    entered, cancelled, delivered = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    async def blocked(*args):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def notify(owner, target, event_id, payload):
        calls.append(event_id)
        await asyncio.sleep(0)  # Let competing explicit drains try the same notice.
        delivered.set()
        return True

    host.notify = notify
    if blocked_operation == "refresh":
        host.refresh_remote = blocked
    else:
        host.deliver = blocked
        service.store.enqueue("a", "old-remote", "input", {"content": "continue", "version": "0", "attachments": []})

    await service.start()
    try:
        await asyncio.wait_for(entered.wait(), 2)
        if blocked_operation == "delivery":
            assert service.target_lock("old-remote").locked()
            assert not service.lock.locked()
        # This is a new completion during the remote wait, not a startup notice.
        await asyncio.to_thread(service.store.notify, "completion", "a", "local-result",
                                {"owner_version": "0", "event": {"status": "completed"}})
        # I/O stays blocked until teardown, so ordering is the contract. Allow
        # loaded runners time to schedule the independent notification worker.
        await asyncio.wait_for(delivered.wait(), 10)
        await asyncio.gather(service.notify_tasks(), service.notify_tasks())
        assert calls == ["completion"]
        assert not service.store.notifications()
        assert not cancelled.is_set()
        assert host.chats["old-remote"]["workDevice"]["device_id"] == "offline-peer"
    finally:
        await asyncio.wait_for(service.stop(), 2)
    assert cancelled.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked_operation", ["refresh", "delivery", "running-update"])
async def test_new_tasks_start_while_unrelated_remote_io_is_still_blocked(tmp_path, blocked_operation):
    host = Host(tmp_path)
    service = SessionManagementService(tmp_path / "plugin", host)
    host.create("b", "remote", "Remote task", str(tmp_path))
    host.chats["remote"]["workDevice"] = host.chats["b"]["workDevice"] = {"device_id": "peer"}
    service.store.register("remote", "b")
    entered, cancelled = asyncio.Event(), asyncio.Event()
    both_started, release = asyncio.Event(), asyncio.Event()
    started = []
    deliver = host.deliver

    async def block(*args):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def admit(owner, target, message_id, payload):
        if target == "remote":
            return await block()
        started.append(message_id)
        if len(started) == 2:
            both_started.set()
        await release.wait()
        return await deliver(owner, target, message_id, payload)

    host.deliver = admit
    if blocked_operation == "refresh":
        host.refresh_remote = block
    elif blocked_operation == "delivery":
        service.store.enqueue("b", "remote", "remote-input", {"content": "go", "version": "0"})
    await service.start()
    update = None
    try:
        if blocked_operation == "running-update":
            host.states["remote"] = "running"
            update = asyncio.create_task(service.command(
                "b", "session_send_message", {"session_id": "remote", "message": "continue"}, "update", tmp_path,
            ))
        await asyncio.wait_for(entered.wait(), 2)
        # Neither remote I/O nor the first local admission may stall later tasks.
        async with asyncio.timeout(2):
            first = await create(service, effect="first", message="one")
            second = await create(service, effect="second", message="two")
            await both_started.wait()
        assert sorted(started) == sorted([first["message_id"], second["message_id"]])
        assert not cancelled.is_set()
        release.set()
        async with asyncio.timeout(2):
            while any(service.store.message(mid)["status"] != "delivered" for mid in started):
                await asyncio.sleep(.01)
        assert host.accepted == set(started)
    finally:
        release.set()
        await asyncio.wait_for(service.stop(), 2)
        if update:
            update.cancel()
            await asyncio.gather(update, return_exceptions=True)
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_busy_task_keeps_fifo_without_blocking_later_queue_entries(tmp_path):
    host = Host(tmp_path)
    service = SessionManagementService(tmp_path / "plugin", host)
    first_started, release, other_done, second_done = (asyncio.Event() for _ in range(4))
    calls = []

    async def deliver(owner, target, message_id, payload):
        calls.append(message_id)
        if message_id == "one":
            first_started.set()
            await release.wait()
        elif message_id == "two":
            second_done.set()
        else:
            other_done.set()
        return True

    host.deliver = deliver
    for target in ("slow", "other"):
        host.create("a", target, target, str(tmp_path))
        service.store.register(target, "a")
    service.store.enqueue("a", "slow", "one", {})
    await service.start()
    try:
        await asyncio.wait_for(first_started.wait(), 2)
        service.store.enqueue("a", "slow", "two", {})
        service.store.enqueue("a", "other", "three", {})
        await asyncio.wait_for(other_done.wait(), 2)
        assert calls == ["one", "three"]
        release.set()
        await asyncio.wait_for(second_done.wait(), 2)
        assert calls == ["one", "three", "two"]
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_notification_consumer_retries_and_replays_after_shutdown(tmp_path):
    host = Host(tmp_path)
    service = SessionManagementService(tmp_path / "plugin", host)
    first_attempt, retry, cancelled = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    async def notify(owner, target, event_id, payload):
        calls.append(event_id)
        if len(calls) == 1:
            first_attempt.set()
            return False  # Owner is awaiting user input; receipt must stay pending.
        retry.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    host.notify = notify
    service.store.notify("completion", "a", "task", {"event": {"status": "completed"}})
    await service.start()
    try:
        await asyncio.wait_for(first_attempt.wait(), 2)
        await asyncio.wait_for(retry.wait(), 3)
        assert len(service.store.notifications()) == 1
    finally:
        await asyncio.wait_for(service.stop(), 2)
    assert cancelled.is_set()

    delivered = asyncio.Event()

    async def accept(owner, target, event_id, payload):
        assert event_id == "completion"
        delivered.set()
        return True

    host.notify = accept
    restarted = SessionManagementService(tmp_path / "plugin", host)
    await restarted.start()
    try:
        await asyncio.wait_for(delivered.wait(), 2)
        await restarted.notify_tasks()
        assert not restarted.store.notifications()
    finally:
        await restarted.stop()
