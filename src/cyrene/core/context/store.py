"""A SQLite-backed store that owns exactly one context tree."""

from __future__ import annotations

from contextlib import nullcontext
import logging
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..hook import CONTEXT_CHANGE, CONTEXT_USED, ContextUsed, HookEvent
from ..observability import log_operation
from .graph_reads import path_nodes
from .task_storage import expand, pack, prepare_root_projection, read_transaction, root_read
from .hook_store import TreeHookStore
from .errors import (
    ContextError,
    NodeHasChildrenError,
    NodeChangedError,
    NodeNotFoundError,
    RootDeletionError,
    TreeNotFoundError,
)
from .tree import ContextChange, ContextNode, ContextTree
from .schema import connect, ensure_tree_schema, transaction
from .serialization import (
    Clock,
    clone_decoded_json,
    clone_json_value,
    decode_value,
    encode_value,
    normalize_time,
    parse_stored_timestamp,
    utc_now,
)

logger = logging.getLogger(__name__)

_MISSING = object()
_NODE_CACHE_LIMIT = 512
TokenCounter = Callable[[Any], int]


def default_token_counter(value: Any) -> int:
    """Return a stable approximation until a model tokenizer is injected."""

    return _encoded_token_count(encode_value(value))


def _encoded_token_count(encoded: str) -> int:
    return max(1, (len(encoded.encode("utf-8")) + 3) // 4)


class ContextTreeStore:
    """Own one tree database, one connection, and one write lock."""

    def __init__(
        self,
        database: str | Path,
        *,
        clock: Clock = utc_now,
        token_counter: TokenCounter = default_token_counter,
        token_limit: int = 0,
        _tree_id: str | None = None,
        _root_id: str | None = None,
        _root_value: Any = _MISSING,
        plugin_active: Callable[[str, HookEvent], bool] | None = None,
    ) -> None:
        self.database = Path(database).expanduser().resolve()
        self._clock = clock
        self._token_counter = token_counter
        self._token_limit = int(token_limit)
        self._lock = threading.RLock()
        self._last_deliveries = threading.local()
        self._model_path = None
        self._node_cache: OrderedDict[str, ContextNode] = OrderedDict()
        self._path_tokens_cache: dict[str, int] = {}
        self._working_root_cache: ContextNode | None = None
        self._children_cache: dict[str | None, list[str]] | None = None
        self._cache_data_version: int | None = None
        self._write_seq = 0
        self._maybe_has_task_bodies = _root_value is _MISSING
        self._closed = False
        self._deleted = False
        self._connection = connect(self.database)
        ensure_tree_schema(self._connection)
        self._backfill_token_counts()
        self.hooks = TreeHookStore(self._connection, self._lock, plugin_active=plugin_active)

        try:
            if _root_value is _MISSING:
                self._tree = self._load_tree()
                prepare_root_projection(self)
            else:
                if not _tree_id or not _root_id:
                    raise ValueError("tree_id and root_id are required when creating a tree")
                self._tree = self._initialize_tree(_tree_id, _root_id, _root_value)
        except Exception as exc:
            log_operation(
                logger,
                "context.store",
                "open",
                phase="failed",
                level=logging.ERROR,
                exc_info=True,
                database=self.database,
                requested_tree_id=_tree_id,
                requested_root_id=_root_id,
                error=exc,
            )
            self.close()
            raise
        log_operation(
            logger,
            "context.store",
            "open",
            phase="completed",
            level=logging.DEBUG,
            database=self.database,
            tree_id=self._tree.id,
            root_id=self._tree.root_id,
            created=_root_value is not _MISSING,
            token_limit=self._token_limit,
        )

    @classmethod
    def create(
        cls,
        database: str | Path,
        *,
        tree_id: str,
        root_id: str,
        root_value: Any = None,
        clock: Clock = utc_now,
        token_counter: TokenCounter = default_token_counter,
        token_limit: int = 0,
        plugin_active: Callable[[str, HookEvent], bool] | None = None,
    ) -> ContextTreeStore:
        return cls(
            database,
            clock=clock,
            token_counter=token_counter,
            token_limit=token_limit,
            _tree_id=str(tree_id),
            _root_id=str(root_id),
            _root_value=root_value,
            plugin_active=plugin_active,
        )

    def __enter__(self) -> ContextTreeStore:
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _traceback: Any) -> None:
        self.close()

    @property
    def tree(self) -> ContextTree:
        return self._tree

    @staticmethod
    def _new_node_id() -> str:
        return f"node_{uuid4().hex}"

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._clear_node_cache_locked()
            self._connection.close()
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "close",
                phase="completed",
                level=logging.DEBUG,
                database=self.database,
                tree_id=getattr(getattr(self, "_tree", None), "id", None),
            )

    def _make_readonly_node(
        self,
        node_id: str,
        parent_id: str | None,
        value: Any,
        created_at: datetime,
        updated_at: datetime,
    ) -> ContextNode:
        node = ContextNode(
            node_id,
            self._tree.id,
            parent_id,
            value,
            created_at,
            updated_at,
        )
        object.__setattr__(node, "_store_readonly", True)
        return node

    @staticmethod
    def _clone_node(node: ContextNode) -> ContextNode:
        return ContextNode(
            node.id,
            node.tree_id,
            node.parent_id,
            clone_json_value(node.value),
            node.created_at,
            node.updated_at,
        )

    def _clear_node_cache_locked(self) -> None:
        self._node_cache.clear()
        self._path_tokens_cache.clear()
        self._working_root_cache = None
        self._children_cache = None
        self._maybe_has_task_bodies = True
        self._write_seq += 1

    def _sync_node_cache_locked(self) -> int:
        version = int(self._connection.execute("PRAGMA data_version").fetchone()[0])
        if self._cache_data_version != version:
            self._clear_node_cache_locked()
            self._cache_data_version = version
        return version

    def _put_cached_node_locked(self, node: ContextNode) -> None:
        node_id = node.id
        if node_id in self._node_cache:
            self._node_cache.move_to_end(node_id)
        elif len(self._node_cache) >= _NODE_CACHE_LIMIT:
            self._node_cache.popitem(last=False)
            self._children_cache = None
        self._node_cache[node_id] = node

    def _get_node_readonly_locked(self, node_id: str) -> ContextNode:
        normalized_id = str(node_id)
        self._sync_node_cache_locked()
        cached = self._node_cache.get(normalized_id)
        if cached is not None:
            self._node_cache.move_to_end(normalized_id)
            return cached
        with read_transaction(self._connection):
            row = self._require_node_row(normalized_id)
            node = self._node_from_row(row, readonly=True)
        self._put_cached_node_locked(node)
        return node

    def _ensure_available(self) -> None:
        if self._closed:
            log_operation(
                logger,
                "context.store",
                "availability_check",
                phase="failed",
                level=logging.ERROR,
                database=self.database,
                tree_id=getattr(getattr(self, "_tree", None), "id", None),
                reason="closed",
            )
            raise ContextError("context tree store is closed")
        if self._deleted:
            log_operation(
                logger,
                "context.store",
                "availability_check",
                phase="failed",
                level=logging.ERROR,
                database=self.database,
                tree_id=self._tree.id,
                reason="deleted",
            )
            raise TreeNotFoundError(f"context tree has been deleted: {self._tree.id}")

    def _now(self) -> datetime:
        return normalize_time(self._clock())

    def _count_tokens(self, value: Any, *, encoded: str | None = None) -> int:
        if encoded is not None and self._token_counter is default_token_counter:
            return _encoded_token_count(encoded)
        count = self._token_counter(value)
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("token_counter must return a non-negative integer")
        return count

    def _backfill_token_counts(self) -> None:
        """Calculate counters once for databases created before token caching."""

        missing = self._connection.execute(
            "SELECT 1 FROM context_nodes "
            "WHERE self_token_count IS NULL OR path_token_count IS NULL LIMIT 1"
        ).fetchone()
        if missing is None:
            return
        rows = self._connection.execute(
            """
            WITH RECURSIVE ordered(node_id, parent_id, value_json, depth) AS (
                SELECT node_id, parent_id, value_json, 0
                FROM context_nodes WHERE parent_id IS NULL
                UNION ALL
                SELECT child.node_id, child.parent_id, child.value_json,
                       ordered.depth + 1
                FROM context_nodes AS child
                JOIN ordered ON child.parent_id = ordered.node_id
            )
            SELECT node_id, parent_id, value_json
            FROM ordered ORDER BY depth, node_id
            """
        ).fetchall()
        path_tokens: dict[str, int] = {}
        updates: list[tuple[int, int, str]] = []
        for row in rows:
            node_id = str(row["node_id"])
            parent_id = (
                str(row["parent_id"]) if row["parent_id"] is not None else None
            )
            value = decode_value(str(row["value_json"]))
            if row["parent_id"] is None:
                expand(self._connection, value)
            self_tokens = self._count_tokens(value)
            path_total = self_tokens + (path_tokens.get(parent_id, 0) if parent_id else 0)
            path_tokens[node_id] = path_total
            updates.append((self_tokens, path_total, node_id))
        if updates:
            with transaction(self._connection):
                self._connection.executemany(
                    "UPDATE context_nodes SET self_token_count = ?, "
                    "path_token_count = ? WHERE node_id = ?",
                    updates,
                )

    def _initialize_tree(self, tree_id: str, root_id: str, root_value: Any) -> ContextTree:
        encoded = encode_value(root_value)
        self_tokens = self._count_tokens(root_value, encoded=encoded)
        created_at = self._now()
        timestamp = created_at.isoformat()
        with transaction(self._connection):
            existing = self._connection.execute(
                "SELECT 1 FROM context_tree_metadata WHERE singleton = 1"
            ).fetchone()
            if existing is not None:
                raise ContextError(f"context tree database is already initialized: {self.database}")
            self._connection.execute(
                """
                INSERT INTO context_tree_metadata(singleton, tree_id, root_id, created_at)
                VALUES (1, ?, ?, ?)
                """,
                (tree_id, root_id, timestamp),
            )
            self._connection.execute(
                """
                INSERT INTO context_nodes(
                    node_id, parent_id, value_json, self_token_count,
                    path_token_count, created_at, updated_at
                ) VALUES (?, NULL, ?, ?, ?, ?, ?)
                """,
                (root_id, encoded, self_tokens, self_tokens, timestamp, timestamp),
            )
        tree = ContextTree(tree_id, root_id, created_at)
        self._tree = tree
        self._cache_data_version = int(
            self._connection.execute("PRAGMA data_version").fetchone()[0]
        )
        cached_root = self._make_readonly_node(
            root_id,
            None,
            clone_decoded_json(root_value, encoded),
            created_at,
            created_at,
        )
        self._node_cache[root_id] = cached_root
        self._path_tokens_cache[root_id] = self_tokens
        self._working_root_cache = cached_root
        self._children_cache = {None: [root_id]}
        self._maybe_has_task_bodies = False
        return tree

    def _load_tree(self) -> ContextTree:
        row = self._connection.execute(
            """
            SELECT tree_id, root_id, created_at
            FROM context_tree_metadata
            WHERE singleton = 1
            """
        ).fetchone()
        if row is None:
            self.close()
            raise TreeNotFoundError(f"context tree database is not initialized: {self.database}")
        return ContextTree(
            id=str(row["tree_id"]),
            root_id=str(row["root_id"]),
            created_at=normalize_time(datetime.fromisoformat(str(row["created_at"]))),
        )

    def committed_state(self) -> tuple[str, str]:
        """Return the public conversation branch accepted by the host."""

        with self._lock:
            self._ensure_available()
            row = self._connection.execute(
                "SELECT committed_leaf_id, committed_run_id "
                "FROM context_tree_metadata WHERE singleton = 1"
            ).fetchone()
        if row is None:
            return "", ""
        return (
            str(row["committed_leaf_id"] or ""),
            str(row["committed_run_id"] or ""),
        )

    def commit_state(self, leaf_id: str, run_id: str) -> None:
        """Atomically select a durable branch after the public reply is saved."""

        normalized_leaf_id = str(leaf_id or "").strip()
        normalized_run_id = str(run_id or "").strip()
        if not normalized_leaf_id or not normalized_run_id:
            raise ValueError("leaf_id and run_id are required")
        with self._lock, transaction(self._connection):
            row = self._connection.execute(
                "SELECT value_json FROM context_nodes WHERE node_id = ?",
                (normalized_leaf_id,),
            ).fetchone()
            if row is None:
                raise NodeNotFoundError(
                    f"context node not found in tree {self._tree.id}: "
                    f"{normalized_leaf_id}"
                )
            value = decode_value(str(row["value_json"]))
            node_run_id = (
                str(value.get("run_id") or "")
                if isinstance(value, dict)
                else ""
            )
            if node_run_id and node_run_id != normalized_run_id:
                raise ValueError(
                    f"run_id {normalized_run_id} does not own node "
                    f"{normalized_leaf_id}"
                )
            self._connection.execute(
                "UPDATE context_tree_metadata "
                "SET committed_leaf_id = ?, committed_run_id = ? "
                "WHERE singleton = 1",
                (normalized_leaf_id, normalized_run_id),
            )

    def _node_from_row(
        self,
        row: sqlite3.Row,
        *,
        working: bool = False,
        readonly: bool = False,
    ) -> ContextNode:
        raw_value, raw_parent = row["value_json"], row["parent_id"]
        value = decode_value(raw_value if type(raw_value) is str else str(raw_value))
        if not working and raw_parent is None:
            value = expand(self._connection, value)
        raw_id, raw_created, raw_updated = row["node_id"], row["created_at"], row["updated_at"]
        node = ContextNode(
            raw_id if type(raw_id) is str else str(raw_id), self._tree.id,
            None if raw_parent is None else (raw_parent if type(raw_parent) is str else str(raw_parent)),
            value,
            parse_stored_timestamp(raw_created if type(raw_created) is str else str(raw_created)),
            parse_stored_timestamp(raw_updated if type(raw_updated) is str else str(raw_updated)),
        )
        if readonly:
            object.__setattr__(node, "_store_readonly", True)
        return node

    def _context_usage(
        self,
        node_id: str,
        time: datetime,
        *,
        include_node_tokens: bool,
    ) -> ContextUsed:
        row = self._connection.execute(
            """SELECT n.path_token_count + root.self_token_count - root.path_token_count AS path_token_count
               FROM context_nodes n, context_nodes root
               WHERE n.node_id = ? AND root.parent_id IS NULL""",
            (str(node_id),),
        ).fetchone()
        if row is None:
            raise NodeNotFoundError(
                f"context node not found in tree {self._tree.id}: {node_id}"
            )
        tokens = int(row["path_token_count"] or 0)
        node_tokens: dict[str, int] = {}
        if include_node_tokens:
            rows = self._connection.execute(
            """
            WITH RECURSIVE ancestors(
                node_id, parent_id, self_token_count, depth
            ) AS (
                SELECT node_id, parent_id, self_token_count, 0
                FROM context_nodes
                WHERE node_id = ?
                UNION ALL
                SELECT parent.node_id, parent.parent_id, parent.self_token_count,
                       ancestors.depth + 1
                FROM context_nodes AS parent
                JOIN ancestors ON parent.node_id = ancestors.parent_id
            )
            SELECT node_id, self_token_count
            FROM ancestors
            ORDER BY depth DESC
            """,
            (str(node_id),),
            ).fetchall()
            node_tokens = {
                str(ancestor["node_id"]): int(ancestor["self_token_count"] or 0)
                for ancestor in rows
            }
        usage = ContextUsed(
            tree_id=self._tree.id,
            node_id=str(node_id),
            tokens=tokens,
            token_limit=self._token_limit,
            usage_ratio=(tokens / self._token_limit) if self._token_limit else 0.0,
            node_tokens=node_tokens,
            time=time,
        )
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "calculate_usage",
                phase="completed",
                tree_id=self._tree.id,
                node_id=node_id,
                tokens=tokens,
                token_limit=self._token_limit,
                usage_ratio=usage.usage_ratio,
                node_tokens=node_tokens,
            )
        return usage

    def _context_used_probe(self) -> ContextUsed:
        limit = self._token_limit
        return ContextUsed(
            tree_id=self._tree.id,
            node_id="",
            tokens=1 if limit else 0,
            token_limit=limit,
            usage_ratio=(1.0 / limit) if limit else 0.0,
            node_tokens={},
            time=self._tree.created_at,
        )

    def _subtree_ids_locked(self, node_id: str) -> tuple[str, ...]:
        rows = self._connection.execute(
            """
            WITH RECURSIVE subtree(node_id, parent_id, created_at) AS (
                SELECT node_id, parent_id, created_at FROM context_nodes WHERE node_id = ?
                UNION ALL
                SELECT child.node_id, child.parent_id, child.created_at
                FROM context_nodes AS child
                JOIN subtree ON child.parent_id = subtree.node_id
            )
            SELECT node_id, parent_id, created_at FROM subtree
            """,
            (node_id,),
        ).fetchall()
        if len(rows) <= 1:
            return tuple(str(row[0]) for row in rows)
        children_by_parent: dict[str, list[tuple[str, str]]] = {}
        for row in rows:
            nid = str(row[0])
            pid = row[1]
            if nid != node_id and pid is not None:
                children_by_parent.setdefault(str(pid), []).append((str(row[2]), nid))
        ordered: list[str] = []
        stack: list[str] = [node_id]
        while stack:
            current = stack.pop()
            ordered.append(current)
            children = children_by_parent.get(current)
            if children:
                if len(children) > 1:
                    children.sort(reverse=True)
                stack.extend(cid for _created, cid in children)
        return tuple(ordered)

    def _enqueue_change(
        self,
        change: ContextChange,
        *,
        report_usage: bool = True,
        data_version: int | None = None,
        node_value: Any = None,
        has_node_value: bool = False,
    ) -> int:
        is_root = change.node_id == self._tree.root_id
        if has_node_value:
            change_deliveries = self.hooks.enqueue(
                HookEvent(
                    CONTEXT_CHANGE,
                    change.tree_id,
                    change.time,
                    payload=change,
                    node_id=change.node_id,
                    is_root=is_root,
                ),
                data_version=data_version,
                node_value=node_value,
            )
        elif self.hooks.has_enabled_hook(
            CONTEXT_CHANGE, is_root=is_root, data_version=data_version
        ):
            change_deliveries = self.hooks.enqueue(
                HookEvent(
                    CONTEXT_CHANGE,
                    change.tree_id,
                    change.time,
                    payload=change,
                    node_id=change.node_id,
                    is_root=is_root,
                ),
                data_version=data_version,
            )
        else:
            change_deliveries = 0
        if report_usage and self.hooks.has_enabled_hook(
            CONTEXT_USED,
            is_root=is_root,
            data_version=data_version,
            payload=self._context_used_probe(),
        ):
            usage = self._context_usage(
                change.node_id,
                change.time,
                include_node_tokens=(
                    self.hooks.context_used_node_tokens_required(
                        data_version=data_version
                    )
                ),
            )
            usage_deliveries = self.hooks.enqueue(
                HookEvent(
                    CONTEXT_USED,
                    usage.tree_id,
                    usage.time,
                    payload=usage,
                    node_id=usage.node_id,
                    is_root=is_root,
                ),
                data_version=data_version,
            )
        else:
            usage_deliveries = 0
        total = change_deliveries + usage_deliveries
        self._last_deliveries.count = getattr(self._last_deliveries, "count", 0) + total
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "enqueue_change",
                phase="completed",
                tree_id=change.tree_id,
                node_id=change.node_id,
                context_action=change.action,
                change=change,
                context_change_deliveries=change_deliveries,
                context_used_deliveries=usage_deliveries,
            )
        return total

    def enqueue_initial_root(self) -> None:
        """Queue root notifications after initial Hooks have been installed."""

        self._last_deliveries.count = 0
        with self._lock:
            self._ensure_available()
            change = ContextChange(
                self._tree.id,
                self._tree.root_id,
                "mount",
                self._tree.created_at,
            )
            with transaction(self._connection):
                self._enqueue_change(change)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "enqueue_initial_root",
                phase="completed",
                tree_id=self._tree.id,
                root_id=self._tree.root_id,
            )

    def enqueue_context_used(self, usage: ContextUsed) -> None:
        self._last_deliveries.count = 0
        with self._lock, transaction(self._connection):
            deliveries = self.hooks.enqueue(
                HookEvent(
                    CONTEXT_USED,
                    usage.tree_id,
                    usage.time,
                    payload=usage,
                    node_id=usage.node_id,
                    is_root=usage.node_id == self._tree.root_id,
                )
            )
            self._last_deliveries.count = deliveries
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "enqueue_context_used",
                phase="completed",
                tree_id=usage.tree_id,
                node_id=usage.node_id,
                tokens=usage.tokens,
                token_limit=usage.token_limit,
                node_tokens=usage.node_tokens,
                deliveries=deliveries,
            )

    def _require_node_row(self, node_id: str, *, include_value: bool = True) -> sqlite3.Row:
        columns = "node_id, parent_id, self_token_count, path_token_count, created_at, updated_at"
        if include_value:
            columns += ", value_json"
        row = self._connection.execute(
            f"SELECT {columns} FROM context_nodes WHERE node_id = ?",
            (node_id,),
        ).fetchone()
        if row is None:
            log_operation(
                logger,
                "context.store",
                "require_node",
                phase="failed",
                level=logging.DEBUG,
                tree_id=self._tree.id,
                node_id=node_id,
                reason="not_found",
            )
            raise NodeNotFoundError(
                f"context node not found in tree {self._tree.id}: {node_id}"
            )
        return row

    def mount(
        self,
        parent_id: str,
        value: Any,
        *,
        node_id: str | None = None,
    ) -> ContextNode:
        parent_id = str(parent_id)
        node_id = str(node_id or self._new_node_id())
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        if debug_enabled:
            log_operation(
                logger,
                "context.store",
                "mount",
                phase="requested",
                tree_id=self._tree.id,
                parent_id=parent_id,
                node_id=node_id,
                value=value,
            )
        encoded = encode_value(value)
        self_tokens = self._count_tokens(value, encoded=encoded)
        created_at = self._now()
        timestamp = created_at.isoformat()
        self._last_deliveries.count = 0
        with self._lock:
            self._ensure_available()
            version = self._sync_node_cache_locked()
            cached_parent_tokens = self._path_tokens_cache.get(parent_id)
            needs_hooks = self.hooks.has_matching_context_change_hook(
                action="mount",
                is_root=False,
                node_value=value,
                data_version=version,
            ) or self.hooks.has_enabled_hook(
                CONTEXT_USED,
                is_root=False,
                data_version=version,
                payload=self._context_used_probe(),
            )
            try:
                if cached_parent_tokens is not None and not needs_hooks:
                    node_path_tokens = cached_parent_tokens + self_tokens
                    self._connection.execute(
                        """
                        INSERT INTO context_nodes(
                            node_id, parent_id, value_json, self_token_count,
                            path_token_count, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            node_id,
                            parent_id,
                            encoded,
                            self_tokens,
                            node_path_tokens,
                            timestamp,
                            timestamp,
                        ),
                    )
                else:
                    with transaction(self._connection):
                        if cached_parent_tokens is not None:
                            parent_path_tokens = cached_parent_tokens
                        else:
                            parent = self._require_node_row(parent_id, include_value=False)
                            parent_path_tokens = int(parent["path_token_count"] or 0)
                            self._path_tokens_cache[parent_id] = parent_path_tokens
                        node_path_tokens = parent_path_tokens + self_tokens
                        self._connection.execute(
                            """
                            INSERT INTO context_nodes(
                                node_id, parent_id, value_json, self_token_count,
                                path_token_count, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                node_id,
                                parent_id,
                                encoded,
                                self_tokens,
                                node_path_tokens,
                                timestamp,
                                timestamp,
                            ),
                        )
                        if needs_hooks:
                            self._enqueue_change(
                                ContextChange(
                                    self._tree.id,
                                    node_id,
                                    "mount",
                                    created_at,
                                    parent_id=parent_id,
                                ),
                                data_version=version,
                                node_value=value,
                                has_node_value=True,
                            )
                cached_node = self._make_readonly_node(
                    node_id,
                    parent_id,
                    clone_decoded_json(value, encoded),
                    created_at,
                    created_at,
                )
                self._put_cached_node_locked(cached_node)
                if len(self._path_tokens_cache) >= _NODE_CACHE_LIMIT:
                    self._path_tokens_cache.clear()
                self._path_tokens_cache[node_id] = node_path_tokens
                if self._children_cache is not None:
                    self._children_cache.setdefault(parent_id, []).append(node_id)
                self._write_seq += 1
                if self._model_path is not None:
                    self._model_path.record(node_id, parent_id, is_mount=True)
            except sqlite3.IntegrityError as exc:
                raise ContextError(f"context node id already exists: {node_id}") from exc
        node = self._clone_node(cached_node)
        if debug_enabled:
            log_operation(
                logger,
                "context.store",
                "mount",
                phase="completed",
                tree_id=self._tree.id,
                parent_id=parent_id,
                node_id=node_id,
                node=node,
            )
        return node

    def mount_many(
        self,
        parent_id: str,
        items: Sequence[tuple[Any, str | None]],
    ) -> list[ContextNode]:
        """Atomically mount a linear chain of nodes in one SQLite transaction."""

        if not items:
            self._last_deliveries.count = 0
            return []
        if len(items) == 1:
            value, node_id = items[0]
            return [self.mount(parent_id, value, node_id=node_id)]
        current_parent = str(parent_id)
        prepared: list[tuple[str, str, Any, str, int, datetime, str]] = []
        for value, raw_node_id in items:
            nid = str(raw_node_id or self._new_node_id())
            encoded = encode_value(value)
            self_tokens = self._count_tokens(value, encoded=encoded)
            created_at = self._now()
            prepared.append(
                (nid, current_parent, value, encoded, self_tokens, created_at, created_at.isoformat())
            )
            current_parent = nid
        self._last_deliveries.count = 0
        with self._lock:
            self._ensure_available()
            version = self._sync_node_cache_locked()
            try:
                with transaction(self._connection):
                    parent = self._require_node_row(str(parent_id), include_value=False)
                    running_tokens = int(parent["path_token_count"] or 0)
                    for nid, pid, node_value, encoded, self_tokens, created_at, timestamp in prepared:
                        running_tokens += self_tokens
                        self._connection.execute(
                            """
                            INSERT INTO context_nodes(
                                node_id, parent_id, value_json, self_token_count,
                                path_token_count, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                nid,
                                pid,
                                encoded,
                                self_tokens,
                                running_tokens,
                                timestamp,
                                timestamp,
                            ),
                        )
                        self._enqueue_change(
                            ContextChange(
                                self._tree.id,
                                nid,
                                "mount",
                                created_at,
                                parent_id=pid,
                            ),
                            data_version=version,
                            node_value=node_value,
                            has_node_value=True,
                        )
                cached_nodes: list[ContextNode] = []
                for nid, pid, value, encoded, _self_tokens, created_at, _timestamp in prepared:
                    cached_node = self._make_readonly_node(
                        nid,
                        pid,
                        clone_decoded_json(value, encoded),
                        created_at,
                        created_at,
                    )
                    self._put_cached_node_locked(cached_node)
                    if self._children_cache is not None:
                        self._children_cache.setdefault(pid, []).append(nid)
                    cached_nodes.append(cached_node)
                self._write_seq += 1
                if self._model_path is not None:
                    for nid, pid, *_rest in prepared:
                        self._model_path.record(nid, pid, is_mount=True)
            except sqlite3.IntegrityError as exc:
                raise ContextError("context node id already exists") from exc
        return [self._clone_node(item) for item in cached_nodes]

    def claim_effect(self, assistant_node_id: str, call_id: str, marker: Any) -> bool:
        """Write an execution fence before any external side effect can start."""
        encoded = encode_value(marker)
        timestamp = self._now().isoformat()
        with self._lock:
            self._ensure_available()
            with transaction(self._connection):
                self._require_node_row(assistant_node_id, include_value=False)
                cursor = self._connection.execute(
                    "INSERT OR IGNORE INTO context_effect_results "
                    "(assistant_node_id, call_id, result_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (assistant_node_id, call_id, encoded, timestamp, timestamp),
                )
        return cursor.rowcount == 1

    def save_effect_result(
        self,
        assistant_node_id: str,
        call_id: str,
        result: Any,
    ) -> None:
        """Persist one in-flight tool result without rewriting its Assistant."""

        assistant_node_id = str(assistant_node_id)
        call_id = str(call_id)
        encoded = encode_value(result)
        timestamp = self._now().isoformat()
        with self._lock:
            self._ensure_available()
            with transaction(self._connection):
                self._require_node_row(assistant_node_id, include_value=False)
                self._connection.execute(
                    """
                    INSERT INTO context_effect_results(
                        assistant_node_id, call_id, result_json,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(assistant_node_id, call_id) DO UPDATE SET
                        result_json = excluded.result_json,
                        updated_at = excluded.updated_at
                    """,
                    (assistant_node_id, call_id, encoded, timestamp, timestamp),
                )

    def effect_results(self, assistant_node_id: str) -> dict[str, Any]:
        with self._lock:
            self._ensure_available()
            rows = self._connection.execute(
                "SELECT call_id, result_json FROM context_effect_results "
                "WHERE assistant_node_id = ? ORDER BY created_at, call_id",
                (str(assistant_node_id),),
            ).fetchall()
        return {
            str(row["call_id"]): decode_value(str(row["result_json"]))
            for row in rows
        }

    def clear_effect_results(self, assistant_node_id: str) -> int:
        with self._lock:
            self._ensure_available()
            with transaction(self._connection):
                cursor = self._connection.execute(
                    "DELETE FROM context_effect_results WHERE assistant_node_id = ?",
                    (str(assistant_node_id),),
                )
        return max(0, cursor.rowcount)

    def update_node(self, node_id: str, value: Any, *, expected_updated_at: str = "", _working: bool = False, _in_transaction: bool = False, _decode_result: bool = True, _owned_value: bool = False, _synced_leaf: str = "") -> ContextNode:
        node_id = str(node_id)
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        if debug_enabled:
            log_operation(
                logger,
                "context.store",
                "update_node",
                phase="requested",
                tree_id=self._tree.id,
                node_id=node_id,
                value=value,
            )
        root = node_id == self.tree.root_id
        if not root:
            encoded = encode_value(value)
            self_tokens = self._count_tokens(value, encoded=encoded)
        updated_at = self._now()
        timestamp = updated_at.isoformat()
        if not _in_transaction:
            self._last_deliveries.count = 0
        with self._lock:
            self._ensure_available()
            version = self._sync_node_cache_locked()
            with nullcontext() if _in_transaction else transaction(self._connection):
                existing = self._require_node_row(node_id, include_value=False)
                if expected_updated_at and str(existing["updated_at"]) != expected_updated_at:
                    if normalize_time(datetime.fromisoformat(existing["updated_at"])).isoformat() != expected_updated_at:
                        raise NodeChangedError("context node changed before this update")
                if root:
                    projected, encoded = pack(
                        self._connection,
                        value,
                        maybe_has_bodies=self._maybe_has_task_bodies,
                    )
                    self._maybe_has_task_bodies = projected != encoded
                    self_tokens = (
                        _encoded_token_count(encoded)
                        if self._token_counter is default_token_counter
                        else self._count_tokens(
                            clone_decoded_json(value, encoded)
                            if projected == encoded
                            else decode_value(encoded)
                        )
                    )
                if not _decode_result:
                    result_value = value
                elif root:
                    if projected == encoded:
                        result_value = clone_decoded_json(value, encoded)
                    else:
                        result_value = decode_value(projected if _working else encoded)
                else:
                    result_value = clone_decoded_json(value, encoded)
                token_delta = self_tokens - int(existing["self_token_count"] or 0)
                leaf_token_update = (
                    bool(token_delta)
                    and (
                        (
                            self._children_cache is not None
                            and node_id in self._node_cache
                            and not self._children_cache.get(node_id)
                        )
                        or (
                            (self._children_cache is None or node_id not in self._node_cache)
                            and self._connection.execute(
                                "SELECT 1 FROM context_nodes WHERE parent_id = ? LIMIT 1",
                                (node_id,),
                            ).fetchone()
                            is None
                        )
                    )
                )
                if leaf_token_update:
                    self._connection.execute(
                        "UPDATE context_nodes SET value_json = ?, self_token_count = ?, "
                        "path_token_count = CASE WHEN parent_id IS NULL THEN ? ELSE path_token_count + ? END, "
                        "updated_at = ? WHERE node_id = ?",
                        (encoded, self_tokens, self_tokens, token_delta, timestamp, node_id),
                    )
                else:
                    self._connection.execute(
                        "UPDATE context_nodes SET value_json = ?, self_token_count = ?, "
                        "updated_at = ? WHERE node_id = ?",
                        (encoded, self_tokens, timestamp, node_id),
                    )
                if root and projected != encoded:
                    self._connection.execute("INSERT OR REPLACE INTO context_root_projection VALUES (?,?)", (node_id, projected))
                if _synced_leaf:
                    self._connection.execute("INSERT OR REPLACE INTO task_body_position VALUES(1,?)", (_synced_leaf,))
                if token_delta and not root and not leaf_token_update:
                    self._connection.execute(
                        """
                        WITH RECURSIVE descendants(node_id) AS (
                            SELECT node_id FROM context_nodes WHERE node_id = ?
                            UNION ALL
                            SELECT child.node_id
                            FROM context_nodes AS child
                            JOIN descendants ON child.parent_id = descendants.node_id
                        )
                        UPDATE context_nodes
                        SET path_token_count = path_token_count + ?
                        WHERE node_id IN (SELECT node_id FROM descendants)
                        """,
                        (node_id, token_delta),
                    )
                self._enqueue_change(
                    ContextChange(
                        self._tree.id,
                        node_id,
                        "update",
                        updated_at,
                        parent_id=(
                            str(existing["parent_id"])
                            if existing["parent_id"] is not None
                            else None
                        ),
                    ),
                    data_version=version,
                    node_value=value,
                    has_node_value=True,
                )
            if token_delta:
                if leaf_token_update and node_id in self._path_tokens_cache:
                    self._path_tokens_cache[node_id] = self_tokens if root else self._path_tokens_cache[node_id] + token_delta
                elif not root:
                    self._path_tokens_cache.clear()
            created_at = parse_stored_timestamp(str(existing["created_at"]))
            parent_id_str = (
                str(existing["parent_id"]) if existing["parent_id"] is not None else None
            )
            if root:
                if projected == encoded:
                    cached_root = self._make_readonly_node(
                        node_id,
                        None,
                        value
                        if (_owned_value and not _decode_result)
                        else clone_decoded_json(value, encoded),
                        created_at,
                        updated_at,
                    )
                    self._put_cached_node_locked(cached_root)
                    self._working_root_cache = cached_root
                else:
                    self._node_cache.pop(node_id, None)
                    self._children_cache = None
                    self._working_root_cache = self._make_readonly_node(
                        node_id,
                        None,
                        decode_value(projected),
                        created_at,
                        updated_at,
                    )
            else:
                cached_node = self._make_readonly_node(
                    node_id,
                    parent_id_str,
                    clone_decoded_json(value, encoded),
                    created_at,
                    updated_at,
                )
                self._put_cached_node_locked(cached_node)
            self._write_seq += 1
            if self._model_path is not None:
                self._model_path.record(node_id, existing["parent_id"])
        node = ContextNode(
            node_id,
            self._tree.id,
            parent_id_str,
            result_value,
            created_at,
            updated_at,
        )
        if debug_enabled:
            log_operation(
                logger,
                "context.store",
                "update_node",
                phase="completed",
                tree_id=self._tree.id,
                node_id=node_id,
                node=node,
            )
        return node

    def replace_subtree(
        self,
        node_id: str,
        value: Any,
        *,
        expected_node_ids: tuple[str, ...] | None = None,
    ) -> tuple[ContextNode, tuple[str, ...]]:
        """Atomically replace one node and remove all of its descendants.

        ``expected_node_ids`` is an optimistic-concurrency guard.  Reflection
        captures a complete source subtree before doing asynchronous model
        work; the commit is rejected when that subtree changed in the
        meantime, so no newly-arrived context can be discarded accidentally.
        """

        node_id = str(node_id)
        encoded = encode_value(value)
        self_tokens = self._count_tokens(value, encoded=encoded)
        updated_at = self._now()
        timestamp = updated_at.isoformat()
        self._last_deliveries.count = 0
        with self._lock:
            self._ensure_available()
            with transaction(self._connection):
                existing = self._require_node_row(node_id, include_value=False)
                token_delta = self_tokens - int(existing["self_token_count"] or 0)
                actual_ids = self._subtree_ids_locked(node_id)
                if expected_node_ids is not None and actual_ids != tuple(
                    str(item) for item in expected_node_ids
                ):
                    raise ContextError(
                        f"context subtree changed before replacement: {node_id}"
                    )
                deleted_ids = actual_ids[1:]
                if deleted_ids:
                    delete_change = ContextChange(
                        self._tree.id,
                        deleted_ids[0],
                        "delete",
                        updated_at,
                        deleted_node_ids=deleted_ids,
                        parent_id=node_id,
                    )
                    self._enqueue_change(delete_change, report_usage=False)
                    self._connection.execute(
                        "DELETE FROM context_nodes WHERE parent_id = ?",
                        (node_id,),
                    )
                self._connection.execute(
                    "UPDATE context_nodes SET value_json = ?, self_token_count = ?, "
                    "path_token_count = CASE WHEN parent_id IS NULL THEN ? ELSE path_token_count + ? END, "
                    "updated_at = ? WHERE node_id = ?",
                    (encoded, self_tokens, self_tokens, token_delta, timestamp, node_id),
                )
                update_change = ContextChange(
                    self._tree.id,
                    node_id,
                    "update",
                    updated_at,
                    parent_id=(
                        str(existing["parent_id"])
                        if existing["parent_id"] is not None
                        else None
                    ),
                )
                self._enqueue_change(update_change)
            self._clear_node_cache_locked()
            if self._model_path is not None:
                self._model_path.release_nodes()
        node = ContextNode(
            node_id,
            self._tree.id,
            str(existing["parent_id"]) if existing["parent_id"] is not None else None,
            clone_decoded_json(value, encoded),
            parse_stored_timestamp(str(existing["created_at"])),
            updated_at,
        )
        log_operation(
            logger,
            "context.store",
            "replace_subtree",
            phase="completed",
            tree_id=self._tree.id,
            node_id=node_id,
            deleted_node_ids=deleted_ids,
        )
        return node, deleted_ids

    def get_node(self, node_id: str) -> ContextNode:
        normalized_id = str(node_id)
        with self._lock:
            self._ensure_available()
            node = self._clone_node(self._get_node_readonly_locked(normalized_id))
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "get_node",
                phase="completed",
                level=logging.DEBUG,
                tree_id=self._tree.id,
                node_id=normalized_id,
                node=node,
            )
        return node

    def is_root(self, node_id: str) -> bool:
        self.get_node(str(node_id))
        result = self._tree.root_id == str(node_id)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "is_root",
                phase="completed",
                level=logging.DEBUG,
                tree_id=self._tree.id,
                node_id=node_id,
                result=result,
            )
        return result

    def has_child(self, node_id: str) -> bool:
        node_id = str(node_id)
        with self._lock:
            self._ensure_available()
            self._sync_node_cache_locked()
            if self._children_cache is not None and node_id in self._node_cache:
                result = bool(self._children_cache.get(node_id))
            else:
                self._require_node_row(node_id, include_value=False)
                row = self._connection.execute(
                    "SELECT 1 FROM context_nodes WHERE parent_id = ? LIMIT 1",
                    (node_id,),
                ).fetchone()
                result = row is not None
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "has_child",
                phase="completed",
                level=logging.DEBUG,
                tree_id=self._tree.id,
                node_id=node_id,
                result=result,
            )
        return result

    @root_read
    def get_parent(self, node_id: str) -> ContextNode | None:
        with self._lock:
            self._ensure_available()
            self._sync_node_cache_locked()
            cached = self._node_cache.get(str(node_id))
            if cached is not None:
                if cached.parent_id is None:
                    result = None
                else:
                    result = self._clone_node(self._get_node_readonly_locked(cached.parent_id))
            else:
                row = self._require_node_row(str(node_id), include_value=False)
                if row["parent_id"] is None:
                    result = None
                else:
                    result = self._clone_node(self._get_node_readonly_locked(str(row["parent_id"])))
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "get_parent",
                phase="completed",
                level=logging.DEBUG,
                tree_id=self._tree.id,
                node_id=node_id,
                parent=result,
            )
        return result

    def get_children(self, node_id: str) -> list[ContextNode]:
        node_id = str(node_id)
        with self._lock:
            self._ensure_available()
            self._sync_node_cache_locked()
            if self._children_cache is not None and node_id in self._node_cache:
                child_ids = self._children_cache.get(node_id)
                if not child_ids:
                    result: list[ContextNode] = []
                else:
                    children_nodes = [self._node_cache[cid] for cid in child_ids]
                    children_nodes.sort(key=lambda child: (child.created_at, child.id))
                    result = [self._clone_node(child) for child in children_nodes]
            else:
                self._require_node_row(node_id, include_value=False)
                rows = self._connection.execute(
                    """
                    SELECT node_id, parent_id, value_json, created_at, updated_at
                    FROM context_nodes
                    WHERE parent_id = ?
                    ORDER BY created_at, node_id
                    """,
                    (node_id,),
                ).fetchall()
                result = [self._node_from_row(row) for row in rows]
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "get_children",
                phase="completed",
                level=logging.DEBUG,
                tree_id=self._tree.id,
                node_id=node_id,
                count=len(result),
                children=result,
            )
        return result

    def get_path(self, node_id: str) -> list[ContextNode]:
        node_id = str(node_id)
        result = path_nodes(self, node_id)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "get_path",
                phase="completed",
                level=logging.DEBUG,
                tree_id=self._tree.id,
                node_id=node_id,
                count=len(result),
                path=result,
            )
        return result

    def get_subtree(self, node_id: str) -> list[ContextNode]:
        node_id = str(node_id)
        with self._lock:
            self._ensure_available()
            self._sync_node_cache_locked()
            if self._children_cache is not None and node_id in self._node_cache:
                cache = self._node_cache
                children_map = self._children_cache
                result: list[ContextNode] = []
                stack_nodes: list[ContextNode] = [cache[node_id]]
                clone = self._clone_node
                while stack_nodes:
                    current = stack_nodes.pop()
                    result.append(clone(current))
                    child_ids = children_map.get(current.id)
                    if child_ids:
                        if len(child_ids) == 1:
                            stack_nodes.append(cache[child_ids[0]])
                        else:
                            siblings = [cache[cid] for cid in child_ids]
                            siblings.sort(key=lambda c: (c.created_at, c.id), reverse=True)
                            stack_nodes.extend(siblings)
            else:
                with read_transaction(self._connection):
                    self._require_node_row(node_id, include_value=False)
                    cursor = self._connection.cursor()
                    cursor.row_factory = None
                    if node_id == self.tree.root_id:
                        rows = cursor.execute(
                            "SELECT node_id, parent_id, value_json, created_at, updated_at FROM context_nodes"
                        ).fetchall()
                    else:
                        rows = cursor.execute("""
                            WITH RECURSIVE descendants(id) AS (
                                VALUES (?) UNION ALL SELECT n.node_id FROM descendants d
                                JOIN context_nodes n ON n.parent_id=d.id
                            ) SELECT n.node_id, n.parent_id, n.value_json, n.created_at, n.updated_at
                            FROM descendants d JOIN context_nodes n ON n.node_id=d.id
                        """, (node_id,)).fetchall()
                    children: dict[str | None, list[tuple[Any, ...]]] = {}
                    root = None
                    for row in rows:
                        if row[0] == node_id:
                            root = row
                        else:
                            children.setdefault(row[1], []).append(row)
                    result = []
                    stack = [root]
                    tree_id = self._tree.id
                    conn = self._connection
                    populate_full = node_id == self.tree.root_id and len(rows) <= _NODE_CACHE_LIMIT
                    new_children: dict[str | None, list[str]] | None = {None: [node_id]} if populate_full else None
                    while stack:
                        nid, pid, val_json, ca, ua = stack.pop()
                        value = decode_value(val_json)
                        if pid is None:
                            value = expand(conn, value)
                        readonly_node = ContextNode(
                            nid,
                            tree_id,
                            pid,
                            value,
                            parse_stored_timestamp(ca),
                            parse_stored_timestamp(ua),
                        )
                        object.__setattr__(readonly_node, "_store_readonly", True)
                        if populate_full:
                            self._put_cached_node_locked(readonly_node)
                            if pid is not None and new_children is not None:
                                new_children.setdefault(pid, []).append(nid)
                            result.append(self._clone_node(readonly_node))
                        else:
                            result.append(
                                ContextNode(
                                    nid,
                                    tree_id,
                                    pid,
                                    value,
                                    readonly_node.created_at,
                                    readonly_node.updated_at,
                                )
                            )
                        siblings = children.pop(nid, None)
                        if siblings:
                            siblings.sort(key=lambda child: (child[3], child[0]), reverse=True)
                            stack.extend(siblings)
                    if populate_full and new_children is not None:
                        self._children_cache = new_children
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "get_subtree",
                phase="completed",
                level=logging.DEBUG,
                tree_id=self._tree.id,
                node_id=node_id,
                count=len(result),
                subtree=result,
            )
        return result

    def delete_node(self, node_id: str, *, recursive: bool = False) -> ContextChange:
        node_id = str(node_id)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.store",
                "delete_node",
                phase="requested",
                tree_id=self._tree.id,
                node_id=node_id,
                recursive=recursive,
            )
        deleted_at = self._now()
        self._last_deliveries.count = 0
        with self._lock:
            self._ensure_available()
            with transaction(self._connection):
                row = self._require_node_row(node_id, include_value=False)
                if row["parent_id"] is None:
                    raise RootDeletionError("a root node can only be removed by delete_tree")
                deleted_ids = self._subtree_ids_locked(node_id)
                if len(deleted_ids) > 1 and not recursive:
                    raise NodeHasChildrenError(f"context node has children: {node_id}")
                change = ContextChange(
                    self._tree.id,
                    node_id,
                    "delete",
                    deleted_at,
                    deleted_node_ids=deleted_ids,
                    parent_id=str(row["parent_id"]),
                )
                self._enqueue_change(change, report_usage=False)
                self._connection.execute("DELETE FROM context_nodes WHERE node_id = ?", (node_id,))
            self._clear_node_cache_locked()
            if self._model_path is not None:
                self._model_path.release_nodes()
        log_operation(
            logger,
            "context.store",
            "delete_node",
            phase="completed",
            tree_id=self._tree.id,
            node_id=node_id,
            recursive=recursive,
            change=change,
        )
        return change

    def mark_deleted(self) -> tuple[str, ...]:
        with self._lock:
            self._ensure_available()
            rows = self._connection.execute(
                "SELECT node_id FROM context_nodes ORDER BY created_at, node_id"
            ).fetchall()
            self._deleted = True
            node_ids = tuple(str(row["node_id"]) for row in rows)
        log_operation(
            logger,
            "context.store",
            "mark_deleted",
            phase="completed",
            tree_id=self._tree.id,
            node_ids=node_ids,
        )
        return node_ids

    def unmark_deleted(self) -> None:
        with self._lock:
            if not self._closed:
                self._deleted = False
        log_operation(
            logger,
            "context.store",
            "unmark_deleted",
            phase="completed",
            tree_id=self._tree.id,
            closed=self._closed,
        )
