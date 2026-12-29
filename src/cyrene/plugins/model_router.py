"""AgentSession model routing over live ``kind=model`` Provider Plugins."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from cyrene.core.plugin.execution import (
    PluginInvocationError,
    invoke_plugin,
    require_plugin_execution,
)
from .tool_call_parsers import (
    CODEX_OAUTH_TOOL_CALL_PARSER_PLUGIN,
    GENERIC_TOOL_CALL_PARSER,
    GENERIC_TOOL_CALL_PARSER_PLUGIN,
)
from .model_catalog import (
    candidate_identity,
    candidate_provider_id,
    configured_model_candidates,
    remember_model_success,
    resolve_registered_model_plugin,
)
from cyrene.core.plugin.plugin import Plugin, PluginContext
from cyrene.model.error_details import (
    ModelCallError,
    ModelErrorDetails,
    classify_model_error,
    details_from_mapping,
    preferred_model_error,
)
from cyrene.model.status import publish_context_model_status

MODEL_ROUTER_PLUGIN = "CyreneModelRouter"
EXACT_MODEL_UNAVAILABLE = "Requested exact model identity is no longer configured"
logger = logging.getLogger(__name__)
_TRUNCATED_FINISH_REASONS = frozenset({
    "length",
    "max_tokens",
    "max_tokens_reached",
    "max_output_tokens",
})


def _invalid_provider_result_details(exc: BaseException) -> ModelErrorDetails:
    """Preserve nested parser retry semantics at the model boundary."""

    details = classify_model_error("invalid Provider Plugin result")
    if not isinstance(exc, PluginInvocationError):
        return details
    failure = exc.result.failure
    if failure is None:
        return details
    return replace(
        details,
        retryable=failure.retryable,
        retry_scope=failure.retry_scope,
    )


def _tool_call_parser(plugin: Plugin) -> str:
    provider = plugin.metadata.get("provider")
    if not isinstance(provider, Mapping):
        return GENERIC_TOOL_CALL_PARSER
    return str(
        provider.get("tool_call_parser") or GENERIC_TOOL_CALL_PARSER
    ).strip()


_BUILTIN_PARSER_HANDLERS = (
    GENERIC_TOOL_CALL_PARSER_PLUGIN.handler,
    CODEX_OAUTH_TOOL_CALL_PARSER_PLUGIN.handler,
)


async def _parse_tool_calls(
    raw_calls: Any,
    provider_plugin: Plugin,
    tools: Any,
) -> list[dict[str, Any]]:
    parser_name = _tool_call_parser(provider_plugin)
    execution = require_plugin_execution()
    parser = execution.runtime.registry.resolve(parser_name)
    if (
        parser.kind != "tool"
        or parser.metadata.get("tool_call_parser") is not True
        or parser.metadata.get("model_visible") is not False
    ):
        raise ValueError(
            f"Provider Plugin selected a non-parser Plugin: {parser_name!r}"
        )
    call_list = raw_calls if isinstance(raw_calls, list) else []
    if not call_list and parser.handler in _BUILTIN_PARSER_HANDLERS:
        return []
    parsed = await invoke_plugin(
        parser_name,
        {
            "tool_calls": call_list,
            "tools": tools if isinstance(tools, list) else [],
        },
        review=False,
        arguments_normalized=True,
    )
    if not isinstance(parsed, Mapping) or not isinstance(
        parsed.get("tool_calls"),
        list,
    ):
        raise ValueError(
            f"Tool-call parser Plugin {parser_name!r} returned an invalid result"
        )
    calls: list[dict[str, Any]] = []
    for call in parsed["tool_calls"]:
        if not isinstance(call, Mapping):
            raise ValueError(
                f"Tool-call parser Plugin {parser_name!r} returned a non-object call"
            )
        name = str(call.get("name") or "").strip()
        arguments = call.get("arguments")
        if not name or not isinstance(arguments, Mapping):
            raise ValueError(
                f"Tool-call parser Plugin {parser_name!r} returned a non-canonical call"
            )
        normalized: dict[str, Any] = {
            "id": str(call.get("id") or ""),
            "name": name,
            "arguments": dict(arguments),
        }
        if call.get("arguments_normalized") is True:
            normalized["arguments_normalized"] = True
        calls.append(normalized)
    return calls


_IMAGE_BLOCK_TYPES = frozenset({"image_url", "input_image", "cyrene_local_image"})


def _split_request_token_components(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
) -> tuple[int, list[Mapping[str, Any]]]:
    """Compute model-independent text/tool tokens and collect image blocks once."""

    from cyrene.observability.context_trace import approx_token_count

    base_total = 0
    image_blocks: list[Mapping[str, Any]] = []
    for message in messages:
        content = message.get("content")
        budget_message = message
        if isinstance(content, list):
            text_blocks = []
            for block in content:
                if isinstance(block, Mapping) and block.get("type") in _IMAGE_BLOCK_TYPES:
                    image_blocks.append(block)
                else:
                    text_blocks.append(block)
            budget_message = {**message, "content": text_blocks}
        base_total += 4 + approx_token_count(
            json.dumps(budget_message, ensure_ascii=False, sort_keys=True, default=str)
        )
    if tools:
        base_total += sum(approx_token_count(json.dumps(t, ensure_ascii=False, sort_keys=True, default=str)) for t in tools)
    return base_total, image_blocks


def request_token_estimate(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    *,
    model: str = "",
) -> int:
    """Conservatively gate configured context windows without the old client."""

    from cyrene.model.image_tokens import estimate_image_tokens

    base_total, image_blocks = _split_request_token_components(messages, tools)
    if not image_blocks:
        return base_total
    return base_total + sum(
        estimate_image_tokens(block, model=model) for block in image_blocks
    )


def _candidate_context_limit(candidate: Mapping[str, Any]) -> int:
    try:
        explicit = int(candidate.get("context_limit") or candidate.get("ctx_limit") or 0)
    except (TypeError, ValueError):
        explicit = 0
    if explicit > 0:
        return explicit
    try:
        from cyrene.platform.config_store import effective_ctx_limit_for_model

        return max(
            0,
            int(effective_ctx_limit_for_model(str(candidate.get("model") or "")) or 0),
        )
    except Exception:
        return 0


def _eligible_candidates(
    candidates: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    max_tokens: Any,
    *,
    estimated_input_tokens: Any = None,
) -> list[dict[str, Any]]:
    try:
        prepared = max(0, int(estimated_input_tokens))
    except (TypeError, ValueError):
        prepared = None
    try:
        output_tokens = max(0, int(max_tokens or 0))
    except (TypeError, ValueError):
        output_tokens = 0
    limits = [_candidate_context_limit(candidate) for candidate in candidates]
    if prepared is None and not any(limits):
        return list(candidates)
    base_tokens: int | None = None
    image_blocks: list[Mapping[str, Any]] = []
    image_tokens_by_bucket: dict[bool, int] = {}
    if prepared is None:
        base_tokens, image_blocks = _split_request_token_components(messages, tools)
    eligible: list[dict[str, Any]] = []
    rejected: list[tuple[str, int, int]] = []
    for candidate, limit in zip(candidates, limits):
        if not limit:
            eligible.append(candidate)
            continue
        if prepared is not None:
            input_tokens = prepared
        else:
            assert base_tokens is not None
            if not image_blocks:
                input_tokens = base_tokens
            else:
                model_name = str(candidate.get("model") or "")
                qwen3_bucket = model_name.lower().startswith(("qwen3", "qwen-3"))
                img_tokens = image_tokens_by_bucket.get(qwen3_bucket)
                if img_tokens is None:
                    from cyrene.model.image_tokens import estimate_image_tokens

                    img_tokens = sum(
                        estimate_image_tokens(block, model=model_name)
                        for block in image_blocks
                    )
                    image_tokens_by_bucket[qwen3_bucket] = img_tokens
                input_tokens = base_tokens + img_tokens
        required = input_tokens + output_tokens
        if required > limit:
            rejected.append((str(candidate.get("model") or ""), limit, required))
            continue
        eligible.append(candidate)
    if not eligible and rejected:
        limits_text = ", ".join(f"{model}={limit}" for model, limit, _ in rejected)
        required = min(required for _, _, required in rejected)
        raise ValueError(
            "Model request exceeds all configured context windows; "
            f"requires about {required} tokens; configured limits: {limits_text}"
        )
    return eligible


def _safe_provider_context(candidate: Mapping[str, Any]) -> dict[str, Any]:
    """Pass only lookup/identity data through Runtime observability."""

    return {
        "id": str(candidate.get("id") or ""),
        "profile_id": str(candidate.get("profile_id") or candidate.get("id") or ""),
        "connection_id": str(candidate.get("connection_id") or ""),
        "model": str(candidate.get("model") or ""),
        "provider": str(candidate.get("provider") or ""),
        "adapter": str(candidate.get("adapter") or ""),
        "reasoning_effort": str(candidate.get("reasoning_effort") or ""),
        "preferred_endpoint": str(candidate.get("preferred_endpoint") or ""),
    }


_REASONING_EFFORT_ORDER: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
    "ultra",
)
_REASONING_EFFORT_RANK: dict[str, int] = {
    name: index for index, name in enumerate(_REASONING_EFFORT_ORDER)
}

_LOWEST_EFFORT_CALL_KINDS: frozenset[str] = frozenset({
    "permission",
    "permission_review",
    "vision",
    "browser_vision",
    "compaction",
    "context_compactor",
    "compactor",
    "workbench_session_namer",
    "workbench_chat_group_metadata",
    "workbench_memory",
    "memory_steward",
    "skill_param_extractor",
    "skill_purpose_namer",
    "skill_candidate_matcher",
    "plugin:example_summary",
    "pdf_context_planner",
    "doctor_probe",
    "cyrene_duplex_talk_arbiter",
    "cyrene_duplex_arbitrator",
    "cyrene_duplex_side_responder",
})


def _extract_effort_names(raw: Any) -> list[str]:
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return []
    efforts: list[str] = []
    for option in raw:
        if isinstance(option, Mapping):
            value = str(
                option.get("reasoningEffort")
                or option.get("reasoning_effort")
                or option.get("effort")
                or ""
            ).strip().lower()
        else:
            value = str(option or "").strip().lower()
        if value in _REASONING_EFFORT_RANK:
            efforts.append(value)
    return efforts


def supported_reasoning_efforts_for(
    candidate: Mapping[str, Any] | None,
    *,
    provider_metadata: Mapping[str, Any] | None = None,
) -> tuple[str, ...]:
    """Return known selectable reasoning effort levels ordered from lowest to highest."""
    source = candidate if isinstance(candidate, Mapping) else {}
    efforts = _extract_effort_names(
        source.get("supported_reasoning_efforts")
        or source.get("supportedReasoningEfforts")
    )
    if not efforts and isinstance(provider_metadata, Mapping):
        efforts = _extract_effort_names(
            provider_metadata.get("supported_reasoning_efforts")
            or provider_metadata.get("supportedReasoningEfforts")
        )
    if not efforts and provider_metadata is None and source:
        try:
            from cyrene.core.plugin import application_plugin_scope

            scope = application_plugin_scope()
            registry = getattr(scope, "registry", None) if scope is not None else None
            if registry is not None:
                provider = resolve_registered_model_plugin(
                    registry,
                    candidate_provider_id(source),
                    str(source.get("adapter") or source.get("provider") or ""),
                )
                meta = provider.metadata.get("provider") if provider is not None and isinstance(provider.metadata, Mapping) else None
                if isinstance(meta, Mapping):
                    efforts = _extract_effort_names(
                        meta.get("supported_reasoning_efforts")
                        or meta.get("supportedReasoningEfforts")
                    )
        except Exception:
            efforts = []
    adapter = str(source.get("adapter") or source.get("provider") or "").strip().lower()
    model_name = str(source.get("model") or source.get("name") or source.get("id") or "").strip().lower()
    if not efforts and adapter == "codex_oauth" and model_name:
        try:
            from cyrene.model.codex_provider import get_codex_provider

            efforts = _extract_effort_names(
                get_codex_provider().cached_supported_reasoning_efforts(model_name)
            )
        except Exception:
            efforts = []
    provider_id = candidate_provider_id(source)
    if not provider_id and isinstance(provider_metadata, Mapping):
        provider_id = str(provider_metadata.get("id") or "").strip().lower()
    if not efforts and provider_id == "opencode_go" and model_name:
        from cyrene.model.opencode_go_catalog import opencode_go_supported_reasoning_efforts

        efforts = list(opencode_go_supported_reasoning_efforts(model_name))
    if not efforts and (adapter == "deepseek" or "deepseek" in model_name):
        efforts = ["low", "high", "max"]
    unique = sorted(set(efforts), key=_REASONING_EFFORT_RANK.__getitem__)
    return tuple(unique)


def lowest_selectable_reasoning_effort(
    candidate: Mapping[str, Any] | None,
    *,
    provider_metadata: Mapping[str, Any] | None = None,
) -> str:
    """Return the lowest selectable reasoning effort for this model/provider, or ''."""
    efforts = supported_reasoning_efforts_for(
        candidate,
        provider_metadata=provider_metadata,
    )
    return efforts[0] if efforts else ""


def highest_selectable_reasoning_effort(
    candidate: Mapping[str, Any] | None,
    *,
    provider_metadata: Mapping[str, Any] | None = None,
) -> str:
    """Return the highest selectable non-'none' reasoning effort for this model/provider, or ''."""
    efforts = [
        e
        for e in supported_reasoning_efforts_for(
            candidate,
            provider_metadata=provider_metadata,
        )
        if e and e != "none"
    ]
    return efforts[-1] if efforts else ""


def downgrade_reasoning_effort_to_lowest(
    effort: Any,
    candidate: Mapping[str, Any] | None,
    *,
    provider_metadata: Mapping[str, Any] | None = None,
) -> str:
    """Downgrade an explicit effort to the model's lowest selectable effort (never upgrading or guessing)."""
    current = str(effort or "").strip().lower()
    if not current:
        return ""
    lowest = lowest_selectable_reasoning_effort(
        candidate,
        provider_metadata=provider_metadata,
    )
    if not lowest:
        return current
    if _REASONING_EFFORT_RANK.get(current, -1) > _REASONING_EFFORT_RANK[lowest]:
        return lowest
    return current


def _provider_arguments(
    arguments: Mapping[str, Any],
    candidate: Mapping[str, Any],
    messages: list[dict[str, Any]],
    *,
    model_call_kind: str = "",
    caller: str = "",
    provider_metadata: Mapping[str, Any] | None = None,
    personal_assistant: bool = False,
    boost_active: bool = False,
    reasoning_effort_override: str = "",
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "operation": "complete",
        "messages": messages,
        "model": str(candidate.get("model") or ""),
    }
    for key in (
        "tools",
        "tool_choice",
        "max_tokens",
        "temperature",
        "response_format",
    ):
        if arguments.get(key) is not None:
            result[key] = arguments[key]
    effort = str(candidate.get("reasoning_effort") or "").strip().lower()
    override = str(reasoning_effort_override or "").strip().lower()
    if override:
        supported = supported_reasoning_efforts_for(
            candidate,
            provider_metadata=provider_metadata,
        )
        if not supported or override in supported:
            effort = override
    is_lowest_aux = (
        model_call_kind in _LOWEST_EFFORT_CALL_KINDS
        or caller in _LOWEST_EFFORT_CALL_KINDS
    )
    if is_lowest_aux:
        if effort:
            effort = downgrade_reasoning_effort_to_lowest(
                effort,
                candidate,
                provider_metadata=provider_metadata,
            )
        elif personal_assistant and not boost_active:
            lowest = lowest_selectable_reasoning_effort(
                candidate,
                provider_metadata=provider_metadata,
            )
            if lowest:
                effort = lowest
    elif personal_assistant:
        if boost_active:
            highest = highest_selectable_reasoning_effort(
                candidate,
                provider_metadata=provider_metadata,
            )
            if highest:
                effort = highest
        else:
            lowest = lowest_selectable_reasoning_effort(
                candidate,
                provider_metadata=provider_metadata,
            )
            if lowest:
                effort = lowest
    if effort:
        result["reasoning_effort"] = effort
    return result


def _provider_id(plugin: Plugin, candidate: Mapping[str, Any]) -> str:
    provider = plugin.metadata.get("provider")
    if isinstance(provider, Mapping) and str(provider.get("id") or "").strip():
        return str(provider.get("id") or "").strip().lower()
    return candidate_provider_id(candidate)


async def _normalized_provider_result(
    value: Mapping[str, Any],
    candidate: Mapping[str, Any],
    provider_plugin: Plugin,
    tools: Any,
) -> dict[str, Any]:
    finish_reason = str(value.get("finish_reason") or "").strip().lower()
    content = value.get("content")
    reasoning = value.get("reasoning")
    if not isinstance(reasoning, str):
        reasoning = value.get("reasoning_content")
    reasoning_details = value.get("reasoning_details")
    usage = value.get("usage")
    model = str(value.get("model") or candidate.get("model") or "")
    endpoint = str(value.get("endpoint") or "")
    identity = candidate_identity(
        candidate,
        model=model,
        endpoint=endpoint,
        provider_id=_provider_id(provider_plugin, candidate),
    )
    try:
        latency_ms = max(0.0, float(value.get("latency_ms") or 0.0))
    except (TypeError, ValueError):
        latency_ms = 0.0
    # A length stop does not imply malformed arguments: some providers return
    # complete tool calls at the output limit. Validate the entire batch before
    # accepting it, just as for any other finish reason.
    try:
        tool_calls = await _parse_tool_calls(
            value.get("tool_calls"), provider_plugin, tools,
        )
    except PluginInvocationError as exc:
        if finish_reason not in _TRUNCATED_FINISH_REASONS:
            raise
        raise ModelCallError(
            classify_model_error("model output truncated"),
            diagnostics=value.get("stream_diagnostics"),
        ) from exc
    result = {
        "content": content if isinstance(content, str) else "",
        "reasoning": reasoning if isinstance(reasoning, str) else "",
        "reasoning_details": ([dict(item) for item in reasoning_details if isinstance(item, Mapping)] if isinstance(reasoning_details, list) else []),
        "tool_calls": tool_calls,
        "finish_reason": str(value.get("finish_reason") or ""),
        "usage": dict(usage) if isinstance(usage, Mapping) else {},
        "usage_observation": (dict(value["usage_observation"]) if isinstance(value.get("usage_observation"), Mapping) else {}),
        "model": model,
        "model_identity": identity,
        "response_id": str(value.get("response_id") or value.get("id") or ""),
        "observation_node_id": str(value.get("observation_node_id") or ""),
        "latency_ms": latency_ms,
        "endpoint": endpoint,
        "provider_plugin": provider_plugin.name,
    }
    stream_diagnostics = value.get("stream_diagnostics")
    if isinstance(stream_diagnostics, Mapping):
        result["stream_diagnostics"] = dict(stream_diagnostics)
    completion_tokens = result["usage"].get("completion_tokens") or result["usage"].get("output_tokens")
    try:
        result["output_tokens_per_second"] = max(0, int(completion_tokens or 0)) / (latency_ms / 1000.0) if latency_ms > 0 else 0.0
    except (TypeError, ValueError):
        result["output_tokens_per_second"] = 0.0
    return result


def _failed_provider_response(value: Mapping[str, Any]) -> dict[str, Any]:
    """Preserve the Provider result that failed router normalization.

    Successful LLM accounting events already retain tool arguments. Keeping the
    same evidence for failed calls makes malformed streamed arguments
    diagnosable instead of replacing the response with an empty object.
    """

    snapshot: dict[str, Any] = {}
    for key in (
        "content",
        "reasoning",
        "reasoning_details",
        "tool_calls",
        "finish_reason",
        "usage",
        "usage_observation",
        "model",
        "model_identity",
        "response_id",
        "observation_node_id",
        "latency_ms",
        "endpoint",
        "stream_diagnostics",
    ):
        if key in value:
            snapshot[key] = value[key]

    diagnostics: list[dict[str, Any]] = []
    raw_calls = value.get("tool_calls")
    for index, raw_call in enumerate(raw_calls if isinstance(raw_calls, list) else ()):
        if not isinstance(raw_call, Mapping):
            diagnostics.append({"index": index, "invalid_call_type": True})
            continue
        function = raw_call.get("function")
        source = function if isinstance(function, Mapping) else raw_call
        arguments = source.get("arguments")
        if isinstance(arguments, str):
            serialized = arguments
        else:
            try:
                serialized = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
            except (TypeError, ValueError):
                serialized = repr(arguments)
        diagnostics.append({
            "index": index,
            "id": str(raw_call.get("id") or ""),
            "name": str(source.get("name") or ""),
            "arguments_length": len(serialized),
            "arguments_sha256": hashlib.sha256(
                serialized.encode("utf-8")
            ).hexdigest(),
        })
    snapshot["normalization_failed"] = True
    snapshot["tool_call_diagnostics"] = diagnostics
    return snapshot


def _clean_llm_event_messages(messages: Sequence[Mapping[str, Any]], stripped: bool) -> list[dict[str, Any]]:
    from cyrene.observability.context_trace import strip_context_metadata

    if stripped and not any(isinstance(m, Mapping) and "_ctx" in m for m in messages):
        return list(messages)
    return strip_context_metadata(messages)


def _llm_event_writer_enabled(context: PluginContext, run_context: Mapping[str, Any]) -> bool:
    writer = context.services.get("runtime_events") or run_context.get("runtime_event_writer") or context.data.get("runtime_event_writer")
    if not callable(writer):
        return False
    accepts = getattr(writer, "accepts_event_type", None)
    return not callable(accepts) or bool(accepts("llm_call"))


async def _publish_llm_event(
    context: PluginContext,
    *,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    candidate: Mapping[str, Any],
    provider_plugin: str,
    response: Mapping[str, Any] | None,
    duration_ms: float,
    status: str,
    error: str = "",
    messages_stripped: bool = False,
) -> None:
    try:
        run_context = context.data.get("run_context")
        run_context = run_context if isinstance(run_context, Mapping) else {}
        if not _llm_event_writer_enabled(context, run_context):
            return
        from cyrene.core.plugin.context import publish_runtime_event
        from cyrene.observability.context_trace import summarize_context_trace

        session_id = str(context.data.get("session_id") or run_context.get("session_id") or context.tree_id or "")
        round_id = str(context.data.get("run_id") or run_context.get("round_id") or run_context.get("run_id") or "")
        stripped_messages = _clean_llm_event_messages(messages, messages_stripped)
        event: dict[str, Any] = {
            "type": "llm_call",
            "caller": str(context.data.get("caller") or run_context.get("caller") or "main_agent"),
            "phase": str(context.data.get("model_call_kind") or "agent"),
            "session_id": session_id,
            "round_id": round_id,
            "model": str((response or {}).get("model") or candidate.get("model") or ""),
            "provider": candidate_provider_id(candidate),
            "provider_plugin": provider_plugin,
            "tools": [str(tool.get("function", {}).get("name") or "") for tool in (tools or []) if isinstance(tool, Mapping)],
            "messages": stripped_messages,
            "context_trace": summarize_context_trace(stripped_messages),
            "response": dict(response or {}),
            "usage": dict((response or {}).get("usage") or {}),
            "usage_observation": dict(
                (response or {}).get("usage_observation") or {}
            ),
            "duration_ms": max(0, int(duration_ms)),
            "status": status,
        }
        if error:
            event["error"] = str(error)[:1000]
        await publish_runtime_event(context, event)
    except Exception:
        # Presentation/accounting telemetry must not invalidate a model result.
        return


async def _publish_fallback(
    context: PluginContext,
    failed: Mapping[str, Any],
    fallback: Mapping[str, Any],
) -> None:
    try:
        from cyrene.core.plugin.context import publish_runtime_event
        fallback_model = str(fallback.get("model") or "")
        await publish_context_model_status(
            context,
            status="switching",
            model=fallback_model,
        )

        await publish_runtime_event(
            context,
            {
                "type": "phase_transition",
                "from": "primary_model",
                "to": "fallback_model",
                "detail": "Primary model unavailable, switching to a fallback model.",
                "detail_key": "phase.modelFallback",
                "detail_params": {
                    "failedModel": str(failed.get("model") or ""),
                    "fallbackModel": fallback_model,
                },
            },
        )
    except Exception:
        return


async def _persist_fallback_result(
    context: PluginContext,
    candidate: Mapping[str, Any],
    *,
    status: str,
) -> None:
    # AgentSession owns recovery and the final run error. A failed provider
    # attempt can still recover, so it must not leave a failure card in chat.
    if status == "failed" and context.data.get("model_call_kind") == "agent":
        return
    await publish_context_model_status(
        context,
        status=status,
        model=str(candidate.get("model") or ""),
    )


async def _reset_model_stream(context: PluginContext) -> None:
    sink = context.services.get("model_stream")
    if not callable(sink):
        return
    result = sink({"type": "reply_start", "reset": True})
    if hasattr(result, "__await__"):
        await result


async def _publish_next_fallback(
    context: PluginContext,
    candidate: Mapping[str, Any],
    eligible: list[dict[str, Any]],
    index: int,
) -> None:
    if index + 1 >= len(eligible):
        return
    await _reset_model_stream(context)
    await _publish_fallback(context, candidate, eligible[index + 1])


def _routed_candidates(
    session_id: str,
    route: str,
    requested_identity: Any,
) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(requested_identity, Mapping):
        candidates = configured_model_candidates(session_id, route=route)
        if not candidates:
            raise ModelCallError(
                classify_model_error(f"No model is configured in the {route} route")
            )
        return candidates, f"{route} model route"

    from .model_catalog import resolve_exact_model_candidate

    exact_identity = dict(requested_identity)
    identity_fields = (
        "candidateId",
        "profileId",
        "profile_id",
        "provider",
        "adapter",
        "model",
        "baseUrl",
    )
    exact_candidate = (
        resolve_exact_model_candidate(exact_identity)
        if any(str(exact_identity.get(key) or "").strip() for key in identity_fields)
        else None
    )
    if exact_candidate is None:
        raise ModelCallError(
            classify_model_error("model not found: " + EXACT_MODEL_UNAVAILABLE)
        )
    return [exact_candidate], "requested exact model"


def _route_call_inputs(
    arguments: dict[str, Any], context: PluginContext
) -> tuple[list[Any], list[Any] | None, str, str, list[dict[str, Any]]]:
    messages = arguments.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty array")
    if not all(isinstance(message, Mapping) for message in messages):
        raise ValueError("messages entries must be objects")
    tools = arguments.get("tools")
    if tools is not None and not isinstance(tools, list):
        raise ValueError("tools must be an array")

    session_id = str(context.data.get("session_id") or context.tree_id or "")
    route = str(arguments.get("route") or context.data.get("model_route") or "primary").strip().lower()
    if route not in {"primary", "secondary", "vision"}:
        raise ValueError(f"Unsupported chat model route: {route}")
    model_messages = messages if all(isinstance(item, dict) for item in messages) else [dict(item) for item in messages]
    return messages, tools, session_id, route, model_messages


async def _prepare_image_request(candidates, model_messages):
    from cyrene.core.context.images import has_local_images, image_references, materialize_images

    if has_local_images(model_messages):
        if not candidates or "vision" not in (candidates[0].get("capabilities") or []):
            # If the user switched from a vision model to a text-only model mid-conversation,
            # degrade historical tool-loaded image observations instead of failing the turn.
            degraded = [
                image_references(msg)
                if isinstance(msg, Mapping) and msg.get("tool_image_observation")
                else msg
                for msg in model_messages
            ]
            if not has_local_images(degraded):
                return candidates, degraded
            from cyrene.core.plugin.plugin import PluginExecutionError, PluginFailure
            raise PluginExecutionError(PluginFailure(
                error_code="model_vision_required",
                message="The selected model does not support image input; select a vision-capable model.",
                retry_scope="after_config_change",
            ))
        candidates = [candidate for candidate in candidates if "vision" in (candidate.get("capabilities") or [])]
        model_messages = await asyncio.to_thread(materialize_images, model_messages)
    return candidates, model_messages


async def route_model_call(
    arguments: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any]:
    """Try configured candidates by invoking their actual Provider Plugins."""

    delegate = context.services.get("model_delegate")
    if delegate is not None:
        return await delegate(arguments, context)
    _messages, tools, session_id, route, model_messages = _route_call_inputs(arguments, context)
    candidates, candidate_context = _routed_candidates(
        session_id,
        route,
        context.data.get("model_identity"),
    )

    candidates, model_messages = await _prepare_image_request(candidates, model_messages)
    from cyrene.model.transcript_policy import require_single_provider_family
    require_single_provider_family(candidates, context=candidate_context)
    try:
        eligible = _eligible_candidates(
            candidates,
            model_messages,
            tools if isinstance(tools, list) else None,
            arguments.get("max_tokens"),
            estimated_input_tokens=context.data.get("prepared_request_tokens"),
        )
    except ValueError as exc:
        raise ModelCallError(classify_model_error(exc)) from exc
    execution = require_plugin_execution()
    # Provider Plugins receive the complete explicit PluginContext below. No
    # legacy Agent ContextVar binding is needed (or allowed) on this path.
    failures: list[str] = []
    public_failures: list[ModelErrorDetails] = []
    failure_diagnostics: list[Mapping[str, Any] | None] = []
    for index, candidate in enumerate(eligible):
        provider = resolve_registered_model_plugin(
            execution.runtime.registry,
            candidate_provider_id(candidate),
            str(candidate.get("adapter") or candidate.get("provider") or ""),
        )
        if provider is None or provider.name == MODEL_ROUTER_PLUGIN:
            error = "no matching kind=model Provider Plugin is registered"
            failures.append(f"{candidate.get('model') or candidate.get('id')}: {error}")
            public_failures.append(classify_model_error("model service unavailable"))
            failure_diagnostics.append(None)
            await _publish_llm_event(
                context,
                messages=model_messages,
                tools=tools if isinstance(tools, list) else None,
                candidate=candidate,
                provider_plugin="",
                response=None,
                duration_ms=0,
                status="failed",
                error=error,
                messages_stripped=True,
            )
            await _publish_next_fallback(context, candidate, eligible, index)
            continue
        provider_meta = (
            provider.metadata.get("provider")
            if isinstance(provider.metadata, Mapping)
            and isinstance(provider.metadata.get("provider"), Mapping)
            else None
        )
        provider_args = _provider_arguments(
            arguments,
            candidate,
            model_messages,
            model_call_kind=str(context.data.get("model_call_kind") or ""),
            caller=str(context.data.get("caller") or ""),
            provider_metadata=provider_meta,
            personal_assistant=context.data.get("personal_assistant") is True,
            boost_active=context.data.get("boost_active") is True,
            reasoning_effort_override=str(
                context.data.get("reasoning_effort_override") or ""
            ),
        )
        effective_effort = str(provider_args.get("reasoning_effort") or "").strip().lower()
        effective_candidate = (
            {**candidate, "reasoning_effort": effective_effort}
            if effective_effort != str(candidate.get("reasoning_effort") or "").strip().lower()
            else candidate
        )
        provider_context = replace(
            context,
            hooks=None,
            data={
                **dict(context.data),
                "model_candidate": _safe_provider_context(effective_candidate),
                "model_profile_id": str(candidate.get("profile_id") or candidate.get("id") or ""),
            },
        )
        started = time.perf_counter()
        result = await execution.runtime.call(
            provider.name,
            provider_args,
            provider_context,
            call_id=f"{execution.call.id}.provider.{index}",
            arguments_normalized=True,
            _owned_arguments=True,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if not result.success or not isinstance(result.value, Mapping):
            error = result.error or "Provider Plugin returned no result"
            failures.append(f"{provider.name}({candidate.get('model')}): {error}")
            public_failure = details_from_mapping(result.error_details)
            if public_failure is None and result.failure is not None:
                # Runtime timeouts are structured Plugin failures. Preserve
                # that code instead of reclassifying a localized message such
                # as Chinese "超时", which previously became the generic
                # model_call_failed error.
                public_failure = details_from_mapping(result.failure.as_dict())
            stream_diagnostics = result.error_details.get("stream_diagnostics")
            public_failures.append(public_failure or classify_model_error(error))
            failure_diagnostics.append(
                dict(stream_diagnostics)
                if isinstance(stream_diagnostics, Mapping)
                else None
            )
            failed_response = (
                {"stream_diagnostics": dict(stream_diagnostics)}
                if isinstance(stream_diagnostics, Mapping)
                else None
            )
            await _publish_llm_event(
                context,
                messages=model_messages,
                tools=tools if isinstance(tools, list) else None,
                candidate=effective_candidate,
                provider_plugin=provider.name,
                response=failed_response,
                duration_ms=elapsed_ms,
                status="failed",
                error=error,
                messages_stripped=True,
            )
            # A malformed request is shared by every candidate. Switching models
            # hides the cause and replays the same invalid tool/message history.
            # A malformed tool name needs a corrected request from the session,
            # not generation against unchanged history by another candidate.
            invalid_tool_name = (
                public_failures[-1].code == "model_response_invalid"
                and isinstance(stream_diagnostics, Mapping)
                and stream_diagnostics.get("termination_reason") == "invalid_tool_name"
            )
            if public_failures[-1].code == "model_request_invalid" or invalid_tool_name:
                await _persist_fallback_result(context, candidate, status="failed")
                raise ModelCallError(public_failures[-1], diagnostics=stream_diagnostics)
            await _publish_next_fallback(context, candidate, eligible, index)
            continue

        try:
            output = await _normalized_provider_result(
                result.value,
                effective_candidate,
                provider,
                tools,
            )
        except Exception as exc:
            error = f"invalid Provider Plugin result: {exc}"
            await _publish_llm_event(
                context,
                messages=model_messages,
                tools=tools if isinstance(tools, list) else None,
                candidate=effective_candidate,
                provider_plugin=provider.name,
                response=_failed_provider_response(result.value),
                duration_ms=elapsed_ms,
                status="failed",
                error=error,
                messages_stripped=True,
            )
            await _persist_fallback_result(
                context,
                candidate,
                status="failed",
            )
            logger.warning(
                "Model Provider Plugin returned a protocol-invalid result: %s(%s): %s",
                provider.name,
                candidate.get("model"),
                error,
            )
            # The Provider was reachable and returned a response.  A failure
            # while normalizing that response (for example, requesting a tool
            # that is not in the current schema) is a protocol error, not
            # evidence that this model candidate is unavailable.  Falling back
            # here can duplicate generation and lets a shared parser failure
            # poison otherwise healthy fallback candidates.
            if isinstance(exc, ModelCallError):
                raise
            raise ModelCallError(
                _invalid_provider_result_details(exc),
                diagnostics=result.value.get("stream_diagnostics"),
            ) from exc
        await _publish_llm_event(
            context,
            messages=model_messages,
            tools=tools if isinstance(tools, list) else None,
            candidate=effective_candidate,
            provider_plugin=provider.name,
            response=output,
            duration_ms=output.get("latency_ms") or elapsed_ms,
            status="completed",
            messages_stripped=True,
        )
        if index > 0:
            await _persist_fallback_result(
                context,
                candidate,
                status="switched",
            )
        try:
            remember_model_success(
                session_id,
                candidate,
                str(output.get("endpoint") or ""),
                route=str(candidate.get("_model_route") or route),
            )
        except Exception:
            pass
        return output

    if eligible:
        await _persist_fallback_result(
            context,
            eligible[-1],
            status="failed",
        )
    logger.warning(
        "All configured model Provider Plugins failed: %s",
        "; ".join(failures),
    )
    preferred = preferred_model_error(public_failures, prefer_primary_response_error=True)
    diagnostics = next(
        (
            failure_diagnostics[index]
            for index, details in enumerate(public_failures)
            if details is preferred
        ),
        None,
    )
    raise ModelCallError(preferred, diagnostics=diagnostics)


def create_model_router_plugin() -> Plugin:
    """Create the AgentSession-only candidate router."""

    return Plugin(
        name=MODEL_ROUTER_PLUGIN,
        description=("Route one Agent model call through the configured editable Provider Plugins."),
        input_schema={
            "type": "object",
            "properties": {
                "messages": {"type": "array"},
                "tools": {"type": "array"},
                "tool_choice": {
                    "oneOf": [
                        {"type": "string", "enum": ["auto", "none", "required"]},
                        {"type": "object"},
                    ]
                },
                "max_tokens": {"type": "integer"},
                "temperature": {"type": "number"},
                "response_format": {"type": "object"},
                "route": {
                    "type": "string",
                    "enum": ["primary", "secondary", "vision"],
                    "default": "primary",
                },
            },
            "required": ["messages"],
            "additionalProperties": False,
        },
        handler=route_model_call,
        kind="model",
    )


__all__ = [
    "EXACT_MODEL_UNAVAILABLE",
    "MODEL_ROUTER_PLUGIN",
    "create_model_router_plugin",
    "request_token_estimate",
    "route_model_call",
]
