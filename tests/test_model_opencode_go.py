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


def test_go_discovery_parses_efforts_context_vision_and_filters_decision_models():
    from cyrene.model.protocol_adapters import parse_discovery_response

    payload = {
        "data": [
            {
                "id": "gpt-6-luna",
                "type": "chat",
                "name": "GPT 6 Luna",
                "description": "Frontier responses model",
                "modalities": {"input": ["text", "image/png"], "output": ["text"]},
                "capabilities": {
                    "tools": {"supported": True},
                    "reasoning": {
                        "supported": True,
                        "effort": ["none", "low", "medium", "high", "xhigh", "max"],
                    },
                },
                "limit": {"context": 1050000, "output": 128000},
            },
            {
                "id": "minimax-m4",
                "type": "chat",
                "name": "MiniMax M4",
                "modalities": {"input": ["text", "image/jpeg"], "output": ["text"]},
                "capabilities": {
                    "tools": {"supported": True},
                    "reasoning": {
                        "supported": True,
                        "default": {"type": "effort", "value": "max"},
                        "effort": ["low", "medium", "high", "xhigh", "max"],
                    },
                },
                "limit": {"context": 1000000, "output": 262144},
            },
            {
                "id": "jev-1.14",
                "type": "decision",
                "name": "Jev 1.14",
                "limit": {"context": 64000},
            },
            {
                "id": "text-embedding-3-small",
                "type": "embedding",
                "name": "Embedding",
                "limit": {"context": 8192},
            },
        ]
    }
    models = parse_discovery_response("openai", payload, provider_preset="opencode_go")
    by_id = {m["id"]: m for m in models}
    assert set(by_id) == {"gpt-6-luna", "minimax-m4", "text-embedding-3-small"}
    assert by_id["gpt-6-luna"]["capabilities"] == ["chat", "vision", "tools", "reasoning"]
    assert by_id["gpt-6-luna"]["context_limit"] == 1050000
    assert by_id["gpt-6-luna"]["supported_reasoning_efforts"] == [
        "none", "low", "medium", "high", "xhigh", "max",
    ]
    assert by_id["minimax-m4"]["default_reasoning_effort"] == "max"
    assert by_id["text-embedding-3-small"]["capabilities"] == ["embedding"]


@pytest.mark.parametrize(
    ("model", "configured", "expected_aux"),
    [
        ("gpt-6-luna", "high", "none"),
        ("gpt-5.6-luna", "max", "none"),
        ("hy4-flash", "high", "none"),
        ("muse-spark-1.3-contributor", "high", "minimal"),
        ("deepseek-v4.1-flash", "high", "low"),
        ("deepseek-v4-pro", "max", "high"),
        ("glm-5.4", "high", "low"),
        ("grok-4.7", "high", "low"),
        ("claude-haiku-5-5", "high", "low"),
        ("qwen4-max", "xhigh", "low"),
        ("minimax-m4", "max", "low"),
        ("kimi-k3.1-pro", "max", "low"),
        ("kimi-k3", "max", "max"),
        ("gemini-4-argon", "high", "low"),
        ("subq-savant-1.4-free", "high", "low"),
    ],
)
def test_go_models_downgrade_auxiliary_reasoning_effort_to_lowest(
    model: str,
    configured: str,
    expected_aux: str,
):
    from cyrene.plugins.model_router import _provider_arguments

    candidate = {
        "model": model,
        "provider_preset": "opencode_go",
        "adapter": "openai",
        "reasoning_effort": configured,
    }
    args = _provider_arguments(
        {},
        candidate,
        [{"role": "user", "content": "decide"}],
        model_call_kind="permission_review",
        caller="permission_reviewer",
    )
    assert args["reasoning_effort"] == expected_aux
    main_args = _provider_arguments(
        {},
        candidate,
        [{"role": "user", "content": "solve"}],
        model_call_kind="agent",
        caller="main_agent",
    )
    assert main_args["reasoning_effort"] == configured


def test_native_protocols_normalize_forced_tool_choice_and_reasoning_effort():
    from cyrene.core.plugin.core_impl.permission import (
        PERMISSION_DECIDE_TOOL,
        PERMISSION_DECIDE_TOOL_CHOICE,
    )
    from cyrene.model.opencode_go_catalog import opencode_go_tool_choices
    from cyrene.model.protocol_adapters import prepare_request

    messages = [{"role": "user", "content": "review"}]
    # OpenAI Responses flattens named function tool_choice.
    resp = prepare_request(
        "openai_responses",
        api_key="k",
        messages=messages,
        tools=[PERMISSION_DECIDE_TOOL],
        model="gpt-6-luna",
        max_tokens=None,
        stream=True,
        response_format=None,
        reasoning_effort="none",
        tool_choice=PERMISSION_DECIDE_TOOL_CHOICE,
        supported_tool_choices=opencode_go_tool_choices("gpt-6-luna"),
    )
    assert resp.payload["tool_choice"] == {"type": "function", "name": "decide"}
    assert resp.payload["reasoning"] == {"effort": "none"}

    # subq-savant only supports auto/none -> degrades forced tool choice to auto.
    subq = prepare_request(
        "openai_responses",
        api_key="k",
        messages=messages,
        tools=[PERMISSION_DECIDE_TOOL],
        model="subq-savant-1.4-free",
        max_tokens=None,
        stream=True,
        response_format=None,
        reasoning_effort="low",
        tool_choice=PERMISSION_DECIDE_TOOL_CHOICE,
        supported_tool_choices=opencode_go_tool_choices("subq-savant-1.4-free"),
    )
    assert subq.payload["tool_choice"] == "auto"

    # Anthropic converts named tool_choice, sets claude-haiku-5 budget, and emits output_config.
    anth = prepare_request(
        "anthropic",
        api_key="k",
        messages=messages,
        tools=[PERMISSION_DECIDE_TOOL],
        model="claude-haiku-5-5",
        max_tokens=None,
        stream=True,
        response_format=None,
        reasoning_effort="low",
        tool_choice=PERMISSION_DECIDE_TOOL_CHOICE,
        supported_tool_choices=opencode_go_tool_choices("claude-haiku-5-5"),
    )
    assert anth.payload["max_tokens"] == 128_000
    assert anth.payload["tool_choice"] == {"type": "tool", "name": "decide"}
    assert anth.payload["output_config"] == {"effort": "low"}

    # minimax-m3 only supports auto tool_choice on Anthropic Messages.
    mm3 = prepare_request(
        "anthropic",
        api_key="k",
        messages=messages,
        tools=[PERMISSION_DECIDE_TOOL],
        model="minimax-m3",
        max_tokens=None,
        stream=True,
        response_format=None,
        reasoning_effort="",
        tool_choice=PERMISSION_DECIDE_TOOL_CHOICE,
        supported_tool_choices=opencode_go_tool_choices("minimax-m3"),
    )
    assert mm3.payload["tool_choice"] == {"type": "auto"}

    # Gemini converts forced tool_choice to ANY + allowedFunctionNames and sets thinkingConfig.
    gem = prepare_request(
        "gemini",
        api_key="k",
        messages=messages,
        tools=[PERMISSION_DECIDE_TOOL],
        model="gemini-4-argon",
        max_tokens=None,
        stream=True,
        response_format=None,
        reasoning_effort="low",
        tool_choice=PERMISSION_DECIDE_TOOL_CHOICE,
        supported_tool_choices=opencode_go_tool_choices("gemini-4-argon"),
    )
    assert gem.payload["toolConfig"] == {
        "functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": ["decide"]},
    }
    assert gem.payload["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "LOW"}


def test_go_chat_completions_compat_tool_choice_temperature_and_reasoning_content():
    from cyrene.core.plugin.core_impl.permission import (
        PERMISSION_DECIDE_TOOL,
        PERMISSION_DECIDE_TOOL_CHOICE,
    )

    # minimax-m4: auto-only tool_choice, no temperature, reasoning_content normalized.
    mm4 = _shared._openai_payload(
        {
            "messages": [
                {"role": "user", "content": "hi"},
                {
                    "role": "assistant",
                    "content": "step",
                    "reasoning_details": [{"type": "reasoning.text", "text": "thought"}],
                },
            ],
            "tools": [PERMISSION_DECIDE_TOOL],
            "tool_choice": PERMISSION_DECIDE_TOOL_CHOICE,
            "temperature": 0.0,
            "reasoning_effort": "low",
        },
        OPENCODE_GO_PROVIDER,
        "minimax-m4",
    )
    assert mm4["tool_choice"] == "auto"
    assert "temperature" not in mm4
    assert mm4["reasoning_effort"] == "low"
    assert "thinking" not in mm4
    assert mm4["messages"][1]["reasoning_content"] == "thought"
    assert "reasoning_details" not in mm4["messages"][1]

    # kimi-k3.1-pro: degrades named tool_choice to required.
    kimi = _shared._openai_payload(
        {
            "messages": [{"role": "user", "content": "review"}],
            "tools": [PERMISSION_DECIDE_TOOL],
            "tool_choice": PERMISSION_DECIDE_TOOL_CHOICE,
            "reasoning_effort": "low",
        },
        OPENCODE_GO_PROVIDER,
        "kimi-k3.1-pro",
    )
    assert kimi["tool_choice"] == "required"

    # HTTP schema accepts none and minimal reasoningEffort.
    from cyrene.workbench.http.schemas import ChatMessageBody, ChatUpdateBody

    assert ChatMessageBody(reasoningEffort="none").reasoningEffort == "none"
    assert ChatUpdateBody(reasoningEffort="minimal").reasoningEffort == "minimal"
