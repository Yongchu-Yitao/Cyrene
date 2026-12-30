"""Chat repository, summary projection, and merge."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cyrene.core.plugin.permission_grants import is_permission_question_kind
from cyrene.workbench.persistence.document_merge import (
    MISSING as _MISSING,
    TrackedDict,
    plain as _plain,
    three_way_merge as _three_way_merge,
)
from cyrene.workbench.persistence.schema import connect as _connect, sqlite_write_lock
from cyrene.workbench.chat.chat_usage import (
    USAGE_KEYS as _CHAT_USAGE_KEYS,
    latest_request_usage,
)


@dataclass(frozen=True, slots=True)
class ChatPorts:
    document_write_lock: Any
    load_row: Any
    write_row: Any


class ChatRepository:
    def __init__(self, ports: ChatPorts):
        self.ports = ports

    def _chat_id(self, chat: Any) -> str:
        if not isinstance(chat, dict):
            return ''
        return str(chat.get('id') or '').strip()

    def _split_chat(self, chat: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        payload = {str(key): _plain(value) for key, value in chat.items() if key != 'messages'}
        messages = [_plain(message) for message in chat.get('messages') or [] if isinstance(message, dict)]
        payload['id'] = self._chat_id(chat)
        return (payload, messages)

    @staticmethod
    def _is_hidden_summary_message(message: dict[str, Any], permission_question_ids: set[str]) -> bool:
        if message.get('hidden_from_ui') or str(message.get('record_kind') or '') in {'execution_handoff', 'execution_outcome'}:
            return True
        if message.get('questionPrompt') and is_permission_question_kind(message.get('questionKind')):
            return True
        if str(message.get('role') or '') == 'user':
            answer_qid = str(message.get('answerToQuestionId') or '').strip()
            if answer_qid and (answer_qid in permission_question_ids or answer_qid.startswith('permission_')):
                return True
        return False

    def _chat_message_summary(self, chat: dict[str, Any]) -> dict[str, Any]:
        messages = [item for item in chat.get('messages') or [] if isinstance(item, dict)]
        permission_question_ids = {
            str(item.get('questionId') or '').strip()
            for item in messages
            if item.get('questionPrompt')
            and is_permission_question_kind(item.get('questionKind'))
            and str(item.get('questionId') or '').strip()
        }
        usage = {key: 0 for key in _CHAT_USAGE_KEYS}
        latest_usage = latest_request_usage(messages)
        preview = ''
        first_message = ''
        first_fallback = ''
        completed_turn_count = 0
        for message in messages:
            hidden = self._is_hidden_summary_message(message, permission_question_ids)
            content = '' if hidden else str(message.get('content') or '').strip()
            if content and (not first_fallback):
                first_fallback = content.replace('\n', ' ')[:80]
            if content and (not first_message) and (str(message.get('role') or '') == 'user'):
                first_message = content.replace('\n', ' ')[:80]
            if str(message.get('role') or '') == 'assistant' and 'processingDurationMs' in message and (not bool(message.get('systemInitiated'))):
                completed_turn_count += 1
            raw_usage = message.get('usage')
            if isinstance(raw_usage, dict):
                for key in _CHAT_USAGE_KEYS:
                    try:
                        usage[key] += int(raw_usage.get(key) or 0)
                    except (TypeError, ValueError):
                        pass
        for message in reversed(messages):
            if self._is_hidden_summary_message(message, permission_question_ids):
                continue
            content = str(message.get('content') or '').strip()
            if content:
                preview = content.replace('\n', ' ')[:80]
                break
        raw_total = usage['total_tokens']
        if not usage['total_tokens']:
            usage['total_tokens'] = usage['prompt_tokens'] + usage['completion_tokens']
        stored_turn_count = chat.get('completedTurnCount')
        if isinstance(stored_turn_count, int) and (not isinstance(stored_turn_count, bool)):
            completed_turn_count = max(0, stored_turn_count)
        return {'rawTotalTokens': raw_total, 'firstUserMessage': first_message, 'messageCount': len(messages), 'preview': preview, 'firstMessage': first_message or first_fallback, 'completedTurnCount': completed_turn_count, 'usage': usage, 'latestUsage': latest_usage}

    @staticmethod
    def _dedupe_messages_by_id(raw_messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen_indices: dict[str, int] = {}
        for item in raw_messages:
            if not isinstance(item, dict):
                continue
            msg_id = str(item.get('id') or '').strip()
            if msg_id:
                existing_idx = seen_indices.get(msg_id)
                if existing_idx is not None:
                    result[existing_idx] = {**result[existing_idx], **item}
                    continue
                seen_indices[msg_id] = len(result)
            result.append(item)
        return result

    def _write_chat_row(self, conn: sqlite3.Connection, chat: dict[str, Any], ordinal: int, *, write_messages: bool=True, previous_messages: list[dict[str, Any]] | None=None) -> None:
        chat_id = self._chat_id(chat)
        if not chat_id:
            raise ValueError('Workbench chat is missing id')
        payload = {str(key): _plain(value) for key, value in chat.items() if key != 'messages'}
        payload['id'] = chat_id
        messages = (
            self._dedupe_messages_by_id(
                [_plain(message) for message in chat.get('messages') or [] if isinstance(message, dict)]
            )
            if write_messages
            else []
        )
        summary_source = {**chat, 'messages': messages} if write_messages else chat
        now = datetime.now(timezone.utc).isoformat()
        conn.execute('\n        INSERT INTO workbench_chats(\n            chat_id, ordinal, payload_json, summary_json, updated_at\n        ) VALUES (?, ?, ?, ?, ?)\n        ON CONFLICT(chat_id) DO UPDATE SET\n            ordinal = excluded.ordinal,\n            payload_json = excluded.payload_json,\n            summary_json = excluded.summary_json,\n            updated_at = excluded.updated_at\n        ', (chat_id, int(ordinal), json.dumps(payload, ensure_ascii=False), json.dumps(self._chat_message_summary(summary_source), ensure_ascii=False), now))
        if not write_messages:
            return
        effective_previous = previous_messages
        if effective_previous is not None:
            stats = conn.execute(
                'SELECT COUNT(*), MIN(ordinal), MAX(ordinal) FROM workbench_chat_messages WHERE chat_id = ?',
                (chat_id,),
            ).fetchone()
            stored_count = int(stats[0] or 0) if stats is not None else 0
            min_ord = stats[1] if stats is not None else None
            max_ord = stats[2] if stats is not None else None
            ordinals_contiguous = stored_count == 0 or (min_ord == 0 and max_ord == stored_count - 1)
            if not ordinals_contiguous:
                effective_previous = None
            elif stored_count != len(effective_previous):
                effective_previous = [
                    message
                    for (raw,) in conn.execute(
                        'SELECT payload_json FROM workbench_chat_messages WHERE chat_id = ? ORDER BY ordinal',
                        (chat_id,),
                    ).fetchall()
                    if isinstance((message := json.loads(str(raw))), dict)
                ]
                if len(effective_previous) != stored_count:
                    effective_previous = None
        prefix = 0
        if effective_previous is not None:
            limit = min(len(effective_previous), len(messages))
            while prefix < limit and effective_previous[prefix] == messages[prefix]:
                prefix += 1
            if prefix > 0:
                anchor_row = conn.execute(
                    'SELECT message_id FROM workbench_chat_messages WHERE chat_id = ? AND ordinal = ?',
                    (chat_id, prefix - 1),
                ).fetchone()
                expected_id = str(messages[prefix - 1].get('id') or messages[prefix - 1].get('message_id') or '')
                if anchor_row is None or str(anchor_row[0] or '') != expected_id:
                    prefix = 0
        conn.execute('DELETE FROM workbench_chat_messages WHERE chat_id = ? AND ordinal >= ?', (chat_id, prefix))
        tail = messages[prefix:]
        if tail:
            conn.executemany('\n            INSERT INTO workbench_chat_messages(\n                chat_id, ordinal, message_id, payload_json\n            ) VALUES (?, ?, ?, ?)\n            ', [(chat_id, index, str(message.get('id') or message.get('message_id') or ''), json.dumps(message, ensure_ascii=False)) for index, message in enumerate(tail, start=prefix)])

    def _load_chat_rows(self, conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        chat_rows = conn.execute('SELECT chat_id, payload_json FROM workbench_chats ORDER BY ordinal, chat_id').fetchall()
        messages: dict[str, list[dict[str, Any]]] = {}
        for chat_id, payload_json in conn.execute('\n        SELECT chat_id, payload_json\n        FROM workbench_chat_messages\n        ORDER BY chat_id, ordinal\n        ').fetchall():
            try:
                message = json.loads(str(payload_json))
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(f'invalid Workbench chat message payload for {chat_id}') from exc
            if isinstance(message, dict):
                messages.setdefault(str(chat_id), []).append(message)
        result: dict[str, dict[str, Any]] = {}
        for chat_id, payload_json in chat_rows:
            try:
                chat = json.loads(str(payload_json))
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(f'invalid Workbench chat payload for {chat_id}') from exc
            if not isinstance(chat, dict):
                continue
            normalized_id = str(chat_id)
            chat['id'] = normalized_id
            chat['messages'] = self._dedupe_messages_by_id(messages.get(normalized_id, []))
            result[normalized_id] = chat
        return result

    def _load_chat_row_with_raw(
        self,
        conn: sqlite3.Connection,
        chat_id: str,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        row = conn.execute('SELECT payload_json FROM workbench_chats WHERE chat_id = ?', (chat_id,)).fetchone()
        if row is None:
            return None
        chat = json.loads(str(row[0]))
        if not isinstance(chat, dict):
            return None
        chat['id'] = chat_id
        raw_messages: list[dict[str, Any]] = []
        for (payload_json,) in conn.execute(
            '\n            SELECT payload_json FROM workbench_chat_messages\n            WHERE chat_id = ? ORDER BY ordinal\n            ',
            (chat_id,),
        ).fetchall():
            message = json.loads(str(payload_json))
            if isinstance(message, dict):
                raw_messages.append(message)
        chat['messages'] = self._dedupe_messages_by_id([_plain(item) for item in raw_messages])
        return chat, raw_messages

    def _load_chat_row(self, conn: sqlite3.Connection, chat_id: str) -> dict[str, Any] | None:
        loaded = self._load_chat_row_with_raw(conn, chat_id)
        return loaded[0] if loaded is not None else None

    def _chat_versions(self, conn: sqlite3.Connection) -> dict[str, str]:
        return {str(chat_id): str(updated_at) for chat_id, updated_at in conn.execute('SELECT chat_id, updated_at FROM workbench_chats').fetchall()}

    def _chat_shell(self, ids: list[str], metadata: dict[str, Any] | None=None) -> dict[str, Any]:
        shell = {str(key): _plain(value) for key, value in (metadata or {}).items() if key not in {'chats', 'chatIds', 'normalizedVersion'}}
        shell.update({'normalizedVersion': 1, 'chatIds': list(ids)})
        return shell

    def _load_chat_bundle_locked(
        self,
        conn: sqlite3.Connection,
        *,
        write_shell: bool,
    ) -> tuple[dict[str, Any], bool]:
        stored = self.ports.load_row(conn, 'chats')
        rows = self._load_chat_rows(conn)
        ids = [str(chat_id) for chat_id in (stored or {}).get('chatIds') or [] if str(chat_id) in rows]
        seen_ids = set(ids)
        ids.extend(chat_id for chat_id in rows if chat_id not in seen_ids)
        expected_shell = self._chat_shell(ids, stored if isinstance(stored, dict) else None)
        shell_update_required = stored != expected_shell
        if shell_update_required and write_shell:
            self.ports.write_row(conn, 'chats', expected_shell)
        value = {str(key): _plain(item) for key, item in expected_shell.items() if key not in {'chatIds', 'normalizedVersion'}}
        value['chats'] = [rows[chat_id] for chat_id in ids]
        return (value, shell_update_required)

    def _tracked_bundle(self, value: dict[str, Any], key: str, *, versions: dict[str, str] | None=None) -> TrackedDict:
        """Track a hydrated normalized bundle with one defensive baseline copy."""
        out = TrackedDict(value)
        out._workbench_base = _plain(value)
        out._workbench_key = key
        if versions is not None:
            out._workbench_versions = dict(versions)
        return out

    def read_chat_bundle(self, db_path: str | Path, default_factory: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """Hydrate the public ``{"chats": [...]}`` shape from row storage."""
        conn = _connect(db_path)
        try:
            conn.execute('BEGIN')
            value, shell_update_required = self._load_chat_bundle_locked(
                conn,
                write_shell=False,
            )
            conn.commit()
            if shell_update_required:
                conn.execute('BEGIN IMMEDIATE')
                value, _ = self._load_chat_bundle_locked(
                    conn,
                    write_shell=True,
                )
                conn.commit()
            versions = self._chat_versions(conn)
            return self._tracked_bundle(value, 'chats', versions=versions)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def read_chat(self, db_path: str | Path, chat_id: str, default_factory: Callable[[], dict[str, Any]]) -> dict[str, Any] | None:
        """Read one normalized chat without decoding every conversation."""
        target = str(chat_id or '').strip()
        if not target:
            return None
        conn = _connect(db_path)
        try:
            row = conn.execute('SELECT payload_json FROM workbench_chats WHERE chat_id = ?', (target,)).fetchone()
            if row is None:
                return None
            chat = json.loads(str(row[0]))
            if not isinstance(chat, dict):
                return None
            chat['id'] = target
            messages: list[dict[str, Any]] = []
            for payload_json, in conn.execute('\n            SELECT payload_json FROM workbench_chat_messages\n            WHERE chat_id = ? ORDER BY ordinal\n            ', (target,)).fetchall():
                message = json.loads(str(payload_json))
                if isinstance(message, dict):
                    messages.append(message)
            chat['messages'] = self._dedupe_messages_by_id(messages)
            return chat
        finally:
            conn.close()

    def read_chat_summaries(self, db_path: str | Path, default_factory: Callable[[], dict[str, Any]]) -> list[dict[str, Any]]:
        """Read chat-list projections without decoding transcript rows."""
        conn = _connect(db_path)
        try:
            rows = conn.execute('\n            SELECT chat_id, payload_json, summary_json\n            FROM workbench_chats ORDER BY ordinal, chat_id\n            ').fetchall()
            result: list[dict[str, Any]] = []
            missing: list[tuple[str, dict[str, Any]]] = []
            for chat_id, payload_json, summary_json in rows:
                chat = json.loads(str(payload_json))
                if not isinstance(chat, dict):
                    continue
                chat['id'] = str(chat_id)
                try:
                    summary = json.loads(str(summary_json or '{}'))
                except (TypeError, ValueError, json.JSONDecodeError):
                    summary = {}
                if not isinstance(summary, dict) or 'messageCount' not in summary or 'latestUsage' not in summary:
                    full_chat = self._load_chat_row(conn, str(chat_id))
                    summary = self._chat_message_summary(full_chat or chat)
                    missing.append((str(chat_id), summary))
                chat['_messageProjection'] = summary
                result.append(chat)
            if missing:
                conn.execute('BEGIN IMMEDIATE')
                conn.executemany('UPDATE workbench_chats SET summary_json = ? WHERE chat_id = ?', [(json.dumps(summary, ensure_ascii=False), chat_id) for chat_id, summary in missing])
                conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _load_metadata(self, conn: sqlite3.Connection, chat_id: str) -> dict[str, Any] | None:
        row = conn.execute(
            'SELECT payload_json, summary_json FROM workbench_chats WHERE chat_id = ?',
            (chat_id,),
        ).fetchone()
        if row is None:
            return None
        metadata = json.loads(row[0])
        metadata['id'] = chat_id
        metadata['_messageProjection'] = json.loads(row[1])
        return metadata

    def read_chat_metadata(self, db_path: str | Path, chat_id: str) -> dict[str, Any] | None:
        """Read metadata and its stored summary without hydrating messages."""
        conn = _connect(db_path)
        try:
            return self._load_metadata(conn, str(chat_id or '').strip())
        finally:
            conn.close()

    def read_chat_resources(self, db_path: str | Path, chat_id: str) -> dict[str, Any] | None:
        """Project only file metadata; never hydrate transcript bodies or traces."""
        conn = _connect(db_path)
        try:
            conn.execute('BEGIN')
            row = conn.execute(
                "SELECT json_extract(payload_json, '$.generatedFiles'), "
                "json_extract(payload_json, '$.workspaceOverride') "
                "FROM workbench_chats WHERE chat_id = ?", (chat_id,),
            ).fetchone()
            if row is None:
                return None
            messages = conn.execute(
                "SELECT json_object('role', json_extract(payload_json, '$.role'), "
                "'createdAt', json_extract(payload_json, '$.createdAt'), "
                "'created_at', json_extract(payload_json, '$.created_at'), "
                "'hidden_from_ui', json_extract(payload_json, '$.hidden_from_ui'), "
                "'record_kind', json_extract(payload_json, '$.record_kind'), "
                "'attachments', json_extract(payload_json, '$.attachments')) "
                "FROM workbench_chat_messages WHERE chat_id = ? "
                "AND json_type(payload_json, '$.attachments') = 'array' "
                "AND json_array_length(payload_json, '$.attachments') > 0 ORDER BY ordinal",
                (chat_id,),
            ).fetchall()
            result = {'id': chat_id, 'messages': [json.loads(item[0]) for item in messages]}
            if row[0] is not None:
                result['generatedFiles'] = json.loads(row[0])
            if row[1]:
                result['workspaceOverride'] = row[1]
            return result
        finally:
            conn.close()

    def chat_has_messages(self, db_path: str | Path, chat_id: str) -> bool:
        """Check binding eligibility using one indexed existence lookup."""
        conn = _connect(db_path)
        try:
            return conn.execute(
                'SELECT 1 FROM workbench_chat_messages WHERE chat_id = ? LIMIT 1',
                (chat_id,),
            ).fetchone() is not None
        finally:
            conn.close()

    def mutate_chat_metadata(
        self, db_path: str | Path, chat_id: str,
        mutation: Callable[[dict[str, Any]], Any],
    ) -> dict[str, Any] | None:
        """Atomically change metadata; transcript, summary and ordering are read-only.

        The callback sees the latest metadata under the same write transaction
        as message commits. It must not introduce transcript/projection fields.
        Advancing updated_at keeps existing bundle three-way merges coherent.
        """
        target = str(chat_id or '').strip()
        with self.ports.document_write_lock, sqlite_write_lock(db_path):
            conn = _connect(db_path)
            try:
                conn.execute('BEGIN IMMEDIATE')
                current = self._load_metadata(conn, target)
                if current is None:
                    conn.rollback()
                    return None
                projection = current.pop('_messageProjection')
                before = _plain(current)
                changed = mutation(current)
                if changed is not False:
                    if self._chat_id(current) != target:
                        raise ValueError('Workbench chat mutation cannot change id')
                    if 'messages' in current or '_messageProjection' in current:
                        raise ValueError('Chat metadata cannot contain messages or their projection')
                    conn.execute(
                        'UPDATE workbench_chats SET payload_json = ?, updated_at = ? WHERE chat_id = ?',
                        (json.dumps(current, ensure_ascii=False), datetime.now(timezone.utc).isoformat(), target),
                    )
                    conn.commit()
                else:
                    conn.rollback()
                    return {**before, '_messageProjection': projection}
                return {**current, '_messageProjection': projection}
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def write_chat_metadata(
        self, db_path: str | Path, metadata: dict[str, Any], *, base_metadata: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Merge an edited metadata snapshot with concurrent metadata changes."""
        if 'messages' in metadata or 'messages' in base_metadata:
            raise ValueError('Use the transcript repository to write messages')
        target = self._chat_id(metadata)
        if target != self._chat_id(base_metadata):
            raise ValueError('Workbench chat mutation cannot change id')
        local = {key: _plain(value) for key, value in metadata.items() if key != '_messageProjection'}
        base = {key: _plain(value) for key, value in base_metadata.items() if key != '_messageProjection'}

        def merge(current: dict[str, Any]) -> None:
            merged = _three_way_merge(base, local, current, ('chats', target))
            current.clear()
            current.update(merged)

        return self.mutate_chat_metadata(db_path, target, merge)

    def mutate_chat(self, db_path: str | Path, chat_id: str, mutation: Callable[[dict[str, Any]], Any], default_factory: Callable[[], dict[str, Any]], *, commit_event: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Mutate one chat atomically without hydrating sibling transcripts."""
        target = str(chat_id or '').strip()
        if not target:
            return None
        with self.ports.document_write_lock, sqlite_write_lock(db_path):
            conn = _connect(db_path)
            try:
                conn.execute('BEGIN IMMEDIATE')
                row = conn.execute('SELECT ordinal FROM workbench_chats WHERE chat_id = ?', (target,)).fetchone()
                if row is None:
                    conn.rollback()
                    return None
                loaded = self._load_chat_row_with_raw(conn, target)
                if loaded is None:
                    conn.rollback()
                    return None
                current, raw_before_messages = loaded
                before_messages = [_plain(item) for item in current.get('messages') or [] if isinstance(item, dict)]
                before_generation = current.get("messageGeneration", 0)
                changed = mutation(current)
                if changed is False:
                    conn.rollback()
                    return current
                if self._chat_id(current) != target:
                    raise ValueError('Workbench chat mutation cannot change id')
                after_messages = self._dedupe_messages_by_id(
                    [_plain(item) for item in current.get('messages') or [] if isinstance(item, dict)]
                )
                current['messages'] = after_messages
                should_write_messages = (before_messages != after_messages) or (raw_before_messages != after_messages)
                self._write_chat_row(
                    conn,
                    current,
                    int(row[0]),
                    write_messages=should_write_messages,
                    previous_messages=raw_before_messages,
                )
                if current.get("messageGeneration", 0) != before_generation:
                    # Clearing a transcript also retires its recoverable inbox;
                    # otherwise startup reconstructs deleted peer/user guidance.
                    conn.execute("DELETE FROM workbench_agent_inbox WHERE session_id=?", (target,))
                save_commit_event(conn, target, commit_event)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        return current

    def write_chat(self, db_path: str | Path, chat: dict[str, Any], default_factory: Callable[[], dict[str, Any]], *, base_chat: dict[str, Any] | None=None, commit_event: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Three-way merge and persist one chat without loading its siblings."""
        target = self._chat_id(chat)
        if not target:
            return None
        local = _plain(chat)
        base = _plain(base_chat) if isinstance(base_chat, dict) else None
    
        def merge_into(current: dict[str, Any]) -> None:
            merged = local if base is None else _three_way_merge(base, local, current, ('chats', target))
            if not isinstance(merged, dict):
                raise ValueError('Workbench chat merge produced an invalid value')
            current.clear()
            current.update(merged)
        return self.mutate_chat(
            db_path,
            target,
            merge_into,
            default_factory,
            commit_event=commit_event,
        )

    def _merge_chat_lists(self, base: list[Any], local: list[Any], remote: list[Any]) -> list[dict[str, Any]]:
        base_by = {self._chat_id(chat): chat for chat in base if self._chat_id(chat)}
        local_by = {self._chat_id(chat): chat for chat in local if self._chat_id(chat)}
        remote_by = {self._chat_id(chat): chat for chat in remote if self._chat_id(chat)}
        order: list[str] = []
        seen_order: set[str] = set()
        for source in (local, remote):
            for chat in source:
                chat_id = self._chat_id(chat)
                if chat_id and chat_id not in seen_order:
                    seen_order.add(chat_id)
                    order.append(chat_id)
        merged: list[dict[str, Any]] = []
        for chat_id in order:
            base_chat = base_by.get(chat_id, _MISSING)
            local_chat = local_by.get(chat_id, _MISSING)
            remote_chat = remote_by.get(chat_id, _MISSING)
            value = _three_way_merge(base_chat, local_chat, remote_chat, ('chats', chat_id))
            if isinstance(value, dict):
                merged.append(value)
        return merged

    def write_chat_bundle(self, db_path: str | Path, value: dict[str, Any], default_factory: Callable[[], dict[str, Any]], *, base_value: dict[str, Any] | None=None) -> dict[str, Any]:
        """Merge chats by id and persist only rows whose content or order changed."""
        local = value if isinstance(value, dict) else default_factory()
        inherited_base = getattr(value, '_workbench_base', None)
        inherited_versions = getattr(value, '_workbench_versions', None)
        base = base_value if base_value is not None else inherited_base
        with self.ports.document_write_lock, sqlite_write_lock(db_path):
            conn = _connect(db_path)
            try:
                conn.execute('BEGIN IMMEDIATE')
                if isinstance(inherited_versions, dict):
                    stored = self.ports.load_row(conn, 'chats')
                    current_versions = self._chat_versions(conn)
                    base_by = {self._chat_id(chat): chat for chat in (base or {}).get('chats') or [] if self._chat_id(chat)}
                    row_ids = [str(row[0]) for row in conn.execute('SELECT chat_id FROM workbench_chats ORDER BY ordinal, chat_id').fetchall()]
                    ordered_ids = [str(chat_id) for chat_id in (stored or {}).get('chatIds') or [] if str(chat_id) in current_versions]
                    seen_ordered = set(ordered_ids)
                    ordered_ids.extend(chat_id for chat_id in row_ids if chat_id not in seen_ordered)
                    remote_chats: list[dict[str, Any]] = []
                    for chat_id in ordered_ids:
                        if inherited_versions.get(chat_id) == current_versions.get(chat_id) and chat_id in base_by:
                            remote_chats.append(base_by[chat_id])
                        else:
                            remote_chat = self._load_chat_row(conn, chat_id)
                            if remote_chat is not None:
                                remote_chats.append(remote_chat)
                    remote = {str(key): _plain(item) for key, item in (stored or {}).items() if key not in {'chatIds', 'normalizedVersion'}}
                    remote['chats'] = remote_chats
                else:
                    remote, _ = self._load_chat_bundle_locked(
                        conn,
                        write_shell=True,
                    )
                if not isinstance(base, dict):
                    merged = {'chats': [_plain(chat) for chat in local.get('chats') or []]}
                else:
                    merged_meta = _three_way_merge({key: item for key, item in base.items() if key != 'chats'}, {key: item for key, item in local.items() if key != 'chats'}, {key: item for key, item in remote.items() if key != 'chats'})
                    merged = dict(merged_meta) if isinstance(merged_meta, dict) else {}
                    merged['chats'] = self._merge_chat_lists(list(base.get('chats') or []), list(local.get('chats') or []), list(remote.get('chats') or []))
                remote_by = {self._chat_id(chat): chat for chat in remote.get('chats') or [] if self._chat_id(chat)}
                remote_ordinals = {self._chat_id(chat): index for index, chat in enumerate(remote.get('chats') or []) if self._chat_id(chat)}
                merged_ids: list[str] = []
                for index, chat in enumerate(merged.get('chats') or []):
                    if not isinstance(chat, dict) or not self._chat_id(chat):
                        continue
                    chat_id = self._chat_id(chat)
                    merged_ids.append(chat_id)
                    remote_chat = remote_by.get(chat_id)
                    remote_messages = remote_chat.get('messages') if isinstance(remote_chat, dict) else _MISSING
                    if remote_chat != chat or index != remote_ordinals.get(chat_id, -1):
                        self._write_chat_row(conn, chat, index, write_messages=remote_messages != chat.get('messages'), previous_messages=remote_messages if isinstance(remote_messages, list) else None)
                removed_ids = set(remote_by) - set(merged_ids)
                if removed_ids:
                    conn.executemany('DELETE FROM workbench_chat_messages WHERE chat_id = ?', [(chat_id,) for chat_id in sorted(removed_ids)])
                    conn.executemany('DELETE FROM workbench_chats WHERE chat_id = ?', [(chat_id,) for chat_id in sorted(removed_ids)])
                self.ports.write_row(conn, 'chats', self._chat_shell(merged_ids, merged))
                conn.commit()
                committed_versions = self._chat_versions(conn)
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        return self._tracked_bundle(merged, 'chats', versions=committed_versions)

    def insert_chat(self, db_path: str | Path, chat: dict[str, Any], *, prepend: bool = True) -> dict[str, Any]:
        """Insert one chat in O(1) without hydrating or rewriting sibling chats."""
        chat_id = self._chat_id(chat)
        if not chat_id:
            raise ValueError('Workbench chat is missing id')
        plain_chat = _plain(chat)
        with self.ports.document_write_lock, sqlite_write_lock(db_path):
            conn = _connect(db_path)
            try:
                conn.execute('BEGIN IMMEDIATE')
                existing = self._load_chat_row(conn, chat_id)
                if existing is not None:
                    conn.rollback()
                    return existing
                if prepend:
                    bound = conn.execute('SELECT MIN(ordinal) FROM workbench_chats').fetchone()[0]
                    ordinal = 0 if bound is None else int(bound) - 1
                else:
                    bound = conn.execute('SELECT MAX(ordinal) FROM workbench_chats').fetchone()[0]
                    ordinal = 0 if bound is None else int(bound) + 1
                self._write_chat_row(conn, plain_chat, ordinal, write_messages=True)
                stored = self.ports.load_row(conn, 'chats')
                existing_ids = [
                    str(item[0])
                    for item in conn.execute(
                        'SELECT chat_id FROM workbench_chats ORDER BY ordinal, chat_id'
                    ).fetchall()
                ]
                self.ports.write_row(
                    conn,
                    'chats',
                    self._chat_shell(existing_ids, stored if isinstance(stored, dict) else None),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        return plain_chat

    def delete_chats(
        self,
        db_path: str | Path,
        chat_ids: list[str] | set[str] | tuple[str, ...],
        *,
        clear_fork_parent_id: str = '',
    ) -> int:
        """Delete one or more chats in O(k) without hydrating sibling transcripts."""
        targets = sorted({str(item or '').strip() for item in chat_ids if str(item or '').strip()})
        if not targets:
            return 0
        fork_parent = str(clear_fork_parent_id or '').strip()
        with self.ports.document_write_lock, sqlite_write_lock(db_path):
            conn = _connect(db_path)
            try:
                conn.execute('BEGIN IMMEDIATE')
                placeholders = ','.join('?' for _ in targets)
                deleted = conn.execute(
                    f'DELETE FROM workbench_chats WHERE chat_id IN ({placeholders})',
                    targets,
                ).rowcount
                conn.execute(
                    f'DELETE FROM workbench_chat_messages WHERE chat_id IN ({placeholders})',
                    targets,
                )
                if fork_parent:
                    now = datetime.now(timezone.utc).isoformat()
                    fork_rows = conn.execute(
                        "SELECT chat_id, payload_json FROM workbench_chats "
                        "WHERE json_extract(payload_json, '$.forkedFromChatId') = ?",
                        (fork_parent,),
                    ).fetchall()
                    updates: list[tuple[str, str, str]] = []
                    for child_id, raw_payload in fork_rows:
                        payload = json.loads(str(raw_payload))
                        if not isinstance(payload, dict):
                            continue
                        changed = False
                        for key in ('forkedFromChatId', 'forkedAtMessageId', 'forkMessage'):
                            if key in payload:
                                payload.pop(key, None)
                                changed = True
                        if changed:
                            updates.append((json.dumps(payload, ensure_ascii=False), now, str(child_id)))
                    if updates:
                        conn.executemany(
                            'UPDATE workbench_chats SET payload_json = ?, updated_at = ? WHERE chat_id = ?',
                            updates,
                        )
                if deleted:
                    stored = self.ports.load_row(conn, 'chats')
                    remaining_ids = [
                        str(item[0])
                        for item in conn.execute(
                            'SELECT chat_id FROM workbench_chats ORDER BY ordinal, chat_id'
                        ).fetchall()
                    ]
                    self.ports.write_row(
                        conn,
                        'chats',
                        self._chat_shell(remaining_ids, stored if isinstance(stored, dict) else None),
                    )
                conn.commit()
                return int(deleted)
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()


def read_side_chat_summaries(db_path: str | Path, parent_chat_id: str) -> list[dict[str, Any]]:
    """Read side-chat summaries for one parent conversation via partial index."""
    parent = str(parent_chat_id or '').strip()
    if not parent:
        return []
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT chat_id, payload_json, summary_json FROM workbench_chats "
            "WHERE json_extract(payload_json, '$.kind') = 'side-chat' "
            "AND json_extract(payload_json, '$.parentChatId') = ? "
            "ORDER BY ordinal, chat_id",
            (parent,),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for chat_id, payload_json, summary_json in rows:
            chat = json.loads(str(payload_json))
            if not isinstance(chat, dict):
                continue
            chat['id'] = str(chat_id)
            try:
                summary = json.loads(str(summary_json or '{}'))
            except (TypeError, ValueError, json.JSONDecodeError):
                summary = {}
            chat['_messageProjection'] = summary if isinstance(summary, dict) else {}
            result.append(chat)
        return result
    finally:
        conn.close()


def list_side_chat_ids(db_path: str | Path, parent_chat_id: str) -> list[str]:
    """List side-chat IDs belonging to one parent conversation via partial index."""
    parent = str(parent_chat_id or '').strip()
    if not parent:
        return []
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT chat_id FROM workbench_chats "
            "WHERE json_extract(payload_json, '$.kind') = 'side-chat' "
            "AND json_extract(payload_json, '$.parentChatId') = ? "
            "ORDER BY ordinal, chat_id",
            (parent,),
        ).fetchall()
        return [str(row[0]) for row in rows]
    finally:
        conn.close()


def save_commit_event(conn, target, commit_event):
    if isinstance(commit_event, dict):
        event_id = str(commit_event.get('event_id') or '').strip()
        event_type = str(commit_event.get('type') or '').strip()
        event_chat_id = str(commit_event.get('chat_id') or '').strip()
        turn_id = str(commit_event.get('turn_id') or '').strip()
        run_id = str(commit_event.get('run_id') or '').strip()
        node_id = str(commit_event.get('node_id') or '').strip()
        if (
            not event_id
            or event_type != 'ConversationTurnCommitted'
            or event_chat_id != target
            or not turn_id
            or not run_id
            or not node_id
        ):
            raise ValueError(
                'invalid ConversationTurnCommitted outbox event'
            )
        now = datetime.now(timezone.utc).isoformat()
        payload_json = json.dumps(commit_event, ensure_ascii=False)
        conn.execute(
            '''
            INSERT OR IGNORE INTO workbench_conversation_commit_outbox(
                event_id, chat_id, turn_id, run_id, node_id,
                payload_json, status, attempts, last_error,
                created_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, '', ?, '')
            ''',
            (
                event_id,
                target,
                turn_id,
                run_id,
                node_id,
                payload_json,
                now,
            ),
        )
        stored_event = conn.execute(
            'SELECT chat_id, turn_id, run_id, node_id, payload_json '
            'FROM workbench_conversation_commit_outbox WHERE event_id = ?',
            (event_id,),
        ).fetchone()
        if stored_event != (
            target,
            turn_id,
            run_id,
            node_id,
            payload_json,
        ):
            raise ValueError(
                'conversation commit event id collides with another payload'
            )
