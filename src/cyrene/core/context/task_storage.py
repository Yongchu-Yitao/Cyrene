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
    docs = documents(value)
    refs: list[tuple[dict, str]] = []
    for doc in docs.values():
        if not isinstance(doc, dict):
            continue
        body = doc.get("body")
        if referenced(body):
            refs.append((doc, body[_REF]))
    if not refs:
        return value
    unique_digests = list(dict.fromkeys(digest for _, digest in refs))
    placeholders = ",".join("?" * len(unique_digests))
    rows = db.execute(
        f"SELECT digest, body FROM context_task_bodies WHERE digest IN ({placeholders})",
        unique_digests,
    ).fetchall()
    bodies_by_digest = {row[0]: row[1] for row in rows}
    for doc, digest in refs:
        if digest not in bodies_by_digest:
            raise ValueError("Missing stored task body")
        doc["body"] = json.loads(bodies_by_digest[digest])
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
    referenced_digests = [
        doc["body"][_REF]
        for doc in docs.values()
        if isinstance(doc, dict) and referenced(doc.get("body"))
    ]
    stored_bodies: dict[str, bytes | str] = {}
    if referenced_digests:
        unique_ref_digests = list(dict.fromkeys(referenced_digests))
        placeholders = ",".join("?" * len(unique_ref_digests))
        rows = db.execute(
            f"SELECT digest, body FROM context_task_bodies WHERE digest IN ({placeholders})",
            unique_ref_digests,
        ).fetchall()
        stored_bodies = {row[0]: row[1] for row in rows}
    for owner, doc in docs.items():
        if not isinstance(doc, dict):
            continue
        body = doc.get("body")
        if referenced(body):
            digest = body[_REF]
            if digest not in stored_bodies or owner == active:
                raise ValueError("Invalid inactive task body reference")
            raw_body = stored_bodies[digest]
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
    if _REF not in raw_json and '"_task_contexts"' not in raw_json:
        return
    with transaction(db):
        row = db.execute(query, (store.tree.root_id,)).fetchone()
        if row is None:
            return
        projected, full = pack(db, expand(db, json.loads(row["value_json"])))
        if full != row["value_json"]:
            db.execute("UPDATE context_nodes SET value_json=? WHERE node_id=?", (full, store.tree.root_id))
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


def _expand_selected_documents(db, state, doc_ids):
    docs = state.get("documents", {})
    for doc_id in doc_ids:
        doc = docs.get(doc_id)
        if isinstance(doc, dict) and referenced(doc.get("body")):
            expand(db, {"_task_contexts": {"documents": {doc_id: doc}}})


def _state_normalized(state):
    docs = state.get("documents") if isinstance(state, dict) else None
    shared = state.get("shared", {}) if isinstance(state, dict) else None
    if not isinstance(docs, dict) or not isinstance(shared, dict):
        return False
    return all(
        isinstance(doc, dict)
        and (isinstance(doc.get("body"), list) or referenced(doc.get("body")))
        and "messages" not in doc
        for doc in (*docs.values(), shared)
    )


def read_working_state(router, tree_id, leaf, *, expand_ids=()):
    """Read synced task state in memory, expanding only requested inactive bodies.

    Returns ``(state, full_path_or_None)``. Falls back to full path sync when
    no matching incremental sync checkpoint exists or documents are legacy.
    """
    from .body import _owned_dialogue, sync_bodies
    from .graph_reads import path_nodes
    from .paths import current_request_start
    from .router import ContextStoreRouter
    from .serialization import clone_json_value
    from .tasks import STATE_KEY, _extension_path

    if not isinstance(router, ContextStoreRouter):
        path = router.get_path(tree_id, leaf)
        state = clone_json_value(path[0].value[STATE_KEY])
        sync_bodies(state, path)
        return state, path
    with router._lease(tree_id) as store, store._lock, read_transaction(store._connection):
        store._ensure_available()
        db = store._connection
        checkpoint = db.execute("SELECT leaf FROM task_body_position WHERE singleton=1").fetchone()
        saved_leaf = checkpoint[0] if checkpoint else None
        if saved_leaf is not None:
            root = working_root(store)
            state = root.value.get(STATE_KEY)
            if _state_normalized(state):
                if saved_leaf == leaf:
                    _expand_selected_documents(db, state, expand_ids)
                    return state, None
                extension = _extension_path(store, leaf, saved_leaf)
                if extension is not None:
                    ext_path, start = extension
                    owned = _owned_dialogue(ext_path[current_request_start(ext_path[:start]):], state)
                    _expand_selected_documents(db, state, (*owned, *expand_ids))
                    sync_bodies(state, ext_path, appended_dialogue=owned)
                    return state, None
        path = path_nodes(store, leaf, clone_values=False)
        state = clone_json_value(path[0].value[STATE_KEY])
        sync_bodies(state, path)
        return state, path
