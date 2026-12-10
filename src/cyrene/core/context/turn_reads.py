"""Indexed reads for the foreground run. All derived indexes follow SQLite writes."""
from __future__ import annotations

import json
from contextlib import contextmanager

from .paths import DIALOGUE_ROLES
from .schema import transaction
from .task_storage import read_transaction

_ROLE = "json_extract(value_json, '$.role')"
_RUN = "json_extract(value_json, '$.run_id')"
_DIALOGUE = _ROLE + " IN (" + ",".join(repr(role) for role in sorted(DIALOGUE_ROLES)) + ")"
_STOPPED = "(json_type(value_json,'$.cancelled')='true' OR json_type(value_json,'$.error')='true')"
_LEGACY = "json_type(value_json,'$.run_id') NOT IN ('text','null')"
_EVENTS = _ROLE + " IN ('user','assistant','tool_results')"


_ACTIVITY = """json_extract(value_json,'$.role')='assistant' AND
    (json_array_length(value_json,'$.tool_calls')>0 OR json_array_length(value_json,'$.permission_reviews')>0)"""
_CLIENT = "json_extract(value_json,'$.metadata.client_request_id')"
_HAS_CLIENT = f"{_ROLE}='user' AND {_CLIENT} IS NOT NULL"
_PENDING = f"""{_ROLE}='tool_results' AND json_type(value_json,'$.trigger_model')='false'
    AND json_type(value_json,'$.pending_question')='object'"""


_TASK_BODY_UPDATE_TRIGGER = """CREATE TRIGGER IF NOT EXISTS task_body_position_update
    AFTER UPDATE OF node_id, parent_id, value_json, created_at, updated_at ON context_nodes
    WHEN OLD.parent_id IS NOT NEW.parent_id
      OR OLD.node_id IS NOT NEW.node_id
      OR OLD.rowid <= COALESCE(
          (SELECT c.rowid FROM task_body_position p
           JOIN context_nodes c ON c.node_id = p.leaf
           WHERE p.singleton = 1),
          OLD.rowid
      )
    BEGIN DELETE FROM task_body_position; END"""

_TASK_BODY_DELETE_TRIGGER = """CREATE TRIGGER IF NOT EXISTS task_body_position_delete
    AFTER DELETE ON context_nodes BEGIN DELETE FROM task_body_position; END"""


def ensure_turn_indexes(db):
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='task_body_position'").fetchone():
        with transaction(db):
            db.execute("""CREATE TABLE IF NOT EXISTS task_body_position (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), leaf TEXT NOT NULL)""")
            if db.execute("SELECT 1 FROM sqlite_schema WHERE name='context_graph_revision'").fetchone():
                if db.execute("SELECT 1 FROM sqlite_schema WHERE name='task_body_sync'").fetchone():
                    db.execute("""INSERT OR IGNORE INTO task_body_position
                        SELECT singleton, leaf FROM task_body_sync WHERE revision =
                        (SELECT revision FROM context_graph_revision WHERE singleton=1)""")
                for trigger in ('graph_node_insert', 'graph_node_delete', 'graph_node_update', 'graph_commit_update',
                                'task_body_sync_node_update', 'task_body_sync_node_delete'):
                    db.execute("DROP TRIGGER IF EXISTS " + trigger)
                db.execute("DROP TABLE context_graph_revision")
            db.execute("DROP TABLE IF EXISTS task_body_sync")
            db.execute(_TASK_BODY_UPDATE_TRIGGER)
            db.execute(_TASK_BODY_DELETE_TRIGGER)
    else:
        trigger_row = db.execute(
            "SELECT sql FROM sqlite_schema WHERE type='trigger' AND name='task_body_position_update'"
        ).fetchone()
        if trigger_row is None or "WHEN" not in str(trigger_row[0] or ""):
            with transaction(db):
                db.execute("DROP TRIGGER IF EXISTS task_body_position_update")
                db.execute(_TASK_BODY_UPDATE_TRIGGER)
                db.execute(_TASK_BODY_DELETE_TRIGGER)
    db.execute(f"CREATE INDEX IF NOT EXISTS idx_turn_client ON context_nodes({_CLIENT}) WHERE {_HAS_CLIENT}")
    db.execute(f"CREATE INDEX IF NOT EXISTS idx_turn_pending ON context_checkpoint_nodes(updated_at,node_id) WHERE {_PENDING}")
    db.execute(f"CREATE INDEX IF NOT EXISTS idx_turn_activity ON context_nodes(created_at) WHERE {_ACTIVITY}")
    # A schema marker and the count are committed together, including on upgrade.
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='turn_event_insert'").fetchone():
        return
    with transaction(db):
        db.execute(f"CREATE INDEX IF NOT EXISTS idx_turn_run ON context_checkpoint_nodes({_RUN})")
        db.execute(f"CREATE INDEX IF NOT EXISTS idx_turn_latest ON context_checkpoint_nodes(created_at,node_id) WHERE {_DIALOGUE}")
        db.execute(f"CREATE INDEX IF NOT EXISTS idx_turn_stopped ON context_checkpoint_nodes(node_id) WHERE {_STOPPED}")
        db.execute(f"CREATE INDEX IF NOT EXISTS idx_turn_legacy ON context_checkpoint_nodes(node_id) WHERE {_LEGACY}")
        db.execute("CREATE TABLE IF NOT EXISTS context_event_count (singleton INTEGER PRIMARY KEY CHECK(singleton=1), total INTEGER NOT NULL)")
        db.execute(f"INSERT OR REPLACE INTO context_event_count SELECT 1,count(*) FROM context_checkpoint_nodes WHERE {_EVENTS}")
        # checkpoint_node_insert/update use UPSERT. Only real changes of role affect the count.
        for event, name, delta in (
            ("INSERT", "insert", f"coalesce(({_EVENTS.replace('value_json','new.value_json')}),0)"),
            ("DELETE", "delete", f"-coalesce(({_EVENTS.replace('value_json','old.value_json')}),0)"),
            ("UPDATE OF value_json", "update", f"coalesce(({_EVENTS.replace('value_json','new.value_json')}),0)-coalesce(({_EVENTS.replace('value_json','old.value_json')}),0)"),
        ):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS turn_event_{name} AFTER {event}
                ON context_checkpoint_nodes WHEN ({delta}) != 0 BEGIN
                UPDATE context_event_count SET total=total+({delta}) WHERE singleton=1; END""")


@contextmanager
def read_view(router, tree_id):
    with router._lease(tree_id) as store, store._lock:
        db = store._connection
        with read_transaction(db):
            yield store, db


def _owned_ids(db, run_id):
    rows = db.execute(f"SELECT node_id FROM context_checkpoint_nodes WHERE {_RUN}=?", (run_id,))
    ids = [row[0] for row in rows]
    # Historical numeric IDs use Python's normalization, including big integers.
    if run_id:
        rows = db.execute(f"""SELECT p.node_id FROM context_checkpoint_nodes p
            JOIN context_nodes n USING(node_id) WHERE {_LEGACY.replace('value_json','p.value_json')}
            AND cyrene_legacy_run_id(n.value_json -> '$.run_id')=?""", (run_id,))
        ids.extend(row[0] for row in rows)
    return ids


def run_nodes(router, tree_id, run_id, *, inherited=False, roles=()):
    """Select explicit owners and optionally their unlabelled observation descendants."""
    with read_view(router, tree_id) as (store, db):
        if run_id:
            ids = _owned_ids(db, run_id)
        else:
            # Old trees may omit the owner entirely. Preserve Python's legacy
            # normalization for falsy IDs without returning unrelated records.
            ids = [row[0] for row in db.execute("""SELECT node_id FROM context_checkpoint_nodes
                WHERE coalesce(cyrene_legacy_run_id(value_json -> '$.run_id'),'')=''""")]

        sql = "SELECT value FROM json_each(?)"
        inherited = inherited and bool(run_id)
        if inherited:
            sql = f"""WITH RECURSIVE owned(id) AS ({sql} UNION ALL
                SELECT n.node_id FROM owned o JOIN context_nodes n ON n.parent_id=o.id
                JOIN context_checkpoint_nodes p ON p.node_id=n.node_id
                WHERE coalesce(json_extract(p.value_json,'$.run_id'),'') IN ('',0))
                SELECT id FROM owned"""
        rows = db.execute(f"""SELECT n.* FROM ({sql}) ids CROSS JOIN context_nodes n
                ON n.node_id=ids.{('id' if inherited else 'value')}
                ORDER BY n.created_at,n.node_id""", (json.dumps(ids),))
        nodes = (store._node_from_row(row) for row in rows)
        return [node for node in nodes if not roles or isinstance(node.value, dict) and node.value.get("role") in roles]


def stopped_run(router, tree_id, run_id):
    if not run_id:
        return False, False
    with read_view(router, tree_id) as (_, db):
        ids = _owned_ids(db, run_id)
        rows = db.execute("""SELECT p.value_json FROM json_each(?) ids
            CROSS JOIN context_checkpoint_nodes p ON p.node_id=ids.value
            WHERE """ + _STOPPED, (json.dumps(ids),))
        values = [json.loads(row[0]) for row in rows]
        return any(v.get("cancelled") is True for v in values), any(v.get("error") is True for v in values)


def checkpoint_inputs(router, tree_id):
    """Recover the active turn and committed retry target within the same read view."""
    with read_view(router, tree_id) as (store, db):
        latest = db.execute(f"""SELECT node_id FROM context_checkpoint_nodes WHERE {_DIALOGUE}
            ORDER BY created_at DESC,node_id DESC LIMIT 1""").fetchone()
        committed = db.execute("SELECT committed_leaf_id FROM context_tree_metadata WHERE singleton=1").fetchone()[0]
        nodes = {}

        def read_branch(start_id):
            if not start_id or start_id in nodes:
                return
            rows = db.execute(
                """
                WITH RECURSIVE branch(
                    node_id, parent_id, value_json, created_at, updated_at,
                    depth, owner, saw_request, stop
                ) AS (
                    SELECT
                        node_id, parent_id, value_json, created_at, updated_at, 0,
                        CASE WHEN json_type(value_json, '$.run_id') = 'text'
                                  AND json_extract(value_json, '$.run_id') != ''
                             THEN json_extract(value_json, '$.run_id') ELSE '' END,
                        CASE WHEN json_extract(value_json, '$.role') = 'user'
                                  AND COALESCE(json_type(value_json, '$.runtime_guidance'), 'null') IN ('null', 'false')
                                  AND json_type(value_json, '$.run_id') = 'text'
                             THEN 1 ELSE 0 END,
                        0
                    FROM context_checkpoint_nodes WHERE node_id = ?
                    UNION ALL
                    SELECT
                        p.node_id, p.parent_id, p.value_json, p.created_at, p.updated_at, b.depth + 1,
                        CASE WHEN b.owner != '' THEN b.owner
                             WHEN json_type(p.value_json, '$.run_id') = 'text'
                                  AND json_extract(p.value_json, '$.run_id') != ''
                             THEN json_extract(p.value_json, '$.run_id') ELSE '' END,
                        CASE WHEN b.saw_request = 1 THEN 1
                             WHEN json_extract(p.value_json, '$.role') = 'user'
                                  AND COALESCE(json_type(p.value_json, '$.runtime_guidance'), 'null') IN ('null', 'false')
                                  AND (
                                      (b.owner = '' AND json_type(p.value_json, '$.run_id') = 'text')
                                      OR (b.owner != '' AND json_type(p.value_json, '$.run_id') = 'text'
                                          AND json_extract(p.value_json, '$.run_id') = b.owner)
                                  )
                             THEN 1 ELSE 0 END,
                        CASE WHEN b.saw_request = 1 AND b.owner != ''
                                  AND json_type(p.value_json, '$.run_id') = 'text'
                                  AND json_extract(p.value_json, '$.run_id') != ''
                                  AND json_extract(p.value_json, '$.run_id') != b.owner
                             THEN 1 ELSE 0 END
                    FROM branch b
                    JOIN context_checkpoint_nodes p ON p.node_id = b.parent_id
                    WHERE b.stop = 0 AND b.parent_id IS NOT NULL
                )
                SELECT node_id, parent_id, value_json, created_at, updated_at
                FROM branch ORDER BY depth ASC
                """,
                (start_id,),
            ).fetchall()
            owner = ""
            saw_request = False
            for row in rows:
                node_id = row["node_id"]
                if node_id in nodes:
                    break
                node = store._node_from_row(row)
                value = node.value
                current = str(value.get("run_id") or "")
                if current and owner and current != owner and saw_request:
                    break
                owner = owner or current
                saw_request |= value.get("role") == "user" and not value.get("runtime_guidance") and current == owner
                nodes[node.id] = node

        read_branch(latest["node_id"] if latest is not None else None)
        if committed and committed not in nodes:
            read_branch(committed)
        return list(nodes.values()), committed or ""


def pending_nodes(router, tree_id):
    with read_view(router, tree_id) as (store, db):
        for row in db.execute(f"""SELECT * FROM context_checkpoint_nodes WHERE {_PENDING}
                ORDER BY updated_at DESC,node_id DESC"""):
            yield store._node_from_row(row)


def admitted_message(router, tree_id, request_id, agent_originated):
    with read_view(router, tree_id) as (_, db):
        rows = db.execute(f"""SELECT value_json FROM context_nodes WHERE {_HAS_CLIENT}
            AND {_CLIENT}=?""", (request_id,))
        return any(bool(json.loads(row[0])["metadata"].get("agent_originated")) == agent_originated for row in rows)


def has_tool_activity(db):
    return db.execute(f"SELECT 1 FROM context_nodes WHERE {_ACTIVITY} LIMIT 1").fetchone() is not None


def request_path(router, tree_id, leaf_id, *, owner=None):
    """Fetch the current request's ancestry up to its original user message."""
    if not leaf_id:
        return []
    with read_view(router, tree_id) as (store, db):
        if owner is None:
            rows = db.execute(
                """
                WITH RECURSIVE branch(
                    node_id, parent_id, value_json, created_at, updated_at, depth, stop
                ) AS (
                    SELECT
                        node_id, parent_id, value_json, created_at, updated_at, 0,
                        CASE WHEN json_extract(value_json, '$.role') = 'user'
                                  AND COALESCE(json_type(value_json, '$.runtime_guidance'), 'null') IN ('null', 'false')
                             THEN 1 ELSE 0 END
                    FROM context_nodes WHERE node_id = ?
                    UNION ALL
                    SELECT
                        n.node_id, n.parent_id, n.value_json, n.created_at, n.updated_at, b.depth + 1,
                        CASE WHEN json_extract(n.value_json, '$.role') = 'user'
                                  AND COALESCE(json_type(n.value_json, '$.runtime_guidance'), 'null') IN ('null', 'false')
                             THEN 1 ELSE 0 END
                    FROM branch b JOIN context_nodes n ON n.node_id = b.parent_id
                    WHERE b.stop = 0 AND b.parent_id IS NOT NULL
                )
                SELECT node_id, parent_id, value_json, created_at, updated_at
                FROM branch ORDER BY depth ASC
                """,
                (leaf_id,),
            ).fetchall()
        else:
            rows = db.execute(
                """
                WITH RECURSIVE branch(
                    node_id, parent_id, value_json, created_at, updated_at, depth, found_user, stop
                ) AS (
                    SELECT
                        node_id, parent_id, value_json, created_at, updated_at, 0,
                        CASE WHEN json_extract(value_json, '$.role') = 'user'
                                  AND COALESCE(json_type(value_json, '$.runtime_guidance'), 'null') IN ('null', 'false')
                                  AND json_type(value_json, '$.run_id') = 'text'
                                  AND json_extract(value_json, '$.run_id') = ?
                             THEN 1 ELSE 0 END,
                        0
                    FROM context_nodes WHERE node_id = ?
                    UNION ALL
                    SELECT
                        n.node_id, n.parent_id, n.value_json, n.created_at, n.updated_at, b.depth + 1,
                        CASE WHEN b.found_user = 1 THEN 1
                             WHEN json_extract(n.value_json, '$.role') = 'user'
                                  AND COALESCE(json_type(n.value_json, '$.runtime_guidance'), 'null') IN ('null', 'false')
                                  AND json_type(n.value_json, '$.run_id') = 'text'
                                  AND json_extract(n.value_json, '$.run_id') = ?
                             THEN 1 ELSE 0 END,
                        CASE WHEN b.found_user = 1
                                  AND json_type(n.value_json, '$.run_id') = 'text'
                                  AND json_extract(n.value_json, '$.run_id') != ''
                                  AND json_extract(n.value_json, '$.run_id') != ?
                             THEN 1 ELSE 0 END
                    FROM branch b JOIN context_nodes n ON n.node_id = b.parent_id
                    WHERE b.stop = 0 AND b.parent_id IS NOT NULL
                )
                SELECT node_id, parent_id, value_json, created_at, updated_at
                FROM branch ORDER BY depth ASC
                """,
                (owner, leaf_id, owner, owner),
            ).fetchall()
        result = []
        found_user = False
        for row in rows:
            node = store._node_from_row(row)
            value = node.value if isinstance(node.value, dict) else {}
            explicit = str(value.get("run_id") or "")
            if owner is not None and found_user and explicit and explicit != owner:
                break
            result.append(node)
            if value.get("role") == "user" and not value.get("runtime_guidance"):
                found_user |= owner is None or explicit == owner
                if owner is None:
                    break
        return list(reversed(result))
