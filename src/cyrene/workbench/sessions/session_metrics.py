"""Pure formatting and accounting helpers for Workbench session views."""

from __future__ import annotations

import json
from typing import Any


def format_duration(seconds: float) -> str:
    seconds = int(seconds)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes:02d}:{seconds:02d}"


def safe_json_loads(value: str) -> dict[str, Any] | list[Any] | None:
    try:
        return json.loads(value)
    except Exception:
        return None


def usage_totals(raw_messages: list[dict]) -> dict[str, int | None]:
    totals: dict[str, int | None] = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "prompt_cache_hit_tokens": 0,
        "prompt_cache_miss_tokens": 0,
        "requests": 0,
    }
    found = False
    for message in raw_messages:
        usage = message.get("usage")
        if not isinstance(usage, dict):
            continue
        totals["requests"] = int(totals["requests"] or 0) + 1
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
        ):
            value = usage.get(key)
            if isinstance(value, int):
                totals[key] = int(totals[key] or 0) + value
                found = True
    if not found and not totals["requests"]:
        return {key: None for key in totals}
    if not totals["total_tokens"] and (
        totals["prompt_tokens"] or totals["completion_tokens"]
    ):
        totals["total_tokens"] = int(totals["prompt_tokens"] or 0) + int(
            totals["completion_tokens"] or 0
        )
    return totals


def format_tokens(usage: dict[str, int | None] | None) -> str:
    if not isinstance(usage, dict):
        return "—"
    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    total_tokens = usage.get("total_tokens")
    parts: list[str] = []
    if prompt_tokens is not None:
        parts.append(f"{format_token_count(prompt_tokens)} in")
    if completion_tokens is not None:
        parts.append(f"{format_token_count(completion_tokens)} out")
    if total_tokens is not None:
        parts.append(f"{format_token_count(total_tokens)} total")
    return " / ".join(parts) if parts else "—"


def format_token_count(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)
