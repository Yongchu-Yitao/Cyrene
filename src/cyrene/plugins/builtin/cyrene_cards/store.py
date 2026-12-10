"""Plugin-owned SQLite state; every mutation and replay receipt commits together."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import threading

from cyrene.platform.database_notifications import notify_database_commit


class Store:
    def __init__(self, directory, *, on_initialize=None):
        self.path = Path(directory) / "cards.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._on_initialize = on_initialize
        self._init_lock = threading.Lock()
        self._initialized = False

    def ensure_initialized(self) -> None:
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA busy_timeout = 5000")
                db.execute("PRAGMA journal_mode = WAL")
                db.execute("PRAGMA synchronous = NORMAL")
                db.execute("PRAGMA temp_store = MEMORY")
                should_notify = False
                with db:
                    db.executescript("""
                        CREATE TABLE IF NOT EXISTS cards (
                            id TEXT PRIMARY KEY, owner TEXT NOT NULL, context_id TEXT,
                            status TEXT NOT NULL, pinned INTEGER NOT NULL, document TEXT NOT NULL);
                        CREATE INDEX IF NOT EXISTS cards_owner ON cards(owner,context_id,status);
                        CREATE TABLE IF NOT EXISTS pinned_groups (
                            owner TEXT NOT NULL, id TEXT NOT NULL, document TEXT NOT NULL,
                            PRIMARY KEY(owner,id));
                        CREATE TABLE IF NOT EXISTS effects (
                            owner TEXT NOT NULL, effect TEXT NOT NULL, fingerprint TEXT NOT NULL,
                            result TEXT NOT NULL, PRIMARY KEY(owner,effect));
                        CREATE TABLE IF NOT EXISTS events (
                            seq INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
                            event_id TEXT NOT NULL, card_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                            document TEXT NOT NULL, UNIQUE(owner,event_id));
                        CREATE INDEX IF NOT EXISTS events_card ON events(card_id,seq);
                        CREATE TABLE IF NOT EXISTS versions (
                            card_id TEXT NOT NULL, revision INTEGER NOT NULL,
                            document TEXT NOT NULL, PRIMARY KEY(card_id,revision));
                        CREATE TABLE IF NOT EXISTS deliveries (
                            owner TEXT NOT NULL, event_id TEXT NOT NULL, version TEXT NOT NULL,
                            state TEXT NOT NULL, detail TEXT NOT NULL,
                            PRIMARY KEY(owner,event_id));
                    """)
                    if self._on_initialize is not None:
                        changes_before = db.total_changes
                        self._on_initialize(db)
                        should_notify = db.total_changes > changes_before
            finally:
                db.close()
            if should_notify:
                notify_database_commit(self.path)
            self._initialized = True

    @contextmanager
    def connect(self, *, write=False):
        self.ensure_initialized()
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute("PRAGMA synchronous = NORMAL")
            db.execute("PRAGMA temp_store = MEMORY")
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
            if db.total_changes:
                notify_database_commit(self.path)
        finally:
            db.close()
