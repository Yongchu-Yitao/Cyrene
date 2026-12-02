"""SQLite connections and schemas used by context storage."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager, suppress
from collections.abc import Iterator
from pathlib import Path


def connect(database: str | Path) -> sqlite3.Connection:
    path = Path(database).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(
        str(path),
        check_same_thread=False,
        isolation_level=None,
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Run one immediate transaction without masking lock errors on rollback."""

    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except Exception:
        with suppress(sqlite3.OperationalError):
            connection.execute("ROLLBACK")
        raise
    else:
        try:
            connection.execute("COMMIT")
        except Exception:
            with suppress(sqlite3.OperationalError):
                connection.execute("ROLLBACK")
            raise


def ensure_tree_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS context_tree_metadata (
            singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
            tree_id TEXT NOT NULL UNIQUE,
            root_id TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            committed_leaf_id TEXT,
            committed_run_id TEXT
        );

        CREATE TABLE IF NOT EXISTS context_task_bodies (
            digest TEXT PRIMARY KEY, body BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS context_nodes (
            node_id TEXT PRIMARY KEY,
            parent_id TEXT,
            value_json TEXT NOT NULL,
            self_token_count INTEGER,
            path_token_count INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(parent_id)
                REFERENCES context_nodes(node_id)
                ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS context_root_projection (
            node_id TEXT PRIMARY KEY REFERENCES context_nodes(node_id) ON DELETE CASCADE,
            value_json TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS invalidate_root_projection
        AFTER UPDATE OF value_json ON context_nodes WHEN NEW.parent_id IS NULL BEGIN
            DELETE FROM context_root_projection WHERE node_id=NEW.node_id;
        END;
        CREATE UNIQUE INDEX IF NOT EXISTS uq_context_tree_root
            ON context_nodes((1))
            WHERE parent_id IS NULL;

        CREATE INDEX IF NOT EXISTS idx_context_nodes_parent
            ON context_nodes(parent_id, created_at, node_id);

        CREATE TABLE IF NOT EXISTS hook_bindings (
            hook_id TEXT PRIMARY KEY,
            event TEXT NOT NULL,
            plugin_id TEXT NOT NULL,
            root_only INTEGER NOT NULL DEFAULT 0 CHECK(root_only IN (0, 1)),
            matcher TEXT,
            failure_policy TEXT NOT NULL DEFAULT 'open'
                CHECK(failure_policy IN ('open', 'block', 'closed')),
            config_json TEXT NOT NULL DEFAULT '{}',
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_hook_bindings_event
            ON hook_bindings(event, enabled, root_only, created_at, hook_id);

        CREATE TABLE IF NOT EXISTS hook_queue (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            hook_id TEXT NOT NULL,
            event TEXT NOT NULL,
            tree_id TEXT NOT NULL,
            event_time TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            node_id TEXT,
            is_root INTEGER NOT NULL DEFAULT 0 CHECK(is_root IN (0, 1)),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending', 'running', 'blocked', 'failed')),
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',
            FOREIGN KEY(hook_id) REFERENCES hook_bindings(hook_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_hook_queue_status_sequence
            ON hook_queue(status, sequence);

        CREATE TABLE IF NOT EXISTS context_effect_results (
            assistant_node_id TEXT NOT NULL,
            call_id TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY(assistant_node_id, call_id),
            FOREIGN KEY(assistant_node_id)
                REFERENCES context_nodes(node_id)
                ON DELETE CASCADE
        );
        """
    )
    _ensure_context_token_columns(connection)
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_context_missing_tokens "
        "ON context_nodes(node_id) "
        "WHERE self_token_count IS NULL OR path_token_count IS NULL"
    )
    _ensure_tree_metadata_columns(connection)
    _ensure_graph_revision(connection)
    _ensure_closed_hook_failure_policy(connection)
    from .checkpoint_reads import ensure_checkpoint_projection
    ensure_checkpoint_projection(connection)
    from .turn_reads import ensure_turn_indexes
    ensure_turn_indexes(connection)
    from .task_path import ensure_task_path_indexes
    ensure_task_path_indexes(connection)


def _ensure_graph_revision(connection: sqlite3.Connection) -> None:
    """Version graph-visible writes in the same transaction, across writers.

    The incarnation distinguishes a newly created database from a deleted tree
    with the same public id. Token accounting and Hook queue writes do not
    invalidate a graph whose visible content has not changed.
    """
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS context_graph_revision (
            singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
            incarnation TEXT NOT NULL,
            revision INTEGER NOT NULL
        );
        INSERT OR IGNORE INTO context_graph_revision
            VALUES (1, lower(hex(randomblob(16))), 0);
        CREATE TRIGGER IF NOT EXISTS graph_node_insert AFTER INSERT ON context_nodes
        BEGIN UPDATE context_graph_revision SET revision = revision + 1; END;
        CREATE TRIGGER IF NOT EXISTS graph_node_delete AFTER DELETE ON context_nodes
        BEGIN UPDATE context_graph_revision SET revision = revision + 1; END;
        CREATE TRIGGER IF NOT EXISTS graph_node_update
        AFTER UPDATE OF value_json, parent_id, created_at, updated_at ON context_nodes
        BEGIN UPDATE context_graph_revision SET revision = revision + 1; END;
        CREATE TRIGGER IF NOT EXISTS graph_commit_update
        AFTER UPDATE OF committed_leaf_id, committed_run_id ON context_tree_metadata
        WHEN NEW.committed_leaf_id IS NOT OLD.committed_leaf_id
          OR NEW.committed_run_id IS NOT OLD.committed_run_id
        BEGIN UPDATE context_graph_revision SET revision = revision + 1; END;
    """)


def _ensure_tree_metadata_columns(connection: sqlite3.Connection) -> None:
    """Add the public-branch commit pointer to existing ContextTree stores."""

    columns = {
        str(row["name"])
        for row in connection.execute(
            "PRAGMA table_info(context_tree_metadata)"
        ).fetchall()
    }
    if "committed_leaf_id" not in columns:
        connection.execute(
            "ALTER TABLE context_tree_metadata ADD COLUMN committed_leaf_id TEXT"
        )
    if "committed_run_id" not in columns:
        connection.execute(
            "ALTER TABLE context_tree_metadata ADD COLUMN committed_run_id TEXT"
        )


def _ensure_context_token_columns(connection: sqlite3.Connection) -> None:
    """Add nullable counters to trees created before incremental accounting."""

    columns = {
        str(row["name"])
        for row in connection.execute("PRAGMA table_info(context_nodes)").fetchall()
    }
    if "self_token_count" not in columns:
        connection.execute(
            "ALTER TABLE context_nodes ADD COLUMN self_token_count INTEGER"
        )
    if "path_token_count" not in columns:
        connection.execute(
            "ALTER TABLE context_nodes ADD COLUMN path_token_count INTEGER"
        )


def _ensure_closed_hook_failure_policy(connection: sqlite3.Connection) -> None:
    """Upgrade pre-closed-policy trees without losing queued Hook deliveries."""

    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'hook_bindings'"
    ).fetchone()
    schema = str(row["sql"] or "") if row is not None else ""
    if "'closed'" in schema:
        return

    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        with transaction(connection):
            connection.execute("DROP INDEX IF EXISTS idx_hook_bindings_event")
            connection.execute("DROP INDEX IF EXISTS idx_hook_queue_status_sequence")
            connection.execute(
                """CREATE TABLE hook_bindings_new (
                    hook_id TEXT PRIMARY KEY,
                    event TEXT NOT NULL,
                    plugin_id TEXT NOT NULL,
                    root_only INTEGER NOT NULL DEFAULT 0 CHECK(root_only IN (0, 1)),
                    matcher TEXT,
                    failure_policy TEXT NOT NULL DEFAULT 'open'
                        CHECK(failure_policy IN ('open', 'block', 'closed')),
                    config_json TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
                    created_at TEXT NOT NULL
                )"""
            )
            connection.execute(
                """CREATE TABLE hook_queue_new (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    hook_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    tree_id TEXT NOT NULL,
                    event_time TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    node_id TEXT,
                    is_root INTEGER NOT NULL DEFAULT 0 CHECK(is_root IN (0, 1)),
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(status IN ('pending', 'running', 'blocked', 'failed')),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(hook_id)
                        REFERENCES hook_bindings_new(hook_id) ON DELETE CASCADE
                )"""
            )
            connection.execute(
                "INSERT INTO hook_bindings_new SELECT * FROM hook_bindings"
            )
            connection.execute("INSERT INTO hook_queue_new SELECT * FROM hook_queue")
            connection.execute("DROP TABLE hook_queue")
            connection.execute("DROP TABLE hook_bindings")
            connection.execute(
                "ALTER TABLE hook_bindings_new RENAME TO hook_bindings"
            )
            connection.execute("ALTER TABLE hook_queue_new RENAME TO hook_queue")
            connection.execute(
                """CREATE INDEX idx_hook_bindings_event
                ON hook_bindings(event, enabled, root_only, created_at, hook_id)"""
            )
            connection.execute(
                """CREATE INDEX idx_hook_queue_status_sequence
                ON hook_queue(status, sequence)"""
            )
    finally:
        connection.execute("PRAGMA foreign_keys = ON")



def ensure_index_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS context_tree_index (
            tree_id TEXT PRIMARY KEY,
            root_id TEXT NOT NULL,
            database_path TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        )
        """
    )
