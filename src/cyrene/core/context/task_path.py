"""Prove when an older dialogue prefix cannot contribute to task projection.

Every contributing record must be on the actual ancestry. When a fork, an edit
or a context mount prevents that proof, use the complete ordered path.
"""
_OWNER = "json_extract(value_json,'$.task_context_id')"
_SPECIAL = """parent_id IS NOT NULL AND (
    coalesce(json_extract(value_json,'$.role'),'') NOT IN ('user','assistant','model_observation')
    OR json_type(value_json,'$.error')='true' OR json_type(value_json,'$.cancelled')='true'
    OR json_type(value_json,'$.task_control')='true')"""
_LIMIT = 256


def ensure_task_path_indexes(db):
    db.execute(f"CREATE INDEX IF NOT EXISTS idx_task_owners ON context_nodes({_OWNER},node_id) WHERE {_OWNER} IS NOT NULL")
    db.execute(f"CREATE INDEX IF NOT EXISTS idx_task_special ON context_nodes(node_id) WHERE {_SPECIAL}")


def visible_suffix(store, root, leaf, *, reconcile=False):
    state = root.value.get("_task_contexts") if isinstance(root.value, dict) else None
    if not state or root.value.get("context_projection") or root.value.get("context_graph_overrides"):
        return None
    docs = state["documents"]
    active = state.get("active")
    if leaf == root.id:
        return [root]
    if not reconcile and active and len(docs) == 1 and active in docs:
        from .graph_reads import path_nodes

        return path_nodes(store, leaf, cached_root=root, clone_values=False)
    selected = docs.values() if reconcile else [docs.get(active, {})]
    needed = set()
    for doc in [*selected, state.get("shared", {})]:
        body = doc.get("body", [])
        if not isinstance(body, list):
            return None
        needed.update(doc.get("user_nodes", []))
        for record in body:
            if not isinstance(record, dict):
                return None
            if "value" in record:
                needed.add(record.get("id"))
            if record.get("after_node_id"):
                needed.add(record["after_node_id"])
    db = store._connection
    special = db.execute(f"SELECT node_id FROM context_nodes INDEXED BY idx_task_special WHERE {_SPECIAL} LIMIT ?",
                         (_LIMIT+1,)).fetchall()
    if len(special) > _LIMIT:
        return None
    needed.update(row[0] for row in special)
    if reconcile or active:
        condition, params = ("", ()) if reconcile else (f" AND {_OWNER}=?", (active,))
        # A task can itself have a large legitimate working set. Scale the
        # proof budget with that visible body, independently of archived turns.
        budget = len(needed) + _LIMIT
        rows = db.execute(f"""SELECT node_id FROM context_nodes WHERE {_OWNER} IS NOT NULL
                              {condition} LIMIT ?""", (*params, budget+1)).fetchall()
        if len(rows) > budget:
            return None
        needed.update(row[0] for row in rows)
    needed.discard(root.id)
    if leaf == root.id:
        return [root]
    walk_budget = 2 * len(needed) + _LIMIT
    rows = db.execute(
        """
        WITH RECURSIVE ancestors(node_id, depth) AS (
            SELECT node_id, 0 FROM context_nodes WHERE node_id = ?
            UNION ALL
            SELECT node.parent_id, ancestors.depth + 1
            FROM ancestors JOIN context_nodes AS node USING (node_id)
            WHERE node.parent_id IS NOT NULL AND node.parent_id != ? AND ancestors.depth < ?
        )
        SELECT node.node_id, node.parent_id, node.value_json, node.created_at, node.updated_at
        FROM ancestors JOIN context_nodes AS node USING (node_id)
        ORDER BY ancestors.depth ASC
        """,
        (leaf, root.id, walk_budget),
    ).fetchall()
    if not rows:
        store._require_node_row(leaf)
    suffix = []
    next_parent = leaf
    for row in rows:
        node = store._node_from_row(row)
        suffix.append(node)
        needed.discard(node.id)
        value = node.value
        if not needed and value.get("role") == "user" and not value.get("runtime_guidance"):
            return [root, *reversed(suffix)]
        next_parent = node.parent_id
    return [root, *reversed(suffix)] if next_parent == root.id else None
