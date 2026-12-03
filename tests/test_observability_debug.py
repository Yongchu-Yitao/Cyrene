from __future__ import annotations


async def test_telemetry_flush_preserves_events_appended_during_database_write(
    monkeypatch,
) -> None:
    from cyrene.observability import debug
    from cyrene.platform import database

    first = {"type": "tool_call", "timestamp": "t1", "tool": "Read"}
    appended_during_write = {
        "type": "tool_call",
        "timestamp": "t2",
        "tool": "Write",
    }
    debug._telemetry_pending.clear()
    debug._telemetry_pending.append(first)

    async def record_batch(*_args, **_kwargs):
        debug._telemetry_pending.append(appended_during_write)

    monkeypatch.setattr(database, "record_usage_stats_batch", record_batch)
    try:
        await debug._flush_telemetry_batch()

        assert list(debug._telemetry_pending) == [appended_during_write]
    finally:
        debug._telemetry_pending.clear()


async def test_plugin_llm_event_updates_both_usage_projections(monkeypatch) -> None:
    from cyrene.observability import debug
    from cyrene.platform import database

    captured = {}

    async def record_batch(*_args, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(database, "record_usage_stats_batch", record_batch)
    debug._telemetry_pending.clear()
    debug._telemetry_pending.extend([
        {
            "type": "llm_call",
            "timestamp": "2026-08-28T12:00:00+00:00",
            "status": "completed",
            "model": "example-model",
            "session_id": "chat-1",
            "round_id": "run-1",
            "caller": "main_agent",
            "duration_ms": 1250,
            "usage": {"input_tokens": 30, "output_tokens": 12},
            "usage_observation": {
                "prompt_tokens": 30,
                "completion_tokens": 12,
                "total_tokens": 42,
                "cached_prompt_tokens": 7,
                "cache_miss_tokens": 23,
            },
        },
        {
            "type": "llm_call",
            "timestamp": "2026-08-28T12:00:01+00:00",
            "status": "failed",
            "model": "failed-model",
            "usage": {},
        },
    ])
    try:
        await debug._flush_telemetry_batch()
    finally:
        debug._telemetry_pending.clear()

    assert captured["runtime_events"] == [
        (
            "2026-08-28T12:00:00+00:00",
            {
                "prompt_tokens": 30,
                "completion_tokens": 12,
                "total_tokens": 42,
                "prompt_cache_hit_tokens": 7,
                "prompt_cache_miss_tokens": 23,
            },
        )
    ]
    assert captured["model_events"][0][1] == "example-model"
    assert captured["token_events"] == [{
        "created_at": "2026-08-28T12:00:00+00:00",
        "model": "example-model",
        "round_id": "run-1",
        "session_id": "chat-1",
        "caller": "main_agent",
        "prompt_tokens": 30,
        "completion_tokens": 12,
        "total_tokens": 42,
        "cache_hit_tokens": 7,
        "cache_miss_tokens": 23,
        "duration_ms": 1250,
    }]


def test_event_images_share_storage_until_last_consumer_releases(monkeypatch):
    import asyncio
    import json
    import weakref
    from collections import deque
    from cyrene.observability import debug

    monkeypatch.setattr(debug, "_full_events", {})
    monkeypatch.setattr(debug, "_recent_events", deque(maxlen=1))
    monkeypatch.setattr(debug, "_MAX_FULL_EVENTS", 1)
    monkeypatch.setattr(debug, "_enqueue_telemetry", lambda event: None)
    queue = asyncio.Queue()
    monkeypatch.setattr(debug, "_event_subscribers", {queue: ""})
    raw = {"type": "llm_call", "messages": [{"content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA", "detail": "high"}},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,BBBB"}},
        {"type": "text", "text": "hello"},
    ]}]}

    def url(event, index=0):
        return event["messages"][0]["content"][index]["image_url"]["url"]

    debug._publish_event_now(raw)
    first = queue.get_nowait()
    debug._publish_event_now(json.loads(json.dumps(raw)))
    second = queue.get_nowait()
    assert json.dumps(raw["messages"]) == json.dumps(second["messages"])
    assert debug.get_full_event(second["event_id"])["messages"] == raw["messages"]
    assert debug.get_recent_events() == [second]
    assert type(url(raw)) is str
    assert url(first) is url(second)
    assert url(second, 1) is not url(second)
    saved = weakref.ref(url(first))
    debug._publish_event_now({"type": "tool_call"})
    del first
    assert saved() is url(second)
    del second
    assert saved() is None


def test_verbose_concurrent_image_events_preserve_disk_and_detail(monkeypatch, tmp_path):
    import json
    from concurrent.futures import ThreadPoolExecutor
    from cyrene.observability import debug

    log_path = tmp_path / "debug_image.jsonl"
    monkeypatch.setattr(debug, "VERBOSE", True)
    monkeypatch.setattr(debug, "_log_file", log_path)
    monkeypatch.setattr(debug, "_full_events", {})
    messages = [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 16000}},
        {"type": "image_url", "image_url": {"url": "https://example.org/image.png"}},
    ]}]
    payload = json.dumps(messages)

    def publish(_):
        debug.log_llm_call("test", "agent", json.loads(payload), [], {}, 1)

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(publish, range(16)))

    shared_urls = set()
    records = [json.loads(line) for line in log_path.read_text().splitlines()]
    assert len(records) == len(debug._full_events) == 16
    for record in records:
        detail = debug.get_full_event(record["event_id"])
        assert detail == record
        assert record["messages"] == messages
        shared_urls.add(id(detail["messages"][0]["content"][0]["image_url"]["url"]))
    assert len(shared_urls) == 1


def test_image_hash_collision_preserves_both_payloads(monkeypatch):
    from cyrene.observability import debug

    monkeypatch.setattr(debug, "hash", lambda _: 0, raising=False)
    first = debug._shared_image_url("data:image/png;base64,AAAA")
    second = debug._shared_image_url("data:image/png;base64,BBBB")
    assert (first, second) == ("data:image/png;base64,AAAA", "data:image/png;base64,BBBB")
    assert debug._shared_image_url(first) is first
