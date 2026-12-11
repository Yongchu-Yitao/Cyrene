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


def projected_working_path(store, root, leaf):
    """Load only ancestry nodes that can affect foreground task projection.

    Uses the compact ``context_checkpoint_nodes`` header table to walk ancestry
    without fetching bulky inactive/archived task payloads, old session prompts,
    or ``model_observation`` records. Returns ``None`` whenever a conservative
    proof cannot be established so callers fall back to full ``path_nodes``.
    """
    import json
    from .tasks import carried_clarifications

    state = root.value.get("_task_contexts") if isinstance(root.value, dict) else None
    if not state or root.value.get("context_projection") or root.value.get("context_graph_overrides"):
        return None
    if leaf == root.id:
        return [root]

    active = state.get("active")
    docs = state.get("documents")
    if not isinstance(docs, dict):
        return None
    doc = docs.get(active, {}) if active else {}
    shared = state.get("shared", {})
    if not isinstance(doc, dict) or not isinstance(shared, dict):
        return None

    db = store._connection
    cp_rows = db.execute(
        """
        WITH RECURSIVE ancestors(node_id, depth) AS (
            SELECT node_id, 0 FROM context_checkpoint_nodes WHERE node_id = ?
            UNION ALL
            SELECT p.parent_id, ancestors.depth + 1
            FROM ancestors JOIN context_checkpoint_nodes AS p USING (node_id)
            WHERE p.parent_id IS NOT NULL AND p.parent_id != ?
        )
        SELECT p.node_id, p.parent_id, p.value_json, ancestors.depth
        FROM ancestors JOIN context_checkpoint_nodes AS p USING (node_id)
        """,
        (leaf, root.id),
    ).fetchall()
    if not cp_rows:
        return None

    count = len(cp_rows)
    headers = [None] * count
    for node_id, parent_id, value_json, depth in cp_rows:
        headers[count - 1 - depth] = (node_id, parent_id, json.loads(value_json))
    if headers[0] is None or headers[0][1] != root.id:
        return None

    path_ids = {entry[0] for entry in headers}

    # Match current_request_start() and projection.py's current_run_id rules.
    request_start = count
    last_user_run_id = ""
    leaf_run_id = ""
    for idx in range(count - 1, -1, -1):
        val = headers[idx][2]
        rid = str(val.get("run_id") or "")
        if not leaf_run_id and rid:
            leaf_run_id = rid
        if val.get("role") == "user":
            if not last_user_run_id:
                last_user_run_id = rid
            if not val.get("runtime_guidance") and request_start == count:
                request_start = idx
                if last_user_run_id and leaf_run_id:
                    break

    active_owned = set()
    if active:
        rows = db.execute(
            f"SELECT node_id FROM context_nodes WHERE {_OWNER} = ?",
            (active,),
        ).fetchall()
        active_owned = {row[0] for row in rows if row[0] in path_ids}

    covered = set(doc.get("covered") or ())
    referenced_ids = set()
    for section in (doc, shared):
        referenced_ids.update(section.get("user_nodes") or ())
        referenced_ids.update(section.get("reference_nodes") or ())
        body = section.get("body") or []
        if not isinstance(body, list):
            return None
        for entry in body:
            if not isinstance(entry, dict):
                return None
            if "value" in entry and entry.get("id"):
                referenced_ids.add(entry["id"])
            if entry.get("after_node_id"):
                referenced_ids.add(entry["after_node_id"])
    referenced_ids.update(carried_clarifications(state))
    referenced_ids.intersection_update(path_ids)

    needed = set(referenced_ids)
    for idx in range(request_start, count):
        nid, _pid, val = headers[idx]
        if val.get("role") != "model_observation":
            needed.add(nid)

    # Walk compact headers to preserve user ownership, interrupted-tool
    # termination markers, reflection/compaction nodes, and active children.
    request_users: list[str] = []
    cur_run_id = None
    active_user_ids = set(doc.get("user_nodes") or ()) & path_ids
    active_assistant_ids: set[str] = set()
    for idx, (nid, pid, val) in enumerate(headers):
        role = val.get("role")
        if val.get("cancelled") is True or val.get("error") is True:
            needed.add(nid)
        if role == "user":
            if not (val.get("runtime_guidance") and cur_run_id and cur_run_id == val.get("run_id")):
                request_users = []
            cur_run_id = val.get("run_id")
            request_users.append(nid)
            if nid in active_owned:
                active_user_ids.add(nid)
        elif role == "assistant":
            if nid in active_owned:
                active_user_ids.update(request_users)
                if nid not in covered or idx >= request_start or nid in referenced_ids:
                    active_assistant_ids.add(nid)
                    needed.add(nid)
        elif role == "tool_results":
            if nid in active_owned and (nid not in covered or idx >= request_start or nid in referenced_ids):
                needed.add(nid)
            elif pid in active_assistant_ids or pid in referenced_ids:
                needed.add(nid)
        elif role in ("context_compaction", "context_reflection"):
            needed.add(nid)
        elif pid in active_assistant_ids and role != "model_observation":
            needed.add(nid)

    needed.update(active_user_ids)

    current_run_ids = {rid for rid in (last_user_run_id, leaf_run_id) if rid}
    keep_empty_run_session = not last_user_run_id
    candidate_context_ids: list[str] = []
    preceding_user_id = None
    for nid, _pid, val in headers:
        role = val.get("role")
        if role == "user":
            preceding_user_id = nid
        elif role == "context" and nid not in needed:
            rid = str(val.get("run_id") or "")
            if (rid and rid in current_run_ids) or (preceding_user_id in needed):
                needed.add(nid)
            else:
                candidate_context_ids.append(nid)

    if candidate_context_ids:
        from .graph_reads import _UNPRUNED_REFERENCE_KINDS, _UNPRUNED_REFERENCE_SOURCES

        kind_literals = ",".join(f"'{item}'" for item in sorted(_UNPRUNED_REFERENCE_KINDS))
        source_literals = ",".join(f"'{item}'" for item in sorted(_UNPRUNED_REFERENCE_SOURCES))
        empty_run_clause = (
            """
                OR (
                  coalesce(json_extract(value_json, '$.run_id'), '') = ''
                  AND coalesce(json_extract(value_json, '$.context_lifecycle'), '') != 'turn'
                  AND coalesce(json_extract(value_json, '$.context_source'), '') != 'TurnStart'
                  AND coalesce(json_extract(value_json, '$.context_kind'), '') NOT LIKE 'turn_%'
                )
            """
            if keep_empty_run_session
            else ""
        )
        source_clause = (
            "OR json_extract(value_json, '$.source_node_id') IN (SELECT value FROM json_each(?))"
            if active_user_ids
            else ""
        )
        params = [json.dumps(candidate_context_ids)]
        if active_user_ids:
            params.append(json.dumps(list(active_user_ids)))
        keep_ctx = db.execute(
            f"""
            SELECT node_id FROM context_nodes
            WHERE node_id IN (SELECT value FROM json_each(?))
              AND (
                json_extract(value_json, '$.context_lifecycle') IN ('reference', 'model')
                OR (
                  coalesce(json_extract(value_json, '$.context_lifecycle'), '') != 'session'
                  AND (
                    json_extract(value_json, '$.context_kind') LIKE 'task_%'
                    OR json_extract(value_json, '$.context_kind') IN ({kind_literals})
                    OR json_extract(value_json, '$.context_source') IN ({source_literals})
                    {source_clause}
                    {empty_run_clause}
                  )
                )
              )
            """,
            params,
        ).fetchall()
        needed.update(row[0] for row in keep_ctx)

    by_id = {}
    if needed:
        store._sync_node_cache_locked()
        missing = []
        for nid in needed:
            cached = store._node_cache.get(nid)
            if cached is not None:
                by_id[nid] = cached
            else:
                missing.append(nid)
        if missing:
            full_rows = db.execute(
                """
                SELECT node_id, parent_id, value_json, created_at, updated_at
                FROM context_nodes
                WHERE node_id IN (SELECT value FROM json_each(?))
                """,
                (json.dumps(missing),),
            ).fetchall()
            for row in full_rows:
                node = store._node_from_row(row, readonly=True)
                store._put_cached_node_locked(node)
                by_id[row[0]] = node

    result = [root]
    for nid, _pid, _val in headers:
        node = by_id.get(nid)
        if node is not None:
            result.append(node)
    return result
