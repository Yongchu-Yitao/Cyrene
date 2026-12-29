from __future__ import annotations

import httpx
import pytest

from cyrene.core.plugin import Plugin, PluginContext, PluginRegistry, PluginRuntime
from cyrene.model.error_details import ModelCallError, classify_model_error
from cyrene.model.protocol_adapters import ModelStreamError


@pytest.mark.parametrize(
    ("message", "code", "retryable"),
    [
        ("HTTP 401 Unauthorized: Invalid API Key", "model_authentication_failed", False),
        ("HTTP 429 Too Many Requests", "model_rate_limited", True),
        ("quota exhausted", "model_quota_exhausted", False),
        ("model not found", "model_unavailable", False),
        ("context length exceeded", "model_request_too_large", False),
        ("connection refused", "model_connection_failed", True),
        ("HTTP 504 gateway timeout", "model_timeout", True),
        ("invalid JSON response", "model_response_invalid", True),
        ("No model is configured", "model_not_configured", False),
        ("MiniMax API key is not configured", "model_credentials_missing", False),
    ],
)
def test_model_errors_are_classified_into_actionable_public_codes(
    message: str,
    code: str,
    retryable: bool,
) -> None:
    details = classify_model_error(message)
    assert details.code == code
    assert details.retryable is retryable
    assert details.message_en
    assert details.message_zh


def test_http_status_error_uses_response_status_without_parsing_sdk_text() -> None:
    request = httpx.Request("POST", "https://model.invalid/v1/chat/completions")
    response = httpx.Response(401, request=request)
    exc = httpx.HTTPStatusError("request rejected", request=request, response=response)

    details = classify_model_error(exc)

    assert details.code == "model_authentication_failed"
    assert details.status_code == 401


def test_model_call_error_exports_only_content_free_stream_diagnostics() -> None:
    error = ModelCallError(
        classify_model_error("invalid JSON response"),
        diagnostics={
            "adapter": "anthropic",
            "http_status": 200,
            "termination_reason": "invalid_tool_arguments",
            "raw_line": 'data: {"secret":"must-not-leak"}',
            "tool_calls": [{
                "name": "toolbox",
                "arguments_length": 42,
                "arguments_sha256": "abc123",
                "arguments_validation": "invalid_json",
                "arguments": '{"secret":"must-not-leak"}',
            }],
        },
    )

    exported = error.as_error_details()

    assert exported["stream_diagnostics"] == {
        "adapter": "anthropic",
        "http_status": 200,
        "termination_reason": "invalid_tool_arguments",
        "tool_calls": [{
            "name": "toolbox",
            "arguments_length": 42,
            "arguments_sha256": "abc123",
            "arguments_validation": "invalid_json",
        }],
    }
    assert "must-not-leak" not in str(exported)


def test_tool_argument_stream_error_requires_changed_arguments() -> None:
    details = classify_model_error(
        ModelStreamError(
            "invalid_tool_arguments",
            "tool arguments were incomplete",
            {},
        )
    )

    assert details.code == "model_response_invalid"
    assert details.retryable is True
    assert details.retry_scope == "different_arguments"


def test_invalid_json_response_allows_immediate_recovery() -> None:
    details = classify_model_error("invalid JSON response")

    assert details.retry_scope == "immediate"
    assert details.as_dict()["retry_scope"] == "immediate"


@pytest.mark.asyncio
async def test_plugin_runtime_preserves_only_explicit_public_error_details() -> None:
    async def failing_model(_arguments, _context):
        raise ModelCallError(classify_model_error("HTTP 401 Unauthorized"))

    registry = PluginRegistry()
    registry.register_plugin(
        Plugin(
            "FailingModel",
            "test",
            {"type": "object"},
            failing_model,
            kind="model",
        ),
        source="test",
    )

    result = await PluginRuntime(registry).call(
        "FailingModel",
        {},
        PluginContext(),
    )

    assert result.success is False
    assert result.error == "Plugin execution failed."
    assert result.error_details["code"] == "model_authentication_failed"
    assert result.error_details["status_code"] == 401


@pytest.mark.asyncio
async def test_model_provider_exports_safe_stream_diagnostics(monkeypatch) -> None:
    from cyrene.plugins.builtin.cyrene_model import _shared

    diagnostics = {
        "adapter": "anthropic",
        "event_count": 3,
        "termination_reason": "eof_without_terminal_event",
        "stream_completed": False,
        "raw_line": 'data: {"private":"must-not-leak"}',
    }

    async def fail_stream(_arguments, _context, _provider):
        raise ModelStreamError(
            "upstream_incomplete",
            "stream ended early",
            diagnostics,
        )

    monkeypatch.setattr(_shared, "complete_model", fail_stream)
    provider = _shared.ModelProvider(
        id="test-provider",
        name="Test Provider",
        plugin_name="TestProvider",
        adapter="anthropic",
        default_base_url="https://provider.test/v1",
    )
    registry = PluginRegistry()
    registry.register_plugin(
        _shared.create_model_plugin(provider),
        source="test",
    )

    result = await PluginRuntime(registry).call(
        "TestProvider",
        {"operation": "complete", "messages": []},
        PluginContext(),
    )

    assert result.success is False
    assert result.error_details["code"] == "model_response_incomplete"
    assert result.error_details["stream_diagnostics"] == {
        "adapter": "anthropic",
        "event_count": 3,
        "termination_reason": "eof_without_terminal_event",
        "stream_completed": False,
    }
    assert "must-not-leak" not in str(result.error_details)


@pytest.mark.asyncio
async def test_endpoint_aggregation_preserves_selected_stream_diagnostics(
    monkeypatch,
) -> None:
    from cyrene.plugins.builtin.cyrene_model import _shared

    diagnostics = {
        "adapter": "anthropic",
        "http_status": 200,
        "termination_reason": "invalid_tool_arguments",
        "tool_calls": [{
            "index": "1",
            "name": "Write",
            "arguments_length": 10_049,
            "arguments_validation": "invalid_json",
        }],
    }

    async def fail_endpoint(**_kwargs):
        raise ModelStreamError(
            "invalid_tool_arguments",
            "invalid tool arguments",
            diagnostics,
        )

    monkeypatch.setattr(_shared, "_complete_stream_endpoint", fail_endpoint)
    provider = _shared.ModelProvider(
        id="test-provider",
        name="Test Provider",
        plugin_name="TestProvider",
        adapter="anthropic",
        default_base_url="https://provider.test/anthropic/v1",
        default_model="test-model",
        auth_type="none",
    )

    with pytest.raises(ModelCallError) as captured:
        await _shared.complete_model(
            {"messages": [{"role": "user", "content": "write a report"}]},
            PluginContext(),
            provider,
        )

    assert captured.value.details.retry_scope == "different_arguments"
    assert captured.value.as_error_details()["stream_diagnostics"] == diagnostics


@pytest.mark.parametrize("header", ["120", "Wed, 21 Oct 2037 07:28:00 GMT", "invalid", None])
def test_rate_limit_retry_after_survives_model_routing(header):
    from datetime import datetime, timezone
    from cyrene.model.error_details import details_from_mapping

    request = httpx.Request("POST", "https://model.invalid")
    response = httpx.Response(429, request=request, headers={"Retry-After": header} if header else {})
    before = datetime.now(timezone.utc).timestamp()
    details = classify_model_error(httpx.HTTPStatusError("busy", request=request, response=response))
    assert details.retry_scope == "after_delay"
    assert details_from_mapping(details.as_dict()) == details
    if header == "120":
        assert before + 120 <= details.retry_at <= datetime.now(timezone.utc).timestamp() + 120
    elif header and header.endswith("GMT"):
        assert details.retry_at == datetime(2037, 10, 21, 7, 28, tzinfo=timezone.utc).timestamp()
    else:
        assert details.retry_at is None


def test_http_429_exhausted_quota_does_not_schedule_rate_limit_recovery():
    request = httpx.Request("POST", "https://model.invalid")
    response = httpx.Response(429, request=request, headers={"Retry-After": "120"})
    exc = httpx.HTTPStatusError("rejected", request=request, response=response)
    exc.diagnostics = {"provider_error_code": "insufficient_quota"}
    details = classify_model_error(exc)
    assert (details.code, details.retryable, details.retry_at) == ("model_quota_exhausted", False, None)


def test_preferred_model_error_preserves_incomplete_and_primary_response_errors() -> None:
    from cyrene.model.error_details import preferred_model_error

    incomplete = classify_model_error(
        ModelStreamError("upstream_incomplete", "EOF", {"termination_reason": "eof_without_terminal_event"})
    )
    truncated = classify_model_error(
        ModelStreamError("output_limit", "length", {"finish_reason": "length"})
    )
    invalid = classify_model_error(
        ModelStreamError("invalid_tool_arguments", "bad args", {})
    )
    connect_err = classify_model_error("connection refused")
    service_503 = classify_model_error("HTTP 503 service unavailable")

    assert preferred_model_error([incomplete, connect_err]) is incomplete
    assert preferred_model_error([incomplete, service_503]) is incomplete
    assert preferred_model_error([truncated, connect_err]) is truncated
    assert preferred_model_error([invalid, connect_err], prefer_primary_response_error=True) is invalid
    assert preferred_model_error([invalid, service_503], prefer_primary_response_error=True) is invalid


def test_classify_endpoint_failure_downgrades_only_exhausted_eof_retries() -> None:
    from cyrene.model.error_details import classify_endpoint_failure

    eof_exc = ModelStreamError(
        "upstream_incomplete",
        "EOF",
        {"termination_reason": "eof_without_terminal_event"},
    )
    provider_incomplete_exc = ModelStreamError(
        "upstream_incomplete",
        "incomplete",
        {"termination_reason": "provider_response_incomplete"},
    )

    exhausted = classify_endpoint_failure(eof_exc, retry_count=3, retry_limit=3)
    assert exhausted.code == "model_response_incomplete"
    assert exhausted.retry_scope == "new_run"

    not_exhausted = classify_endpoint_failure(eof_exc, retry_count=0, retry_limit=3)
    assert not_exhausted.retry_scope == "immediate"

    provider_incomplete = classify_endpoint_failure(
        provider_incomplete_exc, retry_count=3, retry_limit=3
    )
    assert provider_incomplete.retry_scope == "immediate"


@pytest.mark.asyncio
async def test_model_router_preserves_primary_incomplete_error_over_offline_fallback(
    monkeypatch,
) -> None:
    from cyrene.plugins import model_router

    async def primary_fail(_arguments, _context):
        raise ModelCallError(
            classify_model_error(
                ModelStreamError(
                    "upstream_incomplete",
                    "EOF",
                    {"termination_reason": "eof_without_terminal_event"},
                )
            ),
            diagnostics={"termination_reason": "eof_without_terminal_event"},
        )

    async def fallback_fail(_arguments, _context):
        raise ModelCallError(classify_model_error("connection refused"))

    registry = PluginRegistry(include_core=False)
    registry.register_plugin(
        Plugin(
            "OpenCodeGo",
            "primary",
            {"type": "object"},
            primary_fail,
            kind="model",
            metadata={"provider": {"id": "opencode_go"}},
        ),
        source="test",
    )
    registry.register_plugin(
        Plugin(
            "OpenAICompatible",
            "fallback",
            {"type": "object"},
            fallback_fail,
            kind="model",
            metadata={"provider": {"id": "openai_compatible"}},
        ),
        source="test",
    )
    registry.register_plugin(model_router.create_model_router_plugin(), source="test")

    candidates = [
        {"id": "p1", "profile_id": "p1", "provider": "opencode_go", "adapter": "opencode_go", "model": "deepseek-v4.1-flash"},
        {"id": "p2", "profile_id": "p2", "provider": "openai_compatible", "adapter": "openai_compatible", "model": "qwen3.8-flash-next"},
    ]
    monkeypatch.setattr(model_router, "_routed_candidates", lambda *_a, **_kw: (candidates, {}))
    monkeypatch.setattr(model_router, "_eligible_candidates", lambda cands, *_a, **_kw: cands)

    result = await PluginRuntime(registry).call(
        model_router.MODEL_ROUTER_PLUGIN,
        {"messages": [{"role": "user", "content": "hi"}]},
        PluginContext(),
    )

    assert result.success is False
    assert result.error_details["code"] == "model_response_incomplete"
    assert result.error_details["stream_diagnostics"]["termination_reason"] == "eof_without_terminal_event"
