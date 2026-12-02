"""Regression coverage for Go routing headers and protocol-specific URLs."""

import json

import httpx
import pytest

from cyrene.core.plugin import PluginContext
from cyrene.model.protocol_adapters import discovery_request, protocol_endpoints
from cyrene.plugins.builtin.cyrene_model import _shared
from cyrene.plugins.builtin.cyrene_model.opencode_go import OPENCODE_GO_PROVIDER
from cyrene.plugins.builtin.cyrene_model.openai_compatible import OPENAI_COMPATIBLE_PROVIDER

BASE = "https://opencode.ai/inference/go/openai/v1"


@pytest.mark.asyncio
async def test_go_session_header_is_stable_and_probes_have_independent_ids():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={
            "id": "test", "choices": [{"message": {"role": "assistant", "content": "OK"},
                                       "finish_reason": "stop"}],
        })

    async def call(data, provider=OPENCODE_GO_PROVIDER):
        context = PluginContext(data={
            **data,
            "model_connection": {"base_url": BASE, "api_key": "test-key"},
            "http_transport": httpx.MockTransport(respond),
        })
        result = await _shared.complete_model({
            "model": "deepseek-v4.1-flash",
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "max_tokens": 8,
        }, context, provider)
        assert result["content"] == "OK"

    await call({"session_id": "会话一", "run_id": "turn-1"})
    await call({"session_id": "会话一", "run_id": "turn-2"})
    await call({"run_context": {"session_id": "会话一"}})
    await call({"session_id": "conversation-two"})
    await call({"caller": "settings_model_test"})
    await call({"caller": "settings_model_test"})
    await call({}, OPENAI_COMPATIBLE_PROVIDER)
    ids = [request.headers.get("x-opencode-session") for request in requests]
    assert ids[0] == ids[1] == ids[2]
    assert len(set(ids[2:6])) == 4
    assert all(value.startswith("ses_cyrene_") and value.isascii() for value in ids[:6])
    assert ids[6] is None
    assert all(request.headers["authorization"] == "Bearer test-key" for request in requests)
    assert json.loads(requests[0].content)["model"] == "deepseek-v4.1-flash"


@pytest.mark.asyncio
@pytest.mark.parametrize("model,suffix", [
    ("minimax-m3", "/anthropic/v1/messages"),
    ("gpt-5.6-luna", "/openai/v1/responses"),
])
async def test_go_native_protocols_receive_session_header(monkeypatch, model, suffix):
    captured = []

    async def capture(**kwargs):
        captured.append(kwargs)
        return {"content": "OK"}

    monkeypatch.setattr(_shared, "_complete_stream_endpoint", capture)
    context = PluginContext(tree_id="conversation-tree", data={
        "model_connection": {"base_url": BASE, "api_key": "test-key"},
    })
    for _ in range(2):
        await _shared._complete_model_wire({
            "model": model, "messages": [{"role": "user", "content": "OK"}],
        }, context, OPENCODE_GO_PROVIDER)
    assert captured[0]["endpoint"] == "https://opencode.ai/inference/go" + suffix
    first, second = [item["request"].headers["x-opencode-session"] for item in captured]
    assert first == second
    assert first.startswith("ses_cyrene_")


def test_go_default_and_discovery_use_subscription_endpoint():
    assert OPENCODE_GO_PROVIDER.default_base_url == BASE
    assert discovery_request("openai", BASE, "test-key", provider_preset="opencode_go") == (
        "https://opencode.ai/inference/go/v1/models", {"Authorization": "Bearer test-key"},
    )
    assert protocol_endpoints("openai", BASE, "deepseek-v4.1-flash") == [BASE + "/chat/completions"]
    assert protocol_endpoints("anthropic", "https://custom.example/v1", "minimax-m3") == [
        "https://custom.example/v1/messages",
    ]


@pytest.mark.asyncio
async def test_go_retries_partial_stream_on_same_route_until_tool_call_completes(monkeypatch):
    from cyrene.workbench.chat.run_timeline import RunTimeline
    from test_model_stream_diagnostics import Stream, sse, tool_delta

    monkeypatch.setattr(_shared, "MODEL_CONNECT_RETRY_DELAY_SECONDS", 0)
    requests = []
    timeline = RunTimeline("run")
    replay = RunTimeline("run")

    async def publish(event):
        patch = timeline.apply({**event, "sourceId": "model-call"})
        replay.ingest(patch)
        assert replay.messages() == timeline.messages()

    def respond(request):
        requests.append(request)
        if len(requests) <= 3:
            parts = [
                sse({"choices": [{"delta": {"reasoning_content": "unfinished thought"}}]}),
                sse({"choices": [{"delta": {"content": "unfinished reply"}}]}),
                sse(tool_delta('{"path":')),
                httpx.ReadTimeout("stream interrupted", request=request),
            ]
        else:
            parts = [
                sse({"choices": [{"delta": {"reasoning_content": "recovered thought"}}]}),
                sse(tool_delta('{"path":"ready"}', finish="tool_calls")),
                b"data: [DONE]\n\n",
            ]
        return httpx.Response(200, stream=Stream(parts), headers={"content-type": "text/event-stream"})

    result = await _shared.complete_model(
        {
            "model": "deepseek-v4.1-flash",
            "messages": [{"role": "user", "content": "Write the file."}],
            "tools": [{"type": "function", "function": {"name": "Write", "parameters": {"type": "object"}}}],
        },
        PluginContext(services={"model_stream": publish}, data={
            "session_id": "same-conversation",
            "model_connection": {"base_url": BASE, "api_key": "test-key"},
            "http_transport": httpx.MockTransport(respond),
        }),
        OPENCODE_GO_PROVIDER,
    )

    assert len(requests) == 4
    for request in requests:
        assert str(request.url) == BASE + "/chat/completions"
        assert request.headers == requests[0].headers
        assert request.content == requests[0].content
    assert result["reasoning"] == "recovered thought"
    assert [call["function"] for call in result["tool_calls"]] == [
        {"name": "Write", "arguments": '{"path":"ready"}'},
    ]
    assert [m["reasoning"] for m in timeline.messages() if m.get("activityCard")] == ["recovered thought"]
    assert all(not m["content"] for m in timeline.messages())
