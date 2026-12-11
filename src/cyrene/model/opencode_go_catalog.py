"""Curated OpenCode Go model capabilities and `/v1/models` discovery parser."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

_EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
_EFFORT_RANK = {name: idx for idx, name in enumerate(_EFFORT_ORDER)}


@dataclass(frozen=True, slots=True)
class OpenCodeGoModelSpec:
    """Known wire protocol and reasoning/tool capabilities for one model family."""

    adapter: str = "openai"
    efforts: tuple[str, ...] = ()
    default_effort: str = ""
    tool_choices: tuple[str, ...] | None = None
    reasoning_field: str = ""
    supports_temperature: bool = True


_ALL_TOOL_CHOICES = ("auto", "none", "required", "tool")
_AUTO_ONLY_CHOICES = ("auto",)
_AUTO_NONE_CHOICES = ("auto", "none")
_AUTO_NONE_REQUIRED_CHOICES = ("auto", "none", "required")
_AUTO_NONE_TOOL_CHOICES = ("auto", "none", "tool")

# Ordered from most specific to most general prefix.
_SPECS: tuple[tuple[str, bool, OpenCodeGoModelSpec], ...] = (
    # DeepSeek
    (
        "deepseek-v4-pro",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("high", "max"),
            default_effort="high",
            tool_choices=_ALL_TOOL_CHOICES,
            reasoning_field="reasoning_content",
        ),
    ),
    (
        "deepseek-",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("low", "high", "max"),
            default_effort="high",
            tool_choices=_ALL_TOOL_CHOICES,
            reasoning_field="reasoning_content",
        ),
    ),
    # GPT / Grok / Muse / SubQ (Responses API)
    (
        "gpt-",
        False,
        OpenCodeGoModelSpec(
            adapter="openai_responses",
            efforts=("none", "low", "medium", "high", "xhigh", "max"),
            tool_choices=_ALL_TOOL_CHOICES,
        ),
    ),
    (
        "grok-",
        False,
        OpenCodeGoModelSpec(
            adapter="openai_responses",
            efforts=("low", "medium", "high", "xhigh"),
            tool_choices=_ALL_TOOL_CHOICES,
        ),
    ),
    (
        "muse-ember-",
        False,
        OpenCodeGoModelSpec(
            adapter="openai_responses",
            efforts=("minimal", "low", "medium", "high", "xhigh", "max"),
        ),
    ),
    (
        "muse-",
        False,
        OpenCodeGoModelSpec(
            adapter="openai_responses",
            efforts=("minimal", "low", "medium", "high", "xhigh"),
        ),
    ),
    (
        "subq-",
        False,
        OpenCodeGoModelSpec(
            adapter="openai_responses",
            efforts=("low", "high", "max"),
            default_effort="high",
            tool_choices=_AUTO_NONE_CHOICES,
            supports_temperature=False,
        ),
    ),
    # Claude / Qwen / MiniMax M3 (Anthropic Messages API)
    (
        "claude-",
        False,
        OpenCodeGoModelSpec(
            adapter="anthropic",
            efforts=("low", "medium", "high", "xhigh", "max"),
            tool_choices=_ALL_TOOL_CHOICES,
            supports_temperature=False,
        ),
    ),
    (
        "qwen4-",
        False,
        OpenCodeGoModelSpec(
            adapter="anthropic",
            efforts=("low", "high", "xhigh"),
            tool_choices=_AUTO_NONE_TOOL_CHOICES,
        ),
    ),
    (
        "qwen3.8-",
        False,
        OpenCodeGoModelSpec(
            adapter="anthropic",
            efforts=("low", "medium", "xhigh"),
            tool_choices=_AUTO_NONE_TOOL_CHOICES,
        ),
    ),
    (
        "qwen3.",
        False,
        OpenCodeGoModelSpec(
            adapter="anthropic",
            tool_choices=_AUTO_NONE_TOOL_CHOICES,
        ),
    ),
    # MiniMax: M3.1 Flash and M4 recommend Chat Completions; M3 uses Messages.
    (
        "minimax-m4",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("low", "medium", "high", "xhigh", "max"),
            default_effort="max",
            tool_choices=_AUTO_ONLY_CHOICES,
            reasoning_field="reasoning_content",
            supports_temperature=False,
        ),
    ),
    (
        "minimax-m3.1",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("low", "medium", "high", "xhigh", "max"),
            tool_choices=_AUTO_ONLY_CHOICES,
            reasoning_field="reasoning_content",
        ),
    ),
    (
        "minimax-",
        False,
        OpenCodeGoModelSpec(
            adapter="anthropic",
            tool_choices=_AUTO_ONLY_CHOICES,
        ),
    ),
    # Gemini
    (
        "gemini-",
        False,
        OpenCodeGoModelSpec(
            adapter="gemini",
            efforts=("low", "medium", "high"),
            tool_choices=_ALL_TOOL_CHOICES,
            supports_temperature=False,
        ),
    ),
    # GLM / Kimi / MiMo / HY4 / LongCat / Step / Beam / Iceman (Chat Completions)
    (
        "glm-5.",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("low", "high", "max"),
            tool_choices=_AUTO_ONLY_CHOICES,
            reasoning_field="reasoning_content",
        ),
    ),
    (
        "kimi-k3",
        True,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("max",),
            default_effort="max",
            tool_choices=_AUTO_NONE_REQUIRED_CHOICES,
            reasoning_field="reasoning_content",
        ),
    ),
    (
        "kimi-k3.",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("low", "high", "max"),
            default_effort="max",
            tool_choices=_AUTO_NONE_REQUIRED_CHOICES,
            reasoning_field="reasoning_content",
        ),
    ),
    (
        "mimo-",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            tool_choices=_AUTO_ONLY_CHOICES,
            reasoning_field="reasoning_content",
        ),
    ),
    (
        "hy4",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("none", "high"),
            reasoning_field="reasoning_content",
        ),
    ),
    (
        "longcat-",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            reasoning_field="reasoning_content",
        ),
    ),
    (
        "step-5",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("low", "medium", "high", "xhigh", "max"),
            reasoning_field="reasoning_content",
        ),
    ),
    (
        "beam-",
        False,
        OpenCodeGoModelSpec(
            adapter="openai",
            efforts=("low", "medium", "high", "xhigh", "max"),
            tool_choices=_ALL_TOOL_CHOICES,
            reasoning_field="reasoning_content",
        ),
    ),
)


def _normalize_model_id(model: str) -> str:
    return str(model or "").strip().lower().rsplit("/", 1)[-1]


def opencode_go_model_spec(model: str) -> OpenCodeGoModelSpec | None:
    """Return the known capability specification for an OpenCode Go model."""
    model_id = _normalize_model_id(model)
    if not model_id:
        return None
    for pattern, exact, spec in _SPECS:
        if (model_id == pattern) if exact else model_id.startswith(pattern):
            return spec
    return None


def opencode_go_runtime_adapter(model: str) -> str:
    """Return the documented wire protocol adapter for an OpenCode Go model."""
    spec = opencode_go_model_spec(model)
    return spec.adapter if spec is not None else "openai"


def opencode_go_supported_reasoning_efforts(model: str) -> tuple[str, ...]:
    """Return ordered selectable reasoning efforts for an OpenCode Go model."""
    spec = opencode_go_model_spec(model)
    return spec.efforts if spec is not None else ()


def opencode_go_default_reasoning_effort(model: str) -> str:
    """Return the documented default reasoning effort for an OpenCode Go model."""
    spec = opencode_go_model_spec(model)
    return spec.default_effort if spec is not None else ""


def opencode_go_tool_choices(model: str) -> tuple[str, ...] | None:
    """Return supported tool_choice modes if restricted, else None."""
    spec = opencode_go_model_spec(model)
    return spec.tool_choices if spec is not None else None


def opencode_go_uses_reasoning_content(model: str) -> bool:
    """Return True when the Chat Completions model expects reasoning_content."""
    spec = opencode_go_model_spec(model)
    return bool(spec is not None and spec.reasoning_field == "reasoning_content")


def opencode_go_supports_temperature(model: str) -> bool:
    """Return False when the model explicitly rejects temperature parameters."""
    spec = opencode_go_model_spec(model)
    return True if spec is None else spec.supports_temperature


def _extract_efforts(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    found = {
        str(item or "").strip().lower()
        for item in raw
        if str(item or "").strip().lower() in _EFFORT_RANK
    }
    return sorted(found, key=_EFFORT_RANK.__getitem__)


def _parse_single_model(item: dict[str, Any]) -> dict[str, Any] | None:
    model_id = str(item.get("id") or item.get("model") or "").strip()
    if not model_id:
        return None
    model_type = str(item.get("type") or "").strip().lower()
    if model_type == "decision":
        return None
    lowered = model_id.lower()
    if model_type == "embedding" or "embed" in lowered:
        capabilities = ["embedding"]
    else:
        capabilities = ["chat"]
        modalities = item.get("modalities") if isinstance(item.get("modalities"), dict) else {}
        inputs = modalities.get("input") if isinstance(modalities.get("input"), list) else []
        if any("image" in str(val or "").lower() for val in inputs):
            capabilities.append("vision")
        raw_caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
        tools_cap = raw_caps.get("tools")
        if (isinstance(tools_cap, dict) and tools_cap.get("supported") is True) or tools_cap is True:
            capabilities.append("tools")
        reasoning_cap = raw_caps.get("reasoning")
        if (isinstance(reasoning_cap, dict) and reasoning_cap.get("supported") is True) or reasoning_cap is True:
            capabilities.append("reasoning")
    discovered: dict[str, Any] = {
        "id": model_id,
        "model": model_id,
        "name": str(item.get("name") or model_id).strip() or model_id,
        "capabilities": list(dict.fromkeys(capabilities)),
    }
    description = str(item.get("description") or "").strip()
    if description:
        discovered["description"] = description
    limit = item.get("limit") if isinstance(item.get("limit"), dict) else {}
    try:
        context_limit = int(limit.get("context") or item.get("context_length") or 0)
    except (TypeError, ValueError):
        context_limit = 0
    if context_limit > 0:
        discovered["context_limit"] = context_limit
    raw_caps = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
    reasoning_cap = raw_caps.get("reasoning") if isinstance(raw_caps.get("reasoning"), dict) else {}
    efforts = _extract_efforts(reasoning_cap.get("effort"))
    if efforts:
        discovered["supported_reasoning_efforts"] = efforts
    default_block = reasoning_cap.get("default") if isinstance(reasoning_cap.get("default"), dict) else {}
    if str(default_block.get("type") or "").strip().lower() == "effort":
        default_effort = str(default_block.get("value") or "").strip().lower()
        if default_effort in _EFFORT_RANK:
            discovered["default_reasoning_effort"] = default_effort
    return discovered


def parse_opencode_go_models(payload: Any) -> list[dict[str, Any]]:
    """Parse `https://opencode.ai/inference/go/v1/models` into Cyrene entries."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("invalid response: expected a model array")
    result: list[dict[str, Any]] = []
    for item in payload["data"]:
        if not isinstance(item, dict):
            continue
        parsed = _parse_single_model(item)
        if parsed is not None:
            result.append(parsed)
    return result


__all__ = [
    "OpenCodeGoModelSpec",
    "opencode_go_default_reasoning_effort",
    "opencode_go_model_spec",
    "opencode_go_runtime_adapter",
    "opencode_go_supported_reasoning_efforts",
    "opencode_go_supports_temperature",
    "opencode_go_tool_choices",
    "opencode_go_uses_reasoning_content",
    "parse_opencode_go_models",
]
