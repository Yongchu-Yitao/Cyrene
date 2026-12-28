"""GenerationFence, floor-gap DeliverArbiter, and HoldController for cyrene_duplex."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from cyrene.localization import localized

from .models import DeliveryItem, FloorState, TaskLedgerEntry
from .store import DuplexStore

PRIORITY_PERMISSION_OR_CLARIFICATION = 0
PRIORITY_TASK_FAILED = 1
PRIORITY_TASK_COMPLETED = 2
PRIORITY_MILESTONE = 3


def priority_for_task_event(event: Mapping[str, Any]) -> int:
    status = str(event.get("status") or event.get("type") or "").strip().lower()
    if status == "awaiting_user" or event.get("pending_question"):
        return PRIORITY_PERMISSION_OR_CLARIFICATION
    if status in {"failed", "blocked"}:
        return PRIORITY_TASK_FAILED
    if status in {"completed", "cancelled"}:
        return PRIORITY_TASK_COMPLETED
    return PRIORITY_MILESTONE


@dataclass(frozen=True, slots=True)
class DeliveryBatch:
    """One coalesced set of valid background deliveries ready for floor-gap presentation."""

    session_id: str
    items: tuple[DeliveryItem, ...]
    highest_priority: int
    summary_text: str

    @property
    def event_ids(self) -> list[str]:
        return [item.event_id for item in self.items]

    @property
    def task_ids(self) -> list[str]:
        return list(dict.fromkeys(item.task_id for item in self.items))


class GenerationFence:
    """Prevent superseded or stale background task notifications from reaching the user."""

    @staticmethod
    def evaluate(
        store: DuplexStore,
        task_id: str,
        *,
        event_task_generation: int | None = None,
        event_run_id: str = "",
        event_status: str = "",
    ) -> tuple[bool, str, TaskLedgerEntry | None]:
        entry = store.get_task(task_id)
        if entry is None:
            return True, "untracked_task", None
        if entry.status == "superseded":
            return False, f"task_superseded:{entry.superseded_reason or 'user_pivot'}", entry
        if event_task_generation is not None and int(event_task_generation) < entry.task_generation:
            return False, f"stale_task_generation:{event_task_generation}<{entry.task_generation}", entry
        if (
            entry.status == "cancelling"
            and event_status in {"completed", "failed", "awaiting_user"}
        ):
            return False, "task_cancelling_late_event", entry
        if (
            entry.latest_run_id
            and event_run_id
            and entry.latest_run_id != event_run_id
            and entry.status in {"superseded", "cancelling"}
        ):
            return False, "stale_run_id", entry
        return True, "ok", entry


class DeliverArbiter:
    """Coalesce valid background notifications and release them only on safe floor gaps."""

    def __init__(
        self,
        store: DuplexStore,
        *,
        text_quiet_gap_ms: int = 200,
        voice_quiet_gap_ms: int = 400,
        coalesce_window_ms: int = 1200,
    ) -> None:
        self.store = store
        self.text_quiet_gap_ms = max(0, int(text_quiet_gap_ms))
        self.voice_quiet_gap_ms = max(0, int(voice_quiet_gap_ms))
        self.coalesce_window_ms = max(0, int(coalesce_window_ms))
        self._first_pending_at_ms: dict[str, int] = {}

    def accept_task_event(
        self,
        *,
        session_id: str,
        task_id: str,
        event_id: str,
        event: Mapping[str, Any],
        now_ms: int,
        event_task_generation: int | None = None,
    ) -> tuple[str, DeliveryItem]:
        """Apply GenerationFence and persist either as pending or discarded_stale."""
        status = str(event.get("status") or event.get("type") or "").strip().lower()
        run_id = str(event.get("run_id") or "")
        allowed, reason, entry = GenerationFence.evaluate(
            self.store,
            task_id,
            event_task_generation=event_task_generation,
            event_run_id=run_id,
            event_status=status,
        )
        effective_gen = (
            int(event_task_generation)
            if event_task_generation is not None
            else (entry.task_generation if entry is not None else 1)
        )
        priority = priority_for_task_event(event)
        payload = {**dict(event), "fence_reason": reason}
        if not allowed:
            _, item = self.store.enqueue_delivery(
                event_id=event_id,
                session_id=session_id,
                task_id=task_id,
                task_generation=effective_gen,
                priority=priority,
                payload=payload,
                state="discarded_stale",
            )
            return "discarded_stale", item

        # Mirror non-stale terminal or waiting status into TaskLedger.
        mapped_status = (
            "waiting_permission"
            if status == "awaiting_user"
            and isinstance(event.get("pending_question"), Mapping)
            and str(event["pending_question"].get("kind") or "clarification") != "clarification"
            else "waiting_clarification"
            if status == "awaiting_user"
            else status or "running"
        )
        self.store.upsert_task(
            task_id=task_id,
            owner_session_id=session_id,
            origin_context_id=str(event.get("origin_context_id") or ""),
            title=str(event.get("title") or ""),
            status=mapped_status,
            latest_run_id=run_id,
            last_milestone=str(event.get("milestone") or status),
        )
        inserted, item = self.store.enqueue_delivery(
            event_id=event_id,
            session_id=session_id,
            task_id=task_id,
            task_generation=effective_gen,
            priority=priority,
            payload=payload,
            state="pending",
        )
        if inserted and session_id not in self._first_pending_at_ms:
            self._first_pending_at_ms[session_id] = int(now_ms)
        return "queued", item

    def next_release_time_ms(
        self,
        session_id: str,
        *,
        idle_since_ms: int,
        voice_mode: bool = False,
    ) -> int | None:
        pending = self.store.pending_deliveries(session_id)
        if not pending:
            self._first_pending_at_ms.pop(session_id, None)
            return None
        quiet_gap = self.voice_quiet_gap_ms if voice_mode else self.text_quiet_gap_ms
        quiet_ready = int(idle_since_ms) + quiet_gap
        # Priority 0 (permission/clarification) bypasses coalesce batch wait once floor is quiet.
        if pending[0].priority == PRIORITY_PERMISSION_OR_CLARIFICATION:
            return quiet_ready
        first_seen = self._first_pending_at_ms.get(session_id, idle_since_ms)
        coalesce_ready = first_seen + self.coalesce_window_ms
        return max(quiet_ready, coalesce_ready)

    def collect_ready_batch(
        self,
        session_id: str,
        *,
        floor_state: FloorState,
        input_active: bool,
        idle_since_ms: int,
        now_ms: int,
        voice_mode: bool = False,
        force_flush: bool = False,
    ) -> DeliveryBatch | None:
        """Return a coalesced batch if the floor is safely idle and window elapsed."""
        if floor_state != "idle" or input_active:
            return None
        pending = self.store.pending_deliveries(session_id)
        if not pending:
            self._first_pending_at_ms.pop(session_id, None)
            return None

        # Re-verify every queued item against GenerationFence before release.
        valid: list[DeliveryItem] = []
        stale_ids: list[str] = []
        for item in pending:
            allowed, _reason, _entry = GenerationFence.evaluate(
                self.store,
                item.task_id,
                event_task_generation=item.task_generation,
                event_run_id=str(item.payload.get("run_id") or ""),
                event_status=str(item.payload.get("status") or ""),
            )
            if allowed:
                valid.append(item)
            else:
                stale_ids.append(item.event_id)
        if stale_ids:
            self.store.mark_deliveries_state(stale_ids, "discarded_stale")
        if not valid:
            self._first_pending_at_ms.pop(session_id, None)
            return None

        if not force_flush:
            release_at = self.next_release_time_ms(
                session_id,
                idle_since_ms=idle_since_ms,
                voice_mode=voice_mode,
            )
            if release_at is not None and int(now_ms) < release_at:
                return None

        self._first_pending_at_ms.pop(session_id, None)
        self.store.mark_deliveries_state([item.event_id for item in valid], "delivered")
        summary = _summarize_delivery_batch(valid)
        return DeliveryBatch(
            session_id=session_id,
            items=tuple(valid),
            highest_priority=min(item.priority for item in valid),
            summary_text=summary,
        )


def _summarize_delivery_batch(items: list[DeliveryItem]) -> str:
    if len(items) == 1:
        item = items[0]
        title = str(item.payload.get("title") or item.task_id)
        status = str(item.payload.get("status") or "updated")
        return localized(
            "Background task \"{title}\" status update: {status}",
            "后台任务「{title}」状态更新：{status}",
            title=title,
            status=status,
        )
    titles = [str(item.payload.get("title") or item.task_id) for item in items]
    return localized(
        "{count} background tasks have updates: {titles}",
        "共 {count} 项后台任务有新进展：{titles}",
        count=len(items),
        titles=", ".join(titles[:4]),
    )


class HoldController:
    """Paced hold-time progress controller for long-running background work."""

    def __init__(
        self,
        *,
        text_hint_after_ms: int = 25_000,
        voice_schedule_ms: tuple[int, ...] = (8_000, 28_000),
    ) -> None:
        self.text_hint_after_ms = max(1_000, int(text_hint_after_ms))
        self.voice_schedule_ms = voice_schedule_ms
        self._emitted_counts: dict[str, int] = {}
        self._last_emitted_ms: dict[str, int] = {}

    def reset_task(self, task_id: str) -> None:
        self._emitted_counts.pop(task_id, None)
        self._last_emitted_ms.pop(task_id, None)

    def should_emit_hold_update(
        self,
        task: TaskLedgerEntry,
        *,
        started_at_ms: int,
        now_ms: int,
        floor_state: FloorState,
        voice_mode: bool = False,
    ) -> str | None:
        if floor_state != "idle" or task.status not in {"accepted", "running", "holding"}:
            return None
        elapsed = int(now_ms) - int(started_at_ms)
        count = self._emitted_counts.get(task.task_id, 0)
        if voice_mode:
            if count >= len(self.voice_schedule_ms):
                return None
            if elapsed < self.voice_schedule_ms[count]:
                return None
            self._emitted_counts[task.task_id] = count + 1
            self._last_emitted_ms[task.task_id] = int(now_ms)
            title = task.title or localized("Background task", "后台任务")
            return localized(
                "\"{title}\" is still running; I will update you as soon as it finishes.",
                "「{title}」仍在处理中，完成后第一时间告诉你。",
                title=title,
            )
        if count >= 1 or elapsed < self.text_hint_after_ms:
            return None
        self._emitted_counts[task.task_id] = 1
        self._last_emitted_ms[task.task_id] = int(now_ms)
        title = task.title or localized("Background task", "后台任务")
        return localized(
            "\"{title}\" is still running in the background…",
            "「{title}」仍在后台执行中…",
            title=title,
        )
