"""Durable ownership, paused queues and replay receipts for managed sessions."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import threading

from cyrene.platform.database_notifications import database_revision, notify_database_commit
from cyrene.platform.persistence.sqlite_pool import pooled_connection
import time

_INITIALIZED_SM_DBS_LOCK = threading.Lock()
_INITIALIZED_SM_DBS: set[tuple[str, int, int]] = set()
_REQUIRED_SM_TABLES = frozenset({
    "remote_task_snapshots",
    "sessions",
    "task_presentation",
    "effects",
    "messages",
    "assistant_wakes",
    "notifications",
})


def _sm_db_identity(path: Path) -> tuple[str, int, int] | None:
    try:
        resolved = os.path.abspath(str(path))
        st = os.stat(resolved)
        return (resolved, st.st_dev, st.st_ino)
    except OSError:
        return None


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._cache_lock = threading.Lock()
        self._session_ids_rev = -1
        self._session_ids = frozenset()
        identity = _sm_db_identity(self.path)
        if identity is not None and identity in _INITIALIZED_SM_DBS:
            return
        with self.connect() as db:
            existing = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if not _REQUIRED_SM_TABLES.issubset(existing):
                mode = db.execute("PRAGMA journal_mode").fetchone()
                if not mode or str(mode[0]).lower() != "wal":
                    db.execute("PRAGMA journal_mode = WAL")
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS remote_task_snapshots (
                        target TEXT NOT NULL, node TEXT NOT NULL, document TEXT NOT NULL, PRIMARY KEY(target,node));
                    CREATE TABLE IF NOT EXISTS sessions (
                        id TEXT PRIMARY KEY, owner TEXT NOT NULL, paused INTEGER NOT NULL DEFAULT 0,
                        origin_context_id TEXT NOT NULL DEFAULT '');
                    CREATE TABLE IF NOT EXISTS task_presentation (
                        task_id TEXT PRIMARY KEY, document TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS effects (
                        key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result TEXT NOT NULL);
                    CREATE TABLE IF NOT EXISTS messages (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                        owner TEXT NOT NULL, target TEXT NOT NULL, payload TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'queued', error TEXT NOT NULL DEFAULT '',
                        attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0);
                    CREATE TABLE IF NOT EXISTS assistant_wakes (
                        id TEXT PRIMARY KEY, context TEXT NOT NULL, kind TEXT NOT NULL, due REAL NOT NULL,
                        prompt TEXT NOT NULL, version TEXT NOT NULL, state TEXT NOT NULL);
                    CREATE INDEX IF NOT EXISTS assistant_wakes_due ON assistant_wakes(state,due);
                    CREATE TABLE IF NOT EXISTS notifications (
                        id TEXT PRIMARY KEY, owner TEXT NOT NULL, target TEXT NOT NULL,
                        payload TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0);
                    CREATE INDEX IF NOT EXISTS messages_target_status ON messages(target,status,seq);
                    CREATE INDEX IF NOT EXISTS sessions_owner ON sessions(owner);
                    CREATE INDEX IF NOT EXISTS notifications_delivered ON notifications(delivered);
                    CREATE INDEX IF NOT EXISTS messages_status_next_attempt ON messages(status,next_attempt);
                """)
                notify_database_commit(self.path)
            session_columns = {
                row[1]
                for row in db.execute("PRAGMA table_info(sessions)").fetchall()
            }
            if "origin_context_id" not in session_columns:
                db.execute("ALTER TABLE sessions ADD COLUMN origin_context_id TEXT NOT NULL DEFAULT ''")
                notify_database_commit(self.path)
        identity = _sm_db_identity(self.path)
        if identity is not None:
            with _INITIALIZED_SM_DBS_LOCK:
                _INITIALIZED_SM_DBS.add(identity)

    @contextmanager
    def connect(self, *, write: bool = True):
        with pooled_connection(
            self.path,
            timeout=10.0,
            busy_timeout_ms=5000,
            row_factory=sqlite3.Row,
            write=write,
        ) as db:
            changes_before = db.total_changes if write else 0
            yield db
            changed = write and db.total_changes > changes_before
        # Readers woken on another thread must see the committed rows. The
        # pooled connection commits when its context exits, not at yield.
        if changed:
            notify_database_commit(self.path)

    def is_managed_session(self, target):
        rev = database_revision(self.path)
        with self._cache_lock:
            if self._session_ids_rev == rev:
                return target in self._session_ids
        with self.connect(write=False) as db:
            ids = frozenset(row[0] for row in db.execute("SELECT id FROM sessions"))
        with self._cache_lock:
            if database_revision(self.path) == rev:
                self._session_ids = ids
                self._session_ids_rev = rev
        return target in ids

    def remote_sessions(self):
        with self.connect(write=False) as db:
            # Include paused queues: the peer may have accepted an input whose
            # receipt was lost. Local sessions never have a remote snapshot.
            return [dict(row) for row in db.execute("""
                SELECT s.* FROM sessions s JOIN remote_task_snapshots r
                ON r.target=s.id AND r.node=''""")]

    def remote_snapshot(self, target, node=""):
        with self.connect(write=False) as db:
            row = db.execute("SELECT document FROM remote_task_snapshots WHERE target=? AND node=?", (target, node)).fetchone()
        return json.loads(row[0]) if row else {}

    def save_remote_snapshot(self, target, value, node=""):
        encoded = json.dumps(value, ensure_ascii=False)
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO remote_task_snapshots VALUES (?,?,?)", (target, node, encoded))
            checkpoint_node = value.get("checkpoint", {}).get("node_id")
            if (not node and checkpoint_node and value.get("notification")
                    and value.get("status") in {"completed", "failed", "cancelled", "awaiting_user"}):
                db.execute("INSERT INTO remote_task_snapshots VALUES (?,?,?) ON CONFLICT(target,node) DO UPDATE SET document=excluded.document WHERE coalesce(json_extract(remote_task_snapshots.document, '$.result.status'), '') NOT IN ('completed','failed','cancelled','awaiting_user')", (target, checkpoint_node, encoded))

    def queued_ids(self, target):
        with self.connect(write=False) as db:
            return [r[0] for r in db.execute("SELECT id FROM messages WHERE target=? AND status='queued' ORDER BY seq", (target,))]

    def replay(self, key, fingerprint):
        with self.connect(write=False) as db:
            row = db.execute("SELECT * FROM effects WHERE key=?", (key,)).fetchone()
        if row:
            if row["fingerprint"] != fingerprint:
                raise ValueError("Tool replay arguments conflict with the original call")
            return json.loads(row["result"])

    def save(self, key, fingerprint, result):
        with self.connect() as db:
            db.execute("UPDATE effects SET result=? WHERE key=? AND fingerprint=?", (json.dumps(result), key, fingerprint))

    def reserve(self, key, fingerprint):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO effects VALUES (?,?,?)", (key, fingerprint, "null"))
        self.replay(key, fingerprint)

    def register(self, session_id, owner, *, origin_context_id=""):
        with self.connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO sessions(id,owner,origin_context_id) VALUES (?,?,?)",
                (session_id, owner, str(origin_context_id or "")),
            )

    def origin_context_id(self, target):
        with self.connect(write=False) as db:
            row = db.execute("SELECT origin_context_id FROM sessions WHERE id=?", (target,)).fetchone()
        return str(row["origin_context_id"] or "") if row else ""

    def wake_context(self, wake_id):
        if not wake_id:
            return ""
        with self.connect(write=False) as db:
            row = db.execute("SELECT context FROM assistant_wakes WHERE id=?", (wake_id,)).fetchone()
        return str(row["context"] or "") if row else ""

    def sessions(self, owner):
        with self.connect(write=False) as db:
            return [dict(r) for r in db.execute("SELECT * FROM sessions WHERE owner=? ORDER BY rowid", (owner,))]

    def owned(self, owner, target):
        with self.connect(write=False) as db:
            row = db.execute("SELECT * FROM sessions WHERE id=? AND owner=?", (target, owner)).fetchone()
        if not row:
            raise ValueError("Task is not owned by this assistant")
        return dict(row)

    def pause(self, target, *, discard_pending=False):
        with self.connect() as db:
            db.execute("UPDATE sessions SET paused=1 WHERE id=?", (target,))
            if discard_pending:
                db.execute("UPDATE messages SET status='cancelled' WHERE target=? AND status='queued'", (target,))

    def latest_message(self, target):
        with self.connect(write=False) as db:
            row = db.execute(
                "SELECT id,status,error FROM messages WHERE target=? ORDER BY seq DESC LIMIT 1", (target,)
            ).fetchone()
            return dict(row) if row else None

    def enqueue(self, owner, target, message_id, payload, *, retry_at=0):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT id FROM messages WHERE id=?", (message_id,)).fetchone()
            if not existing:
                count = db.execute("SELECT count(*) FROM messages WHERE target=? AND status='queued'", (target,)).fetchone()[0]
                if count >= 100:
                    raise ValueError("Task inbox is full")
                db.execute("INSERT INTO messages(id,owner,target,payload) VALUES (?,?,?,?)", (message_id, owner, target, json.dumps(payload, ensure_ascii=False)))
                # Only a new explicit message resumes the queue, never replay.
                db.execute("UPDATE sessions SET paused=0 WHERE id=?", (target,))
                db.execute("UPDATE messages SET next_attempt=? WHERE target=? AND status='queued'", (retry_at, target))

    def message(self, message_id):
        with self.connect(write=False) as db:
            row = db.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        return dict(row) if row else None

    def has_pending(self):
        with self.connect(write=False) as db:
            return db.execute("""SELECT 1 FROM messages m JOIN sessions s
                ON s.id=m.target AND s.owner=m.owner WHERE m.status='queued' AND s.paused=0
                UNION ALL SELECT 1 FROM notifications WHERE delivered=0 LIMIT 1""").fetchone() is not None

    def pending(self, target=None, *, exclude=()):
        with self.connect(write=False) as db:
            return [
                dict(r)
                for r in db.execute(
                    """SELECT m.* FROM messages m
                JOIN sessions s ON s.id=m.target AND s.owner=m.owner
                WHERE m.status='queued' AND s.paused=0 AND m.next_attempt<=?
                AND (? IS NULL OR m.target=?)
                AND m.target NOT IN (SELECT value FROM json_each(?))
                AND NOT EXISTS (SELECT 1 FROM messages older WHERE older.target=m.target
                    AND older.status='queued' AND older.seq<m.seq)
                ORDER BY m.seq LIMIT 32""",
                    (time.time(), target, target, json.dumps(list(exclude))),
                )
            ]

    def update(self, message_id, status, error="", *, notification=None):
        with self.connect() as db:
            db.execute(
                "UPDATE messages SET status=?,error=?,attempts=attempts+?,next_attempt=? WHERE id=?", (status, error, int(bool(error)), time.time() + 5 if error else 0, message_id)
            )

            if notification is not None:
                self._insert_notification(db, *notification)

    def pending_count(self, target):
        with self.connect(write=False) as db:
            return db.execute("SELECT count(*) FROM messages WHERE target=? AND status='queued'", (target,)).fetchone()[0]

    def delivery_error(self, target):
        with self.connect(write=False) as db:
            row = db.execute("SELECT id,status,error FROM messages WHERE target=? AND error<>'' ORDER BY seq DESC LIMIT 1", (target,)).fetchone()
        return dict(row) if row else None

    def defer(self, message_id, *, until=None):
        with self.connect() as db:
            db.execute("UPDATE messages SET next_attempt=? WHERE id=?", (until if until is not None else time.time() + 2, message_id))

    def session(self, target):
        with self.connect(write=False) as db:
            row = db.execute("SELECT * FROM sessions WHERE id=?", (target,)).fetchone()
        return dict(row) if row else None

    def notify(self, event_id, owner, target, payload):
        with self.connect() as db:
            self._insert_notification(db, event_id, owner, target, payload)

    @staticmethod
    def _insert_notification(db, event_id, owner, target, payload):
        db.execute("INSERT OR IGNORE INTO notifications(id,owner,target,payload) VALUES (?,?,?,?)",
                   (event_id, owner, target, json.dumps(payload, ensure_ascii=False)))

    def notifications(self):
        with self.connect(write=False) as db:
            return [dict(r) for r in db.execute("SELECT * FROM notifications WHERE delivered=0 ORDER BY rowid")]

    def acknowledge(self, event_id):
        with self.connect() as db:
            db.execute("UPDATE notifications SET delivered=1 WHERE id=?", (event_id,))

    def presentation(self, target):
        with self.connect(write=False) as db:
            row = db.execute("SELECT document FROM task_presentation WHERE task_id=?", (target,)).fetchone()
        return json.loads(row[0]) if row else {}

    def save_presentation(self, target, changes):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT document FROM task_presentation WHERE task_id=?", (target,)).fetchone()
            document = json.loads(row[0]) if row else {}
            document.update(changes)
            db.execute("INSERT OR REPLACE INTO task_presentation VALUES (?,?)", (target, json.dumps(document, ensure_ascii=False)))
        return document

    def reset_owner(self, owner, targets):
        with self.connect() as db:
            for target in targets:
                db.execute("DELETE FROM task_presentation WHERE task_id=?", (target,))
                db.execute("DELETE FROM remote_task_snapshots WHERE target=?", (target,))
            db.execute("DELETE FROM messages WHERE owner=?", (owner,))
            db.execute("DELETE FROM notifications WHERE owner=?", (owner,))
            db.execute("DELETE FROM sessions WHERE owner=?", (owner,))
            if owner == "assistant_global":
                db.execute("DELETE FROM assistant_wakes")
            prefix = owner + ":"
            db.execute("DELETE FROM effects WHERE substr(key, 1, ?)=?", (len(prefix), prefix))
