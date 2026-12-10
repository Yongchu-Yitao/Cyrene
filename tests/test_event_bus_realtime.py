import asyncio

import pytest

from cyrene.observability import debug
from cyrene.workbench.chat.chat_events import publish_chat_changed


@pytest.fixture(autouse=True)
def reset_event_subscribers():
    debug._event_subscribers.clear()
    yield
    debug._event_subscribers.clear()


@pytest.mark.asyncio
async def test_event_bus_fans_out_to_every_subscriber():
    first = debug.subscribe()
    second = debug.subscribe()
    first_event = asyncio.create_task(anext(first))
    second_event = asyncio.create_task(anext(second))
    await asyncio.sleep(0)

    await debug.publish_event({"type": "session_update", "status": "running"})

    expected = {"type": "session_update", "status": "running"}
    assert {key: value for key, value in (await first_event).items() if key != "timestamp"} == expected
    assert {key: value for key, value in (await second_event).items() if key != "timestamp"} == expected
    await first.aclose()
    await second.aclose()


@pytest.mark.asyncio
async def test_session_filtering_happens_before_delivery():
    filtered = debug.subscribe(session_id="chat-2")
    event_task = asyncio.create_task(anext(filtered))
    await asyncio.sleep(0)

    await debug.publish_event({"type": "session_update"}, session_id="chat-1")
    await debug.publish_event({"type": "session_update", "status": "done"}, session_id="chat-2")

    event = await event_task
    assert event["session_id"] == "chat-2"
    assert event["status"] == "done"
    assert filtered.ag_frame.f_locals["queue"].empty()
    await filtered.aclose()


@pytest.mark.asyncio
async def test_sync_publisher_hands_worker_thread_event_to_host_loop():
    subscriber = debug.subscribe()
    event_task = asyncio.create_task(anext(subscriber))
    await asyncio.sleep(0)

    published = await asyncio.to_thread(
        debug.publish_event_sync,
        {"type": "notification_changed", "change": "created"},
    )

    assert published is True
    event = await event_task
    assert event["type"] == "notification_changed"
    assert event["change"] == "created"
    await subscriber.aclose()


@pytest.mark.asyncio
async def test_closing_subscription_unregisters_its_queue():
    subscriber = debug.subscribe(session_id="chat-1")
    event_task = asyncio.create_task(anext(subscriber))
    await asyncio.sleep(0)

    assert len(debug._event_subscribers) == 1
    event_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await event_task
    await subscriber.aclose()

    assert not debug._event_subscribers


@pytest.mark.asyncio
async def test_chat_change_helper_uses_one_canonical_envelope():
    subscriber = debug.subscribe(session_id="chat-1")
    event_task = asyncio.create_task(anext(subscriber))
    await asyncio.sleep(0)

    await publish_chat_changed(
        "chat-1",
        "project-1",
        "settled",
        run_status="completed",
        chatSummary={"id": "chat-1", "projectId": "project-1"},
    )

    event = await event_task
    assert event["type"] == "workbench_chat_changed"
    assert event["change"] == "settled"
    assert event["session_id"] == "chat-1"
    assert event["chat_id"] == "chat-1"
    assert event["project_id"] == "project-1"
    assert event["run_status"] == "completed"
    assert event["chatSummary"] == {"id": "chat-1", "projectId": "project-1"}
    await subscriber.aclose()


@pytest.mark.asyncio
async def test_subscribe_emits_heartbeats_while_idle(monkeypatch):
    monkeypatch.setattr(debug, "_HEARTBEAT_INTERVAL_SECONDS", 0.03)
    subscriber = debug.subscribe()
    try:
        first = await asyncio.wait_for(anext(subscriber), timeout=1.0)
        second = await asyncio.wait_for(anext(subscriber), timeout=1.0)
        assert first["type"] == "heartbeat"
        assert second["type"] == "heartbeat"
        assert "timestamp" in first
    finally:
        await subscriber.aclose()


@pytest.mark.asyncio
async def test_subscribe_paused_consumer_does_not_spin_heartbeat_timer(monkeypatch):
    monkeypatch.setattr(debug, "_HEARTBEAT_INTERVAL_SECONDS", 0.03)
    loop = asyncio.get_running_loop()
    original_call_later = loop.call_later
    heartbeat_schedules = 0

    def counting_call_later(delay, callback, *args, **kwargs):
        nonlocal heartbeat_schedules
        if getattr(callback, "__name__", "") == "_on_heartbeat_timer":
            heartbeat_schedules += 1
        return original_call_later(delay, callback, *args, **kwargs)

    monkeypatch.setattr(loop, "call_later", counting_call_later)

    subscriber = debug.subscribe()
    try:
        event_task = asyncio.create_task(anext(subscriber))
        await asyncio.sleep(0)
        await debug.publish_event({"type": "session_update", "status": "running"})
        event = await event_task
        assert event["type"] == "session_update"

        # Pause far longer than the heartbeat interval without calling anext().
        # Previously _on_heartbeat_timer re-armed every 10ms continuously.
        before_pause = heartbeat_schedules
        await asyncio.sleep(0.25)
        scheduled_during_pause = heartbeat_schedules - before_pause
        assert scheduled_during_pause <= 2

        # Resuming consumes the queued heartbeat and continues delivering live heartbeats.
        queued_hb = await asyncio.wait_for(anext(subscriber), timeout=1.0)
        assert queued_hb["type"] == "heartbeat"
        next_hb = await asyncio.wait_for(anext(subscriber), timeout=1.0)
        assert next_hb["type"] == "heartbeat"
    finally:
        await subscriber.aclose()
