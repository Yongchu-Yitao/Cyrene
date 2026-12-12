"""Cursor reads on the persisted transcript. Ordinals order one chat's rows."""
import json
from contextlib import closing

from .schema import connect


def chat_window(database, chat_id, limit, before=None, after=None):
    with closing(connect(database)) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT payload_json,summary_json FROM workbench_chats WHERE chat_id=?", (chat_id,)).fetchone()
        if row is None:
            return None
        chat = json.loads(row[0])
        chat.update(id=chat_id, _messageProjection=json.loads(row[1]))
        ascending = after is not None
        cursor = after if ascending else before
        comparison = ">" if ascending else "<"
        cutoff = "" if cursor is None else f" AND ordinal {comparison} ?"
        params = (chat_id,) if cursor is None else (chat_id, cursor)
        order = "ASC" if ascending else "DESC"
        rows = db.execute(f"""SELECT ordinal,payload_json FROM workbench_chat_messages
            WHERE chat_id=?{cutoff} ORDER BY ordinal {order} LIMIT ?""", (*params, limit)).fetchall()
        page = rows if ascending else list(reversed(rows))
        chat["messages"] = [json.loads(raw) for _, raw in page]
        chat["_historyOrdinals"] = [ordinal for ordinal, _ in page]
        first, last = (page[0][0], page[-1][0]) if page else (0, 0)
        previous = page and db.execute("SELECT 1 FROM workbench_chat_messages WHERE chat_id=? AND ordinal<? LIMIT 1",
                                      (chat_id, first)).fetchone()
        following = page and db.execute("""SELECT payload_json FROM workbench_chat_messages WHERE chat_id=?
            AND ordinal>? ORDER BY ordinal LIMIT 1""", (chat_id, last)).fetchone()
        chat["historyBefore"] = first if previous else None
        chat["historyAfter"] = last if following else None
        chat["_activityUntil"] = (json.loads(following[0]).get("createdAt") if following else None) or "9999"
        # A single tool-heavy turn can fill the latest page. Locate its user
        # through the partial user index, keeping the ordinal cursors intact.
        if cursor is None and previous and not any(m.get("role") == "user" for m in chat["messages"]):
            anchor = db.execute("""SELECT ordinal,payload_json FROM workbench_chat_messages
                WHERE chat_id=? AND ordinal<? AND json_extract(payload_json,'$.role')='user'
                AND NOT coalesce(json_extract(payload_json,'$.hidden_from_ui'),0)
                AND coalesce(json_extract(payload_json,'$.record_kind'),'') NOT IN ('execution_handoff','execution_outcome')
                ORDER BY ordinal DESC LIMIT 1""", (chat_id, first)).fetchone()
            if anchor:
                chat["_historyAnchorOrdinal"] = anchor[0]
                chat["_historyAnchor"] = json.loads(anchor[1])
        return chat


def home_dialogue(database, chat_id):
    from cyrene.plugins.builtin.cyrene_cards.home_freshness import recent_dialogue
    with closing(connect(database)) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT payload_json FROM workbench_chats WHERE chat_id=?", (chat_id,)).fetchone()
        if row is None:
            return None
        chat = json.loads(row[0])
        chat["id"] = chat_id
        selected = []
        cutoff = ""
        params = (chat_id,)
        while len(selected) < 20:
            rows = db.execute(f"""SELECT ordinal,payload_json FROM workbench_chat_messages
                WHERE chat_id=? {cutoff} AND json_extract(payload_json,'$.role') IN ('user','assistant')
                AND (json_extract(payload_json,'$.role')='user' OR
                  (json_type(payload_json,'$.activityCard') IS NOT 'true' AND
                   json_type(payload_json,'$.notificationCard') IS NOT 'true'))
                ORDER BY ordinal DESC LIMIT 32""", params).fetchall()
            if not rows:
                break
            batch = [json.loads(raw) for _, raw in reversed(rows)]
            # A maintenance turn may cross a page boundary.
            previous = db.execute("""SELECT json_extract(payload_json,'$.agentMessageKind')
                FROM workbench_chat_messages WHERE chat_id=? AND ordinal<?
                AND json_extract(payload_json,'$.role')='user' ORDER BY ordinal DESC LIMIT 1""",
                (chat_id, rows[-1][0])).fetchone()
            if previous and previous[0] == "welcome_refresh":
                batch.insert(0, {"role": "user", "agentMessageKind": "welcome_refresh"})
            selected = recent_dialogue({"messages": batch}) + selected
            if len(rows) < 32:
                break
            cutoff, params = "AND ordinal < ?", (chat_id, rows[-1][0])
        chat["messages"] = selected[-20:]
        return chat


def pinned_dialogue(database, chat_id):
    """Read metadata and the three messages shown by a pinned conversation."""
    with closing(connect(database)) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT payload_json,summary_json FROM workbench_chats WHERE chat_id=?", (chat_id,)).fetchone()
        if row is None:
            return None
        chat = json.loads(row[0])
        chat.update(id=chat_id, _messageProjection=json.loads(row[1]))

        def boundary(role, order):
            rows = db.execute(f"""SELECT payload_json FROM workbench_chat_messages
                WHERE chat_id=? AND json_extract(payload_json,'$.role')=?
                ORDER BY ordinal {order}""", (chat_id, role))
            for (raw,) in rows:
                message = json.loads(raw)
                if message.get("systemInitiated") or message.get("notificationCard"):
                    continue
                if role == "assistant" and message.get("intermediate"):
                    continue
                content = message.get("content")
                if isinstance(content, str) and content.strip():
                    return content
            return ""

        return chat, boundary("user", "ASC"), boundary("user", "DESC"), boundary("assistant", "DESC")
