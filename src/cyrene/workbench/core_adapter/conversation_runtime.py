"""Single durable ContextTree runtime for Workbench conversations."""

from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from cyrene.core.context import ContextStoreRouter, TreeNotFoundError
from cyrene.core.permission import runtime_permission_mode
from cyrene.core.plugin import application_plugin_scope, default_plugin_impl_directory
from cyrene.core.plugin.tool_scope import PluginToolScope, ScopedPluginRegistry
from cyrene.plugins import resolve_plugin_registry
from cyrene.core.plugin.session_state import (
    plugin_child_context_ids,
    without_plugin_session_state,
)
from cyrene.plugins.model_router import MODEL_ROUTER_PLUGIN
from cyrene.workbench.persistence.document_merge import plain as _clone_json
from .bridge import (
    WorkbenchChatResult,
    WorkbenchPublisher,
    WorkbenchSessionBridge,
)
from .chat_runtime import (
    ThreadsafeWorkbenchPublisher,
    close_shared_context_routers,
    make_background_submitter,
    make_owner_caller,
    open_bridge_with_shared_router,
    shared_context_router_for,
    workbench_agent_data_directory,
)
from cyrene.localization import app_language
from .publication import PublicationQueue
from .checkpoint import context_checkpoint_from_nodes
from cyrene.platform.task_lifecycle import cancel_and_wait

logger = logging.getLogger(__name__)

_ThreadsafeConversationPublisher = ThreadsafeWorkbenchPublisher
_conversation_data_directory = workbench_agent_data_directory

_IDLE_BRIDGE_TTL_SECONDS = 300.0
_MAX_IDLE_BRIDGES = 16


@dataclass(slots=True)
class _IdleBridge:
    bridge: WorkbenchSessionBridge
    key: tuple[Any, ...]
    tool_scope: PluginToolScope | None
    application_host: Any
    loop: asyncio.AbstractEventLoop
    timer: asyncio.TimerHandle | None = None


class UnfinishedRunError(RuntimeError):
    code = "conversation_unfinished_run"
    retryable = False

    def __init__(self, run_id: str):
        super().__init__(
            f"Conversation has unfinished run {run_id!r}; "
            "resume it or explicitly cancel it before starting a different run."
        )


def _assistant_context_data(config, personal_assistant):
    from .assistant_profile import assistant_context_data
    return assistant_context_data(config, personal_assistant)


def _accounting_publisher(session_id: str) -> WorkbenchPublisher:
    from cyrene.workbench.application.usage_events import accepts_usage_event, publish_usage_event

    async def publish(event: dict[str, Any]) -> None:
        await publish_usage_event(event, session_id=session_id)

    publish.accepts_event_type = accepts_usage_event
    return publish


@dataclass(frozen=True, slots=True)
class ConversationConfig:
    """Host values needed to reopen one Workbench conversation tree."""

    session_id: str
    workspace_dir: str
    db_path: str
    bot: Any = None
    host_chat_id: Any = None
    client_request_id: str = ""
    permission_mode: str = "default"
    command: str = ""
    public_user_message: str = ""
    model_identity: Mapping[str, Any] = field(default_factory=dict)
    attachment_paths: Mapping[str, str] = field(default_factory=dict)
    input_images: tuple[Mapping[str, Any], ...] = ()
    remote_device_ids: Sequence[str] = ()
    soul_enabled: bool | None = None
    workspace_enabled: bool | None = None
    context_activations: Mapping[str, Sequence[str]] = field(default_factory=dict)
    resolved_context_activations: Mapping[str, Sequence[str]] = field(
        default_factory=dict
    )
    system_extra: str = ""
    project_id: str = ""
    project_memory_snapshot: Mapping[str, Any] | None = None
    session_title: str = ""
    memory_write_enabled: bool = True
    memory_trigger_enabled: bool = True
    memory_archive_enabled: bool = True
    memory_short_term_enabled: bool = True
    memory_project_enabled: bool = True
    retry: bool = False
    completed_turn_count: int = 0
    response_capabilities: Sequence[str] = ()
    ui_instance_id: str = ""
    conversation_source: str = ""
    plugin_directory: str | Path | None = None
    data_directory: str | Path | None = None
    max_model_calls: int | None = None
    extra_direct_tool_names: Sequence[str] = ()
    tool_scope: PluginToolScope | None = None
    guidance_channel: Any = None
    read_only: bool = False
    assistant_home_owner: str = ""
    assistant_home_cards: Any = None
    chat_metadata: Mapping[str, Any] | None = None
    keep_warm_for_commit: bool = False
    workspace_baseline_ready: Callable[[], Awaitable[Any]] | None = None
    boost_active: bool = False
    boost_allow_external_agents: bool = False


def _make_baseline_barrier(
    owner_loop: asyncio.AbstractEventLoop,
    ready_fn: Callable[[], Awaitable[Any]],
) -> Callable[[], Awaitable[None]]:
    done = False

    async def wait() -> None:
        nonlocal done
        if done:
            return
        is_ready = getattr(ready_fn, "is_ready", None)
        if callable(is_ready) and is_ready():
            done = True
            return
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is owner_loop:
            await ready_fn()
        elif not owner_loop.is_closed():
            await asyncio.wrap_future(
                asyncio.run_coroutine_threadsafe(ready_fn(), owner_loop)
            )
        done = True

    return wait


def _apply_turn_context(turn_metadata, config):
    # Runtime context is a per-turn durable input mounted exclusively
    # by the cyrene_context TurnStart Hook.
    turn_metadata["ephemeral_context"] = str(config.system_extra or "")
    if config.input_images:
        turn_metadata["input_images"] = [dict(image) for image in config.input_images]
    if config.boost_active:
        turn_metadata["boost_active"] = True


class RuntimeShuttingDownError(RuntimeError):
    """Raised when work is submitted to a ConversationRuntime that is shutting down."""

    retryable = False


class ConversationRuntime:
    """Open, resume, answer, and cancel Workbench Agent trees by chat id.

    Bridges are process-local and short-lived. The ContextTree is the durable
    owner of the run, so an answer after a restart simply opens the same tree.
    """

    def __init__(self, db_path: str = "") -> None:
        self._db_path = str(db_path or "")
        self._active_lock = threading.RLock()
        self._active: dict[str, WorkbenchSessionBridge] = {}
        self._idle_bridges: OrderedDict[str, _IdleBridge] = OrderedDict()
        self._idle_close_tasks: set[asyncio.Task[None]] = set()
        self._in_outbox_drain: set[str] = set()
        self._configs: OrderedDict[str, ConversationConfig] = OrderedDict()
        self._locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
        self._outbox_tasks: dict[str, asyncio.Task[int]] = {}
        self._operations: set[asyncio.Task[Any]] = set()
        self._shutting_down = False
        self._stopping = False

    @staticmethod
    def _has_active_boost_group(config: ConversationConfig) -> bool:
        app_host = application_plugin_scope()
        boost_service = app_host.active_services.get("boost") if app_host else None
        if boost_service is None:
            return False
        chat_meta = config.chat_metadata if isinstance(config.chat_metadata, Mapping) else None
        if chat_meta and chat_meta.get("kind") == "assistant-task" and chat_meta.get("boostGroupId"):
            return False
        return bool(boost_service.store.list_groups_for_owner(str(config.session_id), active_only=True))

    def _idle_bridge_key(self, config: ConversationConfig) -> tuple[Any, ...]:
        chat_meta = config.chat_metadata if isinstance(config.chat_metadata, Mapping) else None
        return (
            str(config.session_id),
            str(config.db_path or ""),
            str(config.workspace_dir or ""),
            str(self._state_root(config)),
            str(config.plugin_directory or ""),
            str(config.assistant_home_owner or ""),
            str(config.project_id or ""),
            config.host_chat_id,
            config.max_model_calls,
            tuple(config.extra_direct_tool_names or ()),
            bool(config.read_only),
            config.soul_enabled,
            config.workspace_enabled,
            bool(config.memory_write_enabled),
            bool(config.memory_trigger_enabled),
            bool(config.memory_archive_enabled),
            bool(config.memory_short_term_enabled),
            bool(config.memory_project_enabled),
            str(chat_meta.get("kind") or "") if chat_meta else "",
            str(chat_meta.get("remoteControllerDeviceId") or "") if chat_meta else "",
            bool(config.boost_active),
            self._has_active_boost_group(config),
            str(chat_meta.get("boostGroupId") or "") if chat_meta else "",
        )

    def _pop_idle_bridge(self, chat_id: str) -> _IdleBridge | None:
        with self._active_lock:
            entry = self._idle_bridges.pop(str(chat_id), None)
        if entry is not None and entry.timer is not None:
            try:
                entry.timer.cancel()
            except Exception:
                pass
            entry.timer = None
        return entry

    def _close_idle_bridge_sync(self, chat_id: str) -> None:
        entry = self._pop_idle_bridge(chat_id)
        if entry is not None:
            entry.bridge.close()

    def _close_all_idle_bridges_sync(self) -> None:
        with self._active_lock:
            entries = list(self._idle_bridges.values())
            self._idle_bridges.clear()
        for entry in entries:
            if entry.timer is not None:
                try:
                    entry.timer.cancel()
                except Exception:
                    pass
                entry.timer = None
            entry.bridge.close()

    def _schedule_idle_eviction(
        self,
        chat_id: str,
        entry: _IdleBridge,
        *,
        already_popped: bool = False,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        target_loop = loop or entry.loop
        if target_loop.is_closed():
            entry.bridge.close()
            return

        async def _evict() -> None:
            async with self._chat_lock(chat_id):
                if not already_popped:
                    with self._active_lock:
                        if self._idle_bridges.get(chat_id) is not entry:
                            return
                        self._idle_bridges.pop(chat_id, None)
                entry.timer = None
                await asyncio.to_thread(entry.bridge.close)

        task = target_loop.create_task(_evict())
        self._idle_close_tasks.add(task)

        def _done(completed: asyncio.Task[None]) -> None:
            self._idle_close_tasks.discard(completed)
            if not completed.cancelled():
                exc = completed.exception()
                if exc is not None:
                    logger.debug("Idle bridge eviction failed for %s: %s", chat_id, exc)

        task.add_done_callback(_done)

    async def release_idle_bridge(self, chat_id: str) -> None:
        """Close any warm idle bridge stashed for chat_id."""
        target = str(chat_id or "").strip()
        if not target:
            return
        async with self._chat_lock(target):
            entry = self._pop_idle_bridge(target)
            if entry is not None:
                await asyncio.to_thread(entry.bridge.close)

    def configure(self, db_path: str) -> None:
        with self._active_lock:
            if self._active:
                raise RuntimeError("cannot reconfigure ConversationRuntime while runs are active")
            self._db_path = str(db_path or "")
        self._close_all_idle_bridges_sync()

    @property
    def state_root(self) -> Path:
        return self._state_root()

    def _state_root(self, config: ConversationConfig | None = None) -> Path:
        if config is not None and config.data_directory is not None:
            return _conversation_data_directory(config.db_path, config.data_directory)
        return _conversation_data_directory(self._db_path)

    def has_context(self, chat_id: str) -> bool:
        """Return whether a durable Agent tree exists without resuming it."""

        router = ContextStoreRouter(self._state_root() / "context")
        try:
            router.get_tree(str(chat_id))
            return True
        except TreeNotFoundError:
            return False
        finally:
            router.close()

    def _checkpoint_with_router(self, router: ContextStoreRouter, chat_id: str) -> dict[str, Any] | None:
        from cyrene.core.context.turn_reads import checkpoint_inputs
        from cyrene.workbench.chat.context_read_cache import CONTEXT_READ_CACHE

        try:
            path = router.tree_database_path(chat_id)
            return CONTEXT_READ_CACHE.read(
                path,
                lambda _owner, target=chat_id: context_checkpoint_from_nodes(
                    *checkpoint_inputs(router, target)
                ),
                lambda _name: None,
                variant="checkpoint",
            )
        except TreeNotFoundError:
            return None

    def context_checkpoint(self, chat_id: str, config: ConversationConfig | None = None) -> dict[str, Any] | None:
        """Read a tree's durable outcome without binding Plugins or resuming Hooks."""
        return self.context_checkpoints((chat_id,), config).get(str(chat_id))

    def read_only_context_snapshot(
        self,
        chat_id: str,
        *,
        max_messages: int = 12,
        config: ConversationConfig | None = None,
    ) -> dict[str, Any]:
        """Return a lock-free read-only snapshot for duplex side replies and arbitration."""
        from cyrene.core.context.graph_reads import graph_snapshot
        from cyrene.core.context.paths import context_path, select_context_leaf
        from cyrene.core.context.tasks import STATE_KEY

        target = str(chat_id or "").strip()
        empty = {
            "chat_id": target,
            "active_context_id": "",
            "context_catalog": [],
            "recent_messages": [],
            "checkpoint": None,
        }
        if not target:
            return empty
        with ContextStoreRouter(self._state_root(config) / "context") as router:
            try:
                nodes, committed = graph_snapshot(router, target)
            except TreeNotFoundError:
                return empty
            if not nodes:
                return empty
            leaf = select_context_leaf(nodes, committed)
            path = context_path(nodes, leaf.id)
        root_value = path[0].value if path and isinstance(path[0].value, Mapping) else {}
        task_state = root_value.get(STATE_KEY) if isinstance(root_value.get(STATE_KEY), Mapping) else {}
        active_context_id = str(task_state.get("active") or "")
        docs = task_state.get("documents") if isinstance(task_state.get("documents"), Mapping) else {}
        catalog = [
            {
                "context_id": str(cid),
                "title": str(doc.get("title") or ""),
                "summary": str(doc.get("summary") or "")[:240],
                "active": str(cid) == active_context_id,
            }
            for cid, doc in docs.items()
            if isinstance(doc, Mapping) and not doc.get("archived")
        ]
        recent: list[dict[str, Any]] = []
        limit = max(1, int(max_messages or 12))
        for node in path[1:]:
            val = node.value if isinstance(node.value, Mapping) else {}
            role = str(val.get("role") or "")
            if role not in {"user", "assistant"}:
                continue
            content = str(val.get("content") or "").strip()
            if not content:
                continue
            recent.append({
                "node_id": node.id,
                "role": role,
                "content": content[:2000],
                "partial": bool(val.get("partial")),
                "interrupted": bool(val.get("interrupted")),
            })
        checkpoint = context_checkpoint_from_nodes(path)
        return {
            "chat_id": target,
            "active_context_id": active_context_id,
            "context_catalog": catalog[:24],
            "recent_messages": recent[-limit:],
            "checkpoint": checkpoint,
        }

    def context_checkpoints(self, chat_ids, config: ConversationConfig | None = None):
        """Batch status reads; unchanged trees reuse only their small checkpoint."""
        if "context_checkpoint" in self.__dict__:
            return {
                chat_id: self.context_checkpoint(chat_id, config)
                for chat_id in dict.fromkeys(str(item) for item in chat_ids)
            }
        from cyrene.core.context.turn_reads import checkpoint_inputs
        from cyrene.workbench.chat.context_read_cache import CONTEXT_READ_CACHE

        result = {}
        with ContextStoreRouter(self._state_root(config) / "context") as router:
            for chat_id in dict.fromkeys(str(item) for item in chat_ids):
                try:
                    path = router.tree_database_path(chat_id)
                    result[chat_id] = CONTEXT_READ_CACHE.read(
                        path,
                        lambda _owner, target=chat_id: context_checkpoint_from_nodes(
                            *checkpoint_inputs(router, target)
                        ),
                        lambda _name: None,
                        variant="checkpoint",
                    )
                except TreeNotFoundError:
                    result[chat_id] = None
        return result

    def stop_interrupted(
        self, chat_id: str, *, reason: str, config: ConversationConfig | None = None,
        expected_run_id: str = "",
    ) -> bool:
        """Settle an ownerless checkpoint using the Session cancellation protocol.

        Used before startup admission, or while the caller owns the chat lock.
        Paused restoration prevents model requests and tool replay during cleanup.
        """
        with self._active_lock:
            if chat_id in self._active:
                return False
        self._close_idle_bridge_sync(chat_id)
        checkpoint = self.context_checkpoint(chat_id, config)
        if not checkpoint or checkpoint.get("status") != "running":
            return False
        if expected_run_id and checkpoint.get("run_id") != expected_run_id:
            return False
        config = config or ConversationConfig(
            session_id=chat_id, workspace_dir=str(self._state_root()), db_path=self._db_path,
        )
        owner_loop = asyncio.new_event_loop()
        try:
            bridge = self._open_bridge(
                config, owner_loop=owner_loop, raw_publisher=None, resume_on_restore=False,
            )
            try:
                return bridge.session.request_cancel(reason)
            finally:
                bridge.close()
        finally:
            owner_loop.close()

    def has_admitted_agent_message(self, chat_id: str, request_id: str) -> bool:
        return self.has_admitted_message(chat_id, request_id, agent_originated=True)

    def has_admitted_message(self, chat_id: str, request_id: str, *, agent_originated: bool) -> bool:
        """Only committed ContextTree input proves idle-run admission."""
        with ContextStoreRouter(self._state_root() / "context") as router:
            try:
                tree = router.get_tree(str(chat_id))
                from cyrene.core.context.turn_reads import admitted_message
                return admitted_message(router, tree.id, request_id, agent_originated)
            except TreeNotFoundError:
                return False

    def fork_context(
        self,
        source_chat_id: str,
        target_chat_id: str,
        *,
        user_ordinal: int = 0,
        source_leaf_id: str = "",
        boundary_node_id: str = "",
        include_boundary: bool = False,
        include_user_node: bool = False,
        copy_all: bool = False,
    ) -> dict[str, Any]:
        """Copy the active source prefix before (or up to) one turn into a new tree."""

        source_id = str(source_chat_id or "").strip()
        target_id = str(target_chat_id or "").strip()
        ordinal = int(user_ordinal)
        if not source_id or not target_id:
            raise ValueError("source and target chat ids are required")
        if source_id == target_id:
            raise ValueError("source and target chat ids must differ")
        if ordinal < 1 and not boundary_node_id and not copy_all:
            raise ValueError("user_ordinal must be at least one")
        self._close_idle_bridge_sync(source_id)
        self._close_idle_bridge_sync(target_id)

        router = ContextStoreRouter(self._state_root() / "context")
        target_created = False
        staged_artifacts = None
        try:
            source = router.get_tree(source_id)
            nodes = router.get_subtree(source.id, source.root_id)
            dialogue = [
                node
                for node in nodes
                if isinstance(node.value, Mapping)
                and node.value.get("role")
                in {
                    "system",
                    "user",
                    "context",
                    "context_compaction",
                    "context_reflection",
                    "assistant",
                    "tool_results",
                }
            ]
            if not dialogue:
                raise RuntimeError("source conversation has no durable dialogue")
            from cyrene.core.context.paths import select_context_leaf
            leaf = router.get_node(source.id, source_leaf_id) if source_leaf_id else select_context_leaf(nodes, router.committed_state(source.id)[0])
            path = router.get_path(source.id, leaf.id)
            seen_users = 0
            cutoff = len(path) if copy_all else -1
            if not copy_all and not boundary_node_id:
                for index, node in enumerate(path):
                    value = node.value if isinstance(node.value, Mapping) else {}
                    if value.get("role") != "user":
                        continue
                    seen_users += 1
                    if seen_users == ordinal:
                        cutoff = index + int(include_user_node)
                        break
            if boundary_node_id:
                cutoff = next((i + int(include_boundary) for i, n in enumerate(path) if n.id == boundary_node_id), -1)
            if cutoff < 1:
                raise LookupError("source boundary was not found or excludes the root")

            from cyrene.core.context.tasks import STATE_KEY, fork_task_state
            root_value = without_plugin_session_state(path[0].value)
            root_value.pop("permission_session_grants", None)
            prefix_ids = {node.id for node in path[:cutoff]}
            overrides = root_value.get("context_graph_overrides")
            if isinstance(overrides, dict):
                root_value["context_graph_overrides"] = {key: value for key, value in overrides.items()
                    if isinstance(value, dict) and (not value.get("nodeId") or value["nodeId"] in prefix_ids)}
            task_state = fork_task_state(path[:cutoff])
            if task_state is not None:
                root_value[STATE_KEY] = task_state
            source_artifacts = router.artifact_directory(source_id)
            target_artifacts = router.artifact_directory(target_id)

            def rebase_artifacts(value):
                if isinstance(value, str):
                    return value.replace(str(source_artifacts) + "/", str(target_artifacts) + "/")
                if isinstance(value, list):
                    return [rebase_artifacts(item) for item in value]
                if isinstance(value, dict):
                    return {key: rebase_artifacts(item) for key, item in value.items()}
                return value

            target = router.create_tree(
                rebase_artifacts(root_value),
                tree_id=target_id,
                root_id=path[0].id,
            )
            target_created = True
            if source_artifacts.exists():
                staged_artifacts = target_artifacts.with_name(target_artifacts.name + ".copying")
                if staged_artifacts.exists():
                    shutil.rmtree(staged_artifacts)
                shutil.copytree(source_artifacts, staged_artifacts)
                staged_artifacts.rename(target_artifacts)
            parent_id = target.root_id
            copied = 0
            for node in path[1:cutoff]:
                router.mount(
                    target.id,
                    parent_id,
                    rebase_artifacts(_clone_json(node.value)),
                    node_id=node.id,
                )
                parent_id = node.id
                copied += 1
            return {
                "source_tree_id": source.id,
                "target_tree_id": target.id,
                "leaf_id": parent_id,
                "copied_nodes": copied,
                "user_ordinal": ordinal,
            }
        except Exception:
            if target_created:
                router.delete_tree(target_id)
            raise
        finally:
            if staged_artifacts is not None and staged_artifacts.exists():
                shutil.rmtree(staged_artifacts)
            router.close()

    def delete_context(self, chat_id: str) -> bool:
        """Delete one conversation tree and every recorded subagent tree."""

        self._close_idle_bridge_sync(chat_id)
        router = shared_context_router_for(self, self._state_root())
        deleted = False
        visited: set[str] = set()

        def delete_tree(tree_id: str) -> None:
            nonlocal deleted
            normalized = str(tree_id or "").strip()
            if not normalized or normalized in visited:
                return
            visited.add(normalized)
            artifacts = router.artifact_directory(normalized)
            staged = artifacts.with_name(artifacts.name + ".copying")
            if staged.exists():
                shutil.rmtree(staged)
            try:
                tree = router.get_tree(normalized)
                root = router.get_node(tree.id, tree.root_id)
            except TreeNotFoundError:
                return
            value = root.value if isinstance(root.value, Mapping) else {}
            for child_id in plugin_child_context_ids(value):
                delete_tree(child_id)
            router.delete_tree(normalized)
            deleted = True

        delete_tree(str(chat_id))
        return deleted

    def _chat_lock(self, chat_id: str) -> asyncio.Lock:
        target = str(chat_id)
        lock = self._locks.get(target)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[target] = lock
        return lock

    @staticmethod
    def _permission_mode(value: str) -> str:
        return runtime_permission_mode(value)

    @staticmethod
    def _background_submitter(
        owner_loop: asyncio.AbstractEventLoop,
    ) -> Callable[[Awaitable[Any]], Any]:
        return make_background_submitter(owner_loop)

    @staticmethod
    def _owner_caller(owner_loop: asyncio.AbstractEventLoop) -> Callable[[Callable[[], Any]], Any]:
        return make_owner_caller(owner_loop)

    def _open_bridge(
        self,
        config: ConversationConfig,
        *,
        owner_loop: asyncio.AbstractEventLoop,
        raw_publisher: WorkbenchPublisher | None,
        resume_on_restore: bool = True,
    ) -> WorkbenchSessionBridge:
        from .assistant_profile import assistant_task_config, personal_assistant_config
        application_host = application_plugin_scope()
        management = application_host.active_services.get("session_management") if application_host else None
        from cyrene.workbench.chat.chat_repository import ChatRepository
        chat = config.chat_metadata
        read_metadata = None
        if chat is None or config.assistant_home_owner:
            read_metadata = (getattr(management.host, "chat_metadata", management.host.chat) if management
                             else ChatRepository(config.db_path).get_metadata)
        if chat is None and read_metadata is not None:
            chat = read_metadata(str(config.session_id))
        if chat and chat.get('kind') == 'assistant-task' and chat.get('workDevice'):
            raise ValueError('This task runs on its selected device; continue it through the assistant.')
        personal_assistant = bool(chat and chat.get('kind') == 'personal-assistant')
        if personal_assistant:
            config = personal_assistant_config(config)
        elif chat and chat.get('kind') == 'assistant-task' and config.tool_scope is None:
            config = assistant_task_config(config)
        boost_service = application_host.active_services.get("boost") if application_host else None
        is_boost_worker = bool(chat and chat.get("kind") == "assistant-task" and chat.get("boostGroupId"))
        has_active_boost = bool(
            boost_service is not None
            and not is_boost_worker
            and boost_service.store.list_groups_for_owner(str(config.session_id), active_only=True)
        )
        is_boost_commander = bool((config.boost_active or has_active_boost) and not is_boost_worker and not config.assistant_home_owner)
        if is_boost_worker:
            from cyrene.plugins.builtin.cyrene_boost import BOOST_WORKER_TOOL_NAMES
            base_scope = config.tool_scope or PluginToolScope(include_all_tools=True)
            config = replace(
                config,
                extra_direct_tool_names=tuple(dict.fromkeys((*config.extra_direct_tool_names, *BOOST_WORKER_TOOL_NAMES))),
                tool_scope=replace(
                    base_scope,
                    visible_tool_names=base_scope.visible_tool_names | frozenset(BOOST_WORKER_TOOL_NAMES),
                ),
            )
        elif is_boost_commander:
            from cyrene.plugins.builtin.cyrene_boost import BOOST_COMMANDER_TOOL_NAMES
            logger.info(
                "Boost commander mode active [session=%s personal_assistant=%s boost_turn=%s active_groups=%s]",
                config.session_id,
                personal_assistant,
                bool(config.boost_active),
                bool(has_active_boost),
            )
            commander_tool_names = tuple(
                name
                for name in BOOST_COMMANDER_TOOL_NAMES
                if not (has_active_boost and name == "boost_dispatch")
            )
            base_scope = config.tool_scope or PluginToolScope(include_all_tools=True)
            boost_subagent_msg = (
                "spawn_subagent",
                "Boost mode orchestrates parallel work through the assistant task system, not subagents. Use boost_dispatch / boost_steer instead.",
                "Boost 模式通过助理任务组协同并行工作，不创建子代理。请改用 boost_dispatch / boost_steer。",
            )
            extra_excluded = {"spawn_subagent"}
            extra_messages = [boost_subagent_msg]
            if has_active_boost:
                extra_excluded.add("boost_dispatch")
                extra_messages.append((
                    "boost_dispatch",
                    "An unfinished Boost task group is already active in this conversation. Only one active Boost task group is allowed at a time; use boost_steer, boost_inspect, boost_control, or boost_deliver to steer the existing group instead of calling boost_dispatch.",
                    "当前对话已存在未完成的 Boost 任务组，同一时间只能存在一个活跃任务组。请使用 boost_steer / boost_inspect / boost_control / boost_deliver 调整现有任务组，不要再调用 boost_dispatch。",
                ))
            if personal_assistant and config.boost_active:
                extra_excluded.add("task_start")
                extra_messages.append((
                    "task_start",
                    "Boost mode is active for this turn. Use boost_dispatch to create a Boost task group and command group instead of standalone task_start.",
                    "本轮已开启 Boost 模式，请使用 boost_dispatch 提交 Boost 任务组并创建指挥群，不要改用单独的 task_start。",
                ))
            config = replace(
                config,
                extra_direct_tool_names=tuple(dict.fromkeys((*config.extra_direct_tool_names, *commander_tool_names))),
                tool_scope=replace(
                    base_scope,
                    tool_names=(base_scope.tool_names | frozenset(commander_tool_names)) if not base_scope.include_all_tools else base_scope.tool_names,
                    visible_tool_names=base_scope.visible_tool_names | frozenset(commander_tool_names),
                    excluded_tool_names=base_scope.excluded_tool_names | frozenset(extra_excluded),
                    excluded_tool_messages=(*base_scope.excluded_tool_messages, *extra_messages),
                ),
            )
        if config.assistant_home_owner:
            from cyrene.plugins.builtin.cyrene_cards.home_preparation import HOME_CARD_TOOLS, home_tool_scope
            source = read_metadata(config.assistant_home_owner) if (management and read_metadata is not None) else None
            if not source or source.get("kind") != "personal-assistant" or config.assistant_home_cards is None:
                raise ValueError("Invalid assistant home maintenance owner")
            if config.session_id == config.assistant_home_owner:
                raise ValueError("Home maintenance requires an isolated session")
            personal_assistant = True
            config = replace(config, extra_direct_tool_names=tuple(dict.fromkeys((*config.extra_direct_tool_names, *HOME_CARD_TOOLS))))
        plugin_root = Path(
            config.plugin_directory or default_plugin_impl_directory()
        ).expanduser().resolve()
        registry, load_plugins = resolve_plugin_registry(plugin_root)
        if config.assistant_home_owner:
            config = replace(config, tool_scope=home_tool_scope())
        if config.tool_scope is not None:
            registry = ScopedPluginRegistry(registry, config.tool_scope)

        worker_publisher: WorkbenchPublisher | None = None
        if raw_publisher is not None:
            worker_publisher = _ThreadsafeConversationPublisher(
                owner_loop,
                raw_publisher,
            )

        live_stream_active = [raw_publisher is not None]
        plugin_services = dict(
            application_host.active_services
            if application_host is not None
            else {}
        )
        if chat:
            def save_hook_message(tree_id, message_id, run_id, stamp, body):
                if tree_id != config.session_id:
                    return
                from cyrene.workbench.chat.chat_application import merge_chat_messages_chronologically
                from cyrene.workbench.chat.chat_events import publish_chat_changed

                def append(current):
                    merge_chat_messages_chronologically(current, [{
                        "id": message_id, "role": "assistant", "content": "", "runId": run_id,
                        "roundId": run_id, "createdAt": stamp, "status": "completed", "intermediate": True,
                        "notificationCard": True, "notification": {**body, "id": message_id,
                            "category": "hook", "severity": "info", "source": "hook"},
                    }])

                ChatRepository(config.db_path).mutate_one(tree_id, append)
                # After a public commit there is no live run stream to wake the UI.
                if not live_stream_active[0] and not owner_loop.is_closed():
                    asyncio.run_coroutine_threadsafe(publish_chat_changed(
                        tree_id, config.project_id, "updated", message_id=message_id,
                    ), owner_loop)
            plugin_services["save_hook_message"] = save_hook_message
        if chat and chat.get("remoteControllerDeviceId"):
            from cyrene.plugins.builtin.cyrene_remote.task_execution import model_delegate
            plugin_services["model_delegate"] = model_delegate(chat, owner_loop, ChatRepository(config.db_path))
            plugin_services["model_context_limit"] = lambda *a, **kw: int(chat.get("remoteModelContextLimit") or 32768)
        if config.assistant_home_owner:
            plugin_services["cards"] = config.assistant_home_cards
        if config.guidance_channel is not None:
            plugin_services["guidance_channel"] = config.guidance_channel
        if config.workspace_baseline_ready is not None:
            plugin_services["workspace_baseline_ready"] = _make_baseline_barrier(
                owner_loop,
                config.workspace_baseline_ready,
            )

        run_context = {
            "agent_id": "main",
            "caller": "main_agent",
            "client_request_id": str(config.client_request_id or ""),
            "command": str(config.command or ""),
            "user_request_text": str(config.public_user_message or ""),
            "conversation_source": str(config.conversation_source or ""),
            "language": app_language(),
            "session_id": str(config.session_id),
            "ui_instance_id": str(config.ui_instance_id or ""),
            "workspace_dir": str(config.workspace_dir or ""),
            "soul_enabled": config.soul_enabled,
            "workspace_enabled": config.workspace_enabled,
            "permission_mode": self._permission_mode(config.permission_mode),
            "temporary_full_access": self._permission_mode(config.permission_mode) == "full_access",
            "response_capabilities": frozenset(
                str(item or "").strip()
                for item in config.response_capabilities
                if str(item or "").strip()
            ),
            "deep_research": str(config.command or "").strip() == "deep-research",
            "read_only": bool(config.read_only),
            "attachment_paths": dict(config.attachment_paths),
        }
        if worker_publisher is not None:
            run_context["reply_stream_writer"] = worker_publisher
            run_context["runtime_event_writer"] = worker_publisher

        state_root = self._state_root(config)
        plugin_context_data = {
            "session_id": str(config.session_id),
            "context_activations": _clone_json(
                dict(config.context_activations or {})
            ),
            "resolved_context_activations": _clone_json(
                dict(config.resolved_context_activations or {})
            ),
            "project_id": str(config.project_id or ""),
            "project_memory_snapshot": (
                _clone_json(dict(config.project_memory_snapshot))
                if isinstance(config.project_memory_snapshot, Mapping)
                else None
            ),
            "session_title": str(config.session_title or ""),
            "remote_device_ids": tuple(
                str(item or "").strip()
                for item in config.remote_device_ids
                if str(item or "").strip()
            ),
            "soul_enabled": config.soul_enabled,
            "memory_write_enabled": bool(config.memory_write_enabled),
            "memory_trigger_enabled": bool(config.memory_trigger_enabled),
            "memory_archive_enabled": bool(config.memory_archive_enabled),
            "memory_short_term_enabled": bool(config.memory_short_term_enabled),
            "memory_project_enabled": bool(config.memory_project_enabled),
            "read_only": bool(config.read_only),
            "retry": bool(config.retry),
            "completed_turn_count": max(0, int(config.completed_turn_count or 0)),
            "background_submitter": self._background_submitter(owner_loop),
            "owner_call": self._owner_caller(owner_loop),
            "run_context": run_context,
        }
        plugin_context_data.update(_assistant_context_data(config, personal_assistant))
        plugin_context_data["boost_active"] = bool(is_boost_commander)
        plugin_context_data["boost_allow_external_agents"] = bool(
            config.boost_allow_external_agents
            or (chat.get("boostAllowExternalAgents") if isinstance(chat, Mapping) else False)
        )
        plugin_context_data["boost_group_id"] = str(chat.get("boostGroupId") or "") if chat else ""
        plugin_context_data["assistant_owner_session_id"] = (
            str(chat.get("assistantOwnerSessionId") or "")
            if chat and chat.get("kind") == "assistant-task" else ""
        )
        if (
            chat
            and chat.get("kind") == "assistant-task"
            and not str(chat.get("modelSelectionId") or "").strip()
            and str(chat.get("reasoningEffort") or "").strip()
        ):
            plugin_context_data["reasoning_effort_override"] = str(
                chat.get("reasoningEffort") or ""
            ).strip().lower()
        if config.model_identity:
            plugin_context_data["model_identity"] = _clone_json(
                dict(config.model_identity)
            )

        bridge = open_bridge_with_shared_router(
            self, state_root, config.workspace_dir, plugin_root,
            registry=registry, load_plugins=load_plugins, model_plugin=MODEL_ROUTER_PLUGIN,
            chat_id=str(config.session_id),
            host_context={"bot": config.bot, "chat_id": config.host_chat_id, "db_path": str(config.db_path or ""), "notify_state": None},
            plugin_context_data=plugin_context_data, plugin_services=plugin_services,
            application_scope=application_host, max_model_calls=config.max_model_calls,
            extra_direct_tool_names=config.extra_direct_tool_names, resume_on_restore=resume_on_restore,
        )

        if isinstance(bridge, WorkbenchSessionBridge):
            def _prepare_for_idle_handoff() -> None:
                live_stream_active[0] = False
                run_context.pop("reply_stream_writer", None)
                run_context.pop("runtime_event_writer", None)
                plugin_services.pop("guidance_channel", None)
                plugin_services.pop("workspace_baseline_ready", None)
                session_services = getattr(bridge.session, "_plugin_service_values", None)
                if isinstance(session_services, dict):
                    session_services.pop("guidance_channel", None)
                    session_services.pop("workspace_baseline_ready", None)
                    guidance_svc = session_services.get("guidance")
                    if guidance_svc is not None and hasattr(guidance_svc, "channel"):
                        guidance_svc.channel = None

            def _rebind_for_turn(
                next_config: ConversationConfig,
                next_owner_loop: asyncio.AbstractEventLoop,
                next_raw_publisher: WorkbenchPublisher | None,
            ) -> None:
                effective = personal_assistant_config(next_config) if personal_assistant else next_config
                live_stream_active[0] = next_raw_publisher is not None
                next_perm = self._permission_mode(effective.permission_mode)
                run_context.update(
                    {
                        "client_request_id": str(effective.client_request_id or ""),
                        "command": str(effective.command or ""),
                        "user_request_text": str(effective.public_user_message or ""),
                        "conversation_source": str(effective.conversation_source or ""),
                        "language": app_language(),
                        "ui_instance_id": str(effective.ui_instance_id or ""),
                        "permission_mode": next_perm,
                        "temporary_full_access": next_perm == "full_access",
                        "response_capabilities": frozenset(
                            str(item or "").strip()
                            for item in effective.response_capabilities
                            if str(item or "").strip()
                        ),
                        "deep_research": str(effective.command or "").strip() == "deep-research",
                        "attachment_paths": dict(effective.attachment_paths),
                    }
                )
                if next_raw_publisher is not None:
                    next_worker_pub = _ThreadsafeConversationPublisher(
                        next_owner_loop,
                        next_raw_publisher,
                    )
                    run_context["reply_stream_writer"] = next_worker_pub
                    run_context["runtime_event_writer"] = next_worker_pub
                else:
                    run_context.pop("reply_stream_writer", None)
                    run_context.pop("runtime_event_writer", None)

                session_data = getattr(bridge.session, "_plugin_context_data", None)
                if isinstance(session_data, dict):
                    session_data.update(
                        {
                            "context_activations": _clone_json(
                                dict(effective.context_activations or {})
                            ),
                            "resolved_context_activations": _clone_json(
                                dict(effective.resolved_context_activations or {})
                            ),
                            "project_memory_snapshot": (
                                _clone_json(dict(effective.project_memory_snapshot))
                                if isinstance(effective.project_memory_snapshot, Mapping)
                                else None
                            ),
                            "session_title": str(effective.session_title or ""),
                            "remote_device_ids": tuple(
                                str(item or "").strip()
                                for item in effective.remote_device_ids
                                if str(item or "").strip()
                            ),
                            "retry": bool(effective.retry),
                            "completed_turn_count": max(
                                0, int(effective.completed_turn_count or 0)
                            ),
                            "run_context": run_context,
                        }
                    )
                    if effective.model_identity:
                        session_data["model_identity"] = _clone_json(
                            dict(effective.model_identity)
                        )
                    else:
                        session_data.pop("model_identity", None)
                    if isinstance(effective.chat_metadata, Mapping):
                        if (
                            effective.chat_metadata.get("kind") == "assistant-task"
                            and not str(effective.chat_metadata.get("modelSelectionId") or "").strip()
                            and str(effective.chat_metadata.get("reasoningEffort") or "").strip()
                        ):
                            session_data["reasoning_effort_override"] = str(
                                effective.chat_metadata.get("reasoningEffort") or ""
                            ).strip().lower()
                        else:
                            session_data.pop("reasoning_effort_override", None)

                session_services = getattr(bridge.session, "_plugin_service_values", None)
                if isinstance(session_services, dict):
                    if effective.guidance_channel is not None:
                        session_services["guidance_channel"] = effective.guidance_channel
                        plugin_services["guidance_channel"] = effective.guidance_channel
                    else:
                        session_services.pop("guidance_channel", None)
                        plugin_services.pop("guidance_channel", None)
                    if effective.workspace_baseline_ready is not None:
                        barrier = _make_baseline_barrier(
                            next_owner_loop,
                            effective.workspace_baseline_ready,
                        )
                        session_services["workspace_baseline_ready"] = barrier
                        plugin_services["workspace_baseline_ready"] = barrier
                    else:
                        session_services.pop("workspace_baseline_ready", None)
                        plugin_services.pop("workspace_baseline_ready", None)
                    guidance_svc = session_services.get("guidance")
                    if guidance_svc is not None and hasattr(guidance_svc, "channel"):
                        guidance_svc.channel = effective.guidance_channel
                    memory_svc = session_services.get("memory.v1")
                    if (
                        memory_svc is not None
                        and isinstance(getattr(memory_svc, "data", None), dict)
                        and isinstance(session_data, dict)
                    ):
                        memory_svc.data.update(session_data)

            bridge._on_idle_handoff = _prepare_for_idle_handoff  # type: ignore[attr-defined]
            bridge._rebind_for_turn = _rebind_for_turn  # type: ignore[attr-defined]
            bridge._reusable_across_turns = not (  # type: ignore[attr-defined]
                bool(config.assistant_home_owner)
                or bool(chat and chat.get("remoteControllerDeviceId"))
            )
        return bridge

    @property
    def is_shutting_down(self) -> bool:
        return bool(self._stopping or self._shutting_down)

    async def _with_bridge(
        self,
        config: ConversationConfig,
        operation: Callable[[WorkbenchSessionBridge], Awaitable[Any]],
        *,
        publish: WorkbenchPublisher | None,
        expected_run_id: str | None = None,
        replace_interrupted_run: bool = False,
    ) -> Any:
        if self._stopping or (self._shutting_down and asyncio.current_task() not in self._outbox_tasks.values()):
            raise RuntimeShuttingDownError("Conversation runtime is shutting down")
        # The runtime, not a request/waiter, owns the bridge and its chat lock.
        operation_options = {}
        if replace_interrupted_run:
            operation_options["replace_interrupted_run"] = True
        task = asyncio.create_task(self._own_bridge(
            config, operation, publish=publish, expected_run_id=expected_run_id,
            **operation_options,
        ))
        self._operations.add(task)
        def settled(completed):
            self._operations.discard(completed)
            if not completed.cancelled():
                error = completed.exception()
                if error is not None:
                    logger.error("Conversation operation failed", exc_info=(type(error), error, error.__traceback__))
        task.add_done_callback(settled)
        return await asyncio.shield(task)

    async def _own_bridge(
        self,
        config: ConversationConfig,
        operation: Callable[[WorkbenchSessionBridge], Awaitable[Any]],
        *,
        publish: WorkbenchPublisher | None,
        expected_run_id: str | None = None,
        replace_interrupted_run: bool = False,
    ) -> Any:
        chat_id = str(config.session_id or "").strip()
        if not chat_id:
            raise ValueError("session_id cannot be empty")
        owner_loop = asyncio.get_running_loop()
        async with self._chat_lock(chat_id):
            reuse_idle = publish is None and chat_id in self._in_outbox_drain
            idle = self._pop_idle_bridge(chat_id)
            try:
                bridge_key = self._idle_bridge_key(config)
                current_app_host = application_plugin_scope()
                can_reuse_base = (
                    idle is not None
                    and idle.key == bridge_key
                    and idle.tool_scope == config.tool_scope
                    and idle.application_host is current_app_host
                    and not getattr(idle.bridge.session._transitions, "closed", True)
                    and getattr(idle.bridge.session._transitions.thread, "is_alive", lambda: False)()
                )
                can_reuse_for_turn = (
                    can_reuse_base
                    and not reuse_idle
                    and config.keep_warm_for_commit
                    and idle is not None
                    and idle.loop is owner_loop
                    and getattr(idle.bridge, "_reusable_across_turns", False)
                    and callable(getattr(idle.bridge, "_rebind_for_turn", None))
                )
                can_reuse_for_outbox = can_reuse_base and reuse_idle
                checkpoint = None
                if expected_run_id is not None:
                    idle_router = (
                        getattr(getattr(idle.bridge, "session", None), "store", None)
                        if idle is not None
                        else None
                    )
                    if (
                        (can_reuse_for_turn or can_reuse_for_outbox)
                        and isinstance(idle_router, ContextStoreRouter)
                        and "context_checkpoint" not in self.__dict__
                    ):
                        checkpoint = await asyncio.to_thread(
                            self._checkpoint_with_router, idle_router, chat_id
                        )
                    else:
                        checkpoint = await asyncio.to_thread(self.context_checkpoint, chat_id, config)
                    if (checkpoint and checkpoint.get("status") == "running"
                        and checkpoint.get("run_id") != expected_run_id
                        and not replace_interrupted_run):
                        raise UnfinishedRunError(checkpoint.get("run_id"))
                replace_running = bool(
                    replace_interrupted_run
                    and checkpoint
                    and checkpoint.get("status") == "running"
                    and checkpoint.get("run_id") != expected_run_id
                )
                reused_bridge = False
                if (
                    idle is not None
                    and not replace_running
                    and (can_reuse_for_outbox or can_reuse_for_turn)
                ):
                    bridge = idle.bridge
                    if can_reuse_for_turn:
                        bridge._rebind_for_turn(config, owner_loop, publish)  # type: ignore[attr-defined]
                    idle = None
                    open_duration_ms = 0.0
                    reused_bridge = True
                else:
                    if idle is not None:
                        stale_idle = idle
                        idle = None
                        await asyncio.to_thread(stale_idle.bridge.close)
                    open_started = time.perf_counter()
                    open_options = {}
                    if replace_running:
                        open_options["resume_on_restore"] = False
                    opening = asyncio.create_task(asyncio.to_thread(
                        self._open_bridge, config, owner_loop=owner_loop, raw_publisher=publish,
                        **open_options,
                    ))
                    try:
                        bridge = await asyncio.shield(opening)
                    except asyncio.CancelledError:
                        # Cancelling to_thread cannot stop the worker. The operation
                        # retains the lock and owns the acquired bridge through close.
                        bridge = await opening
                        await asyncio.to_thread(bridge.close)
                        raise
                    open_duration_ms = max(
                        0.0,
                        (time.perf_counter() - open_started) * 1000,
                    )
            except BaseException:
                if idle is not None:
                    stale_idle = idle
                    idle = None
                    await asyncio.to_thread(stale_idle.bridge.close)
                raise
            stored_config = replace(config, input_images=()) if config.input_images else config
            with self._active_lock:
                self._configs[chat_id] = stored_config
                self._configs.move_to_end(chat_id)
                while len(self._configs) > 64:
                    evict_id = next(
                        (
                            cid
                            for cid in self._configs
                            if cid != chat_id
                            and cid not in self._active
                            and cid not in self._idle_bridges
                            and cid not in self._outbox_tasks
                        ),
                        None,
                    )
                    if evict_id is None:
                        break
                    self._configs.pop(evict_id, None)
                self._active[chat_id] = bridge
            timing = PublicationQueue(publish) if publish is not None else None
            operation_result: Any = None
            operation_succeeded = False
            try:
                if checkpoint and checkpoint.get("status") == "completed":
                    # A saved answer may still have compensatory SessionEnd
                    # work. Settle that work before accepting another turn.
                    if not (reused_bridge and not bridge.session.has_pending_drain_work()):
                        await bridge.session.drain()
                if timing is not None:
                    timing.submit(
                        {
                            "type": "chat_timing",
                            "stage": "agent_bridge_open",
                            "durationMs": round(open_duration_ms, 3),
                        }
                    )
                operation_result = await operation(bridge)
                operation_succeeded = True
                return operation_result
            finally:
                try:
                    foreground_handoff = (
                        not reuse_idle
                        and isinstance(operation_result, WorkbenchChatResult)
                        and operation_result.status in {"completed", "awaiting_user"}
                    )
                    outbox_handoff = (
                        reuse_idle
                        and getattr(bridge, "_reusable_across_turns", False)
                    )
                    can_handoff = (
                        operation_succeeded
                        and config.keep_warm_for_commit
                        and (foreground_handoff or outbox_handoff)
                        and isinstance(bridge, WorkbenchSessionBridge)
                        and not self._stopping
                        and not self._shutting_down
                        and not owner_loop.is_closed()
                    )
                    if can_handoff:
                        handoff = getattr(bridge, "_on_idle_handoff", None)
                        if callable(handoff):
                            handoff()
                        evicted: list[tuple[str, _IdleBridge]] = []
                        entry = _IdleBridge(
                            bridge=bridge,
                            key=bridge_key,
                            tool_scope=config.tool_scope,
                            application_host=current_app_host,
                            loop=owner_loop,
                        )
                        with self._active_lock:
                            if self._active.get(chat_id) is bridge:
                                self._active.pop(chat_id, None)
                            self._idle_bridges[chat_id] = entry
                            self._idle_bridges.move_to_end(chat_id)
                            while len(self._idle_bridges) > _MAX_IDLE_BRIDGES:
                                evicted_id, evicted_entry = self._idle_bridges.popitem(last=False)
                                evicted.append((evicted_id, evicted_entry))
                        entry.timer = owner_loop.call_later(
                            _IDLE_BRIDGE_TTL_SECONDS,
                            self._schedule_idle_eviction,
                            chat_id,
                            entry,
                        )
                        for _evicted_id, evicted_entry in evicted:
                            if evicted_entry.timer is not None:
                                try:
                                    evicted_entry.timer.cancel()
                                except Exception:
                                    pass
                                evicted_entry.timer = None
                            self._schedule_idle_eviction(
                                _evicted_id,
                                evicted_entry,
                                already_popped=True,
                                loop=owner_loop,
                            )
                        close_duration_ms = 0.0
                    else:
                        close_started = time.perf_counter()
                        closing = asyncio.create_task(asyncio.to_thread(bridge.close))
                        try:
                            await asyncio.shield(closing)
                        except asyncio.CancelledError:
                            await closing
                            raise
                        finally:
                            with self._active_lock:
                                if self._active.get(chat_id) is bridge:
                                    self._active.pop(chat_id, None)
                        close_duration_ms = max(
                            0.0,
                            (time.perf_counter() - close_started) * 1000,
                        )
                    if timing is not None and not self._stopping:
                        timing.submit({
                            "type": "chat_timing",
                            "stage": "agent_bridge_close",
                            "durationMs": round(close_duration_ms, 3),
                        })
                finally:
                    if timing is not None:
                        await timing.close()

    async def send(
        self,
        config: ConversationConfig,
        text: str,
        *,
        run_id: str,
        metadata: Mapping[str, Any] | None = None,
        publish: WorkbenchPublisher | None = None,
    ) -> WorkbenchChatResult:
        if config.command == "proactive-heartbeat":
            raise ValueError("Legacy proactive work sessions are disabled")
        normalized_run_id = str(run_id or "").strip()
        if not normalized_run_id:
            raise ValueError("run_id cannot be empty")
        event_publisher = publish or _accounting_publisher(config.session_id)

        retry_branch = bool(
            config.retry
            and not (
                isinstance(metadata, Mapping)
                and metadata.get("fork_replay") is True
            )
        )

        # A fresh user turn may replace a checkpoint whose execution owner has
        # exited. _own_bridge acquires the chat lock before restoring it, and
        # pauses restoration so neither the old model nor tools run again.
        replace_interrupted = retry_branch or bool(
            str(text or "").strip()
            and not (metadata and metadata.get("agent_originated"))
        )

        async def operate(bridge: WorkbenchSessionBridge) -> WorkbenchChatResult:
            snapshot = bridge.snapshot(include_history=False)
            status = str(snapshot.get("status") or "")
            restored_run_id = str(snapshot.get("run_id") or "")
            if status == "awaiting_user":
                if metadata and metadata.get("agent_originated"):
                    raise RuntimeError("Agent messages cannot answer or replace a pending user question.")
                if restored_run_id == normalized_run_id:
                    return await asyncio.to_thread(bridge.pending_result, restored_run_id)
                if not str(text or "").strip():
                    raise ValueError("Message cannot be empty.")
                await bridge.reject_pending_for_new_message()
                status = "idle"
            if status == "idle" and restored_run_id == normalized_run_id:
                return await asyncio.to_thread(bridge.current_result, restored_run_id)
            if status != "idle" and restored_run_id != normalized_run_id and replace_interrupted:
                # Preserve the transcript and settle the abandoned run locally;
                # cancellation must not depend on its model becoming available.
                await bridge.cancel(
                    "replaced_by_retry" if retry_branch else "replaced_by_new_message"
                )
                status = str(bridge.snapshot(include_history=False).get("status") or "")
            if status != "idle":
                if restored_run_id == normalized_run_id:
                    return await bridge.resume_result(
                        publish=event_publisher,
                        cancel_on_caller_cancel=False,
                    )
                raise UnfinishedRunError(restored_run_id)
            retry_origin: Mapping[str, str] = {}
            graph_replay = bool(metadata and metadata.get("fork_replay") and bridge.has_graph_draft())
            if retry_branch or graph_replay:
                retry_origin = bridge.prepare_retry()
            turn_metadata = dict(metadata or {})
            if retry_origin:
                turn_metadata.update(
                    {
                        "retry_of_run_id": str(
                            retry_origin.get("previous_run_id") or ""
                        ),
                        "retry_of_user_node_id": str(
                            retry_origin.get("user_node_id") or ""
                        ),
                        "retry_parent_node_id": str(
                            retry_origin.get("parent_node_id") or ""
                        ),
                    }
                )
            _apply_turn_context(turn_metadata, config)
            return await bridge.submit_result(
                str(text or "").strip(),
                run_id=normalized_run_id,
                metadata=turn_metadata,
                publish=event_publisher,
                cancel_on_caller_cancel=False,
            )

        try:
            bridge_options = {}
            if replace_interrupted:
                bridge_options["replace_interrupted_run"] = True
            from cyrene.core.retry import retry_runtime_operation

            return await retry_runtime_operation(
                lambda: self._with_bridge(config, operate, publish=event_publisher,
                                         expected_run_id=normalized_run_id,
                                         **bridge_options),
                should_retry=lambda: not self._stopping,
            )
        except Exception as exc:
            if getattr(exc, "_cyrene_runtime_retry_exhausted", False):
                async with self._chat_lock(config.session_id):
                    await asyncio.to_thread(
                        self.stop_interrupted, config.session_id,
                        reason="runtime_retry_exhausted", config=config,
                        expected_run_id=normalized_run_id,
                    )
            raise
        finally:
            self.kick_commit_outbox(config.session_id)

    async def drain_commit_outbox(
        self,
        config: ConversationConfig | None = None,
        *,
        chat_id: str = "",
    ) -> int:
        """Apply durable post-chat-commit work and acknowledge it afterwards."""

        target = str(chat_id or (config.session_id if config is not None else "")).strip()
        if config is None:
            with self._active_lock:
                config = self._configs.get(target)
        if config is None or not target:
            return 0

        from cyrene.workbench.chat.chat_repository import ChatRepository

        repository = ChatRepository(config.db_path)
        completed = 0

        async def operate(bridge: WorkbenchSessionBridge) -> bool:
            nonlocal completed
            from cyrene.core.context import NodeNotFoundError

            # Yield the per-chat bridge to foreground sends between recovery batches.
            for _ in range(32):
                claim = asyncio.create_task(asyncio.to_thread(repository.pending_commit_events, target, limit=1))
                try:
                    events = await asyncio.shield(claim)
                except asyncio.CancelledError:
                    for event in await claim:
                        await asyncio.to_thread(repository.fail_commit_event, event["event_id"], "delivery cancelled")
                    raise
                if not events:
                    return False
                event = events[0]
                event_id = str(event["event_id"])
                run_id = str(event["run_id"])
                node_id = str(event["node_id"])
                try:
                    obsolete = historical = False
                    reason = ""
                    if event.get("turn_id"):
                        tree = bridge.session.tree
                        obsolete, historical = await asyncio.to_thread(
                            repository.commit_position, event_id, tree.created_at.isoformat())
                        if obsolete or historical:
                            try:
                                node = bridge.session.store.get_node(tree.id, node_id)
                            except NodeNotFoundError:
                                if not obsolete:
                                    raise
                                reason = "Original conversation tree and public turn were replaced"
                            else:
                                reason = await bridge.deliver_historical_turn(run_id, node, event)
                    if not (obsolete or historical):
                        reason = await bridge.commit_public_turn(run_id, node_id, event)
                    if reason:
                        await asyncio.to_thread(repository.complete_commit_event, event_id, reason=reason)
                    else:
                        await asyncio.to_thread(repository.complete_commit_event, event_id)
                        completed += 1
                    if len(self._operations) > 1:
                        # Another bridge operation may already be waiting for this chat.
                        return True
                except asyncio.CancelledError:
                    await asyncio.to_thread(repository.fail_commit_event, event_id, "delivery cancelled")
                    raise
                except Exception as exc:
                    await asyncio.to_thread(repository.fail_commit_event, event_id, str(exc))
                    logger.warning("Conversation commit delivery failed [chat=%s event=%s]: %s",
                                   target, event_id, exc, exc_info=True)
                    return False
            return True

        while await asyncio.to_thread(repository.has_pending_commit, target):
            self._in_outbox_drain.add(target)
            try:
                keep_going = await self._with_bridge(config, operate, publish=None)
            finally:
                self._in_outbox_drain.discard(target)
            if not keep_going:
                break
        return completed

    def kick_commit_outbox(self, chat_id: str) -> None:
        """Start the durable post-commit consumer without delaying the reply."""

        if self._stopping:
            return
        target = str(chat_id or "").strip()
        if not target:
            return
        current = self._outbox_tasks.get(target)
        if current is not None and not current.done():
            return
        task = asyncio.create_task(self.drain_commit_outbox(chat_id=target))
        self._outbox_tasks[target] = task

        def forget(completed: asyncio.Task[int]) -> None:
            if self._outbox_tasks.get(target) is completed:
                self._outbox_tasks.pop(target, None)
            try:
                completed.result()
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception(
                    "Conversation commit consumer crashed [chat=%s]",
                    target,
                )

        task.add_done_callback(forget)

    async def answer(
        self,
        config: ConversationConfig,
        question_id: str,
        answer: str,
        *,
        publish: WorkbenchPublisher | None = None,
    ) -> WorkbenchChatResult:
        event_publisher = publish or _accounting_publisher(config.session_id)

        async def operate(bridge: WorkbenchSessionBridge) -> WorkbenchChatResult:
            return await bridge.answer_result(
                question_id,
                answer,
                publish=event_publisher,
                cancel_on_caller_cancel=False,
            )

        try:
            return await self._with_bridge(config, operate, publish=event_publisher)
        finally:
            self.kick_commit_outbox(config.session_id)

    async def resume(
        self,
        config: ConversationConfig,
        *,
        publish: WorkbenchPublisher | None = None,
    ) -> WorkbenchChatResult:
        event_publisher = publish or _accounting_publisher(config.session_id)

        async def operate(bridge: WorkbenchSessionBridge) -> WorkbenchChatResult:
            return await bridge.resume_result(
                publish=event_publisher,
                cancel_on_caller_cancel=False,
            )

        try:
            return await self._with_bridge(config, operate, publish=event_publisher)
        finally:
            self.kick_commit_outbox(config.session_id)

    def begin_shutdown(self) -> None:
        """Close admission while existing runs may still enqueue their commits."""
        self._shutting_down = True

    async def shutdown(self, *, grace_seconds: float = 20.0, timeout: float = 5.0) -> None:
        """Drain, then stop the owned operations without cancelling durable runs.

        Operation cancellation reaches bridge.close(), which stops process-local
        Session workers and preserves the ContextTree for startup recovery. It
        never invokes the explicit user-cancellation protocol. Unacknowledged
        outbox work remains durable for the next host.
        """
        self.begin_shutdown()
        deadline = asyncio.get_running_loop().time() + max(0.0, grace_seconds)
        while not self._stopping:
            tasks = {task for task in (*self._operations, *self._outbox_tasks.values()) if not task.done()}
            remaining = deadline - asyncio.get_running_loop().time()
            if not tasks or remaining <= 0:
                break
            await asyncio.wait(tasks, timeout=remaining)
        self._stopping = True
        await cancel_and_wait(
            (*self._operations, *self._outbox_tasks.values()), timeout=timeout,
        )
        self._outbox_tasks.clear()
        with self._active_lock:
            self._configs.clear()
        await asyncio.to_thread(self._close_all_idle_bridges_sync)
        if self._idle_close_tasks:
            await cancel_and_wait(tuple(self._idle_close_tasks), timeout=timeout)
            self._idle_close_tasks.clear()
        await asyncio.to_thread(close_shared_context_routers, self)

    async def compact(
        self,
        config: ConversationConfig,
        *,
        context_limit: int,
    ) -> dict[str, Any]:
        """Force idle-tree compaction with the same services as a Chat turn."""

        async def operate(bridge: WorkbenchSessionBridge) -> dict[str, Any]:
            return await bridge.compact(context_limit=context_limit)

        result = await self._with_bridge(
            config,
            operate,
            publish=_accounting_publisher(config.session_id),
        )
        return dict(result)

    def request_cancel(self, chat_id: str, reason: str = "user_cancelled") -> bool:
        with self._active_lock:
            bridge = self._active.get(str(chat_id))
        return bool(bridge is not None and bridge.session.request_cancel(reason))


__all__ = ["ConversationConfig", "ConversationRuntime"]
