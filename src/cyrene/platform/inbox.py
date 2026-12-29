"""Agent Inbox System -- file-system-level agent-to-agent communication.

Each agent has an inbox directory:

    data/inbox/{agent_name}/
        msg_001.json   -- message file
        msg_002.json   -- message file
        .unread        -- counter file (integer)

Message format::

    {
        "message_id": "msg_001",
        "from": "agent_a",
        "to": "agent_b",
        "type": "message" | "task_result" | "question" | "guidance",
        "content": "...",
        "timestamp": "2026-05-11T12:00:00"
    }
"""

import heapq
import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from cyrene.config import DATA_DIR

logger = logging.getLogger(__name__)

INBOX_DIR = DATA_DIR / "inbox"
_INBOX_LOCK = threading.RLock()
# Stat-validated caches keyed by str(inbox_dir):
# _UNREAD_CACHE: path_str -> (dir_mtime_ns, unread_mtime_ns, unread_size, count)
# _NO_MSG_CACHE: path_str -> dir_mtime_ns (dir exists with zero msg_*.json files)
_UNREAD_CACHE: dict[str, tuple[int, int, int, int]] = {}
_NO_MSG_CACHE: dict[str, int] = {}
# path_str -> (dir_mtime_ns, unread_mtime_ns, unread_size, next_seq, unread_count, dedup_map)
_INBOX_STATE_CACHE: dict[str, tuple[int, int, int, int, int, dict[str, dict]]] = {}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _inbox_path(agent_name: str, session_id: str = "") -> Path:
    if session_id:
        return INBOX_DIR / session_id / agent_name
    return INBOX_DIR / agent_name


def _unread_path(agent_name: str, session_id: str = "") -> Path:
    return _inbox_path(agent_name, session_id) / ".unread"


def _next_msg_id(agent_name: str, session_id: str = "") -> str:
    """Generate the next monotonically increasing message ID (msg_001, ...)."""
    inbox = _inbox_path(agent_name, session_id)
    existing = sorted(inbox.glob("msg_*.json"))
    if not existing:
        return "msg_001"
    nums: list[int] = []
    for p in existing:
        try:
            nums.append(int(p.stem.split("_")[1]))
        except (IndexError, ValueError):
            continue
    next_num = max(nums) + 1 if nums else 1
    return f"msg_{next_num:03d}"


def _read_unread(agent_name: str, session_id: str = "") -> int:
    """Read the current unread counter."""
    path = _unread_path(agent_name, session_id)
    try:
        if path.exists():
            return int(path.read_text(encoding="utf-8").strip())
    except Exception:
        logger.exception("Failed to read unread count for %s", agent_name)
    return 0


def _write_unread(agent_name: str, count: int, session_id: str = "") -> None:
    """Write the unread counter."""
    path = _unread_path(agent_name, session_id)
    temporary = path.with_name(f"{path.name}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(str(count), encoding="utf-8")
        temporary.replace(path)
    except Exception:
        logger.exception("Failed to write unread count for %s", agent_name)
        raise


def _write_message(path: Path, message: dict) -> None:
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(
        json.dumps(message, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)


def _message_file_sort_key(path: Path) -> tuple[int, str]:
    try:
        sequence = int(path.stem.rsplit("_", 1)[1])
    except (IndexError, ValueError):
        sequence = -1
    return sequence, path.name


def _invalidate_cache(inbox_dir: Path | None = None) -> None:
    if inbox_dir is None:
        _UNREAD_CACHE.clear()
        _NO_MSG_CACHE.clear()
        _INBOX_STATE_CACHE.clear()
        return
    key = str(inbox_dir)
    _UNREAD_CACHE.pop(key, None)
    _NO_MSG_CACHE.pop(key, None)
    _INBOX_STATE_CACHE.pop(key, None)


def _cached_inbox_state(inbox_dir: Path) -> tuple[int, int, dict[str, dict]] | None:
    key = str(inbox_dir)
    cached = _INBOX_STATE_CACHE.get(key)
    if cached is None:
        return None
    try:
        dir_st = os.stat(key)
        unread_st = os.stat(os.path.join(key, ".unread"))
    except OSError:
        _INBOX_STATE_CACHE.pop(key, None)
        return None
    if cached[0] == dir_st.st_mtime_ns and cached[1] == unread_st.st_mtime_ns and cached[2] == unread_st.st_size:
        return cached[3], cached[4], cached[5]
    _INBOX_STATE_CACHE.pop(key, None)
    return None


def _record_inbox_state(inbox_dir: Path, next_seq: int, unread_count: int, dedup_map: dict[str, dict]) -> None:
    key = str(inbox_dir)
    try:
        dir_st = os.stat(key)
        unread_st = os.stat(os.path.join(key, ".unread"))
    except OSError:
        _INBOX_STATE_CACHE.pop(key, None)
        return
    if len(_INBOX_STATE_CACHE) >= 256:
        _INBOX_STATE_CACHE.clear()
    _INBOX_STATE_CACHE[key] = (dir_st.st_mtime_ns, unread_st.st_mtime_ns, unread_st.st_size, next_seq, unread_count, dedup_map)


def _next_seq_from_records(records: list[tuple[Path, dict]]) -> int:
    max_num = 0
    for path, _message in records:
        try:
            num = int(path.stem.split("_")[1])
            if num > max_num:
                max_num = num
        except (IndexError, ValueError):
            continue
    return max_num + 1


def _build_dedup_map(records: list[tuple[Path, dict]]) -> dict[str, dict]:
    dedup_map: dict[str, dict] = {}
    for _path, message in records:
        dkey = str(message.get("dedup_key") or "")
        if dkey and dkey not in dedup_map:
            dedup_map[dkey] = message
    return dedup_map


def _record_unread_cache(inbox_dir: Path, count: int) -> None:
    key = str(inbox_dir)
    try:
        dir_st = os.stat(key)
        unread_st = os.stat(os.path.join(key, ".unread"))
    except OSError:
        _UNREAD_CACHE.pop(key, None)
        return
    if len(_UNREAD_CACHE) >= 512:
        _UNREAD_CACHE.clear()
    _UNREAD_CACHE[key] = (
        dir_st.st_mtime_ns,
        unread_st.st_mtime_ns,
        unread_st.st_size,
        count,
    )


def _cached_unread_count(inbox_dir: Path) -> int | None:
    key = str(inbox_dir)
    cached = _UNREAD_CACHE.get(key)
    if cached is None:
        return None
    try:
        dir_st = os.stat(key)
        unread_st = os.stat(os.path.join(key, ".unread"))
    except OSError:
        _UNREAD_CACHE.pop(key, None)
        return None
    if (
        cached[0] == dir_st.st_mtime_ns
        and cached[1] == unread_st.st_mtime_ns
        and cached[2] == unread_st.st_size
    ):
        return cached[3]
    _UNREAD_CACHE.pop(key, None)
    return None


def _scan_msg_paths(inbox_dir: Path) -> list[Path]:
    """Fast os.scandir listing of msg_*.json sorted by numeric sequence."""
    key = str(inbox_dir)
    entries: list[Path] = []
    try:
        with os.scandir(key) as it:
            for entry in it:
                name = entry.name
                if name.startswith("msg_") and name.endswith(".json"):
                    entries.append(Path(entry.path))
    except OSError:
        return []
    entries.sort(key=_message_file_sort_key)
    return entries


def _iter_message_files(agent_name: str, session_id: str = "") -> Iterable[Path]:
    return _scan_msg_paths(_inbox_path(agent_name, session_id))


def _load_messages_from_files(msg_files: Iterable[Path]) -> list[dict]:
    messages: list[dict] = []
    for msg_file in msg_files:
        try:
            data = json.loads(msg_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                messages.append(data)
        except Exception:
            logger.exception("Failed to read inbox message %s", msg_file.name)
    return messages


def _message_records(
    agent_name: str,
    session_id: str = "",
) -> list[tuple[Path, dict]]:
    records: list[tuple[Path, dict]] = []
    for path in _iter_message_files(agent_name, session_id):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                records.append((path, data))
        except Exception:
            logger.exception("Failed to read inbox message %s", path.name)
    return records


def _ensure_read_states(
    agent_name: str,
    session_id: str = "",
) -> list[tuple[Path, dict]]:
    """Migrate counter-only messages to durable per-message read state."""

    records = _message_records(agent_name, session_id)
    legacy_unread = max(0, _read_unread(agent_name, session_id))
    legacy_unread_paths = {
        path for path, _message in records[-legacy_unread:]
    } if legacy_unread else set()
    for path, message in records:
        changed = False
        if "read" not in message:
            message["read"] = path not in legacy_unread_paths
            changed = True
        if "delivery_ready" not in message:
            message["delivery_ready"] = True
            changed = True
        if changed:
            _write_message(path, message)
    return records


def _sync_unread_counter(
    agent_name: str,
    records: Iterable[tuple[Path, dict]],
    session_id: str = "",
) -> int:
    count = sum(1 for _path, message in records if message.get("read") is not True)
    inbox_dir = _inbox_path(agent_name, session_id)
    unread_file = inbox_dir / ".unread"
    count_text = str(count)
    already_synced = False
    try:
        if unread_file.is_file() and unread_file.read_text(encoding="utf-8").strip() == count_text:
            already_synced = True
    except OSError:
        already_synced = False
    if not already_synced:
        try:
            _write_unread(agent_name, count, session_id)
        except Exception:
            # The counter is now only a compatibility cache. Per-message state is
            # authoritative, so a failed cache write cannot hide a durable message.
            pass
    _NO_MSG_CACHE.pop(str(inbox_dir), None)
    _record_unread_cache(inbox_dir, count)
    return count


def _read_unread_messages(agent_name: str, session_id: str = "") -> list[dict]:
    records = _ensure_read_states(agent_name, session_id)
    _sync_unread_counter(agent_name, records, session_id)
    return [
        message
        for _path, message in records
        if message.get("read") is not True
    ]


def _read_unread_messages_readonly(agent_name: str, session_id: str = "") -> list[dict]:
    """Read unread messages without creating directories or rewriting .unread."""
    inbox_dir = _inbox_path(agent_name, session_id)
    msg_paths = _scan_msg_paths(inbox_dir)
    if not msg_paths:
        return []
    records: list[tuple[Path, dict]] = []
    needs_legacy = False
    for path in msg_paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                records.append((path, data))
                if "read" not in data:
                    needs_legacy = True
        except Exception:
            logger.exception("Failed to read inbox message %s", path.name)
    if not needs_legacy:
        return [message for _path, message in records if message.get("read") is not True]
    legacy_unread = max(0, _read_unread(agent_name, session_id))
    legacy_unread_paths = (
        {path for path, _message in records[-legacy_unread:]}
        if legacy_unread
        else set()
    )
    unread: list[dict] = []
    for path, message in records:
        is_read = message.get("read")
        if is_read is None:
            if path in legacy_unread_paths:
                unread.append(message)
        elif is_read is not True:
            unread.append(message)
    return unread


def _message_for_dedup_key(
    agent_name: str,
    dedup_key: str,
    session_id: str = "",
) -> dict | None:
    if not dedup_key:
        return None
    for message in _load_messages_from_files(
        _iter_message_files(agent_name, session_id)
    ):
        if str(message.get("dedup_key") or "") == dedup_key:
            return message
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def ensure_inbox(agent_name: str, session_id: str = "") -> Path:
    """Make sure the inbox directory for *agent_name* exists."""
    path = _inbox_path(agent_name, session_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _resolve_dedup_hit(
    inbox_dir: Path,
    to_agent: str,
    session_id: str,
    existing: dict,
    existing_records: list[tuple[Path, dict]] | None,
    next_seq: int,
    unread_count: int,
    dedup_map: dict[str, dict],
) -> str:
    existing_id = str(existing.get("message_id") or "")
    if not existing_id:
        raise RuntimeError("deduplicated inbox message has no message_id")
    if existing.get("delivery_ready") is False:
        existing["delivery_ready"] = True
        existing["read"] = False
        _write_message(inbox_dir / f"{existing_id}.json", existing)
        unread_count += 1
        try:
            _write_unread(to_agent, unread_count, session_id)
        except Exception:
            _INBOX_STATE_CACHE.pop(str(inbox_dir), None)
        else:
            _record_inbox_state(inbox_dir, next_seq, unread_count, dedup_map)
        _record_unread_cache(inbox_dir, unread_count)
    elif existing_records is not None:
        _sync_unread_counter(to_agent, existing_records, session_id)
        _record_inbox_state(inbox_dir, next_seq, unread_count, dedup_map)
    return existing_id


async def send_message(
    from_agent: str,
    to_agent: str,
    msg_type: str,
    content: str,
    round_id: str = "",
    priority: str = "normal",
    in_reply_to: str = "",
    session_id: str = "",
    dedup_key: str = "",
) -> str:
    """Send a message to *to_agent*'s inbox and return the generated message_id."""
    try:
        with _INBOX_LOCK:
            inbox_dir = ensure_inbox(to_agent, session_id)
            norm_dedup = str(dedup_key or "")
            cached_state = _cached_inbox_state(inbox_dir)
            if cached_state is not None:
                next_seq, unread_count, dedup_map = cached_state
                existing = dedup_map.get(norm_dedup) if norm_dedup else None
                existing_records = None
            else:
                existing_records = _ensure_read_states(to_agent, session_id)
                dedup_map = _build_dedup_map(existing_records)
                existing = dedup_map.get(norm_dedup) if norm_dedup else None
                next_seq = _next_seq_from_records(existing_records)
                unread_count = sum(1 for _p, m in existing_records if m.get("read") is not True)

            if existing is not None:
                return _resolve_dedup_hit(inbox_dir, to_agent, session_id, existing, existing_records, next_seq, unread_count, dedup_map)

            msg_id = f"msg_{next_seq:03d}"
            summary = content[:120].replace("\n", " ").strip() + ("..." if len(content) > 120 else "")
            message = {
                "message_id": msg_id, "from": from_agent, "to": to_agent, "type": msg_type,
                "content": content, "timestamp": datetime.now(timezone.utc).isoformat(),
                "summary": summary, "priority": priority, "delivery_ready": True, "read": False,
            }
            if round_id:
                message["round_id"] = round_id
            if in_reply_to:
                message["in_reply_to"] = in_reply_to
            if norm_dedup:
                message["dedup_key"] = norm_dedup
            _write_message(inbox_dir / f"{msg_id}.json", message)
            new_unread = unread_count + 1
            write_ok = True
            try:
                _write_unread(to_agent, new_unread, session_id)
            except Exception:
                write_ok = False
            _NO_MSG_CACHE.pop(str(inbox_dir), None)
            _record_unread_cache(inbox_dir, new_unread)
            if norm_dedup:
                dedup_map[norm_dedup] = message
            if write_ok:
                _record_inbox_state(inbox_dir, next_seq + 1, new_unread, dedup_map)
            else:
                _INBOX_STATE_CACHE.pop(str(inbox_dir), None)
        logger.info("Message %s sent from %s to %s (type=%s priority=%s)", msg_id, from_agent, to_agent, msg_type, priority)
    except Exception:
        logger.exception("Failed to send message from %s to %s", from_agent, to_agent)
        msg_id = ""
    return msg_id


def has_unread_messages(agent_name: str, session_id: str = "") -> bool:
    """Fast read-only unread check that never creates dirs or writes .unread."""
    inbox_dir = _inbox_path(agent_name, session_id)
    key = str(inbox_dir)
    try:
        dir_st = os.stat(key)
    except OSError:
        return False
    with _INBOX_LOCK:
        if _NO_MSG_CACHE.get(key) == dir_st.st_mtime_ns:
            return False
        cached = _cached_unread_count(inbox_dir)
        if cached is not None:
            return cached > 0
        msg_paths = _scan_msg_paths(inbox_dir)
        if not msg_paths:
            if len(_NO_MSG_CACHE) >= 512:
                _NO_MSG_CACHE.clear()
            _NO_MSG_CACHE[key] = dir_st.st_mtime_ns
            return False
        unread = _read_unread_messages_readonly(agent_name, session_id)
        _record_unread_cache(inbox_dir, len(unread))
        return bool(unread)


def get_unread_count(agent_name: str, session_id: str = "") -> int:
    """Return the number of unread messages for *agent_name*."""
    inbox_dir = _inbox_path(agent_name, session_id)
    with _INBOX_LOCK:
        cached = _cached_unread_count(inbox_dir)
        if cached is not None:
            return cached
        return len(_read_unread_messages(agent_name, session_id))


async def mark_all_read(agent_name: str, session_id: str = "") -> None:
    """Reset the unread counter to zero without touching message files.

    Messages on disk are kept as a permanent log; only the unread counter
    is reset so subsequent inbox injections show 0 new messages.
    """
    with _INBOX_LOCK:
        records = _ensure_read_states(agent_name, session_id)
        for path, message in records:
            if message.get("read") is not True:
                message["read"] = True
                _write_message(path, message)
        _sync_unread_counter(agent_name, records, session_id)
        _INBOX_STATE_CACHE.pop(str(_inbox_path(agent_name, session_id)), None)


async def mark_read_count(agent_name: str, count: int = 1, session_id: str = "") -> None:
    """Acknowledge the oldest unread inbox messages for *agent_name*.

    Unread messages are always interpreted as the oldest entries inside the
    trailing unread tail. Decrementing the unread counter therefore advances
    the read cursor without mutating message log files on disk.
    """
    if count <= 0:
        return
    with _INBOX_LOCK:
        records = _ensure_read_states(agent_name, session_id)
        remaining = int(count)
        for path, message in records:
            if remaining <= 0:
                break
            if message.get("read") is True:
                continue
            message["read"] = True
            _write_message(path, message)
            remaining -= 1
        _sync_unread_counter(agent_name, records, session_id)
        _INBOX_STATE_CACHE.pop(str(_inbox_path(agent_name, session_id)), None)


async def clear_inbox(agent_name: str, session_id: str = "") -> None:
    """Delete all message files and reset unread state for one inbox."""
    with _INBOX_LOCK:
        ensure_inbox(agent_name, session_id)
        for msg_file in _iter_message_files(agent_name, session_id):
            try:
                msg_file.unlink()
            except FileNotFoundError:
                continue
        unread_path = _unread_path(agent_name, session_id)
        if unread_path.exists():
            try:
                unread_path.unlink()
            except FileNotFoundError:
                pass
        _invalidate_cache(_inbox_path(agent_name, session_id))


async def clear_all_inboxes(session_id: str = "") -> None:
    """Delete every inbox directory and unread counter under the inbox root.

    When *session_id* is provided, only that session's inbox tree is cleared.
    Otherwise the entire ``inbox/`` directory tree is wiped.
    """
    import shutil

    with _INBOX_LOCK:
        _invalidate_cache(None)
        if session_id:
            session_dir = INBOX_DIR / session_id
            if session_dir.exists():
                # Session inbox contains per-agent subdirectories, not plain files.
                # shutil.rmtree handles the nested structure correctly on all platforms.
                shutil.rmtree(session_dir, ignore_errors=True)
            return
        # Clear all inboxes (legacy behavior)
        if INBOX_DIR.exists():
            for inbox_dir in sorted(path for path in INBOX_DIR.iterdir() if path.is_dir()):
                for path in inbox_dir.glob("*"):
                    try:
                        path.unlink()
                    except (FileNotFoundError, OSError):
                        continue
                try:
                    inbox_dir.rmdir()
                except (FileNotFoundError, OSError):
                    continue
        INBOX_DIR.mkdir(parents=True, exist_ok=True)


async def read_messages(agent_name: str, mark_read: bool = True, session_id: str = "") -> list[dict]:
    """Read all messages currently in *agent_name*'s inbox.

    When *mark_read* is ``True`` (the default) the unread counter is reset
    to zero after reading.
    """
    with _INBOX_LOCK:
        ensure_inbox(agent_name, session_id)
        records = _ensure_read_states(agent_name, session_id)
        messages = [message for _path, message in records]

        if mark_read:
            for path, message in records:
                if message.get("read") is not True:
                    message["read"] = True
                    _write_message(path, message)
            _sync_unread_counter(agent_name, records, session_id)
            _INBOX_STATE_CACHE.pop(str(_inbox_path(agent_name, session_id)), None)

    return messages


def peek_messages(
    agent_name: str,
    session_id: str = "",
    *,
    round_id: str = "",
    limit: int = 100,
) -> dict:
    """Read a bounded, read-only window for the Workbench Agent inbox.

    File writes are atomic, so the panel does not need to hold the global inbox
    lock while it polls. Only the newest ``limit + 1`` files are parsed; the
    extra record tells the caller that the visible window is truncated.
    """

    visible_limit = max(1, min(int(limit or 100), 500))
    file_limit = visible_limit + 1
    newest: list[tuple[int, str, Path]] = []
    file_count = 0
    inbox_dir = _inbox_path(agent_name, session_id)
    try:
        with os.scandir(inbox_dir) as it:
            for entry in it:
                name = entry.name
                if not (name.startswith("msg_") and name.endswith(".json")):
                    continue
                file_count += 1
                try:
                    sequence = int(name[4:-5].rsplit("_", 1)[-1])
                except ValueError:
                    sequence = -1
                candidate = (sequence, name, Path(entry.path))
                if len(newest) < file_limit:
                    heapq.heappush(newest, candidate)
                else:
                    heapq.heappushpop(newest, candidate)
    except OSError:
        pass

    messages = _load_messages_from_files(
        path for _sequence, _name, path in sorted(newest)
    )
    requested_round = str(round_id or "").strip()
    resolved_round = requested_round or next(
        (
            str(message.get("round_id") or "").strip()
            for message in reversed(messages)
            if str(message.get("round_id") or "").strip()
        ),
        "",
    )
    if resolved_round:
        messages = [
            message
            for message in messages
            if str(message.get("round_id") or "").strip() == resolved_round
        ]
    else:
        messages = []
    matching_truncated = len(messages) > visible_limit
    messages = messages[-visible_limit:]
    return {
        "messages": [dict(message) for message in messages],
        "roundId": resolved_round,
        "limit": visible_limit,
        "eventsTruncated": matching_truncated,
        "historyWindowTruncated": file_count > file_limit,
    }


async def read_unread_messages(agent_name: str, session_id: str = "") -> list[dict]:
    """Read unread messages in FIFO order without acknowledging them."""
    with _INBOX_LOCK:
        ensure_inbox(agent_name, session_id)
        return _read_unread_messages(agent_name, session_id)


def get_unread_messages(agent_name: str, session_id: str = "") -> list[dict]:
    """Return unread messages in FIFO order without mutating inbox state."""
    try:
        with _INBOX_LOCK:
            return _read_unread_messages_readonly(agent_name, session_id)
    except Exception:
        logger.exception("Failed to read unread inbox messages for %s", agent_name)
        return []
