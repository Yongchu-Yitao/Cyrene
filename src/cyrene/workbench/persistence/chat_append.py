"""Point writes for a normal foreground append, with projection and outbox in one transaction."""
from contextlib import closing
from datetime import datetime, timezone
import json

from .schema import connect, sqlite_write_lock
from .document_merge import three_way_merge
from .store import _DOCUMENT_WRITE_LOCK, _chat_message_summary


def read_append_base(database, chat_id):
    with closing(connect(database)) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT payload_json,summary_json,updated_at FROM workbench_chats WHERE chat_id=?", (chat_id,)).fetchone()
        if not row:
            return None
        chat = json.loads(row[0])
        summary = json.loads(row[1])
        chat.update(id=chat_id, _messageProjection=summary, _appendRevision=row[2])
        # The previous user is sufficient for first-message detection. Retain the
        # current turn's tail for timeline reconciliation and idempotent retries.
        # Skip mid-turn guidance/interruption user rows so pre-guidance live
        # checkpoints of the active run remain inside the append window.
        user_rows = db.execute("""SELECT ordinal, payload_json FROM workbench_chat_messages WHERE chat_id=?
            AND json_extract(payload_json,'$.role')='user' ORDER BY ordinal DESC LIMIT 16""", (chat_id,)).fetchall()
        start = None
        for ord_val, raw_user in user_rows:
            parsed = json.loads(raw_user)
            if isinstance(parsed, dict) and not parsed.get("guidance") and not parsed.get("interruption"):
                start = ord_val
                break
        if start is None and user_rows:
            start = user_rows[-1][0]
        if start is None:
            last = db.execute("SELECT max(ordinal) FROM workbench_chat_messages WHERE chat_id=?", (chat_id,)).fetchone()[0]
            start = max(0, (last or 0) - 63)
        chat["_appendOrdinal"] = start
        chat["messages"] = [json.loads(raw) for raw, in db.execute("""SELECT payload_json
            FROM workbench_chat_messages WHERE chat_id=? AND ordinal>=? ORDER BY ordinal""",
            (chat_id, start))]
        return chat


def _metadata(chat):
    return {k: v for k, v in chat.items() if k not in ("messages", "_appendRevision", "_appendOrdinal", "_messageProjection")}


def merge_tail(base, local, current):
    """A window owns only the tail. Preserve the unobserved prefix verbatim."""
    chat_id = base["id"]
    window_ids = {
        m.get("id")
        for source in (base["messages"], local["messages"])
        for m in source
        if isinstance(m, dict) and m.get("id")
    }
    messages = current["messages"]
    start = next((i for i, m in enumerate(messages) if m.get("id") in window_ids), len(messages))
    existing = messages[start:]
    # Remote ordering wins ties for concurrent or undated appends.
    tail = three_way_merge(base["messages"], local["messages"], existing, ("chats", chat_id, "messages"))
    order = {m.get("id"): i for i, m in enumerate(existing)}
    tail.sort(key=lambda m: (m.get("createdAt") or m.get("startedAt") or "", order.get(m.get("id"), len(order))))
    merged = three_way_merge(_metadata(base), _metadata(local), _metadata(current), ("chats", chat_id))
    return {**merged, "messages": [*messages[:start], *tail]}


def _extend_summary(summary, additions, metadata):
    delta = _chat_message_summary({"messages": additions})
    usage = {key: value + delta["usage"][key] for key, value in summary["usage"].items()}
    raw_total = summary["rawTotalTokens"] + delta["rawTotalTokens"]
    usage["total_tokens"] = raw_total or usage["prompt_tokens"] + usage["completion_tokens"]
    first_user = summary["firstUserMessage"] or delta["firstUserMessage"]
    latest = any(isinstance(m.get(k), dict) for m in additions for k in ("usage", "latestRequestUsage"))
    return {**summary, "messageCount": summary["messageCount"] + len(additions),
            "firstMessage": first_user or summary["firstMessage"] or delta["firstMessage"],
            "firstUserMessage": first_user, "rawTotalTokens": raw_total,
            "preview": delta["preview"] or summary["preview"], "usage": usage,
            "latestUsage": delta["latestUsage"] if latest else summary["latestUsage"],
            "completedTurnCount": metadata.get("completedTurnCount", summary["completedTurnCount"] + delta["completedTurnCount"])}


def upgrade_summary(db, chat_id, summary):
    """Enrich an older projection without loading its transcript into memory."""
    if not all(key in summary for key in ("usage", "latestUsage", "messageCount", "completedTurnCount")):
        return False
    if "firstUserMessage" not in summary:
        rows = db.execute("""SELECT json_extract(payload_json,'$.content') FROM workbench_chat_messages
            WHERE chat_id=? AND json_extract(payload_json,'$.role')='user' ORDER BY ordinal""", (chat_id,))
        summary["firstUserMessage"] = next((str(raw).strip().replace("\n", " ")[:80]
                                            for raw, in rows if str(raw or "").strip()), "")
    if "rawTotalTokens" not in summary:
        usage = summary["usage"]
        total = usage["total_tokens"]
        if total and total == usage["prompt_tokens"] + usage["completion_tokens"]:
            total = 0
            rows = db.execute("""SELECT json_extract(payload_json,'$.usage.total_tokens')
                FROM workbench_chat_messages WHERE chat_id=?
                AND json_type(payload_json,'$.usage.total_tokens') IS NOT NULL""", (chat_id,))
            for raw, in rows:
                try:
                    total += int(raw or 0)
                except (ValueError, TypeError):
                    pass
        summary["rawTotalTokens"] = total
    return True


def _is_metric_free_checkpoint(message):
    return (
        isinstance(message, dict)
        and str(message.get("role") or "") != "user"
        and not isinstance(message.get("usage"), dict)
        and not isinstance(message.get("latestRequestUsage"), dict)
        and "processingDurationMs" not in message
    )


def _preview_of(messages):
    for message in reversed(messages):
        content = str(message.get("content") or "").strip()
        if content:
            return content.replace("\n", " ")[:80]
    return ""


def write_append(database, chat, base, commit_event):
    """Return False for an edit, legacy summary or race requiring a full merge.

    Supports both pure appends and in-place tail updates inside the current turn
    window (e.g. finalizing live-checkpointed timeline records) without loading
    or three-way-merging the full transcript.
    """
    from .chat_repository import save_commit_event
    chat_id = base["id"]
    base_messages = base["messages"]
    local_messages = chat["messages"]
    prefix = len(base_messages)
    changed_from = 0
    limit = min(prefix, len(local_messages))
    while changed_from < limit and local_messages[changed_from] == base_messages[changed_from]:
        changed_from += 1
    replaced = base_messages[changed_from:]
    additions = local_messages[changed_from:]
    if replaced:
        if not all(_is_metric_free_checkpoint(item) for item in replaced):
            return False
        if _preview_of(replaced) and not _preview_of(additions):
            return False
    seen_ids = set()
    for message in additions:
        mid = str(message.get("id") or "")
        if not mid or mid in seen_ids:
            return False
        seen_ids.add(mid)

    with _DOCUMENT_WRITE_LOCK, sqlite_write_lock(database), closing(connect(database)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT payload_json,summary_json,updated_at FROM workbench_chats WHERE chat_id=?", (chat_id,)).fetchone()
        if row is None:
            return False
        remote = json.loads(row[0])
        if row[2] != base["_appendRevision"]:
            if remote.get("messageGeneration", 0) != base.get("messageGeneration", 0):
                raise RuntimeError("Conversation was cleared during the turn")
            # Metadata writes do not invalidate a still-identical transcript tail.
            tail = db.execute("""SELECT payload_json FROM workbench_chat_messages
                WHERE chat_id=? AND ordinal>=? ORDER BY ordinal LIMIT ?""",
                (chat_id, base["_appendOrdinal"], prefix + 1)).fetchall()
            if [json.loads(raw) for raw, in tail] != base_messages:
                return False
        summary = json.loads(row[1])
        if not upgrade_summary(db, chat_id, summary):
            return False
        if replaced:
            cut_ordinal = int(base["_appendOrdinal"]) + changed_from
            for message in additions:
                if db.execute(
                    "SELECT 1 FROM workbench_chat_messages WHERE chat_id=? AND ordinal<? AND message_id=? LIMIT 1",
                    (chat_id, cut_ordinal, message["id"]),
                ).fetchone():
                    return False
        else:
            for message in additions:
                if db.execute(
                    "SELECT 1 FROM workbench_chat_messages WHERE chat_id=? AND message_id=? LIMIT 1",
                    (chat_id, message["id"]),
                ).fetchone():
                    return False
        metadata = three_way_merge(_metadata(base), _metadata(chat), remote, ("chats", chat_id))
        if replaced:
            summary = {**summary, "messageCount": max(0, int(summary["messageCount"]) - len(replaced))}
        summary = _extend_summary(summary, additions, metadata)
        if replaced:
            ordinal = int(base["_appendOrdinal"]) + changed_from
            db.execute("DELETE FROM workbench_chat_messages WHERE chat_id=? AND ordinal>=?", (chat_id, ordinal))
        else:
            last = db.execute("SELECT MAX(ordinal) FROM workbench_chat_messages WHERE chat_id=?", (chat_id,)).fetchone()[0]
            ordinal = 0 if last is None else last + 1
        if additions:
            db.executemany("INSERT INTO workbench_chat_messages VALUES(?,?,?,?)", [
                (chat_id, ordinal + i, m["id"], json.dumps(m, ensure_ascii=False)) for i, m in enumerate(additions)])
        revision = datetime.now(timezone.utc).isoformat()
        db.execute("UPDATE workbench_chats SET payload_json=?,summary_json=?,updated_at=? WHERE chat_id=?",
                   (json.dumps(metadata, ensure_ascii=False), json.dumps(summary, ensure_ascii=False), revision, chat_id))
        save_commit_event(db, chat_id, commit_event)
    chat["_messageProjection"] = summary
    chat["_appendRevision"] = revision
    return True


def _activity_cards_conflict(entry, last_msg):
    if not (entry.get("activityCard") and isinstance(last_msg, dict) and last_msg.get("activityCard")):
        return False
    if not (entry.get("timelineVersion") and last_msg.get("timelineVersion")):
        return True
    e_ids = {t.get("toolCallId") or t.get("tool_call_id") for t in (entry.get("trace") or ()) if isinstance(t, dict)} - {None, ""}
    l_ids = {t.get("toolCallId") or t.get("tool_call_id") for t in (last_msg.get("trace") or ()) if isinstance(t, dict)} - {None, ""}
    return not e_ids or not l_ids or bool(e_ids & l_ids)


def upsert_live_message(database, chat_id, entry):
    """O(1) point upsert for a live-checkpointed timeline message.

    Returns True when persisted (or safely skipped as missing/unchanged), and
    False when an edge case (out-of-order timestamp, legacy summary, usage
    modification, or deduplication conflict) requires a full ``mutate_chat``.
    """
    from cyrene.workbench.chat.chat_application import (
        message_event_time,
        restore_bash_trace_details,
        utc_now_iso,
    )

    target = str(chat_id or "").strip()
    message_id = str(entry.get("id") or "").strip() if isinstance(entry, dict) else ""
    if not target or not message_id or not _is_metric_free_checkpoint(entry):
        return False

    with closing(connect(database)) as db:
        if db.execute("SELECT 1 FROM workbench_chats WHERE chat_id=?", (target,)).fetchone() is None:
            return True
        with _DOCUMENT_WRITE_LOCK, sqlite_write_lock(database), db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload_json, summary_json FROM workbench_chats WHERE chat_id=?",
                (target,),
            ).fetchone()
            if row is None:
                return True
            metadata = json.loads(row[0])
            summary = json.loads(row[1])
            if not upgrade_summary(db, target, summary):
                return False

            model_status = entry.get("modelStatus") if isinstance(entry.get("modelStatus"), dict) else {}
            switched_model = (
                str(model_status.get("model") or "").strip()
                if str(model_status.get("status") or "") == "switched"
                else ""
            )
            new_updated_at = str(entry.get("createdAt") or metadata.get("updatedAt") or utc_now_iso())

            existing_row = db.execute(
                "SELECT ordinal, payload_json FROM workbench_chat_messages WHERE chat_id=? AND message_id=? LIMIT 1",
                (target, message_id),
            ).fetchone()
            if existing_row is not None:
                ordinal, raw_existing = existing_row
                existing = json.loads(raw_existing)
                if not _is_metric_free_checkpoint(existing):
                    return False
                merged = {**existing, **entry}
                restore_bash_trace_details(merged, existing)
                meta_changed = (
                    (bool(switched_model) and metadata.get("lastModel") != switched_model)
                    or metadata.get("updatedAt") != new_updated_at
                )
                if merged == existing and not meta_changed:
                    return True
                db.execute(
                    "UPDATE workbench_chat_messages SET payload_json=? WHERE chat_id=? AND ordinal=?",
                    (json.dumps(merged, ensure_ascii=False), target, ordinal),
                )
                new_preview = _preview_of([merged])
                if new_preview:
                    max_ord = db.execute(
                        "SELECT MAX(ordinal) FROM workbench_chat_messages WHERE chat_id=?",
                        (target,),
                    ).fetchone()[0]
                    if max_ord == ordinal:
                        summary["preview"] = new_preview
            else:
                last_row = db.execute(
                    "SELECT ordinal, payload_json FROM workbench_chat_messages WHERE chat_id=? ORDER BY ordinal DESC LIMIT 1",
                    (target,),
                ).fetchone()
                if last_row is not None:
                    last_msg = json.loads(last_row[1])
                    entry_time = message_event_time(entry)
                    last_time = message_event_time(last_msg) if isinstance(last_msg, dict) else None
                    if entry_time is not None and last_time is not None and entry_time < last_time:
                        return False
                    if _activity_cards_conflict(entry, last_msg):
                        return False
                    next_ordinal = int(last_row[0]) + 1
                else:
                    next_ordinal = 0
                db.execute(
                    "INSERT INTO workbench_chat_messages(chat_id, ordinal, message_id, payload_json) VALUES (?,?,?,?)",
                    (target, next_ordinal, message_id, json.dumps(entry, ensure_ascii=False)),
                )
                summary = _extend_summary(summary, [entry], metadata)

            if switched_model:
                metadata["lastModel"] = switched_model
            metadata["updatedAt"] = new_updated_at
            revision = datetime.now(timezone.utc).isoformat()
            db.execute(
                "UPDATE workbench_chats SET payload_json=?, summary_json=?, updated_at=? WHERE chat_id=?",
                (json.dumps(metadata, ensure_ascii=False), json.dumps(summary, ensure_ascii=False), revision, target),
            )
    return True


def remove_live_message(database, chat_id, message_id):
    """O(1) removal for a replaced live-checkpointed timeline message."""
    target = str(chat_id or "").strip()
    mid = str(message_id or "").strip()
    if not target or not mid:
        return True
    with closing(connect(database)) as db:
        if db.execute("SELECT 1 FROM workbench_chats WHERE chat_id=?", (target,)).fetchone() is None:
            return True
        with _DOCUMENT_WRITE_LOCK, sqlite_write_lock(database), db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT ordinal, payload_json FROM workbench_chat_messages WHERE chat_id=? AND message_id=? LIMIT 1",
                (target, mid),
            ).fetchone()
            if existing is None:
                return True
            ordinal, raw_payload = existing
            msg = json.loads(raw_payload)
            if not _is_metric_free_checkpoint(msg):
                return False
            max_ord = db.execute(
                "SELECT MAX(ordinal) FROM workbench_chat_messages WHERE chat_id=?",
                (target,),
            ).fetchone()[0]
            if max_ord != ordinal:
                return False
            row = db.execute("SELECT summary_json FROM workbench_chats WHERE chat_id=?", (target,)).fetchone()
            if row is None:
                return True
            summary = json.loads(row[0])
            if not upgrade_summary(db, target, summary):
                return False
            db.execute(
                "DELETE FROM workbench_chat_messages WHERE chat_id=? AND ordinal=?",
                (target, ordinal),
            )
            summary["messageCount"] = max(0, int(summary["messageCount"]) - 1)
            if _preview_of([msg]):
                prev_rows = db.execute(
                    "SELECT payload_json FROM workbench_chat_messages WHERE chat_id=? ORDER BY ordinal DESC LIMIT 16",
                    (target,),
                ).fetchall()
                summary["preview"] = _preview_of([json.loads(r[0]) for r in reversed(prev_rows)])
            db.execute(
                "UPDATE workbench_chats SET summary_json=?, updated_at=? WHERE chat_id=?",
                (json.dumps(summary, ensure_ascii=False), datetime.now(timezone.utc).isoformat(), target),
            )
    return True
