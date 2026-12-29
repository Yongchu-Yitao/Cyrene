"""Provider-neutral message compaction for persistent ContextTree branches."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

COMPACT_TRIGGER_RATIO = 0.6
DUPLEX_COMPACT_TRIGGER_RATIO = 0.82
COMPACT_RECENT_RATIO = 0.3
COMPACT_BLOCK_PREFIX = "[Compacted earlier context]"
_MIN_TRIGGER_RATIO = 0.3
_MAX_TRIGGER_RATIO = 0.92


def resolve_compaction_trigger_ratio(plugin_context_data: Mapping[str, Any] | None = None) -> float:
    """Resolve per-session compaction trigger ratio while keeping 0.60 as default."""
    if isinstance(plugin_context_data, Mapping):
        raw = plugin_context_data.get("compaction_trigger_ratio")
        if raw is not None and raw != "":
            try:
                value = float(raw)
                if value == value:
                    return max(_MIN_TRIGGER_RATIO, min(_MAX_TRIGGER_RATIO, value))
            except (TypeError, ValueError):
                pass
    return COMPACT_TRIGGER_RATIO


def _build_compacted_block(prefix: list[dict[str, Any]]) -> dict[str, Any]:
    summary = _render_prefix(prefix) or "Earlier context contained only tool results and was omitted."
    compacted_dialogue = sum(1 for item in prefix if item.get("role") in {"user", "assistant"})
    recall_anchor = (
        f"\n[Recall anchor: {compacted_dialogue} earlier messages compacted; exact history remains searchable via search_context.]"
        if compacted_dialogue > 0
        else ""
    )
    return {
        "role": "system",
        "content": f"{COMPACT_BLOCK_PREFIX}\n{summary}{recall_anchor}",
        "compacted_block": True,
        "compacted_message_count": len(prefix),
    }
_TOKEN_JSON_ENCODE = json.JSONEncoder(
    ensure_ascii=False,
    separators=(",", ":"),
    default=str,
).encode


def message_token_estimate(message: dict[str, Any]) -> int:
    from .token_estimate import approx_token_count

    visual_tokens = 0
    content = message.get("content")
    if isinstance(content, list):
        from .image_tokens import estimate_image_tokens

        images = [block for block in content if isinstance(block, dict)
                  and block.get("type") in {"cyrene_local_image", "image_url", "input_image"}]
        if images:
            visual_tokens = sum(estimate_image_tokens(block) for block in images)
            message = {**message, "content": [block for block in content if block not in images]}
    encoded = _TOKEN_JSON_ENCODE(message)
    return visual_tokens + max(1, approx_token_count(encoded))


def messages_token_estimate(messages: list[dict[str, Any]]) -> int:
    return sum(message_token_estimate(message) for message in messages)


def _compacted_text(message: dict[str, Any]) -> str:
    content = message.get("content") or ""
    if isinstance(content, list):
        content = "\n".join(str(block.get("text") or "") for block in content if isinstance(block, dict))
    content = str(content).strip()
    if content.startswith(COMPACT_BLOCK_PREFIX):
        return content[len(COMPACT_BLOCK_PREFIX) :].lstrip("\n")
    return content


def _render_prefix(messages: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for message in messages:
        role = str(message.get("role") or "")
        content = _compacted_text(message)
        if message.get("compacted_block"):
            if content:
                lines.append(content)
            continue
        if role == "tool":
            if content:
                name = str(message.get("name") or "tool").strip() or "tool"
                preview = content[:500]
                suffix = " … [truncated]" if len(content) > len(preview) else ""
                lines.append(f"  [tool result] {name}: {preview}{suffix}")
            continue
        if role == "user" and content:
            lines.append(f"User: {content}")
            continue
        if role == "assistant":
            if content:
                lines.append(f"Assistant: {content}")
            for call in message.get("tool_calls") or ():
                if not isinstance(call, dict):
                    continue
                function = call.get("function")
                source = function if isinstance(function, dict) else call
                name = str(source.get("name") or "").strip()
                arguments = source.get("arguments")
                if name:
                    rendered = (
                        arguments
                        if isinstance(arguments, str)
                        else json.dumps(arguments or {}, ensure_ascii=False, default=str)
                    )
                    lines.append(f"  [tool] {name}({str(rendered)[:200]})")
            continue
        if role == "system" and content:
            lines.append(content)
    return "\n".join(lines).strip()


def _safe_recent_start(messages: list[dict[str, Any]], index: int) -> int:
    bounded = max(0, min(int(index), len(messages)))
    while bounded < len(messages) and messages[bounded].get("role") == "tool":
        bounded += 1
    return bounded


def _minimum_exact_tail_start(messages: list[dict[str, Any]]) -> int:
    """Keep the newest message and newest complete assistant/tool episode."""

    if not messages:
        return 0
    newest_message = len(messages) - 1
    for index in range(len(messages) - 2, -1, -1):
        message = messages[index]
        if message.get("role") != "assistant" or not message.get("tool_calls"):
            continue
        if (
            index + 1 < len(messages)
            and messages[index + 1].get("role") == "tool"
        ):
            return min(index, newest_message)
    return newest_message


@dataclass(frozen=True, slots=True)
class ContextCompaction:
    messages: tuple[dict[str, Any], ...]
    before_tokens: int
    after_tokens: int
    context_limit: int
    compacted: bool
    needs_distillation: bool


def _bound_oversized_recent_tool_results(
    recent: list[dict[str, Any]],
    *,
    max_tool_tokens: int,
) -> list[dict[str, Any]]:
    """Defensively cap any unprojected giant tool result left in the exact tail."""

    bounded: list[dict[str, Any]] = []
    char_budget = max(1_000, int(max_tool_tokens) * 2)
    head_chars = char_budget // 2
    tail_chars = char_budget - head_chars
    for message in recent:
        if message.get("role") != "tool" or message_token_estimate(message) <= max_tool_tokens:
            bounded.append(message)
            continue
        content = str(message.get("content") or "")
        if len(content) <= char_budget:
            bounded.append(message)
            continue
        omitted = len(content) - head_chars - tail_chars
        preview = (
            f"{content[:head_chars]}\n"
            f"... [compacted {omitted} chars of bulky tool output] ...\n"
            f"{content[-tail_chars:]}"
        )
        bounded.append({**message, "content": preview})
    return bounded


def compact_messages(
    messages: list[dict[str, Any]],
    *,
    context_limit: int,
    force: bool = False,
    reserved_tokens: int = 0,
    before_tokens: int | None = None,
    trigger_ratio: float | None = None,
) -> ContextCompaction:
    """Keep the exact recent 30% and fold the older prefix at the configured trigger ratio."""

    original = [dict(message) for message in messages]
    limit = max(0, int(context_limit or 0))
    reserved = max(0, int(reserved_tokens or 0))
    ratio = COMPACT_TRIGGER_RATIO if trigger_ratio is None else max(_MIN_TRIGGER_RATIO, min(_MAX_TRIGGER_RATIO, float(trigger_ratio)))
    before = (
        max(0, int(before_tokens))
        if before_tokens is not None
        else messages_token_estimate(original) + reserved
    )
    if not original or (not force and (not limit or before <= int(limit * ratio))):
        return ContextCompaction(tuple(original), before, before, limit, False, False)

    from .images import image_references
    original = [image_references(message) for message in original]

    leading_system: list[dict[str, Any]] = []
    cursor = 0
    while (
        cursor < len(original)
        and original[cursor].get("role") == "system"
        and original[cursor].get("compacted_block") is not True
    ):
        leading_system.append(original[cursor])
        cursor += 1
    live = original[cursor:]
    if not live:
        return ContextCompaction(tuple(original), before, before, limit, False, False)

    minimum_tail_start = _minimum_exact_tail_start(live)
    if force:
        cut = minimum_tail_start
    else:
        recent_budget = max(1, int(limit * COMPACT_RECENT_RATIO))
        accumulated = 0
        cut = 0
        for index in range(len(live) - 1, -1, -1):
            accumulated += message_token_estimate(live[index])
            if accumulated > recent_budget:
                cut = index + 1
                break
        cut = min(cut, minimum_tail_start)
    cut = _safe_recent_start(live, cut)
    prefix = live[:cut]
    recent = live[cut:]
    if not prefix:
        after = messages_token_estimate(original) + reserved
        return ContextCompaction(tuple(original), before, after, limit, after < before, False)

    block = _build_compacted_block(prefix)
    compacted_messages = [*leading_system, block, *recent]
    after = messages_token_estimate(compacted_messages) + reserved
    if limit and after > int(limit * ratio):
        recent_tool_cap = max(512, int(limit * COMPACT_RECENT_RATIO) // 2)
        bounded_recent = _bound_oversized_recent_tool_results(recent, max_tool_tokens=recent_tool_cap)
        if bounded_recent != recent:
            compacted_messages = [*leading_system, block, *bounded_recent]
            after = messages_token_estimate(compacted_messages) + reserved
    if after >= before:
        return ContextCompaction(tuple(compacted_messages), before, after, limit, True, True)
    return ContextCompaction(tuple(compacted_messages), before, after, limit, True, bool(limit and after > int(limit * ratio)))


def replace_compacted_summary(
    messages: list[dict[str, Any]],
    summary: str,
) -> list[dict[str, Any]]:
    replacement = str(summary or "").strip()
    if not replacement:
        return [dict(message) for message in messages]
    result = [dict(message) for message in messages]
    for message in result:
        if message.get("compacted_block"):
            message["content"] = f"{COMPACT_BLOCK_PREFIX}\n{replacement}"
            message["llm_compacted"] = True
            break
    return result


__all__ = [
    "COMPACT_BLOCK_PREFIX",
    "COMPACT_RECENT_RATIO",
    "COMPACT_TRIGGER_RATIO",
    "ContextCompaction",
    "DUPLEX_COMPACT_TRIGGER_RATIO",
    "compact_messages",
    "message_token_estimate",
    "messages_token_estimate",
    "replace_compacted_summary",
    "resolve_compaction_trigger_ratio",
]
