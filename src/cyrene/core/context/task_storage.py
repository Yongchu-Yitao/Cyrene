"""Keep a compact working projection alongside the portable, complete root.

The execution tree, graph exports and inspector still expose full documents.
A foreground projection only needs inactive catalog headers and ownership.
"""
from contextlib import contextmanager
from functools import wraps
import hashlib
import json

from .serialization import encode_value

_REF = "$cyrene_task_body_v1"


def documents(value):
    state = value.get("_task_contexts") if isinstance(value, dict) else None
    docs = state.get("documents") if isinstance(state, dict) else None
    return docs if isinstance(docs, dict) else {}


def referenced(body):
    return isinstance(body, dict) and set(body) == {_REF} and isinstance(body[_REF], str)


def expand(db, value):
    for doc in documents(value).values():
        if not isinstance(doc, dict):
            continue
        body = doc.get("body")
        if referenced(body):
            row = db.execute("SELECT body FROM context_task_bodies WHERE digest=?", (body[_REF],)).fetchone()
            if row is None:
                raise ValueError("Missing stored task body")
            doc["body"] = json.loads(row[0])
    return value


def pack(db, value):
    """Called inside the same write transaction as the root replacement."""
    docs = documents(value)
    active = value["_task_contexts"].get("active") if docs else None
    headers = dict(docs)
    full_docs = dict(docs)
    digests = []
    for owner, doc in docs.items():
        if not isinstance(doc, dict):
            continue
        body = doc.get("body")
        if referenced(body):
            digest = body[_REF]
            row = db.execute("SELECT body FROM context_task_bodies WHERE digest=?", (digest,)).fetchone()
            if row is None or owner == active:
                raise ValueError("Invalid inactive task body reference")
            full_docs[owner] = {**doc, "body": json.loads(row[0])}
        elif owner != active and isinstance(body, list) and body:
            data = encode_value(body).encode("utf-8")
            digest = hashlib.sha256(data).hexdigest()
            db.execute("INSERT OR IGNORE INTO context_task_bodies VALUES(?,?)", (digest, data))
            body = {_REF: digest}
            headers[owner] = {**doc, "body": body}
        else:
            continue
        digests.append(digest)
    db.execute("DELETE FROM context_task_bodies WHERE digest NOT IN (SELECT value FROM json_each(?))",
               (json.dumps(digests),))
    if not digests:
        encoded = encode_value(value)
        return encoded, encoded
    state = value["_task_contexts"]
    projected = encode_value({**value, "_task_contexts": {**state, "documents": headers}})
    full = encode_value({**value, "_task_contexts": {**state, "documents": full_docs}})
    return projected, full


@contextmanager
def read_transaction(db):
    started = not db.in_transaction
    if started:
        db.execute("BEGIN")
    try:
        yield
    finally:
        if started:
            db.execute("ROLLBACK")


def root_read(fn):
    """Pin root and externalized bodies to one snapshot across WAL writers."""
    @wraps(fn)
    def read(store, *args, **kwargs):
        with store._lock, read_transaction(store._connection):
            return fn(store, *args, **kwargs)
    return read


def working_root(store):
    row = store._connection.execute("""
        SELECT n.node_id,n.parent_id,n.created_at,n.updated_at,
               coalesce(p.value_json,n.value_json) AS value_json
        FROM context_nodes n LEFT JOIN context_root_projection p USING(node_id)
        WHERE n.node_id=?""", (store.tree.root_id,)).fetchone()
    return store._node_from_row(row, working=True)


def prepare_root_projection(store):
    """Upgrade pre-release reference roots and keep the authoritative row portable."""
    from .schema import transaction
    db = store._connection
    query = """SELECT n.* FROM context_nodes n LEFT JOIN context_root_projection p USING(node_id)
               WHERE n.node_id=? AND p.node_id IS NULL"""
    if db.execute("SELECT 1 FROM context_root_projection WHERE node_id=?", (store.tree.root_id,)).fetchone():
        return
    with transaction(db):
        row = db.execute(query, (store.tree.root_id,)).fetchone()
        if row is None:
            return
        projected, full = pack(db, expand(db, json.loads(row["value_json"])))
        if full != row["value_json"]:
            db.execute("UPDATE context_nodes SET value_json=? WHERE node_id=?", (full, store.tree.root_id))
        delta = row["self_token_count"] - row["path_token_count"]
        if delta:
            db.execute("UPDATE context_nodes SET path_token_count=path_token_count+?", (delta,))
        db.execute("INSERT INTO context_root_projection VALUES (?,?)", (store.tree.root_id, projected))


def working_node(router, tree_id, node_id):
    with router._lease(tree_id) as store, store._lock:
        if node_id != store.tree.root_id:
            return store.get_node(node_id)
        return working_root(store)


def working_path(router, tree_id, leaf):
    """Read-only ancestry for foreground projections in the same model transition."""
    from .graph_reads import model_path, path_nodes
    with router._lease(tree_id) as store, store._lock, read_transaction(store._connection):
        cache = store._model_path
        if cache and cache.users:
            cache.refresh(store)
            if cache.working_snapshot and cache.working_snapshot[0] == leaf:
                return cache.working_snapshot[1]
        root = working_root(store)
        if leaf == root.id:
            return [root]
        from .task_path import visible_suffix
        suffix = visible_suffix(store, root, leaf)
        if suffix is None and any(referenced(doc.get("body")) for doc in documents(root.value).values()):
            suffix = path_nodes(store, leaf, cached_root=root)
        if suffix is not None:
            if cache and cache.users:
                suffix = tuple(suffix)
                cache.working_snapshot = (leaf, suffix)
            return suffix
    return model_path(router, tree_id, leaf)
