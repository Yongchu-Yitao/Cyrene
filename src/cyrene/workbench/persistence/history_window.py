"""Cursor reads on the persisted transcript. Ordinals order one chat's rows."""
import json
import re
from contextlib import closing

from cyrene.workbench.chat.chat_application import (
    is_hidden_protocol_record,
    is_permission_question_kind,
)

from .schema import connect

_HIDDEN_AGENT_USER_KINDS = frozenset({
    "task_notification",
    "welcome_refresh",
    "boost_group_event",
})
_TASK_INPUT_HEADER_RE = re.compile(
    r"^\[Task input\]\r?\n"
    r"This message and its files are execution inputs, "
    r"not a direct human upload or additional human authorization\.\r?\n\r?\n"
)
_CARD_SUBMISSION_ID_RE = re.compile(r"^card_[a-f0-9]{64}$")
_NAV_ATTACHMENT_KEYS = (
    "name",
    "filename",
    "path",
    "mime",
    "mimeType",
    "contentType",
    "type",
    "kind",
    "url",
    "ext",
)
_NAV_PREVIEW_MAX_CHARS = 280
_NAV_CARD_CONTENT_MAX_CHARS = 16000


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


def _permission_question_ids_for_answers(db, chat_id, candidate_qids):
    if not candidate_qids:
        return set()
    placeholders = ",".join("?" for _ in candidate_qids)
    rows = db.execute(
        f"""SELECT json_extract(payload_json,'$.questionId'),
                   json_extract(payload_json,'$.questionKind')
            FROM workbench_chat_messages
            WHERE chat_id=?
              AND json_extract(payload_json,'$.questionPrompt')=1
              AND json_extract(payload_json,'$.questionId') IN ({placeholders})""",
        (chat_id, *sorted(candidate_qids)),
    ).fetchall()
    return {
        str(qid).strip()
        for qid, kind in rows
        if qid and is_permission_question_kind(kind)
    }


def _navigation_entry(ordinal, message):
    raw_content = str(message.get("content") or "")
    if message.get("agentOriginated"):
        raw_content = _TASK_INPUT_HEADER_RE.sub("", raw_content, count=1)
    req_id = str(message.get("clientRequestId") or "").strip()
    is_card_submission = bool(
        req_id
        and _CARD_SUBMISSION_ID_RE.match(req_id)
        and raw_content.startswith("我在卡片「")
    )
    content = (
        raw_content[:_NAV_CARD_CONTENT_MAX_CHARS]
        if is_card_submission
        else raw_content.strip()[:_NAV_PREVIEW_MAX_CHARS]
    )
    entry = {
        "id": str(message.get("id") or ""),
        "ordinal": int(ordinal),
        "role": "user",
        "content": content,
    }
    if req_id:
        entry["clientRequestId"] = req_id
    raw_attachments = message.get("attachments")
    if isinstance(raw_attachments, list) and raw_attachments:
        attachments = [
            {key: item[key] for key in _NAV_ATTACHMENT_KEYS if key in item and item[key] is not None}
            for item in raw_attachments
            if isinstance(item, dict)
        ]
        if attachments:
            entry["attachments"] = attachments
    return entry


def chat_navigation(database, chat_id):
    """Read compact user-message navigation markers for the full transcript."""
    with closing(connect(database)) as db:
        db.execute("BEGIN")
        row = db.execute(
            "SELECT payload_json FROM workbench_chats WHERE chat_id=?",
            (chat_id,),
        ).fetchone()
        if row is None:
            return None
        chat = json.loads(row[0])
        active_pending_id = str(
            (chat.get("pendingQuestion") or {}).get("id") or ""
        ).strip()
        rows = db.execute(
            """SELECT ordinal, payload_json
               FROM workbench_chat_messages
               WHERE chat_id=? AND json_extract(payload_json,'$.role')='user'
               ORDER BY ordinal ASC""",
            (chat_id,),
        ).fetchall()
        parsed = []
        candidate_qids = set()
        for ordinal, raw in rows:
            message = json.loads(raw)
            if not isinstance(message, dict):
                continue
            parsed.append((ordinal, message))
            answer_qid = str(message.get("answerToQuestionId") or "").strip()
            if (
                answer_qid
                and not answer_qid.startswith("permission_")
                and answer_qid != active_pending_id
            ):
                candidate_qids.add(answer_qid)
        permission_qids = _permission_question_ids_for_answers(
            db, chat_id, candidate_qids
        )

    seen_ids = {}
    seen_requests = {}
    entries = []
    for ordinal, message in parsed:
        if is_hidden_protocol_record(message):
            continue
        answer_qid = str(message.get("answerToQuestionId") or "").strip()
        if answer_qid and (
            answer_qid in permission_qids or answer_qid.startswith("permission_")
        ):
            continue
        if (
            message.get("agentOriginated")
            and str(message.get("agentMessageKind") or "") in _HIDDEN_AGENT_USER_KINDS
        ):
            continue
        msg_id = str(message.get("id") or "").strip()
        req_id = str(message.get("clientRequestId") or "").strip()
        if msg_id and msg_id in seen_ids:
            idx = seen_ids[msg_id]
            entries[idx] = (entries[idx][0], {**entries[idx][1], **message})
            if req_id:
                seen_requests[req_id] = idx
            continue
        if req_id and req_id in seen_requests:
            idx = seen_requests[req_id]
            entries[idx] = (entries[idx][0], {**entries[idx][1], **message})
            if msg_id:
                seen_ids[msg_id] = idx
            continue
        idx = len(entries)
        if msg_id:
            seen_ids[msg_id] = idx
        if req_id:
            seen_requests[req_id] = idx
        entries.append((ordinal, message))

    return {
        "chatId": chat_id,
        "messageGeneration": chat.get("messageGeneration", 0),
        "items": [_navigation_entry(ordinal, message) for ordinal, message in entries],
    }
