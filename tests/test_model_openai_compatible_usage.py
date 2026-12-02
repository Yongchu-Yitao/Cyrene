import asyncio
import json
import socket

import httpx
import pytest

from cyrene.plugins.builtin.cyrene_model._shared import _IPv4FallbackTransport
from cyrene.plugins.builtin.cyrene_model._shared import _openai_payload
from cyrene.plugins.builtin.cyrene_model.openai_compatible import (
    OPENAI_COMPATIBLE_PROVIDER,
)
from cyrene.plugins.builtin.cyrene_model.aliyun_bailian import (
    ALIYUN_BAILIAN_PROVIDER,
)
from cyrene.plugins.builtin.cyrene_model.local_onnx import LOCAL_ONNX_PLUGIN
from cyrene.plugins.builtin.cyrene_model.minimax import MINIMAX_PLUGIN


@pytest.mark.asyncio
async def test_official_gpt6_agent_uses_responses_with_tools_and_tool_history() -> None:
    from cyrene.core.plugin import PluginContext
    from cyrene.plugins.builtin.cyrene_model._shared import complete_model
    from cyrene.plugins.builtin.cyrene_model.openai import OPENAI_PROVIDER

    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.url.path == "/v1/responses"
        payload = json.loads(request.content)
        assert "messages" not in payload
        assert payload["tools"][0]["name"] == "weather"
        assert payload["tools"][0]["type"] == "function"
        assert any(item["type"] == "function_call_output" for item in payload["input"])
        assistant_messages = [
            item for item in payload["input"]
            if item.get("role") == "assistant"
        ]
        assert len(assistant_messages) == 1
        assert assistant_messages[0]["content"] == [
            {"type": "output_text", "text": "Hello!"},
        ]
        events = [
            {"type": "response.output_text.delta", "output_index": 0, "delta": "Sunny."},
            {"type": "response.completed", "response": {
                "id": "resp_test", "status": "completed", "output": [],
                "usage": {"input_tokens": 20, "output_tokens": 2, "total_tokens": 22},
            }},
        ]
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"},
            text="".join("data: " + json.dumps(event) + "\n\n" for event in events),
        )

    context = PluginContext(data={
        "model_connection": {
            "adapter": "openai", "base_url": "https://api.openai.test/v1",
            "api_key": "test-key",
        },
        "http_transport": httpx.MockTransport(respond),
    })
    result = await complete_model({
        "model": "gpt-6.1-terra",
        "messages": [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hello!"},
            {"role": "user", "content": "How is the weather?"},
            {"role": "assistant", "content": "", "tool_calls": [{
                "id": "call_weather", "type": "function", "function": {
                    "name": "weather", "arguments": "{}",
                },
            }]},
            {"role": "tool", "tool_call_id": "call_weather", "content": "Sunny"},
        ],
        "tools": [{"type": "function", "function": {
            "name": "weather", "parameters": {"type": "object", "properties": {}},
        }}],
    }, context, OPENAI_PROVIDER)

    assert len(calls) == 1
    assert result["content"] == "Sunny."
    assert result["usage"]["prompt_tokens"] == 20
    assert result["endpoint"] == "https://api.openai.test/v1/responses"


def test_model_plugins_have_no_fixed_wall_clock_timeout() -> None:
    assert MINIMAX_PLUGIN.timeout_seconds is None
    assert LOCAL_ONNX_PLUGIN.timeout_seconds is None


def test_openai_compatible_stream_requests_usage() -> None:
    assert OPENAI_COMPATIBLE_PROVIDER.include_stream_usage is True

    payload = _openai_payload(
        {"messages": [{"role": "user", "content": "hello"}]},
        OPENAI_COMPATIBLE_PROVIDER,
        "local-model",
    )

    assert payload["stream"] is True
    assert payload["stream_options"] == {"include_usage": True}


def test_aliyun_bailian_stream_requests_usage_and_reasoning_effort() -> None:
    payload = _openai_payload(
        {
            "messages": [{"role": "user", "content": "hello"}],
            "reasoning_effort": "high",
        },
        ALIYUN_BAILIAN_PROVIDER,
        "qwen3-max",
    )

    assert payload["stream_options"] == {"include_usage": True}
    assert payload["reasoning_effort"] == "high"


@pytest.mark.asyncio
@pytest.mark.parametrize("families,should_fallback", [
    ([socket.AF_INET6, socket.AF_INET], True),
    ([socket.AF_INET, socket.AF_INET], False),
    ([socket.AF_INET6], False),
    ([], False),
])
async def test_direct_transport_only_retries_dual_stack_over_ipv4(monkeypatch, families, should_fallback) -> None:
    calls: list[str] = []

    async def resolve(host, port, *, type):
        if not families:
            raise socket.gaierror("resolution failed")
        return [(family, type, 0, "", ()) for family in families]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)

    def fail_preferred(request: httpx.Request) -> httpx.Response:
        calls.append("preferred")
        raise httpx.ConnectError("TLS connection reset", request=request)

    def succeed_ipv4(request: httpx.Request) -> httpx.Response:
        calls.append("ipv4")
        return httpx.Response(200, json={"ok": True}, request=request)

    transport = _IPv4FallbackTransport(
        primary=httpx.MockTransport(fail_preferred),
        ipv4=httpx.MockTransport(succeed_ipv4),
    )
    async with httpx.AsyncClient(transport=transport) as client:
        if should_fallback:
            response = await client.get("https://provider.test/models")
            assert response.json() == {"ok": True}
            assert calls == ["preferred", "ipv4"]
        else:
            with pytest.raises(httpx.ConnectError, match="TLS connection reset"):
                await client.get("https://provider.test/models")
            assert calls == ["preferred"]


@pytest.mark.asyncio
async def test_direct_transport_does_not_replay_http_responses() -> None:
    calls: list[str] = []

    def reject(request: httpx.Request) -> httpx.Response:
        calls.append("preferred")
        return httpx.Response(401, request=request)

    def unexpected_ipv4(request: httpx.Request) -> httpx.Response:
        calls.append("ipv4")
        return httpx.Response(200, request=request)

    transport = _IPv4FallbackTransport(
        primary=httpx.MockTransport(reject),
        ipv4=httpx.MockTransport(unexpected_ipv4),
    )
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.get("https://dashscope.aliyuncs.com/api/v1/models")

    assert response.status_code == 401
    assert calls == ["preferred"]


@pytest.mark.asyncio
async def test_provider_resolves_profile_once_per_request(monkeypatch):
    from cyrene.core.plugin import PluginContext
    from cyrene.plugins.builtin.cyrene_model import configuration
    from cyrene.plugins.builtin.cyrene_model.opencode_go import OPENCODE_GO_PLUGIN

    lookups = []
    requests = []

    def resolve(profile_id):
        lookups.append(profile_id)
        return {"model": "deepseek-v4.1-flash", "base_url": "https://model.test/v1",
                "api_key": f"test-{len(lookups)}"}

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
        })

    monkeypatch.setattr(configuration, "candidate_for_profile", resolve)
    context = PluginContext(data={"model_profile_id": "agent", "http_transport": httpx.MockTransport(respond)})
    arguments = {"messages": [{"role": "user", "content": "hello", "_ctx": {"source": "local"}}]}
    for _ in range(2):
        await OPENCODE_GO_PLUGIN.handler(arguments, context)
    assert lookups == ["agent", "agent"]
    assert [request.headers["authorization"] for request in requests] == ["Bearer test-1", "Bearer test-2"]
    assert json.loads(requests[0].content)["messages"] == [{"role": "user", "content": "hello"}]
    assert "_ctx" in arguments["messages"][0]
    assert not context.services
