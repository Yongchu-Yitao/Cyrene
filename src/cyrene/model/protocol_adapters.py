"""Wire-protocol adapters for remote model providers.

Convert OpenAI-shaped tool-loop messages to native protocols for Anthropic
Messages, OpenAI Responses, Gemini generateContent, and OpenAI-compatible
Chat Completions for the editable model Provider Plugins.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, AsyncIterator, Awaitable, Callable, Mapping
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import httpx

from .http_errors import raise_for_model_status
from .opencode_go_catalog import (
    opencode_go_runtime_adapter,
    parse_opencode_go_models,
)
from .stream_encoding import ModelStreamError, strict_utf8_lines
from .stream_diagnostics import enrich_stream_errors, new_stream_diagnostics

from cyrene.model.stream_decoder import StreamDecoder


NATIVE_PROTOCOL_ADAPTERS = frozenset({"anthropic", "openai_responses", "gemini"})
OPENAI_CHAT_ADAPTERS = frozenset({"openai", "openai_compatible", "ollama"})
_OFFICIAL_VERSIONED_OPENAI_CHAT_HOSTS = frozenset({
    "api.deepseek.com",
    "api.moonshot.cn",
    "api.minimax.com",
    "api.minimax.io",
    "api.minimaxi.com",
})


@dataclass(frozen=True, slots=True)
class PreparedRequest:
    payload: dict[str, Any]
    headers: dict[str, str]


def runtime_adapter_for_provider(
    adapter_id: str,
    model: str,
    *,
    provider_preset: str = "",
) -> str:
    """Resolve provider presets whose models use more than one wire protocol.

    Official GPT-6 models use Responses for Agent/tool requests. Existing
    OpenAI connections may still be saved with the Chat Completions adapter.
    OpenCode Go publishes one model catalog backed by Chat Completions,
    Responses, and Anthropic Messages endpoints. The durable connection stays
    a single service while each selected profile is routed over the protocol
    documented for its model family.
    """

    adapter = str(adapter_id or "openai_compatible").strip().lower()
    preset = str(provider_preset or "").strip().lower()
    model_id = str(model or "").strip().lower().rsplit("/", 1)[-1]
    if (
        preset == "openai"
        and adapter in {"openai", "openai_compatible"}
        and model_id.startswith("gpt-6")
    ):
        return "openai_responses"
    if preset != "opencode_go":
        return adapter
    return opencode_go_runtime_adapter(model_id)


def official_versioned_chat_endpoint(base_url: str) -> str | None:
    """Return the sole supported Chat Completions route for known providers."""
    base = str(base_url or "").strip().rstrip("/")
    try:
        parsed = urlsplit(base)
        port = parsed.port
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme.lower() != "https"
        or host not in _OFFICIAL_VERSIONED_OPENAI_CHAT_HOSTS
        or port not in {None, 443}
        or parsed.path.lower() not in {"", "/v1"}
        or parsed.query
        or parsed.fragment
    ):
        return None
    return f"https://{host}/v1/chat/completions"


def protocol_endpoints(adapter_id: str, base_url: str, model: str) -> list[str]:
    adapter = str(adapter_id or "openai_compatible").strip().lower()
    base = str(base_url or "").strip().rstrip("/")
    if base == "https://opencode.ai/inference/go/openai/v1":
        if adapter == "anthropic":
            base = "https://opencode.ai/inference/go/anthropic/v1"
        elif adapter == "gemini":
            base = "https://opencode.ai/inference/go/google/v1beta"
    if adapter == "openai_responses":
        return [f"{base}/responses"]
    if adapter == "anthropic":
        return [f"{base}/messages"]
    if adapter == "gemini":
        model_id = str(model or "").strip()
        if model_id.startswith("models/"):
            model_id = model_id[len("models/"):]
        return [f"{base}/models/{quote(model_id, safe='')}:generateContent"]
    if adapter == "ollama":
        compatibility_base = base if base.endswith("/v1") else f"{base}/v1"
        return [f"{compatibility_base}/chat/completions"]
    official_endpoint = official_versioned_chat_endpoint(base)
    if official_endpoint:
        return [official_endpoint]
    return [f"{base}/chat/completions"]


def _aliyun_bailian_discovery_url(base_url: str) -> str:
    """Map a Bailian OpenAI-compatible endpoint to its model catalog API."""

    parsed = urlsplit(str(base_url or "").strip().rstrip("/"))
    path = parsed.path.rstrip("/")
    compatible_suffix = "/compatible-mode/v1"
    if path.endswith(compatible_suffix):
        path = path[: -len(compatible_suffix)] + "/api/v1/models"
    else:
        path += "/models"
    query = urlencode({"page_no": 1, "page_size": 100})
    return urlunsplit((parsed.scheme, parsed.netloc, path, query, ""))


def discovery_request(
    adapter_id: str,
    base_url: str,
    api_key: str,
    *,
    provider_preset: str = "",
) -> tuple[str, dict[str, str]]:
    adapter = str(adapter_id or "openai_compatible").strip().lower()
    base = str(base_url or "").strip().rstrip("/")
    preset = str(provider_preset or "").strip().lower()
    if preset == "opencode_go" and base == "https://opencode.ai/inference/go/openai/v1":
        return "https://opencode.ai/inference/go/v1/models", {
            "Authorization": f"Bearer {api_key}"
        }
    if preset == "aliyun_bailian":
        return _aliyun_bailian_discovery_url(base), {
            "Authorization": f"Bearer {api_key}"
        }
    if adapter == "ollama":
        return f"{base}/api/tags", {}
    if adapter == "anthropic":
        return f"{base}/models", {
            "x-api-key": str(api_key or ""),
            "anthropic-version": "2023-06-01",
        }
    if adapter == "gemini":
        return f"{base}/models", {"x-goog-api-key": str(api_key or "")}
    official_endpoint = official_versioned_chat_endpoint(base)
    if official_endpoint:
        base = official_endpoint.removesuffix("/chat/completions")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    return f"{base}/models", headers


def next_discovery_page(
    endpoint: str,
    payload: Any,
    *,
    provider_preset: str = "",
) -> str | None:
    """Return the next catalog page URL for a paginated Provider response."""

    if str(provider_preset or "").strip().lower() != "aliyun_bailian":
        return None
    source = payload if isinstance(payload, dict) else {}
    output = source.get("output") if isinstance(source.get("output"), dict) else {}
    try:
        page_no = max(1, int(output.get("page_no") or 1))
        page_size = int(output.get("page_size") or 0)
        total = max(0, int(output.get("total") or 0))
    except (TypeError, ValueError):
        return None
    if page_size <= 0 or page_no * page_size >= total:
        return None
    parsed = urlsplit(str(endpoint or ""))
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["page_no"] = str(page_no + 1)
    query["page_size"] = str(page_size)
    return urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment)
    )


def _parse_aliyun_bailian_models(payload: Any) -> list[dict[str, Any]]:
    source = payload if isinstance(payload, dict) else {}
    if source.get("success") is False:
        detail = str(source.get("message") or source.get("code") or "").strip()
        raise ValueError(
            "Alibaba Cloud Model Studio model discovery failed"
            + (f": {detail}" if detail else "")
        )
    output = source.get("output") if isinstance(source.get("output"), dict) else {}
    raw_items = output.get("models") if isinstance(output.get("models"), list) else []
    result: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("model") or "").strip()
        if not model_id:
            continue
        raw_capabilities = {
            str(value or "").strip().lower()
            for value in item.get("capabilities") or []
            if str(value or "").strip()
        }
        features = {
            str(value or "").strip().lower()
            for value in item.get("features") or []
            if str(value or "").strip()
        }
        inference = (
            item.get("inference_metadata")
            if isinstance(item.get("inference_metadata"), dict)
            else {}
        )
        request_modalities = {
            str(value or "").strip().lower()
            for value in inference.get("request_modality") or []
            if str(value or "").strip()
        }
        response_modalities = {
            str(value or "").strip().lower()
            for value in inference.get("response_modality") or []
            if str(value or "").strip()
        }
        supports_chat = bool(
            raw_capabilities.intersection({"tg", "vu", "multimodal-omni"})
            or (
                "text" in request_modalities
                and "text" in response_modalities
            )
        )
        if not supports_chat:
            continue
        capabilities = ["chat"]
        if "image" in request_modalities or "vu" in raw_capabilities:
            capabilities.append("vision")
        if "function-calling" in features:
            capabilities.append("tools")
        if "reasoning" in raw_capabilities:
            capabilities.append("reasoning")
        discovered: dict[str, Any] = {
            "id": model_id,
            "model": model_id,
            "name": str(item.get("name") or model_id).strip() or model_id,
            "capabilities": capabilities,
        }
        description = str(item.get("description") or "").strip()
        if description:
            discovered["description"] = description
        model_info = item.get("model_info") if isinstance(item.get("model_info"), dict) else {}
        try:
            context_limit = int(model_info.get("context_window") or 0)
        except (TypeError, ValueError):
            context_limit = 0
        if context_limit > 0:
            discovered["context_limit"] = context_limit
        result.append(discovered)
    return result


def parse_discovery_response(
    adapter_id: str,
    payload: Any,
    *,
    provider_preset: str = "",
) -> list[dict[str, Any]]:
    adapter = str(adapter_id or "openai_compatible").strip().lower()
    preset = str(provider_preset or "").strip().lower()
    if preset == "aliyun_bailian":
        return _parse_aliyun_bailian_models(payload)
    if preset == "opencode_go":
        return parse_opencode_go_models(payload)
    if not isinstance(payload, dict):
        raise ValueError("invalid response: expected a model discovery object")
    source = payload
    raw_items: Any
    if adapter == "ollama":
        raw_items = source.get("models")
    elif adapter == "gemini":
        raw_items = source.get("models")
    else:
        raw_items = source.get("data")
    if not isinstance(raw_items, list):
        raise ValueError("invalid response: expected a model array")
    result: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        model_id = str(
            item.get("id") or item.get("name") or item.get("model") or ""
        ).strip()
        if adapter == "gemini" and model_id.startswith("models/"):
            model_id = model_id[len("models/"):]
        if not model_id:
            continue
        if adapter == "gemini":
            methods = item.get("supportedGenerationMethods") or []
            if isinstance(methods, list) and "generateContent" not in methods:
                continue
        capabilities = ["chat"]
        lowered = model_id.lower()
        if "embed" in lowered:
            capabilities = ["embedding"]
        elif adapter in {"anthropic", "gemini"}:
            capabilities.extend(["vision", "tools", "reasoning"])
        else:
            architecture = (
                item.get("architecture")
                if isinstance(item.get("architecture"), dict)
                else {}
            )
            input_modalities = architecture.get("input_modalities") or []
            if not isinstance(input_modalities, list):
                input_modalities = []
            supported_parameters = item.get("supported_parameters") or []
            if not isinstance(supported_parameters, list):
                supported_parameters = []
            if "image" in input_modalities or any(
                token in lowered for token in ("vision", "gpt-4o", "gpt-5")
            ):
                capabilities.append("vision")
            if "tools" in supported_parameters or "tool_choice" in supported_parameters:
                capabilities.append("tools")
            if "reasoning" in supported_parameters or "include_reasoning" in supported_parameters:
                capabilities.append("reasoning")
        discovered = {
            "id": model_id,
            "model": model_id,
            "name": str(
                item.get("displayName")
                or item.get("display_name")
                or item.get("name")
                or model_id
            ),
            "capabilities": list(dict.fromkeys(capabilities)),
        }
        try:
            context_limit = int(item.get("context_length") or 0)
        except (TypeError, ValueError):
            context_limit = 0
        if context_limit > 0:
            discovered["context_limit"] = context_limit
        result.append(discovered)
    return result


def _data_uri(value: str) -> tuple[str, str] | None:
    source = str(value or "")
    if not source.startswith("data:") or ";base64," not in source:
        return None
    header, data = source.split(",", 1)
    media_type = header[5:].split(";", 1)[0] or "application/octet-stream"
    return media_type, data


def _openai_image_url(block: dict[str, Any]) -> str:
    image = block.get("image_url")
    if isinstance(image, dict):
        return str(image.get("url") or "")
    return str(image or block.get("url") or "")


def _tool_definitions(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        function = tool.get("function") if isinstance(tool.get("function"), dict) else {}
        name = str(function.get("name") or "").strip()
        if not name:
            continue
        result.append({
            "name": name,
            "description": str(function.get("description") or ""),
            "parameters": function.get("parameters") if isinstance(function.get("parameters"), dict) else {"type": "object", "properties": {}},
        })
    return result


def schema_accepts_null(schema: Mapping[str, Any]) -> bool:
    expected = schema.get("type")
    if expected == "null":
        return True
    if isinstance(expected, list) and "null" in expected:
        return True
    enum = schema.get("enum")
    if isinstance(enum, list) and None in enum:
        return True
    for keyword in ("anyOf", "oneOf"):
        branches = schema.get(keyword)
        if isinstance(branches, list) and any(
            isinstance(branch, Mapping) and schema_accepts_null(branch)
            for branch in branches
        ):
            return True
    return False


_schema_accepts_null = schema_accepts_null


_OPENAI_STRICT_UNSUPPORTED_KEYWORDS = frozenset({
    "allOf",
    "contains",
    "dependentRequired",
    "dependentSchemas",
    "else",
    "if",
    "maxContains",
    "minContains",
    "not",
    "oneOf",
    "patternProperties",
    "propertyNames",
    "then",
    "unevaluatedProperties",
    "uniqueItems",
})
_STRICT_RECURSIVE_KEYS = frozenset({
    "default",
    "anyOf",
    "oneOf",
    "allOf",
    "$defs",
    "definitions",
    "items",
    "properties",
})
_LENGTH_FINISH_REASONS = frozenset({
    "max_tokens",
    "max_tokens_reached",
    "max_output_tokens",
})


def _normalize_finish_reason(finish: str) -> str:
    lowered = finish.lower()
    return "length" if lowered in _LENGTH_FINISH_REASONS else lowered


def _clone_json_schema(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _clone_json_schema(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clone_json_schema(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _clone_json_schema(item) for key, item in value.items()}
    return value


def _supports_openai_strict_schema(value: Any) -> bool:
    """Return whether strict mode can preserve this schema's semantics."""

    if isinstance(value, list):
        return all(_supports_openai_strict_schema(item) for item in value)
    if not isinstance(value, Mapping):
        return True
    if _OPENAI_STRICT_UNSUPPORTED_KEYWORDS.intersection(value):
        return False
    expected = value.get("type")
    if expected == "object" or "properties" in value:
        if not isinstance(value.get("properties"), Mapping):
            return False
        if (
            "additionalProperties" in value
            and value.get("additionalProperties") is not False
        ):
            return False
    return all(_supports_openai_strict_schema(item) for item in value.values())


def _openai_strict_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Return a strict-mode schema without changing the runtime contract.

    OpenAI strict function tools require every object property to be listed in
    ``required``. Preserve optional Plugin fields by making them nullable at
    the wire boundary; the tool-call parser removes those synthetic nulls
    before validating against the original Plugin schema.
    """

    result = {
        str(key): _clone_json_schema(value)
        for key, value in schema.items()
        if key not in _STRICT_RECURSIVE_KEYS
    }
    for keyword in ("anyOf", "oneOf", "allOf"):
        if keyword in schema:
            branches = schema[keyword]
            if isinstance(branches, list):
                result[keyword] = [
                    _openai_strict_schema(branch)
                    if isinstance(branch, Mapping)
                    else _clone_json_schema(branch)
                    for branch in branches
                ]
            else:
                result[keyword] = _clone_json_schema(branches)
    for keyword in ("$defs", "definitions"):
        if keyword in schema:
            definitions = schema[keyword]
            if isinstance(definitions, Mapping):
                result[keyword] = {
                    str(name): _openai_strict_schema(value)
                    if isinstance(value, Mapping)
                    else _clone_json_schema(value)
                    for name, value in definitions.items()
                }
            else:
                result[keyword] = _clone_json_schema(definitions)
    if "items" in schema:
        items = schema["items"]
        result["items"] = (
            _openai_strict_schema(items)
            if isinstance(items, Mapping)
            else _clone_json_schema(items)
        )

    if "properties" in schema:
        properties = schema["properties"]
        if isinstance(properties, Mapping):
            raw_required = schema.get("required")
            originally_required = {
                str(name)
                for name in (raw_required if isinstance(raw_required, list) else ())
                if isinstance(name, str)
            }
            strict_properties: dict[str, Any] = {}
            for raw_name, raw_schema in properties.items():
                name = str(raw_name)
                child = (
                    _openai_strict_schema(raw_schema)
                    if isinstance(raw_schema, Mapping)
                    else {}
                )
                if name not in originally_required and not schema_accepts_null(child):
                    child = {"anyOf": [child, {"type": "null"}]}
                strict_properties[name] = child
            result["properties"] = strict_properties
            result["required"] = list(strict_properties)
            result["additionalProperties"] = False
        else:
            result["properties"] = _clone_json_schema(properties)
    return result


@lru_cache(maxsize=256)
def _cached_openai_tool_schema(schema_json: str) -> tuple[bool, dict[str, Any]]:
    parsed = json.loads(schema_json)
    strict = _supports_openai_strict_schema(parsed)
    return strict, (_openai_strict_schema(parsed) if strict else parsed)


def _openai_response_tool(item: Mapping[str, Any]) -> dict[str, Any]:
    parameters = item.get("parameters")
    schema = parameters if isinstance(parameters, Mapping) else {}
    try:
        schema_json = json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        strict = _supports_openai_strict_schema(schema)
        resolved = _openai_strict_schema(schema) if strict else _clone_json_schema(schema)
    else:
        strict, cached = _cached_openai_tool_schema(schema_json)
        resolved = _clone_json_schema(cached)
    return {
        "type": "function",
        "name": str(item.get("name") or ""),
        "description": str(item.get("description") or ""),
        "parameters": resolved,
        "strict": strict,
    }


def _anthropic_content(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    result: list[dict[str, Any]] = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") in {"text", "input_text", "output_text"}:
            result.append({"type": "text", "text": str(block.get("text") or "")})
        elif block.get("type") in {"image_url", "input_image"}:
            url = _openai_image_url(block)
            inline = _data_uri(url)
            if inline:
                result.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": inline[0], "data": inline[1]},
                })
            elif url.startswith(("http://", "https://")):
                result.append({"type": "image", "source": {"type": "url", "url": url}})
            else:
                raise ValueError("Anthropic image input requires an HTTPS URL or base64 data URI")
    return result


def _anthropic_messages(messages: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, Any]]]:
    system_parts: list[str] = []
    converted: list[dict[str, Any]] = []
    tool_names: dict[str, str] = {}
    for message in messages:
        role = str(message.get("role") or "user")
        if role in {"system", "developer"}:
            text = str(message.get("content") or "")
            if text:
                system_parts.append(text)
            continue
        if role == "assistant":
            content = _anthropic_content(message.get("content"))
            for call in message.get("tool_calls") or []:
                function = call.get("function") if isinstance(call, dict) else {}
                call_id = str(call.get("id") or f"toolu_{uuid.uuid4().hex}")
                name = str((function or {}).get("name") or "")
                tool_names[call_id] = name
                arguments = (function or {}).get("arguments") or "{}"
                try:
                    parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
                except json.JSONDecodeError:
                    parsed = {"value": str(arguments)}
                content.append({"type": "tool_use", "id": call_id, "name": name, "input": parsed})
            if content:
                converted.append({"role": "assistant", "content": content})
            continue
        if role == "tool":
            call_id = str(message.get("tool_call_id") or "")
            block = {
                "type": "tool_result",
                "tool_use_id": call_id,
                "content": str(message.get("content") or ""),
            }
            if converted and converted[-1].get("role") == "user" and all(
                isinstance(item, dict) and item.get("type") == "tool_result"
                for item in converted[-1].get("content") or []
            ):
                converted[-1]["content"].append(block)
            else:
                converted.append({"role": "user", "content": [block]})
            continue
        user_content = _anthropic_content(message.get("content"))
        if user_content:
            converted.append({"role": "user", "content": user_content})
    return system_parts, converted


def _with_anthropic_cache_breakpoint(block: dict[str, Any]) -> dict[str, Any]:
    return {**block, "cache_control": {"type": "ephemeral"}}


def _mark_message_tail_cache(message: dict[str, Any]) -> dict[str, Any]:
    content = message.get("content")
    return {**message, "content": [*content[:-1], _with_anthropic_cache_breakpoint(content[-1])]} if content else message


def _anthropic_cached_prompt(
    system: str | list[str],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> tuple[str | list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Place cache breakpoints on protocol content blocks, never at request root."""
    cached_tools = [*tools[:-1], _with_anthropic_cache_breakpoint(tools[-1])] if tools else []
    system_blocks = [system] if isinstance(system, str) and system else ([p for p in system if p] if isinstance(system, list) else [])
    cached_system: str | list[dict[str, Any]] = (
        [_with_anthropic_cache_breakpoint({"type": "text", "text": system_blocks[0]}), *({"type": "text", "text": p} for p in system_blocks[1:])]
        if system_blocks else ""
    )
    cached_messages = list(messages)
    if cached_messages and cached_messages[-1].get("content"):
        cached_messages[-1] = _mark_message_tail_cache(cached_messages[-1])
        if len(cached_messages) >= 6 and cached_messages[-3].get("content"):
            cached_messages[-3] = _mark_message_tail_cache(cached_messages[-3])
    return cached_system, cached_messages, cached_tools


def _responses_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for message in messages:
        role = str(message.get("role") or "user")
        if role == "tool":
            result.append({
                "type": "function_call_output",
                "call_id": str(message.get("tool_call_id") or ""),
                "output": str(message.get("content") or ""),
            })
            continue
        content = message.get("content")
        blocks: list[dict[str, Any]] = []
        text_type = "output_text" if role == "assistant" else "input_text"
        if isinstance(content, str):
            blocks = [{"type": text_type, "text": content}] if content else []
        else:
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") in {"text", "input_text", "output_text"}:
                    text = str(block.get("text") or "")
                    if text:
                        blocks.append({"type": text_type, "text": text})
                elif block.get("type") in {"image_url", "input_image"}:
                    blocks.append({"type": "input_image", "image_url": _openai_image_url(block)})
        # Assistant history is model output, even when it is replayed as input.
        # Tool-only turns are represented by function_call items below; an
        # empty assistant message is not a valid Responses output message.
        if blocks or role != "assistant":
            result.append({"type": "message", "role": role, "content": blocks})
        if role == "assistant":
            for call in message.get("tool_calls") or []:
                function = call.get("function") if isinstance(call, dict) else {}
                result.append({
                    "type": "function_call",
                    "call_id": str(call.get("id") or ""),
                    "name": str((function or {}).get("name") or ""),
                    "arguments": str((function or {}).get("arguments") or "{}"),
                })
    return result


def _gemini_parts(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"text": content}] if content else []
    result: list[dict[str, Any]] = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        if block.get("type") in {"text", "input_text", "output_text"}:
            result.append({"text": str(block.get("text") or "")})
        elif block.get("type") in {"image_url", "input_image"}:
            url = _openai_image_url(block)
            inline = _data_uri(url)
            if not inline:
                raise ValueError("Gemini image input requires a base64 data URI")
            result.append({"inlineData": {"mimeType": inline[0], "data": inline[1]}})
    return result


def _append_gemini_tool_response(contents: list[dict[str, Any]], name: str, raw: Any) -> None:
    try:
        response = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        response = {"result": str(raw or "")}
    if not isinstance(response, dict):
        response = {"result": response}
    part = {"functionResponse": {"name": name, "response": response}}
    if contents and contents[-1].get("role") == "user" and all(
        isinstance(item, dict) and "functionResponse" in item
        for item in contents[-1].get("parts") or []
    ):
        contents[-1]["parts"].append(part)
    else:
        contents.append({"role": "user", "parts": [part]})


def _gemini_messages(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    system_parts: list[dict[str, Any]] = []
    contents: list[dict[str, Any]] = []
    call_names: dict[str, str] = {}
    for message in messages:
        role = str(message.get("role") or "user")
        if role in {"system", "developer"}:
            system_parts.extend(_gemini_parts(message.get("content")))
            continue
        if role == "tool":
            call_id = str(message.get("tool_call_id") or "")
            name = call_names.get(call_id) or str(message.get("name") or "tool")
            _append_gemini_tool_response(contents, name, message.get("content"))
            continue
        parts = _gemini_parts(message.get("content"))
        if role == "assistant":
            for call in message.get("tool_calls") or []:
                function = call.get("function") if isinstance(call, dict) else {}
                call_id = str(call.get("id") or "")
                name = str((function or {}).get("name") or "")
                call_names[call_id] = name
                arguments = (function or {}).get("arguments") or "{}"
                try:
                    args = json.loads(arguments) if isinstance(arguments, str) else arguments
                except json.JSONDecodeError:
                    args = {"value": str(arguments)}
                parts.append({"functionCall": {"name": name, "args": args}})
        if parts:
            contents.append({"role": "model" if role == "assistant" else "user", "parts": parts})
    return system_parts, contents


def _anthropic_output_budget(model: str, max_tokens: int | None) -> int | None:
    """Omit client caps for compatible providers; Claude requires a budget.

    Claude values are the standard streaming output ceilings, not context sizes.
    https://platform.claude.com/docs/en/models/overview
    Keep explicit caller budgets (including probes) intact.
    """
    if max_tokens is not None:
        return int(max_tokens)
    model_id = str(model).lower().rsplit("/", 1)[-1]
    if not model_id.startswith("claude-"):
        return None
    ceilings = (
        (("claude-fable-5", "claude-opus-5", "claude-sonnet-5",
          "claude-haiku-5", "claude-opus-4-6", "claude-opus-4-7",
          "claude-opus-4-8", "claude-sonnet-4-6"), 128_000),
        (("claude-sonnet-4", "claude-haiku-4-5", "claude-opus-4-5",
          "claude-3-7-sonnet"), 64_000),
        (("claude-opus-4",), 32_000),
        (("claude-3-5",), 8_192),
        (("claude-3",), 4_096),
    )
    for prefixes, ceiling in ceilings:
        if model_id.startswith(prefixes):
            return ceiling
    raise ValueError("Unknown Claude output ceiling; specify max_tokens explicitly")


def _extract_forced_tool_name(tool_choice: Any) -> str:
    if not isinstance(tool_choice, dict):
        return ""
    fn = tool_choice.get("function")
    if isinstance(fn, dict) and str(fn.get("name") or "").strip():
        return str(fn.get("name") or "").strip()
    if tool_choice.get("type") in {"function", "tool"}:
        return str(tool_choice.get("name") or "").strip()
    return ""


def degrade_tool_choice(
    tool_choice: str | dict[str, Any] | None,
    supported: tuple[str, ...] | None,
) -> str | dict[str, Any] | None:
    if not supported or tool_choice is None:
        return tool_choice
    allowed = set(supported)
    forced_name = _extract_forced_tool_name(tool_choice)
    if forced_name:
        if "tool" in allowed:
            return tool_choice
        if "required" in allowed:
            return "required"
        return "auto"
    if isinstance(tool_choice, str):
        normalized = tool_choice.strip().lower()
        if normalized in allowed:
            return normalized
        if normalized == "required":
            return "auto"
        return "auto" if "auto" in allowed else normalized
    return tool_choice


def _anthropic_tool_choice(tool_choice: str | dict[str, Any] | None) -> dict[str, Any]:
    forced_name = _extract_forced_tool_name(tool_choice)
    if forced_name:
        return {"type": "tool", "name": forced_name}
    if isinstance(tool_choice, dict):
        return dict(tool_choice)
    normalized = str(tool_choice or "").strip().lower()
    if normalized == "required":
        return {"type": "any"}
    return {"type": "auto"}


def _responses_tool_choice(tool_choice: str | dict[str, Any] | None) -> str | dict[str, Any]:
    if tool_choice is None:
        return "auto"
    forced_name = _extract_forced_tool_name(tool_choice)
    if forced_name:
        return {"type": "function", "name": forced_name}
    return tool_choice


def _gemini_tool_config(tool_choice: str | dict[str, Any] | None) -> dict[str, Any]:
    forced_name = _extract_forced_tool_name(tool_choice)
    if forced_name:
        return {
            "functionCallingConfig": {
                "mode": "ANY",
                "allowedFunctionNames": [forced_name],
            }
        }
    normalized = str(tool_choice or "").strip().lower()
    if normalized == "none":
        mode = "NONE"
    elif normalized == "required":
        mode = "ANY"
    else:
        mode = "AUTO"
    return {"functionCallingConfig": {"mode": mode}}


def _apply_anthropic_reasoning(payload: dict[str, Any], reasoning_effort: str) -> None:
    effort = str(reasoning_effort or "").strip().lower()
    if not effort:
        return
    if effort == "none":
        payload["thinking"] = {"type": "disabled"}
        return
    payload["output_config"] = {"effort": effort}


def _apply_gemini_reasoning(generation: dict[str, Any], reasoning_effort: str) -> None:
    effort = str(reasoning_effort or "").strip().lower()
    if not effort:
        return
    if effort == "none":
        generation["thinkingConfig"] = {"thinkingBudget": 0}
        return
    level_map = {
        "minimal": "LOW",
        "low": "LOW",
        "medium": "MEDIUM",
        "high": "HIGH",
        "xhigh": "HIGH",
        "max": "HIGH",
        "ultra": "HIGH",
    }
    level = level_map.get(effort)
    if level:
        generation["thinkingConfig"] = {"thinkingLevel": level}


def prepare_request(
    adapter_id: str,
    *,
    api_key: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    model: str,
    max_tokens: int | None,
    stream: bool,
    response_format: dict[str, Any] | None,
    reasoning_effort: str = "",
    tool_choice: str | dict[str, Any] | None = None,
    supported_tool_choices: tuple[str, ...] | None = None,
) -> PreparedRequest:
    adapter = str(adapter_id or "").strip().lower()
    tool_defs = _tool_definitions(tools)
    effective_choice = degrade_tool_choice(tool_choice, supported_tool_choices)
    if adapter == "anthropic":
        system, converted = _anthropic_messages(messages)
        anthropic_tools = [
            {"name": item["name"], "description": item["description"], "input_schema": item["parameters"]}
            for item in tool_defs
        ]
        system, converted, anthropic_tools = _anthropic_cached_prompt(
            system,
            converted,
            anthropic_tools,
        )
        payload: dict[str, Any] = {
            "model": model,
            "messages": converted,
            "stream": bool(stream),
        }
        output_budget = _anthropic_output_budget(model, max_tokens)
        if output_budget is not None:
            payload["max_tokens"] = output_budget
        if system:
            payload["system"] = system
        if anthropic_tools:
            payload["tools"] = anthropic_tools
            # Anthropic's native Messages API has no schema-preserving "none"
            # mode. Keep the definitions stable and rely on the explicit final
            # synthesis instruction when callers disable tool selection.
            payload["tool_choice"] = _anthropic_tool_choice(effective_choice)
        _apply_anthropic_reasoning(payload, reasoning_effort)
        if response_format is not None:
            raise ValueError("Anthropic adapter does not yet support response_format")
        return PreparedRequest(payload, {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        })
    if adapter == "openai_responses":
        payload = {"model": model, "input": _responses_input(messages), "stream": bool(stream)}
        if max_tokens is not None:
            payload["max_output_tokens"] = int(max_tokens)
        if tool_defs:
            payload["tools"] = [_openai_response_tool(item) for item in tool_defs]
            payload["tool_choice"] = _responses_tool_choice(effective_choice)
        if response_format is not None:
            canonical_format = dict(response_format)
            if canonical_format.get("type") == "json_schema":
                nested = canonical_format.pop("json_schema", None)
                if isinstance(nested, dict):
                    canonical_format.update(nested)
                    canonical_format["type"] = "json_schema"
            payload["text"] = {"format": canonical_format}
        if reasoning_effort:
            payload["reasoning"] = {"effort": reasoning_effort}
        return PreparedRequest(payload, {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        })
    if adapter == "gemini":
        system_parts, contents = _gemini_messages(messages)
        payload = {"contents": contents}
        if system_parts:
            payload["systemInstruction"] = {"parts": system_parts}
        generation: dict[str, Any] = {}
        if max_tokens is not None:
            generation["maxOutputTokens"] = int(max_tokens)
        if response_format is not None:
            generation["responseMimeType"] = "application/json"
            if response_format.get("type") == "json_schema":
                schema = response_format.get("json_schema")
                if isinstance(schema, dict) and isinstance(schema.get("schema"), dict):
                    generation["responseSchema"] = schema["schema"]
        _apply_gemini_reasoning(generation, reasoning_effort)
        if generation:
            payload["generationConfig"] = generation
        if tool_defs:
            payload["tools"] = [{"functionDeclarations": tool_defs}]
            payload["toolConfig"] = _gemini_tool_config(effective_choice)
        return PreparedRequest(payload, {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        })
    raise ValueError(f"adapter {adapter!r} does not use the native protocol layer")


def _usage(adapter: str, data: dict[str, Any]) -> dict[str, int]:
    if adapter == "gemini":
        raw = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
        prompt = int(raw.get("promptTokenCount") or 0)
        completion = int(raw.get("candidatesTokenCount") or raw.get("thoughtsTokenCount") or 0)
        result = {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": int(raw.get("totalTokenCount") or prompt + completion)}
        if isinstance(raw.get("cachedContentTokenCount"), int):
            hit = max(0, int(raw["cachedContentTokenCount"]))
            result["prompt_cache_hit_tokens"] = hit
            result["prompt_cache_miss_tokens"] = max(0, prompt - hit)
        return result
    raw = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    if adapter == "anthropic":
        # Anthropic reports uncached, cache-write, and cache-read input as
        # disjoint buckets. Their sum is the complete prompt token count.
        uncached = max(0, int(raw.get("input_tokens") or 0))
        cache_write = max(0, int(raw.get("cache_creation_input_tokens") or 0))
        cache_read = max(0, int(raw.get("cache_read_input_tokens") or 0))
        prompt = uncached + cache_write + cache_read
        completion = max(0, int(raw.get("output_tokens") or 0))
        result = {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": prompt + completion,
        }
        if (
            raw.get("cache_creation_input_tokens") is not None
            or raw.get("cache_read_input_tokens") is not None
        ):
            result["prompt_cache_hit_tokens"] = cache_read
            result["prompt_cache_miss_tokens"] = uncached + cache_write
        return result
    prompt = int(raw.get("input_tokens") or raw.get("prompt_tokens") or 0)
    completion = int(raw.get("output_tokens") or raw.get("completion_tokens") or 0)
    result = {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": int(raw.get("total_tokens") or prompt + completion)}
    details = raw.get("prompt_tokens_details") or raw.get("input_tokens_details")
    details = details if isinstance(details, dict) else {}
    hit_value = next(
        (
            value
            for value in (
                raw.get("prompt_cache_hit_tokens"),
                raw.get("cache_hit_tokens"),
                raw.get("cached_tokens"),
                raw.get("cached_input_tokens"),
                raw.get("cache_read_input_tokens"),
                details.get("cached_tokens"),
            )
            if value is not None
        ),
        None,
    )
    miss_value = next(
        (
            value
            for value in (
                raw.get("prompt_cache_miss_tokens"),
                raw.get("cache_miss_tokens"),
                raw.get("cache_creation_input_tokens"),
            )
            if value is not None
        ),
        None,
    )
    if hit_value is not None:
        hit = max(0, int(hit_value or 0))
        result["prompt_cache_hit_tokens"] = hit
        result["prompt_cache_miss_tokens"] = (
            max(0, int(miss_value or 0))
            if miss_value is not None
            else max(0, prompt - hit)
        )
    elif miss_value is not None:
        result["prompt_cache_hit_tokens"] = 0
        result["prompt_cache_miss_tokens"] = max(0, int(miss_value or 0))
    return result


def parse_response(adapter_id: str, data: dict[str, Any]) -> dict[str, Any]:
    adapter = str(adapter_id or "").strip().lower()
    message: dict[str, Any] = {"role": "assistant", "content": ""}
    tool_calls: list[dict[str, Any]] = []
    reasoning: list[str] = []
    finish = ""
    if adapter == "anthropic":
        text: list[str] = []
        for block in data.get("content") if isinstance(data.get("content"), list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                text.append(str(block.get("text") or ""))
            elif block.get("type") in {"thinking", "redacted_thinking"}:
                reasoning.append(str(block.get("thinking") or ""))
            elif block.get("type") == "tool_use":
                tool_calls.append({
                    "id": str(block.get("id") or f"toolu_{uuid.uuid4().hex}"),
                    "type": "function",
                    "function": {"name": str(block.get("name") or ""), "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False)},
                })
        message["content"] = "".join(text)
        finish = str(data.get("stop_reason") or "")
    elif adapter == "openai_responses":
        text = []
        for item in data.get("output") if isinstance(data.get("output"), list) else []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "message":
                for block in item.get("content") if isinstance(item.get("content"), list) else []:
                    if isinstance(block, dict) and block.get("type") in {"output_text", "text"}:
                        text.append(str(block.get("text") or ""))
            elif item.get("type") == "function_call":
                tool_calls.append({
                    "id": str(item.get("call_id") or item.get("id") or f"call_{uuid.uuid4().hex}"),
                    "type": "function",
                    "function": {"name": str(item.get("name") or ""), "arguments": str(item.get("arguments") or "{}")},
                })
            elif item.get("type") == "reasoning":
                for summary in item.get("summary") if isinstance(item.get("summary"), list) else []:
                    if isinstance(summary, dict):
                        reasoning.append(str(summary.get("text") or ""))
        message["content"] = "".join(text)
        finish = "completed" if data.get("status") == "completed" else str(data.get("status") or "")
    elif adapter == "gemini":
        text = []
        candidates = data.get("candidates") if isinstance(data.get("candidates"), list) else []
        candidate = candidates[0] if candidates and isinstance(candidates[0], dict) else {}
        content = candidate.get("content") if isinstance(candidate.get("content"), dict) else {}
        for part in content.get("parts") if isinstance(content.get("parts"), list) else []:
            if not isinstance(part, dict):
                continue
            if part.get("thought") is True and isinstance(part.get("text"), str):
                reasoning.append(part["text"])
            elif isinstance(part.get("text"), str):
                text.append(part["text"])
            function = part.get("functionCall") if isinstance(part.get("functionCall"), dict) else None
            if function is not None:
                tool_calls.append({
                    "id": f"call_gemini_{uuid.uuid4().hex[:16]}",
                    "type": "function",
                    "function": {"name": str(function.get("name") or ""), "arguments": json.dumps(function.get("args") or {}, ensure_ascii=False)},
                })
        message["content"] = "".join(text)
        finish = str(candidate.get("finishReason") or "")
    else:
        raise ValueError(f"unsupported native adapter: {adapter}")
    if tool_calls:
        message["tool_calls"] = tool_calls
    if reasoning:
        message["reasoning_content"] = "".join(reasoning)
    if finish:
        message["finish_reason"] = _normalize_finish_reason(finish)
    message["usage"] = _usage(adapter, data)
    return message


def _decode_stream_payload(
    value: str,
    diagnostics: dict[str, Any] | None,
) -> dict[str, Any]:
    if diagnostics is not None:
        diagnostics["data_chunk_count"] = int(
            diagnostics.get("data_chunk_count") or 0
        ) + 1
    try:
        data = json.loads(value)
    except json.JSONDecodeError as exc:
        if diagnostics is not None:
            diagnostics["invalid_json_line_count"] = int(
                diagnostics.get("invalid_json_line_count") or 0
            ) + 1
            diagnostics["termination_reason"] = "invalid_sse_json"
            diagnostics["stream_completed"] = False
        raise ModelStreamError(
            "protocol_invalid_json",
            "The model stream contained an invalid JSON event.",
            diagnostics or {},
        ) from exc
    if not isinstance(data, dict):
        if diagnostics is not None:
            diagnostics["termination_reason"] = "invalid_sse_event"
            diagnostics["stream_completed"] = False
        raise ModelStreamError(
            "protocol_invalid_event",
            "The model stream contained a non-object JSON event.",
            diagnostics or {},
        )
    if diagnostics is not None:
        diagnostics["event_count"] = int(
            diagnostics.get("event_count") or 0
        ) + 1
        diagnostics["last_event_type"] = str(data.get("type") or "")
    return data


async def _stream_payloads(
    response: httpx.Response,
    diagnostics: dict[str, Any] | None = None,
    protocol_trace: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    byte_stream: AsyncIterator[bytes] | None = None,
):
    data_lines: list[str] = []
    try:
        async for raw_line in strict_utf8_lines(response, diagnostics, byte_stream):
            if diagnostics is not None:
                diagnostics["line_count"] = int(diagnostics.get("line_count") or 0) + 1
            line = str(raw_line or "").strip()
            if protocol_trace is not None and line:
                try:
                    await protocol_trace({
                        "type": "response_line",
                        "sequence": int((diagnostics or {}).get("line_count") or 0),
                        "line": line,
                    })
                except Exception:
                    # Developer tracing is observational and must never affect a call.
                    pass
            if not line:
                if data_lines:
                    yield _decode_stream_payload("\n".join(data_lines), diagnostics)
                    data_lines.clear()
                continue
            if line.startswith(":") or line.startswith(("event:", "id:", "retry:")):
                continue
            if line.startswith("data:"):
                value = line[5:].lstrip()
                if value == "[DONE]":
                    if data_lines:
                        yield _decode_stream_payload("\n".join(data_lines), diagnostics)
                        data_lines.clear()
                    if diagnostics is not None:
                        diagnostics["saw_done_marker"] = True
                    return
                data_lines.append(value)
                continue
            if data_lines:
                yield _decode_stream_payload("\n".join(data_lines), diagnostics)
                data_lines.clear()
            yield _decode_stream_payload(line, diagnostics)
        if data_lines:
            yield _decode_stream_payload("\n".join(data_lines), diagnostics)
    except ModelStreamError:
        raise
    except (httpx.TransportError, TimeoutError, OSError) as exc:
        # Some providers close the transport uncleanly after their final event.
        # Preserve the response; handle_stream still validates tool arguments
        # and output-limit stops before accepting it. Keep reading after a
        # finish reason so trailing usage events are not lost.
        if diagnostics is not None and (
            diagnostics.get("finish_reason")
            or diagnostics.get("terminal_event_seen")
            or diagnostics.get("saw_done_marker")
        ):
            return
        if diagnostics is not None:
            diagnostics["termination_reason"] = "transport_interrupted"
            diagnostics["stream_completed"] = False
            diagnostics["transport_error_type"] = type(exc).__name__
        raise ModelStreamError(
            "transport_interrupted",
            "The model stream ended because its transport was interrupted.",
            diagnostics or {},
        ) from exc


def _tool_stream_diagnostics(
    tool_calls: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    # Preserve sorted output for multiple calls; a single call is already ordered.
    items = sorted(tool_calls.items(), key=lambda item: item[0]) if len(tool_calls) > 1 else tool_calls.items()
    for key, value in items:
        arguments = str(value.get("arguments") or "")
        validation = "valid_object"
        try:
            decoded = json.loads(arguments or "{}")
            if not isinstance(decoded, dict):
                validation = "not_object"
        except json.JSONDecodeError:
            validation = "invalid_json"
        calls.append({
            "index": key,
            "name": str(value.get("name") or ""),
            "arguments_length": len(arguments),
            "arguments_sha256": hashlib.sha256(
                arguments.encode("utf-8")
            ).hexdigest(),
            "arguments_validation": validation,
        })
    return calls


def _update_tool_stream_diagnostics(
    diagnostics: dict[str, Any],
    tool_calls: Mapping[str, Mapping[str, Any]],
) -> None:
    # Materialize only at a stream outcome, never for each argument fragment.
    diagnostics["tool_calls"] = _tool_stream_diagnostics(tool_calls) if tool_calls else []


def _copy_stream_diagnostics(diagnostics: Mapping[str, Any]) -> dict[str, Any]:
    copied = dict(diagnostics)
    tool_calls = copied.get("tool_calls")
    if isinstance(tool_calls, list):
        copied["tool_calls"] = [dict(item) if isinstance(item, Mapping) else item for item in tool_calls]
    return copied


def _completed_stream_message(
    content: str,
    reasoning_content: str,
    tool_calls: dict[str, dict[str, Any]],
    usage: dict[str, int],
    finish: str,
    response_id: str,
    returned_model: str,
    stream_diagnostics: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    message: dict[str, Any] = {
        "role": "assistant",
        "content": content,
        "usage": usage,
    }
    if reasoning_content:
        message["reasoning_content"] = reasoning_content
    if tool_calls:
        items = (
            sorted(tool_calls.items(), key=lambda item: item[0])
            if len(tool_calls) > 1
            else tool_calls.items()
        )
        message["tool_calls"] = [
            {
                "id": value["id"],
                "type": "function",
                "function": {"name": value["name"], "arguments": str(value["arguments"] or "{}")},
            }
            for _key, value in items
        ]
    if finish:
        message["finish_reason"] = _normalize_finish_reason(finish)
    if response_id:
        message["response_id"] = response_id
    if returned_model:
        message["model"] = returned_model
    if stream_diagnostics is not None:
        message["stream_diagnostics"] = {
            **_copy_stream_diagnostics(stream_diagnostics),
            "finish_reason": str(message.get("finish_reason") or ""),
            "stream_completed": True,
        }
    return message


@asynccontextmanager
async def _model_stream_response(
    client: httpx.AsyncClient,
    target: str,
    request: PreparedRequest,
    diagnostics: dict[str, Any],
) -> AsyncIterator[httpx.Response]:
    """Own transport cleanup until parsing and outcome validation have finished."""
    response = await client.send(
        client.build_request("POST", target, json=request.payload, headers=request.headers),
        stream=True,
    )
    body_failed = False
    try:
        yield response
    except BaseException:
        body_failed = True
        raise
    finally:
        try:
            await response.aclose()
        except (httpx.TransportError, TimeoutError, OSError):
            # Connection disposal is secondary to the validated call outcome.
            # Preserve either the original failure/cancellation or the fully
            # parsed result; a terminal marker alone is not success.
            if not body_failed and not diagnostics.get("stream_completed"):
                raise


async def handle_stream(
    adapter_id: str,
    client: httpx.AsyncClient,
    endpoint: str,
    request: PreparedRequest,
    callback: Callable[[dict[str, Any]], Awaitable[None]] | None,
    timing: dict[str, float] | None = None,
    protocol_trace: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    adapter = str(adapter_id or "").strip().lower()
    target = endpoint
    if adapter == "gemini":
        target = endpoint.replace(":generateContent", ":streamGenerateContent") + "?alt=sse"
    request_started = time.monotonic()
    finish = ""
    response_id = ""
    returned_model = ""
    stream_diagnostics = new_stream_diagnostics(adapter)
    decoder = StreamDecoder(
        adapter, callback, stream_diagnostics, usage_for=_usage,
        parse_response=parse_response, update_diagnostics=_update_tool_stream_diagnostics,
        stream_error=ModelStreamError, openai_event=None,
        openai_adapters=OPENAI_CHAT_ADAPTERS,
    )
    text_parts, reasoning_parts = decoder.text_parts, decoder.reasoning_parts
    tool_calls, usage = decoder.tool_calls, decoder.usage

    async with _model_stream_response(client, target, request, stream_diagnostics) as response:
        stream_diagnostics["http_status"] = int(response.status_code)
        if timing is not None:
            timing["response_headers_ms"] = (time.monotonic() - request_started) * 1000
        await raise_for_model_status(response, adapter)
        if protocol_trace is not None:
            try:
                await protocol_trace({
                    "type": "response_start",
                    "adapter": adapter,
                    "status_code": int(response.status_code),
                })
            except Exception:
                pass
        byte_stream = response.aiter_bytes()
        with enrich_stream_errors(tool_calls, _tool_stream_diagnostics):
            async for data in _stream_payloads(
                response,
                stream_diagnostics,
                protocol_trace,
                byte_stream,
            ):
                if timing is not None and "ttft_ms" not in timing:
                    timing["ttft_ms"] = (time.monotonic() - request_started) * 1000
                data_id = data.get("id")
                if data_id:
                    response_id = str(data_id)
                data_model = data.get("model")
                if data_model:
                    returned_model = str(data_model)
                await decoder.consume(data)
                finish = decoder.finish

                # Keep the text-only diagnostic shape without repeatedly
                # parsing and hashing the growing tool argument strings.
                stream_diagnostics["finish_reason"] = finish
                if stream_diagnostics.get("terminal_event_seen"):
                    break
        if stream_diagnostics.get("terminal_event_seen") or stream_diagnostics.get("saw_done_marker"):
            # A protocol terminal event can precede HTTP's final chunk. Read
            # that tail so HTTPX can return the connection to its pool. Never
            # let a server keeping SSE open delay an already complete answer,
            # and never decode trailing data into additional model output.
            try:
                async with asyncio.timeout(0.1):
                    async for _ in byte_stream:
                        pass
            except (TimeoutError, httpx.TransportError, OSError):
                pass

        _update_tool_stream_diagnostics(stream_diagnostics, tool_calls)
        normalized_finish = _normalize_finish_reason(finish)
        stream_diagnostics["finish_reason"] = normalized_finish
        terminal_seen = bool(
            normalized_finish
            or stream_diagnostics.get("saw_done_marker")
            or stream_diagnostics.get("terminal_event_seen")
        )
        if not terminal_seen:
            stream_diagnostics["termination_reason"] = "eof_without_terminal_event"
            raise ModelStreamError(
                "upstream_incomplete",
                "The model stream ended before a terminal event was received.",
                stream_diagnostics,
            )
        invalid_calls = [
            item
            for item in stream_diagnostics["tool_calls"]
            if item["arguments_validation"] != "valid_object"
        ]
        if invalid_calls:
            stream_diagnostics["termination_reason"] = (
                "output_limit_with_invalid_tool_arguments"
                if normalized_finish == "length"
                else "invalid_tool_arguments"
            )
            raise ModelStreamError(
                "invalid_tool_arguments",
                "The model stream ended with invalid tool arguments.",
                stream_diagnostics,
            )
        if normalized_finish == "length" and not tool_calls:
            stream_diagnostics["termination_reason"] = "output_limit_without_tool_calls"
            raise ModelStreamError(
                "output_limit",
                "The model reached its output limit before completing the response.",
                stream_diagnostics,
            )
        stream_diagnostics["stream_completed"] = True
        stream_diagnostics["termination_reason"] = (
            "provider_finish_reason"
            if normalized_finish
            else "provider_terminal_event"
            if stream_diagnostics.get("terminal_event_seen")
            else "done_marker"
        )
        if protocol_trace is not None:
            try:
                await protocol_trace({
                    "type": "response_end",
                    "status": "completed",
                    "diagnostics": _copy_stream_diagnostics(stream_diagnostics),
                })
            except Exception:
                pass

        content = "".join(text_parts)
        reasoning_content = "".join(reasoning_parts) if reasoning_parts else ""
        if not decoder.started and callback:
            await callback({"type": "reply_start"})
        if decoder.reasoning_started and callback:
            await callback({"type": "reasoning_done", "response": reasoning_content})
        if callback:
            reply_done: dict[str, Any] = {"type": "reply_done", "response": content}
            if tool_calls and content:
                reply_done["intermediate"] = True
            await callback(reply_done)
        return _completed_stream_message(
            content, reasoning_content, tool_calls, usage, finish,
            response_id, returned_model, stream_diagnostics,
        )


__all__ = [
    "NATIVE_PROTOCOL_ADAPTERS",
    "OPENAI_CHAT_ADAPTERS",
    "ModelStreamError",
    "PreparedRequest",
    "discovery_request",
    "handle_stream",
    "next_discovery_page",
    "parse_discovery_response",
    "parse_response",
    "prepare_request",
    "protocol_endpoints",
    "runtime_adapter_for_provider",
    "schema_accepts_null",
]
