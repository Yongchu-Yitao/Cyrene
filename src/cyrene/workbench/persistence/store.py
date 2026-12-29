"""Transactional SQLite storage for Workbench state.

This module exposes the current document-shaped API over SQLite as the sole
source of truth.

Reads return a tracked top-level dict/list carrying its baseline snapshot.
Writes run under ``BEGIN IMMEDIATE`` and three-way merge the caller's changes
with the latest committed document.  Lists of entities are merged by stable
``id`` so concurrent messages, sessions, notifications, and memories are
preserved.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from cyrene.workbench.persistence.document_merge import (
    TrackedDict,
)
from cyrene.workbench.persistence.chat_repository import ChatPorts, ChatRepository
from cyrene.workbench.persistence.document_repository import DocumentPorts, DocumentRepository
from cyrene.workbench.persistence.schema import ensure_schema as ensure_schema

from cyrene.workbench.persistence.chat_repository import (
    list_side_chat_ids as _repo_list_side_chat_ids,
    read_side_chat_summaries as _repo_read_side_chat_summaries,
)

logger = logging.getLogger(__name__)


T = TypeVar("T")
class _PerDatabaseLockProxy:
    """Compatibility placeholder; per-database serialization is handled by sqlite_write_lock(db_path)."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, *_exc: object) -> None:
        return None


_DOCUMENT_WRITE_LOCK = _PerDatabaseLockProxy()


def _load_row(conn: sqlite3.Connection, key: str) -> Any | None:
    return _DOCUMENT_REPOSITORY._load_row(conn, key)


def _write_row(conn: sqlite3.Connection, key: str, value: Any) -> None:
    return _DOCUMENT_REPOSITORY._write_row(conn, key, value)


_CHAT_REPOSITORY = ChatRepository(ChatPorts(
    document_write_lock=_DOCUMENT_WRITE_LOCK,
    load_row=_load_row,
    write_row=_write_row,
))


def _chat_repository() -> ChatRepository:
    return _CHAT_REPOSITORY


def _chat_id(chat: Any) -> str:
    return _CHAT_REPOSITORY._chat_id(chat)


def _split_chat(chat: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return _CHAT_REPOSITORY._split_chat(chat)


def _chat_message_summary(chat: dict[str, Any]) -> dict[str, Any]:
    return _CHAT_REPOSITORY._chat_message_summary(chat)


def _write_chat_row(conn: sqlite3.Connection, chat: dict[str, Any], ordinal: int, *, write_messages: bool=True, previous_messages: list[dict[str, Any]] | None=None) -> None:
    return _CHAT_REPOSITORY._write_chat_row(conn, chat, ordinal, write_messages=write_messages, previous_messages=previous_messages)


def _load_chat_rows(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    return _CHAT_REPOSITORY._load_chat_rows(conn)


def _load_chat_row(conn: sqlite3.Connection, chat_id: str) -> dict[str, Any] | None:
    return _CHAT_REPOSITORY._load_chat_row(conn, chat_id)


def _chat_versions(conn: sqlite3.Connection) -> dict[str, str]:
    return _CHAT_REPOSITORY._chat_versions(conn)


def _chat_shell(ids: list[str], metadata: dict[str, Any] | None=None) -> dict[str, Any]:
    return _CHAT_REPOSITORY._chat_shell(ids, metadata)


def _load_chat_bundle_locked(
    conn: sqlite3.Connection,
    *,
    write_shell: bool,
) -> tuple[dict[str, Any], bool]:
    return _CHAT_REPOSITORY._load_chat_bundle_locked(
        conn,
        write_shell=write_shell,
    )


def _tracked_bundle(value: dict[str, Any], key: str, *, versions: dict[str, str] | None=None) -> TrackedDict:
    return _CHAT_REPOSITORY._tracked_bundle(value, key, versions=versions)


def read_chat_bundle(db_path: str | Path, default_factory: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    return _CHAT_REPOSITORY.read_chat_bundle(db_path, default_factory)


def read_chat(db_path: str | Path, chat_id: str, default_factory: Callable[[], dict[str, Any]]) -> dict[str, Any] | None:
    return _CHAT_REPOSITORY.read_chat(db_path, chat_id, default_factory)


def read_chat_summaries(db_path: str | Path, default_factory: Callable[[], dict[str, Any]]) -> list[dict[str, Any]]:
    return _CHAT_REPOSITORY.read_chat_summaries(db_path, default_factory)



def read_side_chat_summaries(db_path: str | Path, parent_chat_id: str) -> list[dict[str, Any]]:
    return _repo_read_side_chat_summaries(db_path, parent_chat_id)


def list_side_chat_ids(db_path: str | Path, parent_chat_id: str) -> list[str]:
    return _repo_list_side_chat_ids(db_path, parent_chat_id)


def read_chat_metadata(db_path: str | Path, chat_id: str) -> dict[str, Any] | None:
    return _CHAT_REPOSITORY.read_chat_metadata(db_path, chat_id)


def read_chat_resources(db_path: str | Path, chat_id: str) -> dict[str, Any] | None:
    return _CHAT_REPOSITORY.read_chat_resources(db_path, chat_id)


def chat_has_messages(db_path: str | Path, chat_id: str) -> bool:
    return _CHAT_REPOSITORY.chat_has_messages(db_path, chat_id)


def mutate_chat_metadata(db_path: str | Path, chat_id: str, mutation: Callable[[dict[str, Any]], Any]) -> dict[str, Any] | None:
    return _CHAT_REPOSITORY.mutate_chat_metadata(db_path, chat_id, mutation)


def write_chat_metadata(db_path: str | Path, metadata: dict[str, Any], *, base_metadata: dict[str, Any]) -> dict[str, Any] | None:
    return _CHAT_REPOSITORY.write_chat_metadata(db_path, metadata, base_metadata=base_metadata)


def mutate_chat(db_path: str | Path, chat_id: str, mutation: Callable[[dict[str, Any]], Any], default_factory: Callable[[], dict[str, Any]], *, commit_event: dict[str, Any] | None = None) -> dict[str, Any] | None:
    return _CHAT_REPOSITORY.mutate_chat(
        db_path,
        chat_id,
        mutation,
        default_factory,
        commit_event=commit_event,
    )


def write_chat(db_path: str | Path, chat: dict[str, Any], default_factory: Callable[[], dict[str, Any]], *, base_chat: dict[str, Any] | None=None, commit_event: dict[str, Any] | None = None) -> dict[str, Any] | None:
    return _CHAT_REPOSITORY.write_chat(
        db_path,
        chat,
        default_factory,
        base_chat=base_chat,
        commit_event=commit_event,
    )


def insert_chat(db_path: str | Path, chat: dict[str, Any], *, prepend: bool = True) -> dict[str, Any]:
    return _CHAT_REPOSITORY.insert_chat(db_path, chat, prepend=prepend)


def delete_chats(
    db_path: str | Path,
    chat_ids: list[str] | set[str] | tuple[str, ...],
    *,
    clear_fork_parent_id: str = "",
) -> int:
    return _CHAT_REPOSITORY.delete_chats(
        db_path,
        chat_ids,
        clear_fork_parent_id=clear_fork_parent_id,
    )


def _merge_chat_lists(base: list[Any], local: list[Any], remote: list[Any]) -> list[dict[str, Any]]:
    return _CHAT_REPOSITORY._merge_chat_lists(base, local, remote)


def write_chat_bundle(db_path: str | Path, value: dict[str, Any], default_factory: Callable[[], dict[str, Any]], *, base_value: dict[str, Any] | None=None) -> dict[str, Any]:
    return _CHAT_REPOSITORY.write_chat_bundle(db_path, value, default_factory, base_value=base_value)


_DOCUMENT_REPOSITORY = DocumentRepository(DocumentPorts(
    document_write_lock=_DOCUMENT_WRITE_LOCK,
    read_chat_bundle=read_chat_bundle,
    write_chat_bundle=write_chat_bundle,
))


def _document_repository() -> DocumentRepository:
    return _DOCUMENT_REPOSITORY


def _initial_value(default_factory: Callable[[], T]) -> T:
    return _DOCUMENT_REPOSITORY._initial_value(default_factory)


def read_document(db_path: str | Path, key: str, default_factory: Callable[[], T]) -> T:
    return _DOCUMENT_REPOSITORY.read_document(db_path, key, default_factory)


def read_document_readonly(db_path: str | Path, key: str, default_factory: Callable[[], T]) -> T:
    return _DOCUMENT_REPOSITORY.read_document_readonly(db_path, key, default_factory)


def _write_document_locked(db_path: str | Path, key: str, value: T, default_factory: Callable[[], T], *, base_value: Any | None=None) -> T:
    return _DOCUMENT_REPOSITORY._write_document_locked(db_path, key, value, default_factory, base_value=base_value)


def write_document(db_path: str | Path, key: str, value: T, default_factory: Callable[[], T], *, base_value: Any | None=None) -> T:
    return _DOCUMENT_REPOSITORY.write_document(db_path, key, value, default_factory, base_value=base_value)


def patch_document_fields(db_path: str | Path, key: str, fields: dict[str, Any], default_factory: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    return _DOCUMENT_REPOSITORY.patch_document_fields(db_path, key, fields, default_factory)


def delete_document(db_path: str | Path, key: str) -> None:
    return _DOCUMENT_REPOSITORY.delete_document(db_path, key)


def list_document_keys(db_path: str | Path, *, prefix: str='') -> list[str]:
    return _DOCUMENT_REPOSITORY.list_document_keys(db_path, prefix=prefix)


def has_document_data(db_path: str | Path, key: str) -> bool:
    return _DOCUMENT_REPOSITORY.has_document_data(db_path, key)
