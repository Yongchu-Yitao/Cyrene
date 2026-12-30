"""Read-only runtime observation & scoped event push API for application plugins.

Gives plugins a stable, sanitized facade (`context.runtime`) over live
conversation progress, pending user approvals, plans, goals, subagents,
projects, safe SSE event subscriptions, and pack-scoped ``plugin.<pack>.*``
push events—eliminating the need to inspect internal Workbench modules or
SQLite tables directly.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

_SAFE_EVENT_TYPES = frozenset({
    "notification",
    "notification_changed",
    "notification_toast",
    "plugin_registry_changed",
    "plugin_topbar_island_update",
    "settings_changed",
    "workspace_changes",
    "workbench_chat_changed",
    "plan",
    "plan_progress",
    "phase_transition",
    "subagent_update",
})
_TOPIC_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def _now_ms() -> int:
    return int(time.time() * 1000)


def _iso_to_ms(value: Any) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return None


def _is_safe_event_type(event_type: str) -> bool:
    name = str(event_type or "").strip()
    return name in _SAFE_EVENT_TYPES or name.startswith("plugin.")


def _sanitize_pending_question(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    qid = str(raw.get("id") or raw.get("questionId") or "").strip()
    if not qid:
        return None
    kind = str(raw.get("kind") or raw.get("type") or "question").strip()
    return {
        "id": qid,
        "kind": kind,
        "title": str(raw.get("title") or raw.get("question") or raw.get("prompt") or "")[:200],
        "tool_name": str(raw.get("toolName") or raw.get("tool_name") or raw.get("tool") or ""),
        "reason": str(raw.get("reason") or raw.get("summary") or raw.get("detail") or "")[:300],
        "created_at": str(raw.get("createdAt") or raw.get("created_at") or ""),
    }


def _normalize_plan(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    raw_steps = raw.get("steps") or raw.get("items") or ()
    if not isinstance(raw_steps, Sequence) or isinstance(raw_steps, (str, bytes)):
        return None
    steps: list[dict[str, str]] = []
    done = 0
    for item in raw_steps[:50]:
        if not isinstance(item, Mapping):
            continue
        status = str(item.get("status") or "pending").strip().lower()
        if status in {"completed", "done"}:
            done += 1
        steps.append({
            "content": str(item.get("content") or item.get("title") or item.get("label") or "")[:200],
            "status": status,
        })
    if not steps:
        return None
    return {
        "title": str(raw.get("title") or raw.get("goal") or "")[:160],
        "steps": steps,
        "done": done,
        "total": len(steps),
    }


def _tool_target_hint(args: Any) -> str:
    if not isinstance(args, Mapping):
        return ""
    for key in ("path", "file_path", "command", "query", "url", "name", "id"):
        val = args.get(key)
        if val:
            return str(val).replace("\n", " ")[:120]
    return ""


def _apply_run_event(state: dict[str, Any], ev: Mapping[str, Any], running: bool) -> None:
    etype = str(ev.get("type") or "").strip()
    if etype in {"reasoning_start", "reasoning_delta", "thinking"}:
        state["phase"] = "thinking"
        return
    if etype in {"reply_start", "reply_delta", "delta"}:
        state["phase"] = "streaming"
        return
    # ChatRun keeps the Workbench envelope intact. Older producers emit flat fields.
    payload = ev.get("payload")
    data = {**ev, **payload} if payload and isinstance(payload, Mapping) else ev
    if etype == "tool.started":
        state["phase"] = "tool"
        state["tool_count"] += 1
        state["step"] += 1
        state["current_tool"] = {
            "name": str(data.get("name") or data.get("toolName") or data.get("tool") or ""),
            "target": _tool_target_hint(data.get("args") or data.get("arguments") or data.get("input")),
        }
        return
    if etype == "tool.completed":
        if data.get("failed") or data.get("error") or data.get("status") in ("failed", "error"):
            state["error_count"] += 1
        state["current_tool"] = None
        if running:
            state["phase"] = "thinking"
        return
    if etype in {"plan", "plan_progress"}:
        parsed = _normalize_plan(data.get("plan") or data)
        if parsed is not None or etype == "plan":
            state["plan"] = parsed
        return
    _apply_run_meta_event(state, etype, data, running)


def _apply_run_meta_event(state: dict[str, Any], etype: str, ev: Mapping[str, Any], running: bool) -> None:
    if etype == "subagent_update":
        sid = str(ev.get("subagentId") or ev.get("id") or "").strip()
        if sid:
            state["subagents"][sid] = {
                "id": sid,
                "role": str(ev.get("role") or ev.get("name") or sid)[:80],
                "status": str(ev.get("status") or "running"),
                "task": str(ev.get("task") or ev.get("summary") or "")[:160],
            }
    elif etype == "awaiting_user":
        state["phase"] = "awaiting_user"
        pending = ev.get("pendingQuestion") or ev.get("pending_question") or ev.get("question") or ev
        state["pending_q"] = _sanitize_pending_question(pending) or state["pending_q"]
    elif etype in {"error", "failed"}:
        state["error_count"] += 1
        state["phase"] = "error"
        state["current_tool"] = None
    elif etype in {"saved", "interrupted", "done"} and not running:
        state["phase"] = "error" if etype == "interrupted" and state["error_count"] else "done"
        state["current_tool"] = None


def _fold_run_events(run: Any) -> dict[str, Any]:
    """Fold a live ChatRun's replay buffer into clean phase/tool/plan/subagent metrics."""
    events = list(getattr(run, "events", ()) or ())
    done_ev = getattr(run, "done", None)
    running = not bool(done_ev.is_set()) if done_ev is not None else False
    started_ms = _iso_to_ms(getattr(run, "created_at", ""))
    state: dict[str, Any] = {
        "phase": "queued" if running else "done",
        "step": 0,
        "tool_count": 0,
        "error_count": 0,
        "current_tool": None,
        "subagents": {},
        "plan": _normalize_plan(getattr(run, "latest_plan", None)),
        "pending_q": None,
    }
    for ev in events:
        if isinstance(ev, Mapping):
            _apply_run_event(state, ev, running)
    return {
        "running": running,
        "phase": state["phase"],
        "step": state["step"],
        "tool_count": state["tool_count"],
        "error_count": state["error_count"],
        "current_tool": state["current_tool"],
        "plan": state["plan"],
        "subagents": list(state["subagents"].values()),
        "pending_question": state["pending_q"],
        "elapsed_ms": max(0, _now_ms() - started_ms) if started_ms is not None else None,
    }


def _count(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return 0


def _normalize_goal(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    objective = str(raw.get("objective") or raw.get("title") or "").strip()
    if not objective:
        return None
    return {
        "objective": objective[:200],
        "status": str(raw.get("status") or ""),
        "phase": str(raw.get("phase") or ""),
        "round": _count(raw.get("attempt") or raw.get("round")),
        "max_rounds": _count(raw.get("maxRounds") or raw.get("max_rounds")),
    }


def _resolve_session_phase(folded: dict[str, Any] | None, pending: Any, running: bool) -> str:
    if pending is not None:
        return "awaiting_user"
    if folded is not None:
        return str(folded["phase"])
    return "thinking" if running else "idle"


def _build_session_entry(summary: Mapping[str, Any], live_run: Any | None) -> dict[str, Any]:
    chat_id = str(summary.get("id") or "")
    status = str(summary.get("status") or "idle")
    folded = _fold_run_events(live_run) if live_run is not None else None
    f = folded or {}
    running = bool(f["running"]) if folded is not None else (status == "running")
    pending = _sanitize_pending_question(summary.get("pendingQuestion")) or f.get("pending_question")
    projection = summary.get("_messageProjection") or {}
    base_turns = _count(
        summary.get("completedTurnCount", projection.get("completedTurnCount", summary.get("turnCount")))
    )
    return {
        "id": chat_id,
        "project_id": str(summary.get("projectId") or ""),
        "title": str(summary.get("title") or "")[:160],
        "kind": str(summary.get("kind") or "chat"),
        "status": status,
        "running": running,
        "phase": _resolve_session_phase(folded, pending, running),
        "turn": base_turns + (1 if running else 0),
        "step": int(f.get("step") or 0),
        "tool_count": int(f.get("tool_count") or 0),
        "error_count": int(f.get("error_count") or 0),
        "elapsed_ms": f.get("elapsed_ms"),
        "current_tool": f.get("current_tool"),
        "plan": f.get("plan"),
        "goal": _normalize_goal(summary.get("activeGoal")),
        "subagents": f.get("subagents") or [],
        "pending_question": pending,
        "updated_at": str(summary.get("updatedAt") or ""),
    }


def _read_raw_summaries(repo: Any) -> list[Mapping[str, Any]]:
    if repo is None or not callable(getattr(repo, "read_summaries", None)):
        return []
    try:
        payload = repo.read_summaries()
        chats = payload.get("chats") if isinstance(payload, Mapping) else None
        return [c for c in chats if isinstance(c, Mapping)] if isinstance(chats, list) else []
    except Exception:
        logger.debug("PluginRuntimeObserver failed reading chat summaries", exc_info=True)
        return []


def _include_session(entry: Mapping[str, Any], active_only: bool) -> bool:
    return (not active_only) or bool(entry["running"]) or entry["pending_question"] is not None


def _session_counts(entries: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "live": sum(1 for item in entries if _include_session(item, active_only=True)),
        "running": sum(1 for item in entries if item["running"]),
        "awaiting_user": sum(1 for item in entries if item["pending_question"] is not None),
        "total_sessions": len(entries),
    }


def _session_page(entries: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    return entries[:max(1, min(int(limit or 20), 100))]


def _collect_sessions_sync(
    host: Any,
    *,
    project_id: str = "",
    active_only: bool = False,
) -> list[dict[str, Any]]:
    port = host.service("workbench_chat") if host is not None else None
    if port is None:
        return []
    repo = getattr(getattr(port, "service", None), "repository", None)
    live_runs = dict(getattr(getattr(port, "run_manager", None), "runs", {}) or {})
    proj = str(project_id or "").strip()
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for summary in _read_raw_summaries(repo):
        cid = str(summary.get("id") or "")
        if not cid or (proj and str(summary.get("projectId") or "") != proj):
            continue
        seen.add(cid)
        entry = _build_session_entry(summary, live_runs.get(cid))
        if _include_session(entry, active_only):
            entries.append(entry)
    for cid, run in live_runs.items():
        if cid not in seen and not proj:
            entry = _build_session_entry({"id": cid, "title": cid, "status": "running"}, run)
            if _include_session(entry, active_only):
                entries.append(entry)
    entries.sort(
        key=lambda item: (1 if item["pending_question"] else 0, 1 if item["running"] else 0, str(item.get("updated_at") or "")),
        reverse=True,
    )
    return entries


def _list_projects_sync(host: Any) -> list[dict[str, Any]]:
    port = host.service("workbench_projects") if host is not None else None
    if port is not None:
        store = port.projects.repository.read_store_lightweight()
    else:
        # Standalone hosts have no project port. Avoid initializing an empty
        # projects document or reading a different host's global store.
        from cyrene.workbench.persistence.store import has_document_data, read_document_readonly

        db_path = str(getattr(host, "db_path", "") or "")
        if not db_path or not has_document_data(db_path, "projects"):
            return []
        store = read_document_readonly(db_path, "projects", dict)
    items = store.get("projects") or []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        out.append({
            "id": str(item.get("id") or ""),
            "name": str(item.get("name") or "")[:120],
            "description": str(item.get("description") or "")[:240],
            "icon": str(item.get("icon") or ""),
            "color": str(item.get("color") or ""),
            "updated_at": str(item.get("updatedAt") or item.get("updated_at") or ""),
        })
    return out


class RuntimeEventRegistry:
    """Tracks plugin-owned event subscriptions so packs clean up cleanly on stop/reload."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[str, set[asyncio.Task[Any]]] = {}

    def register_task(self, pack_id: str, task: asyncio.Task[Any]) -> None:
        with self._lock:
            self._tasks.setdefault(pack_id, set()).add(task)

        def _discard(_fut: Any) -> None:
            with self._lock:
                bucket = self._tasks.get(pack_id)
                if bucket is not None:
                    bucket.discard(task)
                    if not bucket:
                        self._tasks.pop(pack_id, None)

        task.add_done_callback(_discard)

    def clear_pack(self, pack_id: str) -> None:
        with self._lock:
            tasks = list(self._tasks.pop(pack_id, ()))
        if not tasks:
            return
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        for task in tasks:
            loop = task.get_loop()
            if loop is current:
                task.cancel()
            elif not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(task.cancel)
                except RuntimeError:
                    # The owning loop may have closed after the check.
                    if not loop.is_closed():
                        raise


_EVENT_REGISTRY = RuntimeEventRegistry()


def get_runtime_event_registry() -> RuntimeEventRegistry:
    return _EVENT_REGISTRY


class PluginRuntimeObserver:
    """Pack-scoped read-only runtime observer exposed as ``context.runtime``."""

    def __init__(self, pack_id: str, host: Any) -> None:
        self.pack_id = str(pack_id or "").strip()
        self._host = host

    def list_sessions(
        self,
        *,
        limit: int = 20,
        project_id: str = "",
        active_only: bool = False,
    ) -> list[dict[str, Any]]:
        """Return sanitized session progress snapshots (running & recent)."""
        entries = _collect_sessions_sync(self._host, project_id=project_id, active_only=active_only)
        return _session_page(entries, limit)

    def get_session(self, chat_id: str) -> dict[str, Any] | None:
        """Return one sanitized session snapshot by *chat_id*, or ``None``."""
        target = str(chat_id or "").strip()
        if not target:
            return None
        port = self._host.service("workbench_chat") if self._host is not None else None
        repo = getattr(getattr(port, "service", None), "repository", None)
        run = getattr(getattr(port, "run_manager", None), "runs", {}).get(target)
        if callable(getattr(repo, "get_metadata", None)):
            summary = repo.get_metadata(target)
        else:
            summary = next((s for s in _read_raw_summaries(repo) if s.get("id") == target), None)
        if summary is None:
            if run is None:
                return None
            summary = {"id": target, "title": target, "status": "running"}
        return _build_session_entry(summary, run)

    def get_active_snapshot(
        self,
        *,
        limit: int = 10,
        project_id: str = "",
        include_idle: bool = True,
    ) -> dict[str, Any]:
        """Count all matching sessions and return up to limit sessions and their approvals."""
        sessions = _collect_sessions_sync(
            self._host,
            project_id=project_id,
            active_only=not include_idle,
        )
        counts = _session_counts(sessions)
        page = _session_page(sessions, limit)
        approvals = [
            {
                "id": item["pending_question"]["id"],
                "session_id": item["id"],
                "session_title": item["title"],
                "project_id": item["project_id"],
                "kind": item["pending_question"]["kind"],
                "tool_name": item["pending_question"]["tool_name"],
                "title": item["pending_question"]["title"],
                "reason": item["pending_question"]["reason"],
                "created_at": item["pending_question"]["created_at"],
            }
            for item in page
            if item["pending_question"] is not None
        ]
        return {
            "ok": True,
            "now_ms": _now_ms(),
            "counts": counts,
            "approvals": approvals,
            "sessions": page,
        }

    def list_projects(self) -> list[dict[str, Any]]:
        """Return sanitized Workbench project summaries."""
        return _list_projects_sync(self._host)

    def get_workbench_summary(self) -> dict[str, Any]:
        """Return lightweight counts of projects, active sessions, and approvals."""
        counts = _session_counts(_collect_sessions_sync(self._host))
        return {
            "now_ms": _now_ms(),
            "project_count": len(self.list_projects()),
            "running_sessions": counts["running"],
            "awaiting_approvals": counts["awaiting_user"],
            "total_sessions": counts["total_sessions"],
        }

    def recent_events(
        self,
        *,
        limit: int = 50,
        event_types: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Return sanitized recent safe runtime events."""
        from cyrene.observability import debug as cy_debug

        allowed = {str(t).strip() for t in event_types} if event_types else None
        raw = cy_debug.get_recent_events(limit=max(1, min(int(limit or 50), 200)))
        result: list[dict[str, Any]] = []
        for ev in raw:
            if not isinstance(ev, Mapping):
                continue
            etype = str(ev.get("type") or "")
            if not _is_safe_event_type(etype):
                continue
            if allowed is not None and etype not in allowed:
                continue
            result.append(dict(ev))
        return result

    def subscribe_events(
        self,
        callback: Callable[[dict[str, Any]], Any],
        *,
        event_types: Sequence[str] | None = None,
    ) -> Callable[[], None]:
        """Subscribe to live safe runtime SSE events; auto-cleans on pack stop/reload.

        Must be called inside an active event loop (e.g. an ``on_startup`` handler).
        Returns an ``unsubscribe()`` callable.
        """
        if not callable(callback):
            raise TypeError("event callback must be callable")
        allowed = frozenset(str(t).strip() for t in event_types) if event_types else None
        loop = asyncio.get_running_loop()

        async def _pump() -> None:
            from cyrene.observability import debug as cy_debug

            async for ev in cy_debug.subscribe():
                if not isinstance(ev, Mapping):
                    continue
                etype = str(ev.get("type") or "")
                if not _is_safe_event_type(etype):
                    continue
                if allowed is not None and etype not in allowed:
                    continue
                try:
                    res = callback(dict(ev))
                    if inspect.isawaitable(res):
                        await res
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.warning(
                        "Plugin %s runtime event callback failed for %s",
                        self.pack_id,
                        etype,
                        exc_info=True,
                    )

        task = loop.create_task(_pump())
        _EVENT_REGISTRY.register_task(self.pack_id, task)

        def unsubscribe() -> None:
            if not task.done():
                task.cancel()

        return unsubscribe

    def publish_plugin_event(
        self,
        topic: str,
        payload: Mapping[str, Any] | None = None,
    ) -> bool:
        """Push a scoped ``plugin.<pack_id>.<topic>`` SSE event to UI views and slots."""
        clean_topic = str(topic or "").strip()
        if not _TOPIC_SEGMENT.fullmatch(clean_topic):
            raise ValueError(f"invalid plugin event topic: {topic!r}")
        if not self.pack_id:
            raise ValueError("pack_id is required to publish plugin events")
        from cyrene.observability import debug as cy_debug

        event_type = f"plugin.{self.pack_id}.{clean_topic}"
        event = {
            "type": event_type,
            "pack_id": self.pack_id,
            "topic": clean_topic,
            "payload": dict(payload) if isinstance(payload, Mapping) else {},
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        return cy_debug.publish_event_sync(event)


__all__ = [
    "PluginRuntimeObserver",
    "RuntimeEventRegistry",
    "get_runtime_event_registry",
]
