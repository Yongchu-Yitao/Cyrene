"""Context provenance helpers for LLM calls.

The trace metadata is attached to internal message dictionaries under ``_ctx``.
It must never be sent to the model; ``strip_context_metadata`` removes it before
payload construction while debug logging can still summarize where context came
from.
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from typing import Any

CTX_KEY = "_ctx"
_TOKEN_RUNS = re.compile(r"([A-Za-z0-9_]+)|([^\sA-Za-z0-9_]+)")


def approx_token_count(text: Any) -> int:
    """Small CJK-aware token estimate used for debugging summaries."""
    if not text:
        return 0
    source = text if type(text) is str else str(text)
    if not source:
        return 0
    # Bound entry count and retained payload size while covering long sessions.
    if len(source) <= 16384:
        return _cached_token_count(source)
    return _count_token_runs(source)


def _count_token_runs(source: str) -> int:
    # The old CJK alternative was a subset of non-whitespace. Every non-ASCII
    # non-whitespace character still contributes exactly one token.
    if len(source) > 16384:
        total = 0
        for match in _TOKEN_RUNS.finditer(source):
            start, end = match.span()
            span_len = end - start
            total += (span_len + 3) // 4 if match.lastindex == 1 else span_len
        return total
    return sum(
        (len(ascii_run) + 3) // 4 if ascii_run else len(other_run)
        for ascii_run, other_run in _TOKEN_RUNS.findall(source)
    )


@lru_cache(maxsize=2048)
def _cached_token_count(source: str) -> int:
    return _count_token_runs(source)


@lru_cache(maxsize=2048)
def _cached_content_fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]


def content_fingerprint(content: Any) -> str:
    text = content if type(content) is str else str(content or "")
    if len(text) <= 16384:
        return _cached_content_fingerprint(text)
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]


def context_block(
    block_id: str,
    block_type: str,
    *,
    source: str = "",
    reason: str = "",
    transforms: list[str] | None = None,
    content: Any = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a normalized context block descriptor."""
    text = str(content or "")
    block: dict[str, Any] = {
        "id": str(block_id or "").strip() or "context.unknown",
        "type": str(block_type or "").strip() or "unknown",
        "source": str(source or "").strip(),
        "reason": str(reason or "").strip(),
        "transforms": list(transforms or []),
        "tokens_est": approx_token_count(text),
        "chars": len(text),
        "content_sha256_16": content_fingerprint(text),
    }
    if metadata:
        block["metadata"] = dict(metadata)
    return block


def attach_context(message: dict[str, Any], blocks: list[dict[str, Any]] | dict[str, Any]) -> dict[str, Any]:
    """Return a copy of *message* with trace metadata attached."""
    result = dict(message)
    block_list = [blocks] if isinstance(blocks, dict) else list(blocks or [])
    if not block_list:
        return result
    existing = result.get(CTX_KEY)
    existing_blocks: list[dict[str, Any]] = []
    if isinstance(existing, dict) and isinstance(existing.get("blocks"), list):
        existing_blocks = [dict(item) for item in existing["blocks"] if isinstance(item, dict)]
    result[CTX_KEY] = {"blocks": [*existing_blocks, *[dict(item) for item in block_list if isinstance(item, dict)]]}
    return result


def strip_context_metadata(obj: Any) -> Any:
    """Recursively remove internal context metadata with copy-on-write."""
    if isinstance(obj, dict):
        changed = CTX_KEY in obj
        rebuilt: dict[Any, Any] | None = None
        if changed:
            rebuilt = {}
        for key, value in obj.items():
            if key == CTX_KEY:
                continue
            stripped = strip_context_metadata(value)
            if rebuilt is not None:
                rebuilt[key] = stripped
            elif stripped is not value:
                rebuilt = {}
                for prev_key, prev_val in obj.items():
                    if prev_key == key:
                        break
                    if prev_key != CTX_KEY:
                        rebuilt[prev_key] = prev_val
                rebuilt[key] = stripped
        return rebuilt if rebuilt is not None else obj
    if isinstance(obj, list):
        rebuilt_list: list[Any] | None = None
        for index, item in enumerate(obj):
            stripped = strip_context_metadata(item)
            if rebuilt_list is not None:
                rebuilt_list.append(stripped)
            elif stripped is not item:
                rebuilt_list = obj[:index]
                rebuilt_list.append(stripped)
        return rebuilt_list if rebuilt_list is not None else obj
    if isinstance(obj, tuple):
        rebuilt_items: list[Any] | None = None
        for index, item in enumerate(obj):
            stripped = strip_context_metadata(item)
            if rebuilt_items is not None:
                rebuilt_items.append(stripped)
            elif stripped is not item:
                rebuilt_items = list(obj[:index])
                rebuilt_items.append(stripped)
        return tuple(rebuilt_items) if rebuilt_items is not None else obj
    return obj


def _message_content_text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
        return "\n".join(parts)
    return str(content or "")


def summarize_context_trace(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize context provenance attached to a message list."""
    included: list[dict[str, Any]] = []
    message_map: list[dict[str, Any]] = []
    token_by_type: dict[str, int] = {}
    seen: set[tuple[str, int]] = set()

    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        content_text = _message_content_text(message)
        message_tokens = approx_token_count(content_text)
        ctx = message.get(CTX_KEY)
        blocks = ctx.get("blocks") if isinstance(ctx, dict) else None
        if not isinstance(blocks, list) or not blocks:
            inferred = _infer_block_for_message(
                index, message, message_tokens, content_text=content_text
            )
            blocks = [inferred]

        block_ids: list[str] = []
        for raw in blocks:
            if not isinstance(raw, dict):
                continue
            block = dict(raw)
            block_id = str(block.get("id") or "context.unknown")
            block_type = str(block.get("type") or "unknown")
            block.setdefault("tokens_est", message_tokens)
            block["message_index"] = index
            block["message_role"] = role
            block_ids.append(block_id)
            token_by_type[block_type] = token_by_type.get(block_type, 0) + int(block.get("tokens_est") or 0)
            key = (block_id, index)
            if key not in seen:
                included.append(block)
                seen.add(key)

        message_map.append({
            "message_index": index,
            "role": role,
            "tokens_est": message_tokens,
            "block_ids": block_ids,
        })

    return {
        "included": included,
        "message_map": message_map,
        "token_by_type": token_by_type,
        "total_tokens_est": sum(item["tokens_est"] for item in message_map),
    }


def _infer_block_for_message(
    index: int,
    message: dict[str, Any],
    message_tokens: int,
    *,
    content_text: str | None = None,
) -> dict[str, Any]:
    role = str(message.get("role") or "unknown")
    block_type = "history"
    block_id = f"message.{index}.{role}"
    reason = "message had no explicit context metadata"
    if message.get("compacted_block"):
        block_type = "history_compacted"
        block_id = f"history.compacted.{message.get('message_id') or index}"
    elif message.get("deep_reflection_record"):
        block_type = "history_deep_reflection"
        block_id = f"history.deep_reflection.{message.get('reflection_id') or message.get('message_id') or index}"
    elif role == "tool":
        block_type = "tool_result"
        block_id = f"tool.result.{message.get('tool_call_id') or index}"
    elif role == "system":
        block_type = "system"
        block_id = f"system.message.{index}"
    elif role == "user":
        block_type = "user"
        block_id = f"user.message.{message.get('message_id') or index}"
    elif role == "assistant":
        block_type = "assistant"
        block_id = f"assistant.message.{message.get('message_id') or index}"
    text = _message_content_text(message) if content_text is None else content_text
    return {
        "id": block_id,
        "type": block_type,
        "source": "messages",
        "reason": reason,
        "transforms": [],
        "tokens_est": message_tokens,
        "chars": len(text),
        "content_sha256_16": content_fingerprint(text),
    }
