"""Single durable ContextTree runtime for Workbench conversations."""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import logging
import shutil
import threading
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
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
from .bridge import (
    WorkbenchChatResult,
    WorkbenchPublisher,
    WorkbenchSessionBridge,
)
from cyrene.localization import app_language
from .publication import PublicationQueue
from .checkpoint import context_checkpoint_from_nodes
from cyrene.platform.task_lifecycle import cancel_and_wait

logger = logging.getLogger(__name__)


class UnfinishedRunError(RuntimeError):
    code = "conversation_unfinished_run"
    retryable = False

    def __init__(self, run_id: str):
        super().__init__(
            f"Conversation has unfinished run {run_id!r}; "
            "resume it or explicitly cancel it before starting a different run."
        )


def _assistant_context_data(config, personal_assistant):
    data = {"personal_assistant": personal_assistant, "assistant_home_owner": config.assistant_home_owner}
    return data


def _accounting_publisher(session_id: str) -> WorkbenchPublisher:
    from cyrene.workbench.application.usage_events import accepts_usage_event, publish_usage_event

    async def publish(event: dict[str, Any]) -> None:
        await publish_usage_event(event, session_id=session_id)

    publish.accepts_event_type = accepts_usage_event
    return publish


class _ThreadsafeConversationPublisher:
    """Marshal worker-loop Plugin events onto the Workbench owner loop."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        publish: WorkbenchPublisher,
    ) -> None:
        self._loop = loop
        self._publish = publish

    async def _send(self, event: dict[str, Any]) -> Any:
        result = self._publish(dict(event))
        if inspect.isawaitable(result):
            return await result
        return result

    async def __call__(self, event: dict[str, Any]) -> Any:
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is self._loop:
            return await self._send(event)
        future = asyncio.run_coroutine_threadsafe(self._send(event), self._loop)
        return await asyncio.wrap_future(future)


def _conversation_data_directory(
    db_path: str,
    override: str | Path | None = None,
) -> Path:
    if override is not None:
        return Path(override).expanduser().resolve()
    if str(db_path or "").strip():
        return Path(db_path).expanduser().resolve().parent / "agent-state"
    from cyrene.platform.paths import USER_DATA_DIR

    return Path(USER_DATA_DIR).expanduser().resolve() / "agent-state"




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


def _apply_turn_context(turn_metadata, config):
    # Runtime context is a per-turn durable input mounted exclusively
    # by the cyrene_context TurnStart Hook.
    turn_metadata["ephemeral_context"] = str(config.system_extra or "")
    if config.input_images:
        turn_metadata["input_images"] = [dict(image) for image in config.input_images]


class ConversationRuntime:
    """Open, resume, answer, and cancel Workbench Agent trees by chat id.

    Bridges are process-local and short-lived. The ContextTree is the durable
    owner of the run, so an answer after a restart simply opens the same tree.
    """

    def __init__(self, db_path: str = "") -> None:
        self._db_path = str(db_path or "")
        self._active_lock = threading.RLock()
        self._active: dict[str, WorkbenchSessionBridge] = {}
        self._configs: dict[str, ConversationConfig] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._outbox_tasks: dict[str, asyncio.Task[int]] = {}
        self._operations: set[asyncio.Task[Any]] = set()
        self._shutting_down = False
        self._stopping = False

    def configure(self, db_path: str) -> None:
        with self._active_lock:
            if self._active:
                raise RuntimeError("cannot reconfigure ConversationRuntime while runs are active")
            self._db_path = str(db_path or "")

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

    def context_checkpoint(self, chat_id: str, config: ConversationConfig | None = None) -> dict[str, Any] | None:
        """Read a tree's durable outcome without binding Plugins or resuming Hooks."""
        return self.context_checkpoints((chat_id,), config).get(str(chat_id))

    def context_checkpoints(self, chat_ids, config: ConversationConfig | None = None):
        """Batch status reads; unchanged trees reuse only their small checkpoint."""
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
    ) -> dict[str, Any]:
        """Copy the active source prefix before one user turn into a new tree."""

        source_id = str(source_chat_id or "").strip()
        target_id = str(target_chat_id or "").strip()
        ordinal = int(user_ordinal)
        if not source_id or not target_id:
            raise ValueError("source and target chat ids are required")
        if source_id == target_id:
            raise ValueError("source and target chat ids must differ")
        if ordinal < 1 and not boundary_node_id:
            raise ValueError("user_ordinal must be at least one")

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
            cutoff = -1
            for index, node in enumerate(path):
                value = node.value if isinstance(node.value, Mapping) else {}
                if value.get("role") != "user":
                    continue
                seen_users += 1
                if seen_users == ordinal:
                    cutoff = index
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
                    rebase_artifacts(deepcopy(node.value)),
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

        router = ContextStoreRouter(self._state_root() / "context")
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

        try:
            delete_tree(str(chat_id))
            return deleted
        finally:
            router.close()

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
        def submit(awaitable: Awaitable[Any]):
            try:
                current = asyncio.get_running_loop()
            except RuntimeError:
                current = None
            if current is owner_loop:
                return owner_loop.create_task(awaitable)
            return asyncio.run_coroutine_threadsafe(awaitable, owner_loop)

        return submit

    @staticmethod
    def _owner_caller(owner_loop: asyncio.AbstractEventLoop) -> Callable[[Callable[[], Any]], Any]:
        def call(callback: Callable[[], Any]) -> Any:
            try:
                current = asyncio.get_running_loop()
            except RuntimeError:
                current = None
            if current is owner_loop:
                return callback()
            result: concurrent.futures.Future[Any] = concurrent.futures.Future()

            def invoke() -> None:
                try:
                    result.set_result(callback())
                except BaseException as exc:
                    result.set_exception(exc)

            owner_loop.call_soon_threadsafe(invoke)
            return result.result(timeout=30)

        return call

    def _open_bridge(
        self,
        config: ConversationConfig,
        *,
        owner_loop: asyncio.AbstractEventLoop,
        raw_publisher: WorkbenchPublisher | None,
        resume_on_restore: bool = True,
    ) -> WorkbenchSessionBridge:
        from .assistant_profile import personal_assistant_config
        host = application_plugin_scope()
        management = host.active_services.get("session_management") if host else None
        from cyrene.workbench.chat.chat_repository import ChatRepository
        read_metadata = (getattr(management.host, "chat_metadata", management.host.chat) if management
                         else ChatRepository(config.db_path).get_metadata)
        chat = read_metadata(str(config.session_id))
        if chat and chat.get('kind') == 'assistant-task' and chat.get('workDevice'):
            raise ValueError('This task runs on its selected device; continue it through the assistant.')
        personal_assistant = bool(chat and chat.get('kind') == 'personal-assistant')
        if personal_assistant:
            config = personal_assistant_config(config)
        if config.assistant_home_owner:
            from cyrene.plugins.builtin.cyrene_cards.home_preparation import HOME_CARD_TOOLS, home_tool_scope
            source = read_metadata(config.assistant_home_owner) if management else None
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

        application_host = application_plugin_scope()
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
                if raw_publisher is None and not owner_loop.is_closed():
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
            "context_activations": deepcopy(
                dict(config.context_activations or {})
            ),
            "resolved_context_activations": deepcopy(
                dict(config.resolved_context_activations or {})
            ),
            "project_id": str(config.project_id or ""),
            "project_memory_snapshot": (
                deepcopy(dict(config.project_memory_snapshot))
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
        plugin_context_data["assistant_owner_session_id"] = (
            str(chat.get("assistantOwnerSessionId") or "")
            if chat and chat.get("kind") == "assistant-task" else ""
        )
        if config.model_identity:
            plugin_context_data["model_identity"] = deepcopy(
                dict(config.model_identity)
            )

        return WorkbenchSessionBridge.open(
            state_root,
            config.workspace_dir,
            plugin_root,
            registry=registry,
            load_plugins=load_plugins,
            model_plugin=MODEL_ROUTER_PLUGIN,
            chat_id=str(config.session_id),
            host_context={
                "bot": config.bot,
                "chat_id": config.host_chat_id,
                "db_path": str(config.db_path or ""),
                "notify_state": None,
            },
            plugin_context_data=plugin_context_data,
            plugin_services=plugin_services,
            application_scope=application_host,
            max_model_calls=config.max_model_calls,
            extra_direct_tool_names=config.extra_direct_tool_names,
            resume_on_restore=resume_on_restore,
        )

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
            raise RuntimeError("Conversation runtime is shutting down")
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
            checkpoint = None
            if expected_run_id is not None:
                checkpoint = await asyncio.to_thread(self.context_checkpoint, chat_id, config)
                if (checkpoint and checkpoint.get("status") == "running"
                    and checkpoint.get("run_id") != expected_run_id
                    and not replace_interrupted_run):
                    raise UnfinishedRunError(checkpoint.get("run_id"))
            open_started = time.perf_counter()
            open_options = {}
            if (replace_interrupted_run and checkpoint
                and checkpoint.get("status") == "running"
                and checkpoint.get("run_id") != expected_run_id):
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
            with self._active_lock:
                self._configs[chat_id] = config
                self._active[chat_id] = bridge
            timing = PublicationQueue(publish) if publish is not None else None
            try:
                if checkpoint and checkpoint.get("status") == "completed":
                    # A saved answer may still have compensatory SessionEnd
                    # work. Settle that work before accepting another turn.
                    await bridge.session.drain()
                if timing is not None:
                    timing.submit(
                        {
                            "type": "chat_timing",
                            "stage": "agent_bridge_open",
                            "durationMs": round(open_duration_ms, 3),
                        }
                    )
                return await operation(bridge)
            finally:
                try:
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
            if not await self._with_bridge(config, operate, publish=None):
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
