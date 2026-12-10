"""Daily usage analytics persistence and compatibility backfills."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from cyrene.platform.persistence.schema import PERMISSION_DECISIONS_DDL
from cyrene.platform.persistence.sqlite_pool import pooled_connection
from cyrene.platform.persistence.telemetry import TelemetryRepository, TokenUsageEvent

_TOPIC_RE = re.compile(r"[\u4e00-\u9fff]{2,}|[a-z][a-z0-9_-]{2,}")
_TOPIC_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "have", "about",
    "there", "would", "could", "should", "into", "your", "their", "them",
    "they", "what", "when", "where", "which", "while", "were", "been",
    "user", "assistant", "reply", "response", "just", "like", "than",
    "then", "also", "some", "more", "very", "much", "really",
    "一个", "这个", "那个", "我们", "你们", "他们", "以及", "因为", "所以", "就是",
}



def _local_tzinfo():
    return datetime.now().astimezone().tzinfo or timezone.utc


def _normalize_day(day: str | None = None, timestamp: str | None = None) -> str:
    if day:
        return str(day).strip()[:10]
    if timestamp:
        raw = str(timestamp).strip()
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(_local_tzinfo()).strftime("%Y-%m-%d")
        except Exception:
            return raw[:10]
    return datetime.now(_local_tzinfo()).strftime("%Y-%m-%d")


def activity_column(hour: int) -> str:
    """Return the persisted activity bucket for a local clock hour."""
    if hour < 4:
        return "activity_00_04"
    if hour < 8:
        return "activity_04_08"
    if hour < 12:
        return "activity_08_12"
    if hour < 16:
        return "activity_12_16"
    if hour < 20:
        return "activity_16_20"
    return "activity_20_24"


def bump_activity_sync(db_path: str, timestamp: str | None = None) -> None:
    """Increment the correct daily activity bucket for the given timestamp.

    Synchronous counterpart used by Workbench's per-session archiving, which
    runs synchronously so callers are not forced to be async.
    """
    ts = str(timestamp or datetime.now(_local_tzinfo()).isoformat())
    day = _normalize_day(timestamp=ts)
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hour = int(dt.astimezone(_local_tzinfo()).strftime("%H"))
    except Exception:
        hour = 0
    activity_col = activity_column(hour)
    with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=30000, write=True) as db:
        db.execute("INSERT OR IGNORE INTO daily_stats (day) VALUES (?)", (day,))
        db.execute(
            f"UPDATE daily_stats SET {activity_col} = {activity_col} + 1 WHERE day = ?",
            (day,),
        )


def _extract_topic_terms(text: str, limit: int = 12) -> list[str]:
    source = str(text or "").lower()
    if not source:
        return []
    results: list[str] = []
    seen: set[str] = set()
    for token in _TOPIC_RE.findall(source):
        if token in _TOPIC_STOPWORDS:
            continue
        if token.isascii() and len(token) < 4:
            continue
        if token in seen:
            continue
        seen.add(token)
        results.append(token)
        if len(results) >= limit:
            break
    return results


def extract_topic_terms(text: str, limit: int = 12) -> list[str]:
    """Public deterministic topic extraction for repository consumers."""
    return _extract_topic_terms(text, limit)


def _ensure_day_row_sync(db: sqlite3.Connection, day: str) -> None:
    db.execute("INSERT OR IGNORE INTO daily_stats (day) VALUES (?)", (day,))


def record_memory_touch_sync(db_path: str, *, day: str | None = None, is_new: bool = False) -> None:
    target_day = _normalize_day(day=day)
    with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, write=True) as db:
        _ensure_day_row_sync(db, target_day)
        db.execute(
            """
            UPDATE daily_stats
            SET memory_mentions = memory_mentions + 1,
                memory_new = memory_new + ?
            WHERE day = ?
            """,
            (1 if is_new else 0, target_day),
        )


_EMPTY_DAY_STATS: dict[str, int] = {
    "llm_requests": 0, "prompt_tokens": 0, "completion_tokens": 0,
    "total_tokens": 0, "cache_hit_tokens": 0, "cache_miss_tokens": 0,
    "tool_calls": 0,
}

_ENSURED_PERMISSION_DBS: set[tuple[str, int, int]] = set()
_ENSURED_PERMISSION_LOCK = threading.Lock()


def _db_identity(db_path: str) -> tuple[str, int, int] | None:
    if not db_path or db_path == ":memory:":
        return None
    try:
        resolved = os.path.abspath(db_path)
        info = os.stat(resolved)
        return (resolved, info.st_dev, info.st_ino)
    except OSError:
        return None


def _ensure_permission_table_sync(db: sqlite3.Connection, db_path: str) -> None:
    identity = _db_identity(db_path)
    if identity is not None and identity in _ENSURED_PERMISSION_DBS:
        return
    db.executescript(PERMISSION_DECISIONS_DDL)
    identity = _db_identity(db_path)
    if identity is not None:
        with _ENSURED_PERMISSION_LOCK:
            _ENSURED_PERMISSION_DBS.add(identity)


@dataclass(slots=True)
class UsageStatsBatch:
    daily: dict[str, dict[str, int]] = field(default_factory=dict)
    models: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    tools: dict[tuple[str, str], int] = field(default_factory=dict)


def _safe_int(value: Any) -> int:
    """Coerce numeric/numeric-string counts to int, defaulting invalid values to 0."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else 0
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0
        try:
            return int(text)
        except ValueError:
            try:
                parsed = float(text)
                return int(parsed) if math.isfinite(parsed) else 0
            except ValueError:
                return 0
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def _aggregate_usage_events(
    runtime_events: Sequence[tuple],
    model_events: Sequence[tuple],
    tool_events: Sequence[tuple],
) -> UsageStatsBatch:
    batch = UsageStatsBatch()
    for timestamp, raw_usage in runtime_events:
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        stats = batch.daily.setdefault(
            _normalize_day(timestamp=timestamp), dict(_EMPTY_DAY_STATS)
        )
        stats["llm_requests"] += 1
        stats["prompt_tokens"] += _safe_int(usage.get("prompt_tokens"))
        stats["completion_tokens"] += _safe_int(usage.get("completion_tokens"))
        stats["total_tokens"] += _safe_int(usage.get("total_tokens"))
        stats["cache_hit_tokens"] += _safe_int(usage.get("prompt_cache_hit_tokens"))
        stats["cache_miss_tokens"] += _safe_int(usage.get("prompt_cache_miss_tokens"))
    for timestamp, model, raw_usage in model_events:
        if not model:
            continue
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        key = (_normalize_day(timestamp=timestamp), str(model).strip())
        counts = batch.models.setdefault(key, [0, 0, 0])
        counts[0] += 1
        counts[1] += _safe_int(usage.get("prompt_tokens"))
        counts[2] += _safe_int(usage.get("completion_tokens"))
    for timestamp, tool in tool_events:
        day = _normalize_day(timestamp=timestamp)
        batch.daily.setdefault(day, dict(_EMPTY_DAY_STATS))["tool_calls"] += 1
        tool_name = str(tool or "").strip()
        if tool_name:
            key = (day, tool_name)
            batch.tools[key] = batch.tools.get(key, 0) + 1
    return batch


def _permission_rows(events: Sequence[Mapping[str, Any]]) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    for event in events:
        event_type = str(event.get("type") or "permission_decision")
        approved = event.get("approved") is True or str(
            event.get("decision") or ""
        ).strip().lower() == "approved"
        rows.append((
            str(event.get("event_id") or uuid.uuid4().hex),
            str(event.get("timestamp") or datetime.now(timezone.utc).isoformat()),
            str(event.get("session_id") or ""), str(event.get("round_id") or ""),
            event_type,
            str(event.get("source") or ("auto_reviewer" if event_type == "auto_review" else "user")),
            str(event.get("tool_name") or event.get("tool") or ""),
            str(event.get("operation") or ""), str(event.get("permission_kind") or ""),
            str(event.get("path_hint") or ""), 1 if approved else 0,
            str(event.get("rationale") or ""), str(event.get("fingerprint") or ""),
        ))
    return rows


async def record_usage_stats_batch(
    db_path: str,
    *,
    runtime_events: list[tuple] | tuple = (),
    model_events: list[tuple] | tuple = (),
    tool_events: list[tuple] | tuple = (),
    permission_events: list[dict] | tuple = (),
    token_events: list[dict] | tuple = (),
) -> None:
    """Persist per-day usage counters and permission decisions with one commit.

    Events are aggregated in memory per day / (day, model) / (day, tool) and
    written with a single connection and transaction.
    """
    if not (
        runtime_events
        or model_events
        or tool_events
        or permission_events
        or token_events
    ):
        return
    # The worker owns preparation, connection, transaction and close. No SQL
    # statement waits for the event loop before the transaction can commit.
    await asyncio.to_thread(
        _record_usage_stats_batch, db_path, runtime_events, model_events,
        tool_events, permission_events, token_events,
    )


def _record_usage_stats_batch(
    db_path, runtime_events, model_events, tool_events, permission_events, token_events,
) -> None:
    batch = _aggregate_usage_events(runtime_events, model_events, tool_events)
    now = datetime.now(timezone.utc).isoformat()
    token_rows = [TokenUsageEvent.from_mapping(event, now).as_row() for event in token_events]
    permission_rows = _permission_rows(permission_events)
    with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, write=True) as db:
        if permission_events:
            _ensure_permission_table_sync(db, db_path)
        for day, stats in batch.daily.items():
            db.execute("INSERT OR IGNORE INTO daily_stats (day) VALUES (?)", (day,))
            db.execute(
                """
                UPDATE daily_stats
                SET llm_requests = llm_requests + ?,
                    prompt_tokens = prompt_tokens + ?,
                    completion_tokens = completion_tokens + ?,
                    total_tokens = total_tokens + ?,
                    cache_hit_tokens = cache_hit_tokens + ?,
                    cache_miss_tokens = cache_miss_tokens + ?,
                    tool_calls = tool_calls + ?
                WHERE day = ?
                """,
                (
                    stats["llm_requests"], stats["prompt_tokens"],
                    stats["completion_tokens"], stats["total_tokens"],
                    stats["cache_hit_tokens"], stats["cache_miss_tokens"],
                    stats["tool_calls"], day,
                ),
            )
        for (day, model), counts in batch.models.items():
            db.execute(
                "INSERT OR IGNORE INTO daily_model_stats (day, model) VALUES (?, ?)",
                (day, model),
            )
            db.execute(
                """
                UPDATE daily_model_stats
                SET requests = requests + ?, prompt_tokens = prompt_tokens + ?,
                    completion_tokens = completion_tokens + ?
                WHERE day = ? AND model = ?
                """,
                (counts[0], counts[1], counts[2], day, model),
            )
        for (day, tool), count in batch.tools.items():
            db.execute(
                """
                INSERT INTO daily_tool_stats (day, tool, count) VALUES (?, ?, ?)
                ON CONFLICT(day, tool) DO UPDATE SET count = count + ?
                """,
                (day, tool, count, count),
            )
        if token_events:
            db.executemany(
                """INSERT INTO token_usage
                   (created_at, model, round_id, session_id, caller,
                    prompt_tokens, completion_tokens, total_tokens,
                    cache_hit_tokens, cache_miss_tokens, duration_ms, estimated_cost)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                token_rows,
            )
        if permission_events:
            db.executemany(
                """
                INSERT OR REPLACE INTO permission_decisions (
                    id, created_at, session_id, round_id, event_type, source,
                    tool_name, operation, permission_kind, path_hint, approved,
                    rationale, fingerprint
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                permission_rows,
            )
        db.commit()


async def get_model_stats_range(db_path: str, day_from: str, day_to: str) -> list[dict]:
    def _read() -> list[dict]:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, row_factory=sqlite3.Row) as db:
            rows = db.execute(
                "SELECT day, model, requests, prompt_tokens, completion_tokens FROM daily_model_stats WHERE day >= ? AND day <= ? ORDER BY day ASC, model ASC",
                (day_from, day_to),
            ).fetchall()
            return [dict(row) for row in rows]

    return await asyncio.to_thread(_read)


async def record_tool_call(db_path: str, timestamp: str, tool_name: str = "") -> None:
    day = _normalize_day(timestamp=timestamp)
    tool = str(tool_name or "").strip()

    def _write() -> None:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, write=True) as db:
            db.execute("INSERT OR IGNORE INTO daily_stats (day) VALUES (?)", (day,))
            db.execute(
                "UPDATE daily_stats SET tool_calls = tool_calls + 1 WHERE day = ?",
                (day,),
            )
            if tool:
                db.execute(
                    """
                    INSERT INTO daily_tool_stats (day, tool, count) VALUES (?, ?, 1)
                    ON CONFLICT(day, tool) DO UPDATE SET count = count + 1
                    """,
                    (day, tool),
                )

    await asyncio.to_thread(_write)


async def record_permission_decision(db_path: str, event: dict) -> None:
    """Persist one auditable permission decision with its exact scope."""
    rows = _permission_rows([event])

    def _write() -> None:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, write=True) as db:
            _ensure_permission_table_sync(db, db_path)
            db.executemany(
                """
                INSERT OR REPLACE INTO permission_decisions (
                    id, created_at, session_id, round_id, event_type, source,
                    tool_name, operation, permission_kind, path_hint, approved,
                    rationale, fingerprint
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

    await asyncio.to_thread(_write)


def _canonical_tool_for_stats(tool_name: str) -> str:
    """Return the stable feature key used by profile usage stats."""
    raw = str(tool_name or "").strip()
    if not raw:
        return ""

    compact = re.sub(r"\s+", "", raw).lower()
    localized_aliases = {
        "浏览器": "browser",
        "浏览器操作": "browser",
        "用户浏览器操作": "browser",
        "网络搜索": "web_search",
        "联网搜索": "web_search",
        "网页抓取": "web_fetch",
        "获取网页": "web_fetch",
        "终端": "bash",
        "执行命令": "bash",
    }
    if compact in localized_aliases:
        return localized_aliases[compact]

    snake = re.sub(r"[\s.\-]+", "_", raw)
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", snake)
    snake = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", snake)
    snake = re.sub(r"_+", "_", snake).strip("_").lower()
    if not snake:
        return ""
    if snake == "browser" or snake.startswith("browser_"):
        return "browser"

    aliases = {
        "websearch": "web_search",
        "web_search": "web_search",
        "webfetch": "web_fetch",
        "web_fetch": "web_fetch",
        "fetch_url": "web_fetch",
        "bash": "bash",
        "run_shell": "bash",
        "run_command": "bash",
        "start_shell": "bash",
        "send_shell": "bash",
        "read": "read_file",
        "read_file": "read_file",
        "write": "write_file",
        "write_file": "write_file",
        "edit": "edit_file",
        "edit_file": "edit_file",
        "recallmemory": "recall_memory",
        "recall_memory": "recall_memory",
        "recallconversation": "recall_conversation",
        "recall_conversation": "recall_conversation",
        "listknowledgedocuments": "list_knowledge_documents",
        "list_knowledge_documents": "list_knowledge_documents",
        "searchknowledge": "search_knowledge",
        "search_knowledge": "search_knowledge",
    }
    return aliases.get(snake, snake)


async def get_tool_counts_range(db_path: str, day_from: str, day_to: str, limit: int = 5) -> list[dict]:
    def _read() -> list[dict]:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, row_factory=sqlite3.Row) as db:
            rows = db.execute(
                """
                SELECT tool, SUM(count) AS count
                FROM daily_tool_stats
                WHERE day >= ? AND day <= ?
                GROUP BY tool
                """,
                (day_from, day_to),
            ).fetchall()
        merged: dict[str, int] = {}
        for row in rows:
            tool = _canonical_tool_for_stats(str(row["tool"] or ""))
            if not tool:
                continue
            merged[tool] = merged.get(tool, 0) + int(row["count"] or 0)
        top = sorted(merged.items(), key=lambda item: (-item[1], item[0]))[: int(limit)]
        return [{"tool": tool, "count": count} for tool, count in top]

    return await asyncio.to_thread(_read)


async def record_archive_exchange(
    db_path: str,
    *,
    timestamp: str,
    user_message: str,
    assistant_response: str,
) -> None:
    day = _normalize_day(timestamp=timestamp)
    try:
        dt = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hour = int(dt.astimezone(_local_tzinfo()).strftime("%H"))
    except Exception:
        hour = 0
    activity_col = activity_column(hour)
    topic_terms = _extract_topic_terms(" ".join([user_message or "", assistant_response or ""]))

    def _write() -> None:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, write=True) as db:
            db.execute("INSERT OR IGNORE INTO daily_stats (day) VALUES (?)", (day,))
            db.execute(
                f"""
                UPDATE daily_stats
                SET archive_entries = archive_entries + 1,
                    {activity_col} = {activity_col} + 1
                WHERE day = ?
                """,
                (day,),
            )
            if topic_terms:
                db.executemany(
                    """
                    INSERT INTO daily_topic_terms (day, term, count)
                    VALUES (?, ?, 1)
                    ON CONFLICT(day, term) DO UPDATE SET count = count + 1
                    """,
                    [(day, term) for term in topic_terms],
                )

    await asyncio.to_thread(_write)


async def get_daily_stats_range(db_path: str, day_from: str, day_to: str) -> list[dict]:
    def _read() -> list[dict]:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, row_factory=sqlite3.Row) as db:
            rows = db.execute(
                "SELECT * FROM daily_stats WHERE day >= ? AND day <= ? ORDER BY day ASC",
                (day_from, day_to),
            ).fetchall()
            return [dict(r) for r in rows]

    return await asyncio.to_thread(_read)


async def get_topic_counts_range(db_path: str, day_from: str, day_to: str, limit: int = 18) -> list[dict]:
    def _read() -> list[dict]:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, row_factory=sqlite3.Row) as db:
            rows = db.execute(
                """
                SELECT term, SUM(count) AS count
                FROM daily_topic_terms
                WHERE day >= ? AND day <= ?
                GROUP BY term
                ORDER BY count DESC, term ASC
                LIMIT ?
                """,
                (day_from, day_to, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    return await asyncio.to_thread(_read)


async def count_stat_days(db_path: str) -> int:
    def _read() -> int:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000) as db:
            row = db.execute("SELECT COUNT(*) FROM daily_stats WHERE archive_entries > 0").fetchone()
            return int(row[0] or 0) if row else 0

    return await asyncio.to_thread(_read)


# ---------------------------------------------------------------------------
# Token usage tracking
# ---------------------------------------------------------------------------

def _estimate_cost(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    *,
    cache_hit_tokens: int = 0,
    cache_miss_tokens: int = 0,
) -> float:
    from cyrene.model.pricing import cost_to_cny, effective_price, estimate_cost

    pricing = effective_price(model)
    cost = estimate_cost(
        pricing,
        prompt_tokens,
        completion_tokens,
        cache_hit_tokens=cache_hit_tokens,
        cache_miss_tokens=cache_miss_tokens,
    )
    # ``token_usage.estimated_cost`` has one canonical unit.  Prices may be
    # configured in CNY or USD, but persisted and aggregated costs are CNY.
    return round(cost_to_cny(cost, str(pricing.get("currency") or "CNY")), 6)


estimate_cost = _estimate_cost


async def record_token_usage(
    db_path: str,
    *,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    cache_hit_tokens: int = 0,
    cache_miss_tokens: int = 0,
    duration_ms: int = 0,
    round_id: str = "",
    session_id: str = "",
    caller: str = "main",
) -> None:
    await record_llm_telemetry_batch(
        db_path,
        token_events=[{
            "model": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cache_hit_tokens": cache_hit_tokens,
            "cache_miss_tokens": cache_miss_tokens,
            "duration_ms": duration_ms,
            "round_id": round_id,
            "session_id": session_id,
            "caller": caller,
        }],
    )


async def record_runtime_trace_span(db_path: str, event: dict) -> None:
    """Persist one metadata-only performance span."""
    await record_runtime_trace_spans(db_path, [event])


async def record_runtime_trace_spans(
    db_path: str, events: list[dict] | tuple[dict, ...]
) -> None:
    """Persist one run's metadata-only spans in a single transaction."""
    await TelemetryRepository(db_path).record_trace_spans(events)


async def get_runtime_trace(db_path: str, trace_id: str) -> list[dict]:
    """Return a start-time ordered waterfall for one trace."""
    return await TelemetryRepository(db_path).get_trace(trace_id)


async def record_llm_telemetry_batch(
    db_path: str,
    *,
    token_events: list[dict] | tuple[dict, ...] = (),
    latency_events: list[dict] | tuple[dict, ...] = (),
) -> None:
    """Persist usage and latency events with one connection and one commit."""
    await TelemetryRepository(db_path).record_batch(
        token_events=token_events,
        latency_events=latency_events,
    )


async def record_llm_latency(
    db_path: str,
    **event,
) -> None:
    """Persist one endpoint attempt with optimization-oriented latency spans."""
    await record_llm_telemetry_batch(db_path, latency_events=[event])


async def get_llm_cache_stats_by_phase(
    db_path: str,
    *,
    since: datetime | None = None,
    caller: str = "main_agent",
) -> list[dict]:
    """Aggregate provider-reported prompt-cache usage by execution phase."""
    return await TelemetryRepository(db_path).cache_stats_by_phase(
        since=since,
        caller=caller,
    )


async def get_token_usage_stats(
    db_path: str,
    *,
    days: int = 7,
    model: str = "",
    since: datetime | None = None,
) -> dict:
    """Return aggregated token usage stats.

    Returns::
        {"total": {"requests": N, "prompt_tokens": N, ...},
         "by_model": [{"model": "...", "requests": N, ...}],
         "by_day": [{"day": "...", "requests": N, ...}],
         "total_cost": N}
    """
    return await TelemetryRepository(db_path).token_usage_stats(
        days=days,
        model=model,
        since=since,
    )


def _accumulate_runtime_log_file(log_path: Path, totals: dict[str, dict[str, int]]) -> None:
    try:
        lines = log_path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return
    for line in lines:
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except Exception:
            continue
        if not isinstance(entry, dict):
            continue
        timestamp = str(entry.get("timestamp") or "").strip()
        if not timestamp:
            continue
        bucket = totals.setdefault(_normalize_day(timestamp=timestamp), dict(_EMPTY_DAY_STATS))
        kind = entry.get("type")
        if kind == "llm_call":
            usage = entry.get("usage")
            if not isinstance(usage, dict):
                response = entry.get("response")
                usage = response.get("usage") if isinstance(response, dict) else {}
            usage = usage if isinstance(usage, dict) else {}
            bucket["llm_requests"] += 1
            bucket["prompt_tokens"] += _safe_int(usage.get("prompt_tokens"))
            bucket["completion_tokens"] += _safe_int(usage.get("completion_tokens"))
            bucket["total_tokens"] += _safe_int(usage.get("total_tokens"))
            bucket["cache_hit_tokens"] += _safe_int(usage.get("prompt_cache_hit_tokens"))
            bucket["cache_miss_tokens"] += _safe_int(usage.get("prompt_cache_miss_tokens"))
        elif kind == "tool_call":
            bucket["tool_calls"] += 1


def _collect_runtime_log_totals() -> dict[str, dict[str, int]] | None:
    from cyrene.platform.paths import DATA_DIR

    if not DATA_DIR.exists():
        return None
    totals: dict[str, dict[str, int]] = {}
    for log_path in sorted(DATA_DIR.glob("debug_*.jsonl")):
        _accumulate_runtime_log_file(log_path, totals)
    return totals


def _backfill_runtime_logs_sync(db: sqlite3.Connection) -> None:
    totals = _collect_runtime_log_totals()
    if totals is None:
        return
    if totals:
        db.executemany("INSERT OR IGNORE INTO daily_stats (day) VALUES (?)", [(d,) for d in totals])
        db.executemany(
            """
            UPDATE daily_stats
            SET llm_requests = llm_requests + ?, prompt_tokens = prompt_tokens + ?,
                completion_tokens = completion_tokens + ?, total_tokens = total_tokens + ?,
                cache_hit_tokens = cache_hit_tokens + ?, cache_miss_tokens = cache_miss_tokens + ?,
                tool_calls = tool_calls + ?
            WHERE day = ?
            """,
            [
                (
                    s["llm_requests"], s["prompt_tokens"], s["completion_tokens"],
                    s["total_tokens"], s["cache_hit_tokens"], s["cache_miss_tokens"],
                    s["tool_calls"], day,
                )
                for day, s in totals.items()
            ],
        )
    db.execute(
        "INSERT OR REPLACE INTO analytics_backfills (source, completed_at) VALUES (?, ?)",
        ("runtime_logs_v1", datetime.now(timezone.utc).isoformat()),
    )


async def _backfill_runtime_logs(db_path: str) -> None:
    def _run() -> None:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, write=True) as db:
            _backfill_runtime_logs_sync(db)
    await asyncio.to_thread(_run)


def _backfill_conversation_archives_sync(db: sqlite3.Connection) -> None:
    from cyrene.core.plugin import application_plugin_service

    memory_service = application_plugin_service("memory")
    if memory_service is None:
        return
    day_activity: dict[tuple[str, str], int] = {}
    day_entries: dict[str, int] = {}
    term_counts: dict[tuple[str, str], int] = {}
    for document in reversed(memory_service.list_archive_documents()):
        date_str = str(document.get("date") or "")
        for section in document.get("sections") or []:
            day = str(section.get("date") or date_str).strip()[:10]
            day_entries[day] = day_entries.get(day, 0) + 1
            stamp = str(section.get("timestamp") or "").strip()
            try:
                hour = int(stamp[:2])
            except Exception:
                hour = 0
            col = activity_column(hour)
            day_activity[(day, col)] = day_activity.get((day, col), 0) + 1
            for term in _extract_topic_terms(" ".join([
                str(section.get("user_body") or ""),
                str(section.get("assistant_body") or ""),
            ])):
                key = (day, term)
                term_counts[key] = term_counts.get(key, 0) + 1
    if day_entries:
        db.executemany("INSERT OR IGNORE INTO daily_stats (day) VALUES (?)", [(d,) for d in day_entries])
        db.executemany(
            "UPDATE daily_stats SET archive_entries = archive_entries + ? WHERE day = ?",
            [(count, day) for day, count in day_entries.items()],
        )
        for (day, col), count in day_activity.items():
            db.execute(f"UPDATE daily_stats SET {col} = {col} + ? WHERE day = ?", (count, day))
    if term_counts:
        db.executemany(
            """
            INSERT INTO daily_topic_terms (day, term, count) VALUES (?, ?, ?)
            ON CONFLICT(day, term) DO UPDATE SET count = count + excluded.count
            """,
            [(day, term, count) for (day, term), count in term_counts.items()],
        )
    db.execute(
        "INSERT OR REPLACE INTO analytics_backfills (source, completed_at) VALUES (?, ?)",
        ("conversation_archives_v1", datetime.now(timezone.utc).isoformat()),
    )


async def _backfill_conversation_archives(db_path: str) -> None:
    def _run() -> None:
        with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, write=True) as db:
            _backfill_conversation_archives_sync(db)
    await asyncio.to_thread(_run)


def _backfill_analytics_on_connection(db: sqlite3.Connection) -> None:
    completed = {str(row[0]) for row in db.execute("SELECT source FROM analytics_backfills").fetchall()}
    if "runtime_logs_v1" not in completed:
        _backfill_runtime_logs_sync(db)
    if "conversation_archives_v1" not in completed:
        _backfill_conversation_archives_sync(db)


def _backfill_analytics_sync(db_path: str) -> None:
    with pooled_connection(db_path, timeout=30.0, busy_timeout_ms=5000, write=True) as db:
        _backfill_analytics_on_connection(db)


async def backfill_analytics(db_path: str) -> None:
    await asyncio.to_thread(_backfill_analytics_sync, db_path)


class AnalyticsRepository:
    """Domain entry point for daily aggregates and compatibility backfills.

    The module-level functions remain for the historical database facade;
    application code can depend on this scoped repository without receiving a
    bag of unrelated scheduler or schema operations.
    """

    def __init__(self, db_path: str):
        self.db_path = db_path

    async def record_usage_batch(
        self,
        *,
        runtime_events: Sequence[tuple] = (),
        model_events: Sequence[tuple] = (),
        tool_events: Sequence[tuple] = (),
        permission_events: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        await record_usage_stats_batch(
            self.db_path,
            runtime_events=runtime_events,
            model_events=model_events,
            tool_events=tool_events,
            permission_events=permission_events,
        )

    async def daily_range(self, day_from: str, day_to: str) -> list[dict[str, Any]]:
        return await get_daily_stats_range(self.db_path, day_from, day_to)

    async def model_range(self, day_from: str, day_to: str) -> list[dict[str, Any]]:
        return await get_model_stats_range(self.db_path, day_from, day_to)

    async def topic_range(
        self,
        day_from: str,
        day_to: str,
        limit: int = 18,
    ) -> list[dict[str, Any]]:
        return await get_topic_counts_range(self.db_path, day_from, day_to, limit)

    async def tool_range(
        self,
        day_from: str,
        day_to: str,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        return await get_tool_counts_range(self.db_path, day_from, day_to, limit)

    async def run_backfills(self) -> None:
        await backfill_analytics(self.db_path)


# --- Task CRUD ---
