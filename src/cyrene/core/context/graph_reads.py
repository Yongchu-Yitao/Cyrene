"""Consistent graph reads over leased context stores.

The graph is a read model of the context tree. Keep its snapshot transaction
here rather than expanding the mutation-oriented store and router interfaces.
"""
from __future__ import annotations

from contextlib import contextmanager


def graph_snapshot(router, tree_id: str):
    """Read nodes and the commit pointer from one SQLite snapshot."""
    with router._lease(tree_id) as store, store._lock:
        store._ensure_available()
        store._connection.execute("BEGIN")
        try:
            nodes = store.get_subtree(store.tree.root_id)
            leaf, _run = store.committed_state()
            return nodes, leaf
        finally:
            store._connection.execute("ROLLBACK")


def path_nodes(store, leaf, *, cached_root=None, clone_values=True):
    """Materialize a linear ancestry in depth order, sorting no payloads in SQLite."""
    from .errors import NodeNotFoundError
    from .serialization import clone_json_value, decode_value, parse_stored_timestamp
    from .task_storage import expand, read_transaction
    from .tree import ContextNode

    with store._lock:
        store._ensure_available()
        store._sync_node_cache_locked()
        stop_id = cached_root.id if cached_root is not None else None
        cache = store._node_cache
        chain = []
        cur = leaf
        hit = True
        while cur is not None and cur != stop_id:
            cached = cache.get(cur)
            if cached is None:
                hit = False
                break
            chain.append(cached)
            cur = cached.parent_id
        if hit and chain:
            chain.reverse()
            if cached_root is not None and chain[0].parent_id == stop_id:
                chain.insert(0, cached_root)
            if clone_values:
                tree_id = store.tree.id
                return [
                    ContextNode(
                        n.id,
                        tree_id,
                        n.parent_id,
                        clone_json_value(n.value),
                        n.created_at,
                        n.updated_at,
                    )
                    for n in chain
                ]
            return chain
        with read_transaction(store._connection):
            cursor = store._connection.cursor()
            cursor.row_factory = None
            rows = cursor.execute("""
                WITH RECURSIVE ancestors(node_id, depth) AS (
                    SELECT node_id, 0 FROM context_nodes WHERE node_id = ?
                    UNION ALL
                    SELECT node.parent_id, ancestors.depth + 1
                    FROM ancestors JOIN context_nodes AS node USING (node_id)
                    WHERE node.parent_id IS NOT NULL AND node.parent_id IS NOT ?
                )
                SELECT node.node_id, node.parent_id, node.value_json, node.created_at, node.updated_at, ancestors.depth
                FROM ancestors JOIN context_nodes AS node USING (node_id)
            """, (leaf, stop_id)).fetchall()
            if not rows:
                raise NodeNotFoundError(f"context node not found in tree {store.tree.id}: {leaf}")
            tree_id = store.tree.id
            nodes = [None] * len(rows)
            conn = store._connection
            cache_eligible = len(rows) <= 512
            for node_id, parent_id, value_json, created_at, updated_at, depth in rows:
                value = decode_value(value_json)
                if parent_id is None:
                    value = expand(conn, value)
                readonly_node = ContextNode(
                    node_id,
                    tree_id,
                    parent_id,
                    value,
                    parse_stored_timestamp(created_at),
                    parse_stored_timestamp(updated_at),
                )
                object.__setattr__(readonly_node, "_store_readonly", True)
                if cache_eligible:
                    store._put_cached_node_locked(readonly_node)
                nodes[-1 - depth] = (
                    store._clone_node(readonly_node) if clone_values else readonly_node
                )
    if cached_root is not None and nodes[0].parent_id == stop_id:
        nodes.insert(0, cached_root)
    return nodes


class ModelPath:
    """Share materialized nodes only during an active group of related reads."""

    def __init__(self):
        self.users = 0
        self.external_commits = None
        self.nodes = ()
        self.positions = {}
        self.changed = {}
        self.working_snapshot = None
        self.working_tail = None
        self.working_pruned = False

    def release_nodes(self):
        self.nodes = ()
        self.positions.clear()
        self.changed.clear()
        self.working_snapshot = None
        self.working_tail = None
        self.working_pruned = False

    def cached_working_nodes(self, store, leaf):
        """Return (nodes, pruned) if the active scope already holds leaf's path."""
        if not self.users:
            return None, False
        self.refresh(store)
        if self.working_snapshot is not None and self.working_snapshot[0] == leaf:
            return self.working_snapshot[1], self.working_pruned
        tail = self.working_tail
        if tail is not None and tail[2][-1] == leaf:
            appended = [store._get_node_readonly_locked(nid) for nid in tail[2]]
            result = (*tail[1], *appended)
            self.working_snapshot = (leaf, result)
            self.working_tail = None
            return result, self.working_pruned
        return None, False

    def refresh(self, store):
        # SQLite reports commits by other connections. Local graph mutations
        # notify this short-lived cache directly after the write succeeds.
        external = store._connection.execute("PRAGMA data_version").fetchone()[0]
        if self.external_commits != external:
            self.release_nodes()
            self.external_commits = external

    def record(self, node_id, parent_id, *, is_mount=False):
        if is_mount and self.users:
            if self.working_snapshot is not None and self.working_snapshot[0] == parent_id:
                self.working_tail = (self.working_snapshot[0], self.working_snapshot[1], [node_id])
                self.working_snapshot = None
            elif (
                self.working_tail is not None
                and len(self.working_tail[2]) < 16
                and self.working_tail[2][-1] == parent_id
            ):
                self.working_tail[2].append(node_id)
            else:
                self.working_snapshot = None
                self.working_tail = None
        else:
            self.working_snapshot = None
            self.working_tail = None
            self.working_pruned = False
        if len(self.changed) >= 256:
            self.release_nodes()
        if self.nodes:
            self.changed[node_id] = parent_id

    def read(self, store, leaf):
        self.refresh(store)
        if not self.users:
            return tuple(path_nodes(store, leaf, clone_values=False))
        if self.nodes and not self.changed and self.nodes[-1].id == leaf:
            return self.nodes
        parent = self.changed.get(leaf)
        if leaf in self.positions:
            nodes = list(self.nodes[:self.positions[leaf] + 1])
        elif parent in self.positions:
            nodes = [*self.nodes[:self.positions[parent] + 1], store._get_node_readonly_locked(leaf)]
        elif self.nodes and self.nodes[0].id not in self.changed:
            nodes = path_nodes(store, leaf, cached_root=self.nodes[0])
            self.changed.clear()
        else:
            nodes = store.get_path(leaf)
            self.changed.clear()
        for node_id in self.changed.keys() & self.positions.keys():
            index = self.positions[node_id]
            if index < len(nodes) and nodes[index].id == node_id:
                nodes[index] = store._get_node_readonly_locked(node_id)
        self.nodes = tuple(nodes)
        self.positions = {node.id: index for index, node in enumerate(nodes)}
        self.changed.clear()
        return self.nodes


@contextmanager
def model_read_scope(router, tree_id):
    """Pin a path for related readers. The last reader releases all raw payloads."""
    with router._lease(tree_id) as store, store._lock:
        if store._model_path is None:
            store._model_path = ModelPath()
        cache = store._model_path
        cache.users += 1
    # Hooks may close or evict a tree. Hold neither its lease nor its lock
    # across caller code. A reopened store starts with an empty cache.
    try:
        yield cache
    finally:
        with store._lock:
            cache.users -= 1
            if not cache.users:
                cache.release_nodes()


def model_path(router, tree_id, leaf):
    from .router import ContextStoreRouter
    if not isinstance(router, ContextStoreRouter):
        return router.get_path(tree_id, leaf)
    with router._lease(tree_id) as store, store._lock:
        store._ensure_available()
        if store._model_path is None:
            store._model_path = ModelPath()
        return store._model_path.read(store, leaf)


@contextmanager
def preceding_nodes(router, tree_id, leaf):
    """Visit parents nearest first, reading only as far as the caller consumes."""
    from .router import ContextStoreRouter
    from .turn_reads import read_view

    if not isinstance(router, ContextStoreRouter):
        yield reversed(router.get_path(tree_id, leaf)[:-1])
        return
    with read_view(router, tree_id) as (store, db):
        row = db.execute("SELECT parent_id FROM context_nodes WHERE node_id=?", (leaf,)).fetchone()

        def parents(parent):
            while parent is not None:
                node = store.get_node(parent)
                yield node
                parent = node.parent_id

        yield parents(row[0] if row else None)


_UNPRUNED_REFERENCE_KINDS = frozenset({
    "current_time",
    "assistant_cards",
    "assistant_work_device",
    "session_management_import",
})
_UNPRUNED_REFERENCE_SOURCES = frozenset({
    "cyrene_time_context",
    "cyrene_cards",
    "session_management.work_device",
    "session_management.import",
})


def latest_context_mount(router, tree_id, leaf, *, kind=None, source=None, newest_created=False, root_id=None):
    """Select one matching context record without loading other nodes' bodies.

    A missing leaf is used only for the pinned shelf's tree-wide preview.
    """
    from collections.abc import Mapping
    from datetime import datetime
    from .router import ContextStoreRouter
    from .serialization import clone_json_value
    from .turn_reads import read_view

    if not leaf and not (root_id and newest_created):
        return None
    if not isinstance(router, ContextStoreRouter):
        nodes = router.get_path(tree_id, leaf) if leaf else router.get_subtree(tree_id, root_id)
        matches = (node for node in reversed(nodes) if isinstance(node.value, Mapping)
                   and node.value.get("role") == "context"
                   and (kind is None or node.value.get("context_kind") == kind)
                   and (source is None or node.value.get("context_source") == source))
        node = (max(matches, key=lambda n: (n.created_at, n.id), default=None)
                if newest_created else next(matches, None))
        return clone_json_value(node.value) if node else None

    with read_view(router, tree_id) as (store, db):
        # Fast path: reuse the active model_read_scope working path in memory
        # instead of repeating a full recursive CTE walk per ModelStart hook.
        # When the cached working path is pruned, only trust it for kinds/sources
        # that projected_working_path is guaranteed never to prune.
        if leaf and not newest_created and store._model_path is not None:
            cached_nodes, pruned = store._model_path.cached_working_nodes(store, leaf)
            if cached_nodes is not None and (
                not pruned
                or kind in _UNPRUNED_REFERENCE_KINDS
                or source in _UNPRUNED_REFERENCE_SOURCES
            ):
                for node in reversed(cached_nodes):
                    val = node.value
                    if (
                        (type(val) is dict or isinstance(val, Mapping))
                        and val.get("role") == "context"
                        and (kind is None or val.get("context_kind") == kind)
                        and (source is None or val.get("context_source") == source)
                    ):
                        return clone_json_value(val)
                return None
        # Walk the compact checkpoint rows. Only examine full JSON on context
        # nodes, so reaching the root never decodes archived task documents.
        ancestry = """WITH RECURSIVE branch(node_id, depth) AS (
            SELECT ?, 0 UNION ALL
            SELECT p.parent_id, branch.depth + 1 FROM branch
            JOIN context_checkpoint_nodes p USING (node_id) WHERE p.parent_id IS NOT NULL
        )""" if leaf else ""
        scope = "branch CROSS JOIN context_checkpoint_nodes p USING(node_id)" if leaf else "context_checkpoint_nodes p"
        params = [leaf] if leaf else []
        query = f"""{ancestry} SELECT n.node_id, n.created_at FROM {scope}
            CROSS JOIN context_nodes n USING(node_id) WHERE json_extract(p.value_json,'$.role')='context'"""
        for field, value in (("context_kind", kind), ("context_source", source)):
            if value is not None:
                query += f" AND json_extract(n.value_json,'$.{field}')=?"
                params.append(value)
        if newest_created:
            rows = db.execute(query, params)
            row = max(rows, key=lambda r: (datetime.fromisoformat(r[1]), r[0]), default=None)
        else:
            row = db.execute(query + " ORDER BY branch.depth LIMIT 1", params).fetchone()
        return store.get_node(row[0]).value if row else None


def latest_path_value(router, tree_id, leaf, **fields):
    """Return an isolated matching mount to a hook without exporting a cached node."""
    from .serialization import clone_json_value
    if (leaf and fields.get("role") == "context"
            and fields.keys() <= {"role", "context_kind", "context_source"}
            and all(isinstance(value, str) for value in fields.values())):
        return latest_context_mount(router, tree_id, leaf, kind=fields.get("context_kind"),
                                    source=fields.get("context_source"))
    if leaf:
        path = model_path(router, tree_id, leaf)
        for node in reversed(path):
            if all(node.value.get(key) == value for key, value in fields.items()):
                return clone_json_value(node.value)
    return None


def readonly_full_path(router, tree_id: str, leaf: str):
    """Read-only complete ancestry reusing compact working_root (no inactive body expansion)."""
    from .router import ContextStoreRouter
    from .task_storage import read_transaction, working_root

    if not isinstance(router, ContextStoreRouter):
        return router.get_path(tree_id, leaf)
    with router._lease(tree_id) as store, store._lock:
        store._ensure_available()
        cache = store._model_path
        if cache and cache.users:
            cache.refresh(store)
            if cache.nodes and not cache.changed and cache.nodes[-1].id == leaf:
                return cache.nodes
        with read_transaction(store._connection):
            root = working_root(store, readonly=True)
            if leaf == root.id:
                return [root]
            return path_nodes(store, leaf, cached_root=root, clone_values=False)


def latest_tree_run_id(router, tree_id: str, root_id: str = "") -> str:
    """Return the non-empty run_id of the most recently updated node in the tree."""
    from collections.abc import Mapping
    from .router import ContextStoreRouter
    from .turn_reads import read_view

    if not isinstance(router, ContextStoreRouter):
        nodes = router.get_subtree(tree_id, root_id)
        latest = max(
            (
                node
                for node in nodes
                if str((node.value if isinstance(node.value, Mapping) else {}).get("run_id") or "")
            ),
            key=lambda node: (
                getattr(node, "updated_at", None),
                str(getattr(node, "id", "")),
            ),
            default=None,
        )
        if latest is None:
            return ""
        return str((latest.value if isinstance(latest.value, Mapping) else {}).get("run_id") or "")
    with read_view(router, tree_id) as (_store, db):
        row = db.execute(
            """
            SELECT COALESCE(
                CASE
                    WHEN json_type(value_json, '$.run_id') = 'text'
                        THEN json_extract(value_json, '$.run_id')
                    ELSE cyrene_legacy_run_id(value_json -> '$.run_id')
                END,
                ''
            ) AS run_id
            FROM context_checkpoint_nodes
            WHERE json_type(value_json, '$.run_id') IS NOT NULL
              AND (
                  (json_type(value_json, '$.run_id') = 'text' AND json_extract(value_json, '$.run_id') != '')
                  OR (json_type(value_json, '$.run_id') != 'text'
                      AND COALESCE(cyrene_legacy_run_id(value_json -> '$.run_id'), '') != '')
              )
            ORDER BY updated_at DESC, node_id DESC
            LIMIT 1
            """
        ).fetchone()
        return str(row[0] or "") if row is not None else ""
