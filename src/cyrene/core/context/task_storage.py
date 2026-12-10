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


def pack(db, value, *, maybe_has_bodies=True):
    """Called inside the same write transaction as the root replacement."""
    docs = documents(value)
    if not docs:
        if maybe_has_bodies and db.execute("SELECT 1 FROM context_task_bodies LIMIT 1").fetchone() is not None:
            db.execute("DELETE FROM context_task_bodies")
        encoded = encode_value(value)
        return encoded, encoded
    active = value["_task_contexts"].get("active")
    headers = dict(docs)
    full_docs = dict(docs)
    digests = []
    splices: list[tuple[str, str, bytes | str]] = []
    for owner, doc in docs.items():
        if not isinstance(doc, dict):
            continue
        body = doc.get("body")
        if referenced(body):
            digest = body[_REF]
            row = db.execute("SELECT body FROM context_task_bodies WHERE digest=?", (digest,)).fetchone()
            if row is None or owner == active:
                raise ValueError("Invalid inactive task body reference")
            raw_body = row[0]
            raw_text = (
                raw_body.decode("utf-8")
                if isinstance(raw_body, (bytes, bytearray, memoryview))
                else str(raw_body)
            )
            sentinel = f"__cyrene_task_body_splice_{len(splices)}_{digest}__"
            full_docs[owner] = {**doc, "body": sentinel}
            splices.append((sentinel, raw_text, raw_body))
        elif owner != active and isinstance(body, list) and body:
            raw_text = encode_value(body)
            data = raw_text.encode("utf-8")
            digest = hashlib.sha256(data).hexdigest()
            db.execute("INSERT OR IGNORE INTO context_task_bodies VALUES(?,?)", (digest, data))
            headers[owner] = {**doc, "body": {_REF: digest}}
            sentinel = f"__cyrene_task_body_splice_{len(splices)}_{digest}__"
            full_docs[owner] = {**doc, "body": sentinel}
            splices.append((sentinel, raw_text, data))
        else:
            continue
        digests.append(digest)
    if digests:
        db.execute(
            "DELETE FROM context_task_bodies WHERE digest NOT IN (SELECT value FROM json_each(?))",
            (json.dumps(digests),),
        )
    else:
        if maybe_has_bodies and db.execute("SELECT 1 FROM context_task_bodies LIMIT 1").fetchone() is not None:
            db.execute("DELETE FROM context_task_bodies")
        encoded = encode_value(value)
        return encoded, encoded
    state = value["_task_contexts"]
    projected = encode_value({**value, "_task_contexts": {**state, "documents": headers}})
    full_shell = encode_value({**value, "_task_contexts": {**state, "documents": full_docs}})
    spliced_ok = True
    full = full_shell
    for sentinel, raw_text, _raw_body in splices:
        quoted = f'"{sentinel}"'
        if full.count(quoted) != 1:
            spliced_ok = False
            break
        full = full.replace(quoted, raw_text, 1)
    if not spliced_ok:
        rebuilt_docs = dict(docs)
        for owner, doc in docs.items():
            if not isinstance(doc, dict):
                continue
            body = doc.get("body")
            if referenced(body):
                row = db.execute("SELECT body FROM context_task_bodies WHERE digest=?", (body[_REF],)).fetchone()
                rebuilt_docs[owner] = {**doc, "body": json.loads(row[0])}
        full = encode_value({**value, "_task_contexts": {**state, "documents": rebuilt_docs}})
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


def working_root(store, *, readonly=False):
    with store._lock:
        store._ensure_available()
        store._sync_node_cache_locked()
        cached = store._working_root_cache
        if cached is not None:
            return cached if readonly else store._clone_node(cached)
        row = store._connection.execute("""
            SELECT n.node_id,n.parent_id,n.created_at,n.updated_at,
                   coalesce(p.value_json,n.value_json) AS value_json
            FROM context_nodes n LEFT JOIN context_root_projection p USING(node_id)
            WHERE n.node_id=?""", (store.tree.root_id,)).fetchone()
        node = store._node_from_row(row, working=True, readonly=True)
        store._working_root_cache = node
        return node if readonly else store._clone_node(node)


def prepare_root_projection(store):
    """Upgrade pre-release reference roots and keep the authoritative row portable."""
    from .schema import transaction
    db = store._connection
    query = """SELECT n.* FROM context_nodes n LEFT JOIN context_root_projection p USING(node_id)
               WHERE n.node_id=? AND p.node_id IS NULL"""
    if db.execute("SELECT 1 FROM context_root_projection WHERE node_id=?", (store.tree.root_id,)).fetchone():
        return
    row = db.execute(query, (store.tree.root_id,)).fetchone()
    if row is None:
        return
    raw_json = row["value_json"]
    delta = row["self_token_count"] - row["path_token_count"]
    if not delta and _REF not in raw_json and '"_task_contexts"' not in raw_json:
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
        if projected != full:
            db.execute("INSERT INTO context_root_projection VALUES (?,?)", (store.tree.root_id, projected))


def working_node(router, tree_id, node_id, *, readonly=False):
    with router._lease(tree_id) as store, store._lock:
        if node_id != store.tree.root_id:
            if readonly:
                store._ensure_available()
                return store._get_node_readonly_locked(node_id)
            return store.get_node(node_id)
        return working_root(store, readonly=readonly)


def working_path(router, tree_id, leaf):
    """Read-only ancestry for foreground projections in the same model transition."""
    from .graph_reads import model_path, path_nodes
    with router._lease(tree_id) as store, store._lock:
        store._ensure_available()
        cache = store._model_path
        if cache and cache.users:
            cache.refresh(store)
            if cache.working_snapshot and cache.working_snapshot[0] == leaf:
                return cache.working_snapshot[1]
            tail = cache.working_tail
            if tail is not None and tail[2][-1] == leaf:
                snap_nodes = tail[1]
                appended = [store._get_node_readonly_locked(nid) for nid in tail[2]]
                result = (*snap_nodes, *appended)
                cache.working_snapshot = (leaf, result)
                cache.working_tail = None
                return result
        with read_transaction(store._connection):
            root = working_root(store, readonly=True)
            if leaf == root.id:
                return [root]
            from .task_path import projected_working_path, visible_suffix
            pruned = False
            suffix = visible_suffix(store, root, leaf)
            if suffix is None:
                suffix = projected_working_path(store, root, leaf)
                if suffix is not None:
                    pruned = True
            if suffix is None and any(referenced(doc.get("body")) for doc in documents(root.value).values()):
                suffix = path_nodes(store, leaf, cached_root=root, clone_values=False)
            if suffix is not None:
                if cache and cache.users:
                    suffix = tuple(suffix)
                    cache.working_snapshot = (leaf, suffix)
                    cache.working_tail = None
                    cache.working_pruned = pruned
                return suffix
    return model_path(router, tree_id, leaf)
