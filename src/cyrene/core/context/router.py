"""Route context operations to isolated single-tree SQLite stores."""

from __future__ import annotations

import hashlib
import os
import shutil
import logging
import sqlite3
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..hook import ContextUsed, Hook, HookRegistration, HookSet, PluginRegistry
from ..hook.hook import HookPlugin
from ..hook.storage import QueuedHookEvent
from ..observability import log_operation
from .errors import ContextError, TreeNotFoundError
from .tree import ContextChange, ContextNode, ContextTree
from .publisher import ChangeListener, ChangePublisher
from .schema import connect, ensure_index_schema, transaction
from .serialization import Clock, normalize_time, utc_now
from .store import ContextTreeStore, TokenCounter, default_token_counter

logger = logging.getLogger(__name__)
_TREE_PLUGINS_LOCK = threading.Lock()
_TREE_PLUGINS: weakref.WeakKeyDictionary[ContextStoreRouter, dict[str, PluginRegistry]] = weakref.WeakKeyDictionary()


def _plugins_for_tree(router: ContextStoreRouter, tree_id: str) -> PluginRegistry:
    with _TREE_PLUGINS_LOCK:
        per_tree = _TREE_PLUGINS.get(router)
        if per_tree is None:
            per_tree = {}
            _TREE_PLUGINS[router] = per_tree
        registry = per_tree.get(tree_id)
        if registry is None:
            registry = PluginRegistry(parent=router._plugins)
            per_tree[tree_id] = registry
        return registry


def _drop_tree_plugins(router: ContextStoreRouter, tree_id: str) -> None:
    with _TREE_PLUGINS_LOCK:
        per_tree = _TREE_PLUGINS.get(router)
        if per_tree is not None:
            per_tree.pop(tree_id, None)


def _make_tree_plugin_active(router: ContextStoreRouter, tree_id: str) -> Callable[[str, Any], bool]:
    router_ref = weakref.ref(router)
    normalized = str(tree_id)

    def _is_active(plugin_id: str, event: Any) -> bool:
        owner = router_ref()
        if owner is None:
            return False
        return _plugins_for_tree(owner, normalized).is_active(plugin_id, event)

    return _is_active


@dataclass(slots=True)
class _CachedTree:
    store: ContextTreeStore
    users: int = 0
    last_used: float = 0.0


class _TreeHookPersistence:
    """Lease one tree store for every short Hook persistence operation."""

    def __init__(self, router: ContextStoreRouter, tree_id: str) -> None:
        self._router = router
        self._tree_id = str(tree_id)

    def list_hooks(self) -> tuple[Hook, ...]:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            return store.hooks.list_hooks()

    def recover(self) -> None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            store.hooks.recover()

    def save_hook(self, hook: Hook) -> None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            store.hooks.save_hook(hook)

    def update_hook(self, hook: Hook) -> None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            store.hooks.update_hook(hook)

    def delete_hook(self, hook_id: str) -> bool:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            return store.hooks.delete_hook(hook_id)

    def claim_next(self) -> QueuedHookEvent | None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            return store.hooks.claim_next()

    def claim_batch(self, limit: int = 64) -> list[QueuedHookEvent]:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            return store.hooks.claim_batch(limit)

    def complete_batch(self, sequences: Sequence[int]) -> None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            store.hooks.complete_batch(sequences)

    def complete_batch_and_claim_batch(
        self,
        sequences: Sequence[int],
        limit: int = 64,
    ) -> list[QueuedHookEvent]:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            return store.hooks.complete_batch_and_claim_batch(sequences, limit)

    def release_batch(self, sequences: Sequence[int]) -> None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            store.hooks.release_batch(sequences)

    def complete_and_claim_next(self, sequence: int) -> QueuedHookEvent | None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            return store.hooks.complete_and_claim_next(sequence)

    def complete(self, sequence: int) -> None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            store.hooks.complete(sequence)

    def fail(self, sequence: int, error: str) -> None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            store.hooks.fail(sequence, error)

    def block(self, sequence: int, error: str) -> None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            store.hooks.block(sequence, error)

    def release(self, sequence: int) -> None:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            store.hooks.release(sequence)

    def requeue_blocked(self, plugin_id: str) -> int:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            return store.hooks.requeue_blocked(plugin_id)

    def retry_failed(self) -> int:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            return store.hooks.retry_failed()

    def has_work(self) -> bool:
        with self._router._lease(self._tree_id, allow_deleting=True) as store:
            return store.hooks.has_work()


class ContextStoreRouter:
    """Map every tree to an isolated database, connection, and write lock."""

    def __init__(
        self,
        directory: str | Path,
        *,
        clock: Clock = utc_now,
        max_open_trees: int = 24,
        plugins: Mapping[str, HookPlugin] | None = None,
        token_counter: TokenCounter = default_token_counter,
        token_limit: int = 0,
    ) -> None:
        if max_open_trees < 1:
            raise ValueError("max_open_trees must be at least 1")
        if isinstance(token_limit, bool) or not isinstance(token_limit, int) or token_limit < 0:
            raise ValueError("token_limit must be a non-negative integer")
        self.directory = Path(directory).expanduser().resolve()
        self.trees_directory = self.directory / "trees"
        self.trees_directory.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._max_open_trees = int(max_open_trees)
        self._plugins = PluginRegistry(plugins)
        self._token_counter = token_counter
        self._token_limit = token_limit
        self._condition = threading.Condition(threading.RLock())
        self._cache: OrderedDict[str, _CachedTree] = OrderedDict()
        self._deleting: set[str] = set()
        self._opening: set[str] = set()
        self._creating: set[str] = set()
        self._hook_sets: dict[str, HookSet] = {}
        self._publisher = ChangePublisher()
        self._closed = False
        self._index = connect(self.directory / "index.sqlite3")
        ensure_index_schema(self._index)
        log_operation(
            logger,
            "context.router",
            "initialize",
            phase="completed",
            level=logging.DEBUG,
            directory=self.directory,
            max_open_trees=self._max_open_trees,
            token_limit=self._token_limit,
        )

    def __enter__(self) -> ContextStoreRouter:
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _traceback: Any) -> None:
        self.close()

    @staticmethod
    def _new_tree_id() -> str:
        return f"tree_{uuid4().hex}"

    @staticmethod
    def _new_node_id() -> str:
        return f"node_{uuid4().hex}"

    def _ensure_open(self) -> None:
        if self._closed:
            log_operation(
                logger,
                "context.router",
                "availability_check",
                phase="failed",
                level=logging.ERROR,
                directory=self.directory,
                reason="closed",
            )
            raise ContextError("context store router is closed")

    def _now(self) -> datetime:
        return normalize_time(self._clock())

    def _relative_database_path(self, tree_id: str) -> Path:
        digest = hashlib.sha256(tree_id.encode("utf-8")).hexdigest()
        return Path("trees") / digest[:2] / f"{digest}.sqlite3"

    def _index_row_locked(self, tree_id: str) -> sqlite3.Row:
        row = self._index.execute(
            """
            SELECT tree_id, root_id, database_path, created_at
            FROM context_tree_index
            WHERE tree_id = ?
            """,
            (tree_id,),
        ).fetchone()
        if row is None:
            log_operation(
                logger,
                "context.router",
                "lookup_tree",
                phase="failed",
                level=logging.DEBUG,
                tree_id=tree_id,
                reason="not_found",
            )
            raise TreeNotFoundError(f"context tree not found: {tree_id}")
        return row

    def existing_tree_ids(self, tree_ids: Iterable[str]) -> frozenset[str]:
        """Resolve candidate tree ids with batched index-only queries."""

        candidates = tuple(
            dict.fromkeys(
                normalized
                for tree_id in tree_ids
                if (normalized := str(tree_id or "").strip())
            )
        )
        if not candidates:
            return frozenset()
        found: set[str] = set()
        with self._condition:
            self._ensure_open()
            for start in range(0, len(candidates), 500):
                batch = candidates[start : start + 500]
                placeholders = ",".join("?" for _ in batch)
                rows = self._index.execute(
                    f"SELECT tree_id FROM context_tree_index "
                    f"WHERE tree_id IN ({placeholders})",
                    batch,
                ).fetchall()
                found.update(str(row["tree_id"]) for row in rows)
        log_operation(
            logger,
            "context.router",
            "existing_tree_ids",
            phase="completed",
            level=logging.DEBUG,
            candidate_count=len(candidates),
            existing_count=len(found),
        )
        return frozenset(found)

    def tree_database_path(self, tree_id: str) -> Path:
        with self._condition:
            self._ensure_open()
            row = self._index_row_locked(str(tree_id))
            result = self.directory / str(row["database_path"])
        log_operation(
            logger,
            "context.router",
            "tree_database_path",
            phase="completed",
            level=logging.DEBUG,
            tree_id=tree_id,
            database=result,
        )
        return result

    def subscribe(
        self,
        listener: ChangeListener,
        *,
        tree_id: str | None = None,
    ) -> Callable[[], None]:
        with self._condition:
            self._ensure_open()
            return self._publisher.subscribe(listener, tree_id=tree_id)

    def _hooks_for_row_locked(self, row: sqlite3.Row) -> HookSet:
        tree_id = str(row["tree_id"])
        hooks = self._hook_sets.get(tree_id)
        if hooks is None:
            hooks = HookSet(
                tree_id,
                str(row["root_id"]),
                _TreeHookPersistence(self, tree_id),
                _plugins_for_tree(self, tree_id),
            )
            self._hook_sets[tree_id] = hooks
            hooks.wake()
        return hooks

    def hooks_for(self, tree_id: str) -> HookSet:
        """Return the independent HookSet owned by one tree."""

        normalized_id = str(tree_id)
        with self._condition:
            self._ensure_open()
            hooks = self._hook_sets.get(normalized_id)
            if hooks is None:
                row = self._index_row_locked(normalized_id)
                hooks = self._hooks_for_row_locked(row)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.router",
                "hooks_for",
                phase="completed",
                level=logging.DEBUG,
                tree_id=tree_id,
                root_id=hooks.root_id,
            )
        return hooks

    get_hooks = hooks_for

    def _publish_change(
        self,
        change: ContextChange,
        hooks: HookSet,
        *,
        wake_hooks: bool = True,
    ) -> None:
        """Notify subscribers and Hooks after every database/router lock is free."""

        self._publisher.publish(change)
        if wake_hooks:
            hooks.wake(known_work=True)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.router",
                "publish_change",
                phase="completed",
                tree_id=change.tree_id,
                node_id=change.node_id,
                context_action=change.action,
                change=change,
            )

    def _open_store_locked(self, tree_id: str) -> _CachedTree:
        while True:
            cached = self._cache.get(tree_id)
            if cached is not None:
                self._cache.move_to_end(tree_id)
                return cached
            if tree_id in self._opening:
                self._condition.wait()
                self._ensure_open()
                continue
            row = self._index_row_locked(tree_id)
            db_path = self.directory / str(row["database_path"])
            self._opening.add(tree_id)
            break
        # Open the isolated SQLite file outside self._condition so concurrent
        # Boost workers opening distinct trees never serialize on one lock.
        self._condition.release()
        try:
            store = ContextTreeStore(
                db_path,
                clock=self._clock,
                token_counter=self._token_counter,
                token_limit=self._token_limit,
                plugin_active=_make_tree_plugin_active(self, tree_id),
            )
            if store.tree.id != tree_id:
                store.close()
                raise ContextError(f"context tree index mismatch: {tree_id}")
        except BaseException:
            self._condition.acquire()
            self._opening.discard(tree_id)
            self._condition.notify_all()
            raise
        self._condition.acquire()
        self._opening.discard(tree_id)
        try:
            if self._closed:
                store.close()
                raise ContextError("context store router is closed")
            cached = _CachedTree(store, last_used=time.monotonic())
            self._cache[tree_id] = cached
            self._cache.move_to_end(tree_id)
        finally:
            self._condition.notify_all()
        return cached

    def trim_idle_stores(
        self,
        *,
        idle_seconds: float = 120.0,
        keep_recent: int = 4,
    ) -> int:
        """Close idle cached tree stores and shrink SQLite page caches."""
        now = time.monotonic()
        to_close: list[ContextTreeStore] = []
        to_shrink: list[ContextTreeStore] = []
        with self._condition:
            if self._closed:
                return 0
            try:
                self._index.execute("PRAGMA shrink_memory")
            except sqlite3.Error:
                pass
            idle_candidates = [
                (tree_id, entry)
                for tree_id, entry in self._cache.items()
                if entry.users == 0 and tree_id not in self._deleting
            ]
            # OrderedDict keeps most-recently-used entries at the tail.
            protected = (
                {tid for tid, _ in idle_candidates[-keep_recent:]}
                if keep_recent > 0
                else set()
            )
            for tree_id, entry in idle_candidates:
                if (
                    tree_id not in protected
                    and (now - entry.last_used) >= idle_seconds
                ):
                    self._cache.pop(tree_id, None)
                    to_close.append(entry.store)
                else:
                    to_shrink.append(entry.store)
        for store in to_close:
            try:
                store.close()
            except Exception:
                pass
        for store in to_shrink:
            try:
                with store._lock:
                    if not store._closed:
                        store._connection.execute("PRAGMA shrink_memory")
            except Exception:
                pass
        return len(to_close)

    def _evict_locked(self) -> None:
        while len(self._cache) > self._max_open_trees:
            victim_id = next(
                (
                    tree_id
                    for tree_id, entry in self._cache.items()
                    if entry.users == 0 and tree_id not in self._deleting
                ),
                None,
            )
            if victim_id is None:
                return
            self._cache.pop(victim_id).store.close()
            log_operation(
                logger,
                "context.router",
                "evict_store",
                phase="completed",
                tree_id=victim_id,
                cache_size=len(self._cache),
            )

    @contextmanager
    def _lease(
        self,
        tree_id: str,
        *,
        allow_deleting: bool = False,
    ) -> Iterator[ContextTreeStore]:
        tree_id = str(tree_id)
        with self._condition:
            self._ensure_open()
            if tree_id in self._deleting and not allow_deleting:
                raise TreeNotFoundError(f"context tree is being deleted: {tree_id}")
            cached = self._open_store_locked(tree_id)
            cached.users += 1
            cached.last_used = time.monotonic()
            self._evict_locked()
        try:
            yield cached.store
        finally:
            with self._condition:
                cached.users -= 1
                cached.last_used = time.monotonic()
                if self._closed and cached.users == 0:
                    current = self._cache.get(tree_id)
                    if current is cached:
                        self._cache.pop(tree_id, None)
                        cached.store.close()
                else:
                    self._evict_locked()
                if self._deleting or self._closed:
                    self._condition.notify_all()

    def create_tree(
        self,
        root_value: Any = None,
        *,
        tree_id: str | None = None,
        root_id: str | None = None,
        initial_hooks: Iterable[HookRegistration] = (),
    ) -> ContextTree:
        tree_id = str(tree_id or self._new_tree_id())
        root_id = str(root_id or self._new_node_id())
        initial_hooks = tuple(initial_hooks)
        relative_path = self._relative_database_path(tree_id)
        database = self.directory / relative_path
        with self._condition:
            while True:
                self._ensure_open()
                if tree_id in self._creating or tree_id in self._deleting:
                    self._condition.wait()
                    continue
                if self._index.execute("SELECT 1 FROM context_tree_index WHERE tree_id = ?", (tree_id,)).fetchone() is not None:
                    raise ContextError(f"context tree already exists: {tree_id}")
                if database.exists():
                    raise ContextError(f"context tree database path already exists: {database}")
                self._creating.add(tree_id)
                break
        owns_database_file = False
        store: ContextTreeStore | None = None
        try:
            try:
                database.parent.mkdir(parents=True, exist_ok=True)
                try:
                    fd = os.open(database, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
                except FileExistsError as exc:
                    raise ContextError(f"context tree database path already exists: {database}") from exc
                os.close(fd)
                owns_database_file = True
                store = ContextTreeStore.create(
                    database, tree_id=tree_id, root_id=root_id, root_value=root_value,
                    clock=self._clock, token_counter=self._token_counter,
                    token_limit=self._token_limit, plugin_active=_make_tree_plugin_active(self, tree_id),
                )
                with self._condition:
                    self._ensure_open()
                    with transaction(self._index):
                        if self._index.execute("SELECT 1 FROM context_tree_index WHERE tree_id = ?", (tree_id,)).fetchone() is not None:
                            raise ContextError(f"context tree already exists: {tree_id}")
                        self._index.execute(
                            "INSERT INTO context_tree_index(tree_id, root_id, database_path, created_at) VALUES (?, ?, ?, ?)",
                            (tree_id, root_id, str(relative_path), store.tree.created_at.isoformat()),
                        )
                    self._cache[tree_id] = _CachedTree(store, last_used=time.monotonic())
                    self._cache.move_to_end(tree_id)
                    hooks = HookSet(tree_id, root_id, _TreeHookPersistence(self, tree_id), _plugins_for_tree(self, tree_id))
                    self._hook_sets[tree_id] = hooks
            except BaseException:
                if store is not None:
                    store.close()
                _drop_tree_plugins(self, tree_id)
                if owns_database_file:
                    self._remove_database_files(database)
                raise
            try:
                for reg in initial_hooks:
                    hooks.register(
                        reg.event, reg.plugin, plugin_id=reg.plugin_id, hook_id=reg.hook_id,
                        root_only=reg.root_only, matcher=reg.matcher, failure_policy=reg.failure_policy,
                        config=reg.config, enabled=reg.enabled,
                    )
                store.enqueue_initial_root()
                enqueued = getattr(store._last_deliveries, "count", 1)
            except BaseException:
                with self._condition:
                    self._hook_sets.pop(tree_id, None)
                    self._cache.pop(tree_id, None)
                _drop_tree_plugins(self, tree_id)
                hooks.close(cancel_pending=True)
                store.close()
                with self._condition, transaction(self._index):
                    self._index.execute("DELETE FROM context_tree_index WHERE tree_id = ?", (tree_id,))
                if owns_database_file:
                    self._remove_database_files(database)
                raise
            with self._condition:
                self._evict_locked()
                tree = store.tree
        finally:
            with self._condition:
                self._creating.discard(tree_id)
                self._condition.notify_all()
        self._publish_change(ContextChange(tree.id, tree.root_id, "mount", tree.created_at), hooks, wake_hooks=enqueued > 0)
        return tree

    def get_tree(self, tree_id: str) -> ContextTree:
        with self._lease(tree_id) as store:
            tree = store.tree
        log_operation(
            logger,
            "context.router",
            "get_tree",
            phase="completed",
            level=logging.DEBUG,
            tree_id=tree.id,
            root_id=tree.root_id,
        )
        return tree

    def artifact_directory(self, tree_id: str) -> Path:
        """Artifacts share the tree's lifetime, outside temporary-file cleanup."""
        return (self.directory / self._relative_database_path(tree_id)).with_suffix(".artifacts")

    def delete_tree(self, tree_id: str) -> None:
        tree_id = str(tree_id)
        deleted_at = self._now()
        log_operation(
            logger,
            "context.router",
            "delete_tree",
            phase="requested",
            tree_id=tree_id,
        )
        with self._condition:
            self._ensure_open()
            if tree_id in self._deleting:
                raise TreeNotFoundError(f"context tree is being deleted: {tree_id}")
            self._deleting.add(tree_id)
            try:
                cached = self._open_store_locked(tree_id)
                row = self._index_row_locked(tree_id)
                hooks = self._hooks_for_row_locked(row)
            except Exception:
                self._deleting.discard(tree_id)
                raise
            cached.users += 1
            database = cached.store.database
            root_id = cached.store.tree.root_id

        hooks.close(wait=True)
        try:
            deleted_ids = cached.store.mark_deleted()
        except Exception:
            with self._condition:
                cached.users -= 1
                self._deleting.discard(tree_id)
                self._hook_sets.pop(tree_id, None)
                self._condition.notify_all()
            raise

        with self._condition:
            cached.users -= 1
            while cached.users > 0:
                self._condition.wait()
            try:
                with transaction(self._index):
                    self._index.execute(
                        "DELETE FROM context_tree_index WHERE tree_id = ?",
                        (tree_id,),
                    )
            except Exception:
                cached.store.unmark_deleted()
                self._deleting.discard(tree_id)
                self._hook_sets.pop(tree_id, None)
                self._condition.notify_all()
                raise
            self._cache.pop(tree_id, None)
            self._hook_sets.pop(tree_id, None)
            cached.store.close()
            self._deleting.discard(tree_id)
            self._condition.notify_all()

        self._remove_database_files(database)
        shutil.rmtree(self.artifact_directory(tree_id), ignore_errors=True)
        change = ContextChange(
            tree_id,
            root_id,
            "delete",
            deleted_at,
            deleted_node_ids=deleted_ids,
        )
        self._publisher.publish(change)
        log_operation(
            logger,
            "context.router",
            "delete_tree",
            phase="completed",
            tree_id=tree_id,
            root_id=root_id,
            deleted_node_ids=deleted_ids,
            database=database,
        )

    @staticmethod
    def _remove_database_files(database: Path) -> None:
        for candidate in (
            database,
            Path(str(database) + "-wal"),
            Path(str(database) + "-shm"),
        ):
            candidate.unlink(missing_ok=True)

    def mount(
        self,
        tree_id: str,
        parent_id: str,
        value: Any,
        *,
        node_id: str | None = None,
    ) -> ContextNode:
        hooks = self.hooks_for(tree_id)
        with self._lease(tree_id) as store:
            node = store.mount(parent_id, value, node_id=node_id)
            enqueued = getattr(store._last_deliveries, "count", 1)
        self._publish_change(
            ContextChange(
                node.tree_id,
                node.id,
                "mount",
                node.created_at,
                parent_id=node.parent_id,
            ),
            hooks,
            wake_hooks=enqueued > 0,
        )
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.router",
                "mount",
                phase="completed",
                tree_id=tree_id,
                parent_id=parent_id,
                node_id=node.id,
                value=value,
            )
        return node

    def mount_many(
        self,
        tree_id: str,
        parent_id: str,
        items: Sequence[tuple[Any, str | None]],
    ) -> list[ContextNode]:
        """Atomically mount a linear chain of nodes in one transaction."""

        if not items:
            return []
        hooks = self.hooks_for(tree_id)
        with self._lease(tree_id) as store:
            nodes = store.mount_many(parent_id, items)
            enqueued = getattr(store._last_deliveries, "count", 1)
        for index, node in enumerate(nodes):
            self._publish_change(
                ContextChange(
                    node.tree_id,
                    node.id,
                    "mount",
                    node.created_at,
                    parent_id=node.parent_id,
                ),
                hooks,
                wake_hooks=enqueued > 0 and index == len(nodes) - 1,
            )
        return nodes

    def update_node(self, tree_id: str, node_id: str, value: Any, *, expected_updated_at: str = "", _working: bool = False, _decode_result: bool = True, _synced_leaf: str = "") -> ContextNode:
        hooks = self.hooks_for(tree_id)
        with self._lease(tree_id) as store:
            node = store.update_node(node_id, value, expected_updated_at=expected_updated_at, _working=_working, _decode_result=_decode_result, _synced_leaf=_synced_leaf)
            enqueued = getattr(store._last_deliveries, "count", 1)
        self._publish_change(
            ContextChange(
                node.tree_id,
                node.id,
                "update",
                node.updated_at,
                parent_id=node.parent_id,
            ),
            hooks,
            wake_hooks=enqueued > 0,
        )
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.router",
                "update_node",
                phase="completed",
                tree_id=tree_id,
                node_id=node_id,
                value=value,
            )
        return node

    def sync_task_body(self, tree_id: str, leaf: str) -> None:
        from .tasks import sync_task_body
        hooks = self.hooks_for(tree_id)
        enqueued = 0
        with self._lease(tree_id) as store, store._lock:
            checkpoint = store._connection.execute(
                "SELECT leaf FROM task_body_position WHERE singleton=1"
            ).fetchone()
            if checkpoint and checkpoint[0] == leaf:
                return
            store._last_deliveries.count = 0
            with transaction(store._connection):
                changed = sync_task_body(store, leaf)
            enqueued = getattr(store._last_deliveries, "count", 1)
        if changed is not None:
            self._publish_change(
                ContextChange(tree_id, changed.id, "update", changed.updated_at),
                hooks,
                wake_hooks=enqueued > 0,
            )

    def claim_effect(self, tree_id: str, assistant_node_id: str, call_id: str, marker: Any) -> bool:
        with self._lease(tree_id) as store:
            return store.claim_effect(assistant_node_id, call_id, marker)

    def save_effect_result(
        self,
        tree_id: str,
        assistant_node_id: str,
        call_id: str,
        result: Any,
    ) -> None:
        with self._lease(tree_id) as store:
            store.save_effect_result(assistant_node_id, call_id, result)

    def effect_results(self, tree_id: str, assistant_node_id: str) -> dict[str, Any]:
        with self._lease(tree_id) as store:
            return store.effect_results(assistant_node_id)

    def committed_state(self, tree_id: str) -> tuple[str, str]:
        with self._lease(tree_id) as store:
            return store.committed_state()

    def commit_state(self, tree_id: str, leaf_id: str, run_id: str) -> None:
        with self._lease(tree_id) as store:
            store.commit_state(leaf_id, run_id)

    def clear_effect_results(self, tree_id: str, assistant_node_id: str) -> int:
        with self._lease(tree_id) as store:
            return store.clear_effect_results(assistant_node_id)

    def replace_subtree(
        self,
        tree_id: str,
        node_id: str,
        value: Any,
        *,
        expected_node_ids: tuple[str, ...] | None = None,
    ) -> tuple[ContextNode, tuple[str, ...]]:
        """Atomically replace one active subtree behind an optimistic guard."""

        hooks = self.hooks_for(tree_id)
        with self._lease(tree_id) as store:
            node, deleted_ids = store.replace_subtree(
                node_id,
                value,
                expected_node_ids=expected_node_ids,
            )
            enqueued = getattr(store._last_deliveries, "count", 1)
        if deleted_ids:
            self._publish_change(
                ContextChange(
                    node.tree_id,
                    deleted_ids[0],
                    "delete",
                    node.updated_at,
                    deleted_node_ids=deleted_ids,
                    parent_id=node.id,
                ),
                hooks,
                wake_hooks=False,
            )
        self._publish_change(
            ContextChange(
                node.tree_id,
                node.id,
                "update",
                node.updated_at,
                parent_id=node.parent_id,
            ),
            hooks,
            wake_hooks=enqueued > 0,
        )
        return node, deleted_ids

    def get_node(self, tree_id: str, node_id: str) -> ContextNode:
        with self._lease(tree_id) as store:
            return store.get_node(node_id)

    def is_root(self, tree_id: str, node_id: str) -> bool:
        with self._lease(tree_id) as store:
            return store.is_root(node_id)

    def has_child(self, tree_id: str, node_id: str) -> bool:
        with self._lease(tree_id) as store:
            return store.has_child(node_id)

    def get_parent(self, tree_id: str, node_id: str) -> ContextNode | None:
        with self._lease(tree_id) as store:
            return store.get_parent(node_id)

    def get_children(self, tree_id: str, node_id: str) -> list[ContextNode]:
        with self._lease(tree_id) as store:
            return store.get_children(node_id)

    def get_path(self, tree_id: str, node_id: str) -> list[ContextNode]:
        with self._lease(tree_id) as store:
            return store.get_path(node_id)

    def get_subtree(self, tree_id: str, node_id: str) -> list[ContextNode]:
        with self._lease(tree_id) as store:
            return store.get_subtree(node_id)

    def delete_node(self, tree_id: str, node_id: str, *, recursive: bool = False) -> None:
        hooks = self.hooks_for(tree_id)
        with self._lease(tree_id) as store:
            change = store.delete_node(node_id, recursive=recursive)
            enqueued = getattr(store._last_deliveries, "count", 1)
        self._publish_change(change, hooks, wake_hooks=enqueued > 0)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.router",
                "delete_node",
                phase="completed",
                tree_id=tree_id,
                node_id=node_id,
                recursive=recursive,
                change=change,
            )

    def report_context_used(
        self,
        tree_id: str,
        node_id: str,
        tokens: int,
        *,
        token_limit: int = 0,
        node_tokens: dict[str, int] | None = None,
    ) -> ContextUsed:
        """Report how many model-input tokens one tree path occupied."""

        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
            raise ValueError("tokens must be a non-negative integer")
        if (
            isinstance(token_limit, bool)
            or not isinstance(token_limit, int)
            or token_limit < 0
        ):
            raise ValueError("token_limit must be a non-negative integer")
        normalized_node_tokens: dict[str, int] = {}
        for raw_id, raw_tokens in (node_tokens or {}).items():
            if isinstance(raw_tokens, bool) or not isinstance(raw_tokens, int) or raw_tokens < 0:
                raise ValueError("node token counts must be non-negative integers")
            normalized_node_tokens[str(raw_id)] = raw_tokens

        hooks = self.hooks_for(tree_id)
        usage = ContextUsed(
            tree_id=str(tree_id),
            node_id=str(node_id),
            tokens=tokens,
            token_limit=token_limit,
            usage_ratio=(tokens / token_limit) if token_limit else 0.0,
            node_tokens=normalized_node_tokens,
            time=self._now(),
        )
        with self._lease(tree_id) as store:
            with store._lock:
                store._ensure_available()
                store._require_node_row(str(node_id), include_value=False)
            store.enqueue_context_used(usage)
            enqueued = getattr(store._last_deliveries, "count", 1)
        if enqueued > 0:
            hooks.wake(known_work=True)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "context.router",
                "report_context_used",
                phase="completed",
                tree_id=tree_id,
                node_id=node_id,
                tokens=tokens,
                token_limit=token_limit,
                node_tokens=normalized_node_tokens,
                usage_ratio=usage.usage_ratio,
            )
        return usage

    def close(self) -> None:
        with self._condition:
            if self._closed:
                return
            hook_sets = tuple(self._hook_sets.values())
        for hooks in hook_sets:
            hooks.close(wait=True)
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._publisher.clear()
            self._hook_sets.clear()
            _TREE_PLUGINS.pop(self, None)
            idle_ids = [tree_id for tree_id, entry in self._cache.items() if entry.users == 0]
            for tree_id in idle_ids:
                self._cache.pop(tree_id).store.close()
            self._index.close()
        log_operation(
            logger,
            "context.router",
            "close",
            phase="completed",
            level=logging.DEBUG,
            directory=self.directory,
            closed_hook_sets=len(hook_sets),
            closed_idle_trees=len(idle_ids),
        )


def run_on_tree_db(router: ContextStoreRouter, tree_id: str, fn: Callable[[sqlite3.Connection], Any]) -> Any:
    """Run a short SQLite operation on the tree's single connection under its lock."""
    with router._lease(tree_id) as store, store._lock:
        store._ensure_available()
        return fn(store._connection)


def release_tree(router: ContextStoreRouter, tree_id: str) -> None:
    """Close tree-local Hooks when a borrowed session detaches from a shared router."""
    normalized = str(tree_id)
    with router._condition:
        hooks = router._hook_sets.pop(normalized, None)
        _drop_tree_plugins(router, normalized)
    if hooks is not None:
        hooks.close(wait=True)
