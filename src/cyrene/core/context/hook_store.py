"""Hook bindings and ordered delivery queue stored inside one tree database."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from ..observability import log_operation
from ..hook.hook import Hook, HookEvent
from ..hook.storage import QueuedHookEvent, decode_event_payload, encode_event_payload
from .schema import transaction

logger = logging.getLogger(__name__)
_UNSET = object()
_CORE_CONTEXT_MOUNT_PLUGIN_ID = "cyrene.core.session.context_mount"
_CORE_TRANSITION_PLUGIN_ID = "cyrene.core.session.transition"
_PROBE_TIME = datetime(1970, 1, 1, tzinfo=timezone.utc)


class _ContextChangeProbe:
    __slots__ = ("action",)

    def __init__(self, action: str) -> None:
        self.action = action


def _context_change_prefilter_event(
    action: str,
    is_root: bool,
    node_value: Any,
    event: HookEvent | None,
) -> HookEvent:
    runtime = {"node_value": node_value}
    if event is None:
        return HookEvent(
            "ContextChange",
            "",
            _PROBE_TIME,
            payload=_ContextChangeProbe(action),
            is_root=is_root,
            runtime=runtime,
        )
    if event.runtime is not None:
        return event
    return HookEvent(
        event.name,
        event.tree_id,
        event.time,
        payload=event.payload,
        node_id=event.node_id,
        is_root=event.is_root,
        runtime=runtime,
    )


class TreeHookStore:
    """Persist Hooks using the owning ContextTreeStore connection and lock."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        lock: threading.RLock,
        *,
        plugin_active: Callable[[str, HookEvent], bool] | None = None,
    ) -> None:
        self._connection = connection
        self._lock = lock
        self._plugin_active = plugin_active
        self._cache_version: int | None = None
        self._enabled_any: frozenset[str] | None = None
        self._enabled_non_root: frozenset[str] | None = None
        self._bindings_by_event: dict[str, tuple[tuple[str, bool, str], ...]] = {}
        self._context_change_bindings: tuple[tuple[str, bool, str], ...] = ()
        self._context_used_node_tokens: bool = False
        self._known_empty_version: int | None = None

    def _invalidate_binding_cache_locked(self) -> None:
        self._cache_version = None
        self._enabled_any = None
        self._enabled_non_root = None
        self._bindings_by_event = {}
        self._context_change_bindings = ()

    def _ensure_binding_cache_locked(self, data_version: int | None = None) -> None:
        version = (
            data_version
            if data_version is not None
            else int(self._connection.execute("PRAGMA data_version").fetchone()[0])
        )
        if self._cache_version == version and self._enabled_any is not None:
            return
        rows = self._connection.execute(
            "SELECT hook_id, event, plugin_id, root_only, config_json "
            "FROM hook_bindings WHERE enabled = 1 ORDER BY created_at, hook_id"
        ).fetchall()
        enabled_any: set[str] = set()
        enabled_non_root: set[str] = set()
        by_event: dict[str, list[tuple[str, bool, str]]] = {}
        context_change_bindings: list[tuple[str, bool, str]] = []
        need_node_tokens = False
        for row in rows:
            event_name = str(row["event"])
            is_root_only = bool(row["root_only"])
            binding = (str(row["hook_id"]), is_root_only, str(row["plugin_id"]))
            enabled_any.add(event_name)
            if not is_root_only:
                enabled_non_root.add(event_name)
            by_event.setdefault(event_name, []).append(binding)
            if event_name == "ContextChange":
                context_change_bindings.append(binding)
            elif event_name == "ContextUsed" and not need_node_tokens:
                try:
                    config = json.loads(str(row["config_json"] or "{}"))
                except (TypeError, ValueError, json.JSONDecodeError):
                    need_node_tokens = True
                else:
                    if not isinstance(config, dict) or config.get("include_node_tokens") is not False:
                        need_node_tokens = True
        self._enabled_any = frozenset(enabled_any)
        self._enabled_non_root = frozenset(enabled_non_root)
        self._bindings_by_event = {k: tuple(v) for k, v in by_event.items()}
        self._context_change_bindings = tuple(context_change_bindings)
        self._context_used_node_tokens = need_node_tokens
        self._cache_version = version

    def _matching_context_change_hook_ids_locked(
        self,
        *,
        action: str,
        is_root: bool,
        node_value: Any,
        data_version: int | None = None,
        event: HookEvent | None = None,
    ) -> tuple[str, ...]:
        self._ensure_binding_cache_locked(data_version)
        bindings = self._context_change_bindings
        if not bindings:
            return ()
        is_mutating = action == "mount" or action == "update"
        mapping_value = node_value if isinstance(node_value, Mapping) else None
        prefilter_event: HookEvent | None = None
        matched: list[str] = []
        for hook_id, root_only, plugin_id in bindings:
            if root_only and not is_root:
                continue
            if plugin_id == _CORE_CONTEXT_MOUNT_PLUGIN_ID:
                if (
                    not is_mutating
                    or is_root
                    or mapping_value is None
                    or mapping_value.get("role") != "user"
                    or mapping_value.get("trigger_model") is not False
                ):
                    continue
            elif plugin_id == _CORE_TRANSITION_PLUGIN_ID:
                if (
                    not is_mutating
                    or is_root
                    or mapping_value is None
                    or mapping_value.get("trigger_model") is not True
                ):
                    continue
            elif self._plugin_active is not None:
                if prefilter_event is None:
                    prefilter_event = _context_change_prefilter_event(
                        action, is_root, node_value, event
                    )
                if not self._plugin_active(plugin_id, prefilter_event):
                    continue
            matched.append(hook_id)
        return tuple(matched)

    def has_matching_context_change_hook(
        self,
        *,
        action: str,
        is_root: bool,
        node_value: Any,
        data_version: int | None = None,
    ) -> bool:
        with self._lock:
            return bool(
                self._matching_context_change_hook_ids_locked(
                    action=action,
                    is_root=is_root,
                    node_value=node_value,
                    data_version=data_version,
                )
            )

    @staticmethod
    def _hook_from_row(row: sqlite3.Row) -> Hook:
        return Hook(
            id=str(row["hook_id"]),
            event=str(row["event"]),
            plugin_id=str(row["plugin_id"]),
            root_only=bool(row["root_only"]),
            matcher=str(row["matcher"]) if row["matcher"] is not None else None,
            failure_policy=str(row["failure_policy"]),  # type: ignore[arg-type]
            config=json.loads(str(row["config_json"])),
            enabled=bool(row["enabled"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
        )

    def list_hooks(self) -> tuple[Hook, ...]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT hook_id, event, plugin_id, root_only, matcher,
                       failure_policy, config_json, enabled, created_at
                FROM hook_bindings
                ORDER BY created_at, hook_id
                """
            ).fetchall()
        hooks = tuple(self._hook_from_row(row) for row in rows)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "hook.store",
                "list_bindings",
                phase="completed",
                count=len(hooks),
                hooks=[
                    {"hook_id": hook.id, "event": hook.event, "plugin_id": hook.plugin_id}
                    for hook in hooks
                ],
            )
        return hooks

    def has_enabled_hook(
        self,
        event: str,
        *,
        is_root: bool = True,
        data_version: int | None = None,
        payload: Any = None,
    ) -> bool:
        """Return whether calculating and queuing an event can reach a Hook."""

        name = str(event)
        with self._lock:
            self._ensure_binding_cache_locked(data_version)
            if is_root:
                enabled = name in self._enabled_any  # type: ignore[operator]
            else:
                enabled = name in self._enabled_non_root  # type: ignore[operator]
            if not enabled:
                return False
            if self._plugin_active is None:
                return True
            bindings = self._bindings_by_event.get(name, ())
            probe = HookEvent(name, "", _PROBE_TIME, payload=payload, is_root=is_root)
            return any(
                (not root_only or is_root) and self._plugin_active(plugin_id, probe)
                for _hook_id, root_only, plugin_id in bindings
            )

    def context_used_node_tokens_required(
        self,
        *,
        data_version: int | None = None,
    ) -> bool:
        """Keep detailed per-node usage only for Hooks that request it."""

        with self._lock:
            self._ensure_binding_cache_locked(data_version)
            return self._context_used_node_tokens

    def recover(self) -> None:
        """Release deliveries left claimed by a previous process."""

        with self._lock:
            if (
                self._connection.execute(
                    "SELECT 1 FROM hook_queue WHERE status = 'running' LIMIT 1"
                ).fetchone()
                is None
            ):
                released = 0
            else:
                with transaction(self._connection):
                    cursor = self._connection.execute(
                        "UPDATE hook_queue SET status = 'pending' WHERE status = 'running'"
                    )
                    released = max(cursor.rowcount, 0)
                    if released:
                        self._known_empty_version = None
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "hook.store",
                "recover_queue",
                phase="completed",
                released=released,
            )

    def save_hook(self, hook: Hook) -> None:
        config_json = json.dumps(
            dict(hook.config),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        with self._lock, transaction(self._connection):
            self._connection.execute(
                """
                INSERT INTO hook_bindings(
                    hook_id, event, plugin_id, root_only, matcher,
                    failure_policy, config_json, enabled, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    hook.id,
                    hook.event,
                    hook.plugin_id,
                    int(hook.root_only),
                    hook.matcher,
                    hook.failure_policy,
                    config_json,
                    int(hook.enabled),
                    hook.created_at.isoformat() if hook.created_at else datetime.now().astimezone().isoformat(),
                ),
            )
            self._invalidate_binding_cache_locked()
        log_operation(
            logger,
            "hook.store",
            "save_binding",
            phase="completed",
            hook_id=hook.id,
            event=hook.event,
            plugin_id=hook.plugin_id,
            root_only=hook.root_only,
            matcher=hook.matcher,
            failure_policy=hook.failure_policy,
            config=dict(hook.config),
            enabled=hook.enabled,
        )

    def update_hook(self, hook: Hook) -> None:
        """Update an existing binding without changing its identity or age."""

        config_json = json.dumps(
            dict(hook.config),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        with self._lock, transaction(self._connection):
            cursor = self._connection.execute(
                """
                UPDATE hook_bindings
                SET event = ?, plugin_id = ?, root_only = ?, matcher = ?,
                    failure_policy = ?, config_json = ?, enabled = ?
                WHERE hook_id = ?
                """,
                (
                    hook.event,
                    hook.plugin_id,
                    int(hook.root_only),
                    hook.matcher,
                    hook.failure_policy,
                    config_json,
                    int(hook.enabled),
                    hook.id,
                ),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"Hook binding does not exist: {hook.id}")
            self._invalidate_binding_cache_locked()
        log_operation(
            logger,
            "hook.store",
            "update_binding",
            phase="completed",
            hook_id=hook.id,
            event=hook.event,
            plugin_id=hook.plugin_id,
            config=dict(hook.config),
            enabled=hook.enabled,
        )

    def delete_hook(self, hook_id: str) -> bool:
        with self._lock, transaction(self._connection):
            cursor = self._connection.execute(
                "DELETE FROM hook_bindings WHERE hook_id = ?",
                (str(hook_id),),
            )
            self._invalidate_binding_cache_locked()
        removed = cursor.rowcount > 0
        log_operation(
            logger,
            "hook.store",
            "delete_binding",
            phase="completed",
            hook_id=hook_id,
            removed=removed,
        )
        return removed

    def enqueue(
        self,
        event: HookEvent,
        *,
        data_version: int | None = None,
        node_value: Any = _UNSET,
    ) -> int:
        """Queue one delivery per currently matching binding.

        The caller may already own a transaction; this method deliberately does
        not begin or commit one so Context mutation and queue insertion are atomic.
        """

        if event.name == "ContextChange" and node_value is not _UNSET:
            hook_ids = self._matching_context_change_hook_ids_locked(
                action=str(getattr(event.payload, "action", "") or ""),
                is_root=event.is_root,
                node_value=node_value,
                data_version=data_version,
                event=event,
            )
        else:
            self._ensure_binding_cache_locked(data_version)
            bindings = self._bindings_by_event.get(event.name, ())
            if not bindings:
                return 0
            hook_ids = tuple(
                hook_id
                for hook_id, root_only, plugin_id in bindings
                if (not root_only or event.is_root)
                and (self._plugin_active is None or self._plugin_active(plugin_id, event))
            )
        if not hook_ids:
            return 0
        event_time = event.time.isoformat()
        payload_json = encode_event_payload(event)
        is_root_int = int(event.is_root)
        if len(hook_ids) == 1:
            self._connection.execute(
                """
                INSERT INTO hook_queue(
                    hook_id, event, tree_id, event_time, payload_json, node_id, is_root
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    hook_ids[0],
                    event.name,
                    event.tree_id,
                    event_time,
                    payload_json,
                    event.node_id,
                    is_root_int,
                ),
            )
        else:
            self._connection.executemany(
                """
                INSERT INTO hook_queue(
                    hook_id, event, tree_id, event_time, payload_json, node_id, is_root
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        hook_id,
                        event.name,
                        event.tree_id,
                        event_time,
                        payload_json,
                        event.node_id,
                        is_root_int,
                    )
                    for hook_id in hook_ids
                ],
            )
        count = len(hook_ids)
        self._known_empty_version = None
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "hook.store",
                "enqueue_event",
                phase="completed",
                tree_id=event.tree_id,
                event=event.name,
                node_id=event.node_id,
                is_root=event.is_root,
                payload=event.payload,
                deliveries=count,
            )
        return count

    def enqueue_committed(self, event: HookEvent) -> int:
        with self._lock, transaction(self._connection):
            return self.enqueue(event)

    def _claim_next_locked(self) -> sqlite3.Row | None:
        while True:
            row = self._connection.execute(
                """
                SELECT queue.sequence, queue.event, queue.tree_id, queue.event_time,
                       queue.payload_json, queue.node_id, queue.is_root, queue.attempts,
                       binding.hook_id, binding.plugin_id, binding.root_only,
                       binding.matcher, binding.failure_policy, binding.config_json,
                       binding.enabled, binding.created_at
                FROM hook_queue AS queue
                JOIN hook_bindings AS binding ON binding.hook_id = queue.hook_id
                WHERE queue.status = 'pending'
                ORDER BY queue.sequence
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            sequence = int(row["sequence"])
            cursor = self._connection.execute(
                """
                UPDATE hook_queue
                SET status = 'running', attempts = attempts + 1, last_error = ''
                WHERE sequence = ? AND status = 'pending'
                """,
                (sequence,),
            )
            if cursor.rowcount == 1:
                return row

    def _delivery_from_row(self, row: sqlite3.Row) -> QueuedHookEvent:
        sequence = int(row["sequence"])
        hook = self._hook_from_row(row)
        event = HookEvent(
            name=str(row["event"]),
            tree_id=str(row["tree_id"]),
            time=datetime.fromisoformat(str(row["event_time"])),
            payload=decode_event_payload(str(row["event"]), str(row["payload_json"])),
            node_id=str(row["node_id"]) if row["node_id"] is not None else None,
            is_root=bool(row["is_root"]),
        )
        delivery = QueuedHookEvent(sequence, hook, event, int(row["attempts"]) + 1)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "hook.store",
                "claim_delivery",
                phase="completed",
                sequence=sequence,
                tree_id=event.tree_id,
                event=event.name,
                node_id=event.node_id,
                hook_id=hook.id,
                plugin_id=hook.plugin_id,
                attempt=delivery.attempts,
                payload=event.payload,
            )
        return delivery

    def claim_next(self) -> QueuedHookEvent | None:
        with self._lock:
            row = self._claim_next_locked()
        return None if row is None else self._delivery_from_row(row)

    def _claim_batch_locked(self, limit: int = 64) -> list[sqlite3.Row]:
        rows = self._connection.execute(
            """
            SELECT queue.sequence, queue.event, queue.tree_id, queue.event_time,
                   queue.payload_json, queue.node_id, queue.is_root, queue.attempts,
                   binding.hook_id, binding.plugin_id, binding.root_only,
                   binding.matcher, binding.failure_policy, binding.config_json,
                   binding.enabled, binding.created_at
            FROM hook_queue AS queue
            JOIN hook_bindings AS binding ON binding.hook_id = queue.hook_id
            WHERE queue.status = 'pending'
            ORDER BY queue.sequence
            LIMIT ?
            """,
            (max(1, int(limit)),),
        ).fetchall()
        if not rows:
            return []
        if len(rows) == 1:
            seq = int(rows[0]["sequence"])
            cursor = self._connection.execute(
                """
                UPDATE hook_queue
                SET status = 'running', attempts = attempts + 1, last_error = ''
                WHERE sequence = ? AND status = 'pending'
                """,
                (seq,),
            )
            return rows if cursor.rowcount == 1 else []
        sequences = [int(row["sequence"]) for row in rows]
        placeholders = ",".join("?" for _ in sequences)
        cursor = self._connection.execute(
            f"""
            UPDATE hook_queue
            SET status = 'running', attempts = attempts + 1, last_error = ''
            WHERE sequence IN ({placeholders}) AND status = 'pending'
            """,
            sequences,
        )
        if cursor.rowcount == len(sequences):
            return rows
        row = self._claim_next_locked()
        return [row] if row is not None else []

    def claim_batch(self, limit: int = 64) -> list[QueuedHookEvent]:
        with self._lock:
            version = int(self._connection.execute("PRAGMA data_version").fetchone()[0])
            if self._known_empty_version == version:
                return []
            if (
                self._connection.execute(
                    "SELECT 1 FROM hook_queue WHERE status = 'pending' LIMIT 1"
                ).fetchone()
                is None
            ):
                self._known_empty_version = version
                return []
            with transaction(self._connection):
                rows = self._claim_batch_locked(limit)
            if not rows:
                self._known_empty_version = int(
                    self._connection.execute("PRAGMA data_version").fetchone()[0]
                )
        return [self._delivery_from_row(row) for row in rows]

    def complete_batch(self, sequences: Sequence[int]) -> None:
        normalized = [int(seq) for seq in sequences]
        if not normalized:
            return
        with self._lock:
            self._known_empty_version = None
            if len(normalized) == 1:
                self._connection.execute(
                    "DELETE FROM hook_queue WHERE sequence = ?",
                    (normalized[0],),
                )
            else:
                placeholders = ",".join("?" for _ in normalized)
                self._connection.execute(
                    f"DELETE FROM hook_queue WHERE sequence IN ({placeholders})",
                    normalized,
                )

    def complete_batch_and_claim_batch(
        self,
        sequences: Sequence[int],
        limit: int = 64,
    ) -> list[QueuedHookEvent]:
        """Delete completed deliveries and claim the next pending batch atomically."""

        normalized = [int(seq) for seq in sequences]
        with self._lock:
            if not normalized:
                version = int(
                    self._connection.execute("PRAGMA data_version").fetchone()[0]
                )
                if self._known_empty_version == version:
                    return []
                if (
                    self._connection.execute(
                        "SELECT 1 FROM hook_queue WHERE status = 'pending' LIMIT 1"
                    ).fetchone()
                    is None
                ):
                    self._known_empty_version = version
                    return []
            with transaction(self._connection):
                if len(normalized) == 1:
                    self._connection.execute(
                        "DELETE FROM hook_queue WHERE sequence = ?",
                        (normalized[0],),
                    )
                elif normalized:
                    placeholders = ",".join("?" for _ in normalized)
                    self._connection.execute(
                        f"DELETE FROM hook_queue WHERE sequence IN ({placeholders})",
                        normalized,
                    )
                rows = self._claim_batch_locked(limit)
            if not rows:
                self._known_empty_version = int(
                    self._connection.execute("PRAGMA data_version").fetchone()[0]
                )
        return [self._delivery_from_row(row) for row in rows]

    def release_batch(self, sequences: Sequence[int]) -> None:
        """Return unexecuted claimed batch tail items back to pending without charging attempts."""

        normalized = [int(seq) for seq in sequences]
        if not normalized:
            return
        with self._lock:
            self._known_empty_version = None
            if len(normalized) == 1:
                self._connection.execute(
                    "UPDATE hook_queue SET status = 'pending', attempts = MAX(0, attempts - 1), last_error = '' "
                    "WHERE sequence = ? AND status = 'running'",
                    (normalized[0],),
                )
            else:
                placeholders = ",".join("?" for _ in normalized)
                self._connection.execute(
                    f"UPDATE hook_queue SET status = 'pending', attempts = MAX(0, attempts - 1), last_error = '' "
                    f"WHERE sequence IN ({placeholders}) AND status = 'running'",
                    normalized,
                )

    def complete_and_claim_next(self, sequence: int) -> QueuedHookEvent | None:
        """Delete one completed delivery and claim the next pending one atomically."""

        with self._lock, transaction(self._connection):
            self._connection.execute(
                "DELETE FROM hook_queue WHERE sequence = ?",
                (int(sequence),),
            )
            row = self._claim_next_locked()
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "hook.store",
                "complete_delivery",
                phase="completed",
                sequence=sequence,
                removed=True,
            )
        return None if row is None else self._delivery_from_row(row)

    def _set_status(self, sequence: int, status: str, error: str = "") -> None:
        with self._lock:
            if status == "pending":
                self._known_empty_version = None
            self._connection.execute(
                "UPDATE hook_queue SET status = ?, last_error = ? WHERE sequence = ?",
                (status, str(error), int(sequence)),
            )
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "hook.store",
                "set_delivery_status",
                phase="completed",
                sequence=sequence,
                status=status,
                error=error,
            )

    def complete(self, sequence: int) -> None:
        with self._lock:
            self._connection.execute(
                "DELETE FROM hook_queue WHERE sequence = ?",
                (int(sequence),),
            )
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "hook.store",
                "complete_delivery",
                phase="completed",
                sequence=sequence,
                removed=True,
            )

    def fail(self, sequence: int, error: str) -> None:
        self._set_status(sequence, "failed", error)

    def block(self, sequence: int, error: str) -> None:
        self._set_status(sequence, "blocked", error)

    def release(self, sequence: int) -> None:
        self._set_status(sequence, "pending")

    def requeue_blocked(self, plugin_id: str) -> int:
        with self._lock:
            if (
                self._connection.execute(
                    "SELECT 1 FROM hook_queue WHERE status = 'blocked' LIMIT 1"
                ).fetchone()
                is None
            ):
                count = 0
            else:
                with transaction(self._connection):
                    cursor = self._connection.execute(
                        """
                        UPDATE hook_queue
                        SET status = 'pending', last_error = ''
                        WHERE status = 'blocked'
                          AND hook_id IN (
                              SELECT hook_id FROM hook_bindings WHERE plugin_id = ?
                          )
                        """,
                        (str(plugin_id),),
                    )
                    count = max(cursor.rowcount, 0)
                    if count:
                        self._known_empty_version = None
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "hook.store",
                "requeue_blocked",
                phase="completed",
                plugin_id=plugin_id,
                count=count,
            )
        return count

    def retry_failed(self) -> int:
        with self._lock, transaction(self._connection):
            cursor = self._connection.execute(
                """
                UPDATE hook_queue
                SET status = 'pending', last_error = ''
                WHERE status = 'failed'
                """
            )
            if cursor.rowcount > 0:
                self._known_empty_version = None
        count = max(cursor.rowcount, 0)
        log_operation(
            logger,
            "hook.store",
            "retry_failed",
            phase="completed",
            count=count,
        )
        return count

    def has_work(self) -> bool:
        with self._lock:
            version = int(self._connection.execute("PRAGMA data_version").fetchone()[0])
            if self._known_empty_version == version:
                return False
            row = self._connection.execute(
                "SELECT 1 FROM hook_queue WHERE status = 'pending' LIMIT 1"
            ).fetchone()
            if row is None:
                self._known_empty_version = version
                return False
        return True
