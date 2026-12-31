"""SQLite persistence boundary for Workbench conversation documents."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, closing
from datetime import datetime, timezone
from typing import Any, cast

from cyrene.workbench.chat.chat_dto import ChatDetailDTO, ChatStoreDTO
from cyrene.workbench.persistence.store import (
    chat_has_messages,
    delete_chats,
    insert_chat,
    list_side_chat_ids,
    mutate_chat,
    mutate_chat_metadata,
    read_chat,
    read_chat_metadata,
    read_chat_resources,
    read_chat_summaries,
    read_document,
    read_side_chat_summaries,
    write_chat,
    write_chat_metadata,
    write_document,
)
from cyrene.workbench.persistence.schema import connect, sqlite_write_lock


def _empty_store() -> dict[str, Any]:
    return {"chats": []}


class ChatRepository:
    """Own the durable Workbench chat store without importing an Agent loop."""

    def __init__(self, db_path: str = "") -> None:
        self._db_path = str(db_path or "")
        self._lock = threading.RLock()

    def configure(self, db_path: str) -> None:
        normalized = str(db_path or "").strip()
        if not normalized:
            raise ValueError("Workbench chat repository requires a database path")
        self._db_path = normalized

    def _database(self) -> str:
        if not self._db_path:
            raise RuntimeError("Workbench chat repository is not configured")
        return self._db_path

    def read(self) -> ChatStoreDTO:
        value = read_document(
            self._database(),
            "chats",
            _empty_store,
        )
        return cast(ChatStoreDTO, value if isinstance(value, dict) else _empty_store())

    def read_summaries(self) -> ChatStoreDTO:
        return cast(
            ChatStoreDTO,
            {
                "chats": read_chat_summaries(
                    self._database(),
                    _empty_store,
                )
            },
        )

    def get(self, chat_id: str) -> ChatDetailDTO | None:
        return cast(
            ChatDetailDTO | None,
            read_chat(
                self._database(),
                str(chat_id or ""),
                _empty_store,
            ),
        )

    def write(self, payload: ChatStoreDTO | dict[str, Any]) -> None:
        merged = write_document(
            self._database(),
            "chats",
            cast(dict[str, Any], payload),
            _empty_store,
        )
        if isinstance(payload, dict) and isinstance(merged, dict):
            payload.clear()
            payload.update(merged)
            if hasattr(payload, "_workbench_base"):
                payload._workbench_base = getattr(  # type: ignore[attr-defined]
                    merged,
                    "_workbench_base",
                    dict(merged),
                )
                payload._workbench_versions = getattr(  # type: ignore[attr-defined]
                    merged,
                    "_workbench_versions",
                    {},
                )

    def get_for_append(self, chat_id):
        from cyrene.workbench.persistence.chat_append import read_append_base
        return read_append_base(self._database(), chat_id)

    def write_turn(self, chat, *, base_chat, commit_event=None):
        if "_appendRevision" not in base_chat:
            return self.write_one(chat, base_chat=base_chat, commit_event=commit_event)
        from cyrene.workbench.persistence.chat_append import merge_tail, write_append
        if write_append(self._database(), chat, base_chat, commit_event):
            return chat

        def merge(current):
            if current.get("messageGeneration", 0) != base_chat.get("messageGeneration", 0):
                raise RuntimeError("Conversation was cleared during the turn")
            merged = merge_tail(base_chat, chat, current)
            current.clear()
            current.update(merged)
        result = self.mutate_one(chat["id"], merge, commit_event=commit_event)
        if result is not None:
            metadata = self.get_metadata(chat["id"])
            if metadata:
                chat["_messageProjection"] = metadata["_messageProjection"]
        return result

    def message_window(self, chat_id: str, limit: int, before: int | None = None, after: int | None = None):
        from cyrene.workbench.persistence.history_window import chat_window
        return chat_window(self._database(), chat_id, limit, before, after)

    def navigation_items(self, chat_id: str):
        from cyrene.workbench.persistence.history_window import chat_navigation
        return chat_navigation(self._database(), chat_id)

    def home_dialogue(self, chat_id: str):
        from cyrene.workbench.persistence.history_window import home_dialogue
        return home_dialogue(self._database(), chat_id)

    def get_metadata(self, chat_id: str) -> dict[str, Any] | None:
        """Return metadata and the persisted summary, without messages."""
        return read_chat_metadata(self._database(), chat_id)

    def exists(self, chat_id: str) -> bool:
        with closing(connect(self._database())) as conn:
            return conn.execute(
                "SELECT 1 FROM workbench_chats WHERE chat_id = ?",
                (str(chat_id or "").strip(),),
            ).fetchone() is not None

    def has_messages(self, chat_id: str) -> bool:
        return chat_has_messages(self._database(), chat_id)

    def sync_state(self, chat_id: str) -> tuple[dict[str, Any], str, bool] | None:
        """Read the durable revision and metadata in one snapshot, without history."""
        conn = connect(self._database())
        try:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT payload_json, summary_json, updated_at FROM workbench_chats WHERE chat_id = ?",
                (chat_id,),
            ).fetchone()
            if row is None:
                return None
            metadata = json.loads(row[0])
            metadata["id"] = chat_id
            metadata["_messageProjection"] = json.loads(row[1])
            parent = str(metadata.get("forkedFromChatId") or "")
            parent_exists = not parent or conn.execute(
                "SELECT 1 FROM workbench_chats WHERE chat_id = ?", (parent,),
            ).fetchone() is not None
            return metadata, str(row[2]), parent_exists
        finally:
            conn.close()

    def get_resources(self, chat_id: str) -> dict[str, Any] | None:
        return read_chat_resources(self._database(), chat_id)

    def mutate_metadata(
        self, chat_id: str, mutation: Callable[[dict[str, Any]], Any],
    ) -> dict[str, Any] | None:
        return mutate_chat_metadata(self._database(), chat_id, mutation)

    def write_metadata(
        self, metadata: dict[str, Any], *, base_metadata: dict[str, Any],
    ) -> dict[str, Any] | None:
        return write_chat_metadata(self._database(), metadata, base_metadata=base_metadata)

    def insert(self, chat: dict[str, Any], *, prepend: bool = True) -> dict[str, Any]:
        """Insert a new conversation without hydrating or rewriting sibling chats."""
        with self._lock:
            return insert_chat(self._database(), chat, prepend=prepend)

    def delete_many(
        self,
        chat_ids: list[str] | set[str] | tuple[str, ...],
        *,
        clear_fork_parent_id: str = "",
    ) -> int:
        """Delete one or more chats without loading sibling transcripts."""
        with self._lock:
            return delete_chats(
                self._database(),
                chat_ids,
                clear_fork_parent_id=clear_fork_parent_id,
            )

    def upsert_live_message(self, chat_id: str, entry: dict[str, Any]) -> bool:
        from cyrene.workbench.persistence.chat_append import upsert_live_message
        return upsert_live_message(self._database(), chat_id, entry)

    def remove_live_message(self, chat_id: str, message_id: str) -> bool:
        from cyrene.workbench.persistence.chat_append import remove_live_message
        return remove_live_message(self._database(), chat_id, message_id)

    def write_one(
        self,
        chat: ChatDetailDTO | dict[str, Any],
        *,
        base_chat: ChatDetailDTO | dict[str, Any] | None = None,
        commit_event: dict[str, Any] | None = None,
    ) -> ChatDetailDTO | None:
        return cast(
            ChatDetailDTO | None,
            write_chat(
                self._database(),
                cast(dict[str, Any], chat),
                _empty_store,
                base_chat=(
                    cast(dict[str, Any], base_chat)
                    if base_chat is not None
                    else None
                ),
                commit_event=commit_event,
            ),
        )

    def has_pending_commit(self, chat_id: str) -> bool:
        with closing(connect(self._database())) as conn:
            return conn.execute(
                "SELECT 1 FROM workbench_conversation_commit_outbox WHERE chat_id=? AND status='pending' LIMIT 1",
                (chat_id,)).fetchone() is not None

    def pending_commit_events(
        self,
        chat_id: str = "",
        *,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Claim durable public-commit events for idempotent side effects."""

        with self._lock, sqlite_write_lock(self._database()):
            conn = connect(self._database())
            try:
                conn.execute("BEGIN IMMEDIATE")
                params: list[Any] = []
                where = "status = 'pending'"
                if str(chat_id or "").strip():
                    where += " AND chat_id = ?"
                    params.append(str(chat_id))
                params.append(max(1, int(limit)))
                rows = conn.execute(
                    "SELECT event_id, payload_json "
                    "FROM workbench_conversation_commit_outbox "
                    f"WHERE {where} ORDER BY created_at, event_id LIMIT ?",
                    params,
                ).fetchall()
                events: list[dict[str, Any]] = []
                for event_id, payload_json in rows:
                    payload = json.loads(str(payload_json))
                    if not isinstance(payload, dict):
                        raise ValueError(
                            f"invalid conversation commit payload: {event_id}"
                        )
                    payload.setdefault("event_id", str(event_id))
                    events.append(payload)
                event_ids = [str(row[0]) for row in rows]
                if event_ids:
                    conn.executemany(
                        "UPDATE workbench_conversation_commit_outbox "
                        "SET status = 'running', attempts = attempts + 1 "
                        "WHERE event_id = ?",
                        [(event_id,) for event_id in event_ids],
                    )
                conn.commit()
                return events
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def commit_position(self, event_id: str, tree_created_at: str) -> tuple[bool, bool]:
        """Identify replaced history and commits that no longer own the public tip."""
        with closing(connect(self._database())) as conn:
            row = conn.execute("""
                SELECT e.created_at < ? AND NOT EXISTS (
                    SELECT 1 FROM workbench_chat_messages m
                    WHERE m.chat_id=e.chat_id AND m.message_id=e.turn_id),
                    EXISTS (SELECT 1 FROM workbench_conversation_commit_outbox newer
                        WHERE newer.chat_id=e.chat_id
                        AND (newer.created_at,newer.event_id) > (e.created_at,e.event_id))
                FROM workbench_conversation_commit_outbox e WHERE e.event_id=?""",
                (tree_created_at, event_id)).fetchone()
        if row is None:
            raise ValueError(f"Unknown conversation commit: {event_id}")
        return bool(row[0]), bool(row[1])

    def complete_commit_event(self, event_id: str, *, reason: str = "") -> None:
        with self._lock, sqlite_write_lock(self._database()):
            conn = connect(self._database())
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE workbench_conversation_commit_outbox "
                    "SET status = 'completed', completed_at = ?, last_error = ? "
                    "WHERE event_id = ?",
                    (datetime.now(timezone.utc).isoformat(), reason, str(event_id)),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def fail_commit_event(self, event_id: str, error: str) -> None:
        with self._lock, sqlite_write_lock(self._database()):
            conn = connect(self._database())
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "UPDATE workbench_conversation_commit_outbox "
                    "SET status = 'pending', last_error = ? WHERE event_id = ?",
                    (str(error or "")[:1000], str(event_id)),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def mutate_one(
        self,
        chat_id: str,
        mutation: Callable[[dict[str, Any]], Any],
        *, commit_event=None,
    ) -> ChatDetailDTO | None:
        return cast(
            ChatDetailDTO | None,
            mutate_chat(
                self._database(),
                str(chat_id or ""),
                mutation,
                _empty_store,
                commit_event=commit_event,
            ),
        )

    @staticmethod
    def find(
        payload: ChatStoreDTO | dict[str, Any],
        chat_id: str,
    ) -> ChatDetailDTO | None:
        target = str(chat_id or "")
        return cast(
            ChatDetailDTO | None,
            next(
                (
                    chat
                    for chat in payload.get("chats", [])
                    if isinstance(chat, dict)
                    and str(chat.get("id") or "") == target
                ),
                None,
            ),
        )

    def mutate(self, mutation: Callable[[ChatStoreDTO], Any]) -> Any:
        with self._lock:
            payload = self.read()
            result = mutation(payload)
            self.write(payload)
            return result

    @property
    def lock(self) -> AbstractContextManager[Any]:
        return self._lock


__all__ = ["ChatRepository", "list_side_chat_ids", "read_side_chat_summaries"]
