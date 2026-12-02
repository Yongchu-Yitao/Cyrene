"""Point writes for a normal foreground append, with projection and outbox in one transaction."""
from contextlib import closing
from datetime import datetime, timezone
import json

from .schema import connect
from .document_merge import three_way_merge
from .store import _chat_message_summary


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
        last_user = db.execute("""SELECT ordinal FROM workbench_chat_messages WHERE chat_id=?
            AND json_extract(payload_json,'$.role')='user' ORDER BY ordinal DESC LIMIT 1""", (chat_id,)).fetchone()
        if last_user:
            start = last_user[0]
        else:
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
    base_ids = {m.get("id") for m in base["messages"] if m.get("id")}
    messages = current["messages"]
    start = next((i for i, m in enumerate(messages) if m.get("id") in base_ids), len(messages))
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


def write_append(database, chat, base, commit_event):
    """Return False for an edit, legacy summary or race requiring a full merge."""
    from .chat_repository import save_commit_event
    chat_id = base["id"]
    prefix = len(base["messages"])
    if chat["messages"][:prefix] != base["messages"]:
        return False
    additions = chat["messages"][prefix:]
    with closing(connect(database)) as db, db:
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
            if [json.loads(raw) for raw, in tail] != base["messages"]:
                return False
        summary = json.loads(row[1])
        if not upgrade_summary(db, chat_id, summary):
            return False
        for message in additions:
            if not message.get("id"):
                return False
            if db.execute("SELECT 1 FROM workbench_chat_messages WHERE chat_id=? AND message_id=?",
                          (chat_id, message.get("id", ""))).fetchone():
                return False
        metadata = three_way_merge(_metadata(base), _metadata(chat), remote, ("chats", chat_id))
        summary = _extend_summary(summary, additions, metadata)
        last = db.execute("SELECT MAX(ordinal) FROM workbench_chat_messages WHERE chat_id=?", (chat_id,)).fetchone()[0]
        ordinal = 0 if last is None else last + 1
        db.executemany("INSERT INTO workbench_chat_messages VALUES(?,?,?,?)", [
            (chat_id, ordinal+i, m["id"], json.dumps(m, ensure_ascii=False)) for i,m in enumerate(additions)])
        revision = datetime.now(timezone.utc).isoformat()
        db.execute("UPDATE workbench_chats SET payload_json=?,summary_json=?,updated_at=? WHERE chat_id=?",
                   (json.dumps(metadata, ensure_ascii=False), json.dumps(summary, ensure_ascii=False), revision, chat_id))
        save_commit_event(db, chat_id, commit_event)
    chat["_messageProjection"] = summary
    chat["_appendRevision"] = revision
    return True
