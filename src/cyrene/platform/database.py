"""Persistence facade for analytics and shared runtime database setup."""

from __future__ import annotations

import asyncio
from contextlib import closing
import sqlite3

from cyrene.platform.persistence.analytics import (
    _backfill_analytics_on_connection,
    activity_column,
    backfill_analytics,
    bump_activity_sync,
    count_stat_days,
    estimate_cost,
    extract_topic_terms,
    get_daily_stats_range,
    get_llm_cache_stats_by_phase,
    get_model_stats_range,
    get_runtime_trace,
    get_token_usage_stats,
    get_tool_counts_range,
    get_topic_counts_range,
    record_archive_exchange,
    record_llm_latency,
    record_llm_telemetry_batch,
    record_memory_touch_sync,
    record_permission_decision,
    record_runtime_trace_span,
    record_runtime_trace_spans,
    record_token_usage,
    record_tool_call,
    record_usage_stats_batch,
)
from cyrene.platform.persistence.schema import RUNTIME_SCHEMA
from cyrene.platform.persistence.sqlite_pool import (
    close_all_pooled_connections,
    pooled_connection,
)

__all__ = [
    "activity_column",
    "backfill_analytics",
    "bump_activity_sync",
    "close_all_pooled_connections",
    "count_stat_days",
    "estimate_cost",
    "extract_topic_terms",
    "get_daily_stats_range",
    "get_llm_cache_stats_by_phase",
    "get_model_stats_range",
    "get_runtime_trace",
    "get_execution_time_totals",
    "get_token_usage_stats",
    "get_tool_counts_range",
    "get_topic_counts_range",
    "init_db",
    "pooled_connection",
    "record_archive_exchange",
    "record_llm_latency",
    "record_llm_telemetry_batch",
    "record_memory_touch_sync",
    "record_permission_decision",
    "record_runtime_trace_span",
    "record_runtime_trace_spans",
    "record_token_usage",
    "record_tool_call",
    "record_usage_stats_batch",
]

# Historical diagnostic helper retained without importing a private repository
# member across the package boundary.
_estimate_cost = estimate_cost
# Historical diagnostic export.  New repository consumers should use the
# public ``activity_column`` name imported above.
_activity_column = activity_column


def _init_db_sync(db_path: str) -> None:
    with closing(sqlite3.connect(db_path, timeout=30)) as db, db:
        db.execute("PRAGMA busy_timeout = 5000")
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA synchronous = NORMAL")
        db.execute("PRAGMA temp_store = MEMORY")
        db.executescript(RUNTIME_SCHEMA)
        _backfill_analytics_on_connection(db)


async def init_db(db_path: str) -> None:
    """Initialize the runtime schema and run one-time analytics backfills."""
    await asyncio.to_thread(_init_db_sync, db_path)


async def get_execution_time_totals(db_path: str) -> dict:
    def _read_goal_totals() -> tuple[float, float, int]:
        with pooled_connection(str(db_path), timeout=30.0) as connection:
            row = connection.execute(
                "SELECT COALESCE(SUM(active_seconds), 0), "
                "COALESCE(MAX(active_seconds), 0), COUNT(*) FROM goal_runs"
            ).fetchone()
            return (row[0], row[1], row[2]) if row else (0.0, 0.0, 0)

    goal_total_s, goal_longest_s, goal_runs = await asyncio.to_thread(_read_goal_totals)

    goal_total_ms = int(round(float(goal_total_s or 0) * 1000))
    goal_longest_ms = int(round(float(goal_longest_s or 0) * 1000))
    schedule_total_ms = 0
    schedule_longest_ms = 0
    schedule_runs = 0
    from cyrene.core.plugin import application_plugin_service

    schedules = application_plugin_service("schedules")
    time_totals = getattr(schedules, "time_totals", None)
    if callable(time_totals):
        schedule_totals = await time_totals()
        schedule_total_ms = int(getattr(schedule_totals, "total_ms", 0) or 0)
        schedule_longest_ms = int(getattr(schedule_totals, "longest_ms", 0) or 0)
        schedule_runs = int(getattr(schedule_totals, "runs", 0) or 0)
    return {
        "total_ms": goal_total_ms + schedule_total_ms,
        "longest_ms": max(goal_longest_ms, schedule_longest_ms),
        "runs": int(goal_runs or 0) + schedule_runs,
    }
