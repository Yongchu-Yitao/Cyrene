"""Unified context token estimation and provider-anchored projection.

Both the core AgentSession (capacity checks, automatic compaction, routing) and
Workbench context inspection (/context, /context-blocks) consume this module as
their single source of truth for context window sizing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import json
from typing import Any

from .image_tokens import estimate_image_tokens
from .token_estimate import approx_token_count

SEGMENT_KEYS = ("compacted", "system", "user", "assistant", "tool")
_IMAGE_BLOCK_TYPES = frozenset({"cyrene_local_image", "image_url", "input_image"})
_RESET_ROLES = frozenset({"context_compaction", "context_reflection"})
_RESET_TOOLS = frozenset({"switch_context", "unload_context", "load_context"})
_TOKEN_JSON_ENCODE = json.JSONEncoder(
    ensure_ascii=False,
    separators=(",", ":"),
    default=str,
).encode

TokenCounter = Callable[[str], int]


@dataclass(frozen=True, slots=True)
class UsageAnchor:
    """Authoritative provider prompt sample captured at a known context surface."""

    prompt_tokens: int
    surface_tokens: int
    message_tokens: int
    tool_tokens: int
    model: str = ""
    candidate_id: str = ""
    task_context_id: str = ""
    node_id: str = ""
    legacy: bool = False


@dataclass(frozen=True, slots=True)
class ContextTokenMeasurement:
    """Unified context occupancy snapshot shared by runtime and UI."""

    tokens: int
    surface_tokens: int
    message_tokens: int
    tool_tokens: int
    baseline: str = "estimated"
    anchor_prompt_tokens: int = 0
    anchor_surface_tokens: int = 0
    surface_delta_tokens: int = 0


def _non_negative_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _count_text(text: Any, token_counter: TokenCounter | None = None) -> int:
    counter = token_counter or approx_token_count
    return _non_negative_int(counter(str(text or "")))


def estimate_message_tokens(
    message: Mapping[str, Any],
    *,
    token_counter: TokenCounter | None = None,
) -> int:
    """Estimate tokens for one projected model message including JSON framing and images."""

    visual_tokens = 0
    payload: Mapping[str, Any] = message
    content = message.get("content")
    if isinstance(content, list):
        images = [
            block
            for block in content
            if isinstance(block, Mapping)
            and block.get("type") in _IMAGE_BLOCK_TYPES
        ]
        if images:
            visual_tokens = sum(
                _non_negative_int(estimate_image_tokens(block))
                for block in images
            )
            payload = {
                **message,
                "content": [block for block in content if block not in images],
            }
    encoded = _TOKEN_JSON_ENCODE(payload)
    return visual_tokens + max(1, _count_text(encoded, token_counter))


def estimate_messages_tokens(
    messages: Sequence[Mapping[str, Any]],
    *,
    token_counter: TokenCounter | None = None,
) -> int:
    """Sum unified token estimates across projected model messages."""

    return sum(
        estimate_message_tokens(message, token_counter=token_counter)
        for message in messages
    )


def estimate_tool_definitions_tokens(
    tools: Sequence[Mapping[str, Any]] | None,
    *,
    token_counter: TokenCounter | None = None,
) -> int:
    """Estimate prompt tokens consumed by tool schema definitions."""

    if not tools:
        return 0
    return estimate_message_tokens(
        {"role": "system", "tools": list(tools)},
        token_counter=token_counter,
    )


def split_assistant_message_tokens(
    message: Mapping[str, Any],
    *,
    token_counter: TokenCounter | None = None,
) -> tuple[int, int]:
    """Partition an assistant message exactly into (assistant_tokens, tool_calls_tokens)."""

    total = estimate_message_tokens(message, token_counter=token_counter)
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or not calls:
        return total, 0
    without_calls = {
        key: value for key, value in message.items() if key != "tool_calls"
    }
    assistant_tokens = min(
        total,
        estimate_message_tokens(without_calls, token_counter=token_counter),
    )
    return assistant_tokens, max(0, total - assistant_tokens)


def allocate_tool_call_tokens(
    message: Mapping[str, Any],
    *,
    token_counter: TokenCounter | None = None,
) -> list[int]:
    """Distribute an assistant message's tool-call token cost exactly across its calls."""

    calls = message.get("tool_calls")
    if not isinstance(calls, list) or not calls:
        return []
    _, total_call_tokens = split_assistant_message_tokens(
        message,
        token_counter=token_counter,
    )
    if total_call_tokens <= 0:
        return [0] * len(calls)
    weights = [
        max(1, _count_text(_TOKEN_JSON_ENCODE(call), token_counter))
        for call in calls
    ]
    total_weight = sum(weights)
    allocated = [
        (total_call_tokens * weight) // total_weight
        for weight in weights
    ]
    remainder = total_call_tokens - sum(allocated)
    if remainder > 0:
        # Give integer-division remainder to the heaviest calls so sum matches exactly.
        order = sorted(
            range(len(weights)),
            key=lambda idx: (-weights[idx], idx),
        )
        for idx in order[:remainder]:
            allocated[idx] += 1
    return allocated


def estimate_context_segments(
    messages: Sequence[Mapping[str, Any]],
    *,
    tool_tokens: int = 0,
    token_counter: TokenCounter | None = None,
) -> dict[str, int]:
    """Partition unified surface tokens across the canonical UI segment buckets.

    Guarantees ``sum(segments.values()) == estimate_messages_tokens(messages) + tool_tokens``.
    """

    segments = {key: 0 for key in SEGMENT_KEYS}
    for message in messages:
        role = str(message.get("role") or "")
        if message.get("compacted_block"):
            segments["compacted"] += estimate_message_tokens(
                message,
                token_counter=token_counter,
            )
            continue
        if role == "user":
            segments["user"] += estimate_message_tokens(
                message,
                token_counter=token_counter,
            )
            continue
        if role == "assistant":
            assistant_tokens, calls_tokens = split_assistant_message_tokens(
                message,
                token_counter=token_counter,
            )
            segments["assistant"] += assistant_tokens
            segments["tool"] += calls_tokens
            continue
        if role == "tool":
            segments["tool"] += estimate_message_tokens(
                message,
                token_counter=token_counter,
            )
            continue
        segments["system"] += estimate_message_tokens(
            message,
            token_counter=token_counter,
        )
    segments["tool"] += _non_negative_int(tool_tokens)
    return segments


def extract_provider_prompt_tokens(usage: Mapping[str, Any] | None) -> int:
    """Return authoritative prompt-side token count from a normalized provider usage map."""

    if not isinstance(usage, Mapping):
        return 0
    direct = _non_negative_int(
        usage.get("prompt_tokens") or usage.get("input_tokens")
    )
    if direct > 0:
        return direct
    cache_hit = _non_negative_int(
        usage.get("prompt_cache_hit_tokens")
        or usage.get("cache_hit_tokens")
        or usage.get("cached_prompt_tokens")
        or usage.get("cache_read_input_tokens")
    )
    cache_miss = _non_negative_int(
        usage.get("prompt_cache_miss_tokens")
        or usage.get("cache_miss_tokens")
        or usage.get("cache_creation_input_tokens")
    )
    return cache_hit + cache_miss


def build_token_meter_sample(
    usage: Mapping[str, Any] | None,
    *,
    message_tokens: int,
    tool_tokens: int,
    model: str = "",
    candidate_id: str = "",
    task_context_id: str = "",
) -> dict[str, Any]:
    """Build the compact persisted sample stored on mounted assistant nodes."""

    msg_tokens = _non_negative_int(message_tokens)
    tl_tokens = _non_negative_int(tool_tokens)
    return {
        "prompt_tokens": extract_provider_prompt_tokens(usage),
        "surface_tokens": msg_tokens + tl_tokens,
        "message_tokens": msg_tokens,
        "tool_tokens": tl_tokens,
        "model": str(model or "").strip(),
        "candidate_id": str(candidate_id or "").strip(),
        "task_context_id": str(task_context_id or "").strip(),
    }


def _node_is_reset_barrier(value: Mapping[str, Any]) -> bool:
    role = str(value.get("role") or "")
    if role in _RESET_ROLES:
        return True
    if value.get("context_graph_checkpoint"):
        return True
    if role == "tool_results":
        for item in value.get("results") or ():
            if (
                isinstance(item, Mapping)
                and item.get("success")
                and str(item.get("name") or "") in _RESET_TOOLS
            ):
                return True
    return False


def _active_task_context_id(path: Sequence[Any]) -> str:
    if not path:
        return ""
    root_value = getattr(path[0], "value", None)
    if not isinstance(root_value, Mapping):
        return ""
    task_state = root_value.get("_task_contexts")
    if not isinstance(task_state, Mapping):
        return ""
    return str(task_state.get("active") or "").strip()


def _has_graph_overrides(path: Sequence[Any]) -> bool:
    if not path:
        return False
    root_value = getattr(path[0], "value", None)
    if not isinstance(root_value, Mapping):
        return False
    overrides = root_value.get("context_graph_overrides")
    return isinstance(overrides, Mapping) and bool(overrides)


def _node_timestamp(node: Any, field: str) -> Any:
    value = getattr(node, field, None)
    return value


def _ancestors_edited_after(path: Sequence[Any], anchor_index: int) -> bool:
    anchor_created = _node_timestamp(path[anchor_index], "created_at")
    if anchor_created is None:
        return False
    for node in path[:anchor_index]:
        value = getattr(node, "value", None)
        if not isinstance(value, Mapping):
            continue
        # Root metadata updates on normal turns (task contexts, plugin state),
        # so only treat non-root node edits as legacy-projection invalidations.
        if getattr(node, "parent_id", None) is None:
            continue
        updated = _node_timestamp(node, "updated_at")
        created = _node_timestamp(node, "created_at")
        if updated is not None and created is not None and updated != created:
            try:
                if updated > anchor_created:
                    return True
            except TypeError:
                pass
    return False


def extract_latest_tool_tokens(path: Sequence[Any]) -> int:
    """Recover the latest persisted tool-schema token cost from a ContextTree path."""

    for node in reversed(path):
        value = getattr(node, "value", None)
        if not isinstance(value, Mapping) or value.get("role") != "assistant":
            continue
        sample = value.get("token_meter_sample")
        if isinstance(sample, Mapping) and "tool_tokens" in sample:
            # An explicitly empty catalog supersedes earlier tool definitions.
            return _non_negative_int(sample["tool_tokens"])
    return 0


def find_anchor_candidate(
    path: Sequence[Any],
    *,
    active_task_context_id: str | None = None,
) -> tuple[int, dict[str, Any]] | None:
    """Locate the newest valid assistant node usable as a provider usage anchor.

    Stops at any structural context reset (compaction, reflection, task context
    switch/load/unload, or graph checkpoint) so an older pre-reset sample is
    never applied across a discontinuity.
    """

    if not path:
        return None
    active_tc = (
        str(active_task_context_id or "").strip()
        if active_task_context_id is not None
        else _active_task_context_id(path)
    )
    for index in range(len(path) - 1, -1, -1):
        node = path[index]
        value = getattr(node, "value", None)
        if not isinstance(value, Mapping):
            continue
        if _node_is_reset_barrier(value):
            return None
        if value.get("role") != "assistant":
            continue
        if value.get("error") or value.get("cancelled"):
            continue
        sample = value.get("token_meter_sample")
        if isinstance(sample, Mapping):
            prompt_tokens = _non_negative_int(sample.get("prompt_tokens"))
            if prompt_tokens <= 0:
                continue
            sample_tc = str(
                sample.get("task_context_id")
                or value.get("task_context_id")
                or ""
            ).strip()
            if active_tc and sample_tc and sample_tc != active_tc:
                return None
            return index, {
                "kind": "sample",
                "node_id": str(getattr(node, "id", "") or ""),
                "prompt_tokens": prompt_tokens,
                "surface_tokens": _non_negative_int(sample.get("surface_tokens")),
                "message_tokens": _non_negative_int(sample.get("message_tokens")),
                "tool_tokens": _non_negative_int(sample.get("tool_tokens")),
                "model": str(sample.get("model") or value.get("model") or "").strip(),
                "candidate_id": str(
                    sample.get("candidate_id")
                    or (
                        value.get("model_identity").get("candidateId")
                        if isinstance(value.get("model_identity"), Mapping)
                        else ""
                    )
                    or ""
                ).strip(),
                "task_context_id": sample_tc,
            }
        prompt_tokens = extract_provider_prompt_tokens(value.get("usage"))
        if prompt_tokens <= 0:
            continue
        sample_tc = str(value.get("task_context_id") or "").strip()
        if active_tc and sample_tc and sample_tc != active_tc:
            return None
        if _has_graph_overrides(path) or _ancestors_edited_after(path, index):
            return None
        identity = value.get("model_identity")
        candidate_id = (
            str(identity.get("candidateId") or "").strip()
            if isinstance(identity, Mapping)
            else ""
        )
        return index, {
            "kind": "legacy",
            "node_id": str(getattr(node, "id", "") or ""),
            "prompt_tokens": prompt_tokens,
            "model": str(value.get("model") or "").strip(),
            "candidate_id": candidate_id,
            "task_context_id": sample_tc,
        }
    return None


def extract_usage_anchor(
    path: Sequence[Any],
    *,
    active_task_context_id: str | None = None,
    tool_result_service: Any = None,
    session_id: str = "",
    context_limit_tokens: int | None = None,
    token_counter: TokenCounter | None = None,
) -> UsageAnchor | None:
    """Resolve an authoritative UsageAnchor from a ContextTree path if valid."""

    found = find_anchor_candidate(
        path,
        active_task_context_id=active_task_context_id,
    )
    if found is None:
        return None
    anchor_index, info = found
    if info["kind"] == "sample":
        return UsageAnchor(
            prompt_tokens=info["prompt_tokens"],
            surface_tokens=info["surface_tokens"],
            message_tokens=info["message_tokens"],
            tool_tokens=info["tool_tokens"],
            model=info["model"],
            candidate_id=info["candidate_id"],
            task_context_id=info["task_context_id"],
            node_id=info["node_id"],
            legacy=False,
        )
    # Legacy tree without persisted token_meter_sample: project the prefix just
    # before the anchor assistant node so delta reflects only subsequent changes.
    from .projection import project_model_messages

    pre_messages = project_model_messages(path[:anchor_index])
    if tool_result_service is not None and any(
        isinstance(message, Mapping) and message.get("role") == "tool"
        for message in pre_messages
    ):
        from .tool_results import project_tool_messages

        pre_messages = project_tool_messages(
            pre_messages,
            service=tool_result_service,
            session_id=str(session_id or "context-preview"),
            context_limit_tokens=context_limit_tokens,
        )
    pre_message_tokens = estimate_messages_tokens(
        pre_messages,
        token_counter=token_counter,
    )
    return UsageAnchor(
        prompt_tokens=info["prompt_tokens"],
        surface_tokens=pre_message_tokens,
        message_tokens=pre_message_tokens,
        tool_tokens=0,
        model=info["model"],
        candidate_id=info["candidate_id"],
        task_context_id=info["task_context_id"],
        node_id=info["node_id"],
        legacy=True,
    )


def _anchor_matches_target(
    anchor: UsageAnchor,
    *,
    expected_model: str = "",
    expected_candidate_id: str = "",
    active_task_context_id: str = "",
) -> bool:
    if anchor.prompt_tokens <= 0:
        return False
    if (
        active_task_context_id
        and anchor.task_context_id
        and anchor.task_context_id != active_task_context_id
    ):
        return False
    if (
        expected_candidate_id
        and anchor.candidate_id
        and anchor.candidate_id != expected_candidate_id
    ):
        return False
    if (
        expected_model
        and anchor.model
        and anchor.model != expected_model
    ):
        return False
    return True


def project_anchored_tokens(
    *,
    message_tokens: int,
    tool_tokens: int = 0,
    anchor: UsageAnchor | None = None,
    expected_model: str = "",
    expected_candidate_id: str = "",
    active_task_context_id: str = "",
) -> ContextTokenMeasurement:
    """Combine unified surface estimate with a provider usage anchor when valid."""

    msg_tokens = _non_negative_int(message_tokens)
    tl_tokens = _non_negative_int(tool_tokens)
    surface_tokens = msg_tokens + tl_tokens
    if anchor is None or not _anchor_matches_target(
        anchor,
        expected_model=expected_model,
        expected_candidate_id=expected_candidate_id,
        active_task_context_id=active_task_context_id,
    ):
        return ContextTokenMeasurement(
            tokens=surface_tokens,
            surface_tokens=surface_tokens,
            message_tokens=msg_tokens,
            tool_tokens=tl_tokens,
            baseline="estimated",
        )
    # For legacy anchors (recorded before tool_tokens was persisted), compare on
    # message_tokens so unpersisted tool definitions cancel out cleanly while
    # anchor.prompt_tokens retains the real provider-counted schema overhead.
    if anchor.legacy:
        current_comparable = msg_tokens
        anchor_comparable = anchor.message_tokens
    else:
        current_comparable = surface_tokens
        anchor_comparable = anchor.surface_tokens
    delta = current_comparable - anchor_comparable
    projected = anchor.prompt_tokens + delta
    # Guard against drastic unmodeled shrinkage (e.g. massive manual edits
    # deleting >50% of history) where clamping an old offset would underflow.
    if (
        (surface_tokens > 0 and projected <= 0)
        or (
            delta < 0
            and anchor_comparable > 0
            and current_comparable * 2 < anchor_comparable
        )
    ):
        return ContextTokenMeasurement(
            tokens=surface_tokens,
            surface_tokens=surface_tokens,
            message_tokens=msg_tokens,
            tool_tokens=tl_tokens,
            baseline="estimated",
        )
    return ContextTokenMeasurement(
        tokens=max(0, projected),
        surface_tokens=surface_tokens,
        message_tokens=msg_tokens,
        tool_tokens=tl_tokens,
        baseline="usage",
        anchor_prompt_tokens=anchor.prompt_tokens,
        anchor_surface_tokens=anchor_comparable,
        surface_delta_tokens=delta,
    )


def measure_context_tokens(
    messages: Sequence[Mapping[str, Any]],
    *,
    path: Sequence[Any] = (),
    tool_tokens: int | None = None,
    tools: Sequence[Mapping[str, Any]] | None = None,
    anchor: UsageAnchor | None = None,
    active_task_context_id: str | None = None,
    expected_model: str = "",
    expected_candidate_id: str = "",
    tool_result_service: Any = None,
    session_id: str = "",
    context_limit_tokens: int | None = None,
    token_counter: TokenCounter | None = None,
) -> ContextTokenMeasurement:
    """Measure context tokens with one unified estimator and optional usage anchor."""

    msg_tokens = estimate_messages_tokens(messages, token_counter=token_counter)
    if tool_tokens is not None:
        tl_tokens = _non_negative_int(tool_tokens)
    elif tools is not None:
        tl_tokens = estimate_tool_definitions_tokens(
            tools,
            token_counter=token_counter,
        )
    elif path:
        tl_tokens = extract_latest_tool_tokens(path)
    elif anchor is not None and not anchor.legacy:
        tl_tokens = anchor.tool_tokens
    else:
        tl_tokens = 0
    resolved_tc = (
        str(active_task_context_id or "").strip()
        if active_task_context_id is not None
        else _active_task_context_id(path)
    )
    resolved_anchor = anchor
    if resolved_anchor is None and path:
        resolved_anchor = extract_usage_anchor(
            path,
            active_task_context_id=resolved_tc,
            tool_result_service=tool_result_service,
            session_id=session_id,
            context_limit_tokens=context_limit_tokens,
            token_counter=token_counter,
        )
    return project_anchored_tokens(
        message_tokens=msg_tokens,
        tool_tokens=tl_tokens,
        anchor=resolved_anchor,
        expected_model=expected_model,
        expected_candidate_id=expected_candidate_id,
        active_task_context_id=resolved_tc,
    )


__all__ = [
    "ContextTokenMeasurement",
    "SEGMENT_KEYS",
    "UsageAnchor",
    "allocate_tool_call_tokens",
    "build_token_meter_sample",
    "estimate_context_segments",
    "estimate_message_tokens",
    "estimate_messages_tokens",
    "estimate_tool_definitions_tokens",
    "extract_latest_tool_tokens",
    "extract_provider_prompt_tokens",
    "extract_usage_anchor",
    "find_anchor_candidate",
    "measure_context_tokens",
    "project_anchored_tokens",
    "split_assistant_message_tokens",
]
