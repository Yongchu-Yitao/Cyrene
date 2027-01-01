"""Production event-driven Agent session built from Context, Hook, and Plugin."""

from __future__ import annotations

from .transition_driver import TransitionCallbacks, TransitionDriver
from .session_fastpath import (
    apply_inline_model_start,
    can_inline_model_start,
    close_session_store,
    fast_state,
    permission_conversation_context,
    record_distillation_outcome,
    should_distill_compaction,
)
from .plugin.permission_grants import PermissionGrants, permission_question
from .plugin.session_plugins import SessionPlugins
from .context.mounts import stored_context_mounts, unique_context_mounts, contribution_mounts
from .plugin.result_codec import json_value, decoded_plugin_value, question_options, stored_result, restored_result

from .context.graph_reads import model_path, model_read_scope
from .context.task_storage import working_node, working_path
from .context.turn_reads import checkpoint_inputs, request_path, run_nodes, stopped_run
from .context.checkpoint_reads import durable_event_node_count, run_authorization_nodes
from .context.tasks import (
    TaskContexts,
    TOOLS as TASK_CONTEXT_TOOLS,
    STANDALONE_TOOLS as STANDALONE_CONTEXT_TOOLS,
    task_messages,
    task_nodes,
    context_catalog,
    STATE_KEY as TASK_STATE_KEY,
)

import asyncio
import hashlib
import json
import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from .context.serialization import clone_json_value
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from .context import (
    ContextChange,
    ContextError,
    ContextNode,
    ContextStoreRouter,
    NodeNotFoundError,
    TreeNotFoundError,
)
from .context.compaction import (
    COMPACT_BLOCK_PREFIX,
    compact_messages,
    resolve_compaction_trigger_ratio,
    messages_token_estimate,
    replace_compacted_summary,
)
from .context.token_meter import (
    UsageAnchor,
    build_token_meter_sample,
    estimate_tool_definitions_tokens,
    extract_usage_anchor,
    measure_context_tokens,
    project_anchored_tokens,
)
from .context.projection import (
    project_model_messages,
)
from .hook.action_store import HookActionStore
from .hook.actions import combine_decisions
from .hook import (
    CONTEXT_CHANGE,
    PRE_TOOL_USE,
    SESSION_START,
    TURN_START,
    HookEvent,
    HookRegistration,
)
from .observability import log_operation, operation
from .permission import run_has_full_access
from .session_events import SessionEvents
from .restore_decision import RunTerminatedError, select_restore_action
from .plugin import (
    PluginBatchRunner,
    PluginCall,
    PluginCallResult,
    PluginContext,
    PluginFailure,
    PluginRegistry,
    PluginRuntime,
    PluginSetupContext,
    TOOLBOX_PLUGIN_NAME,
    plugin_session_state,
    split_resource_reveal,
    with_plugin_session_state,
    workspace_resource_locations,
)
from .plugin.core_impl import (
    PERMISSION_BATCH_DECIDE_TOOL,
    PERMISSION_DECIDE_TOOL,
    PERMISSION_DECIDE_TOOL_CHOICE,
    PermissionDecision,
    PermissionRequirement,
    PermissionReviewPlugin,
)
from .plugin.scopes import ApplicationPluginScope, application_plugin_scope
from .localization import localized, normalize_language, system_language


logger = logging.getLogger(__name__)
_DEFAULT_INITIAL_ROOT = object()
_AGENT_LIFECYCLE_STATE_ID = "agent.lifecycle"
_MODEL_RESPONSE_INVALID_RETRY_LIMIT = 3
_MODEL_RESPONSE_RETRY_STATE_KEY = "_model_response_retry"
_MODEL_TOOL_CALL_CORRECTION_TYPE = "cyrene.tool_call_correction"


def _initial_root_value(store, tree, projection):
    root = working_node(store, tree.id, tree.root_id, readonly=True)
    if projection is not None and root.value.get("context_projection") != projection:
        store.update_node(tree.id, tree.root_id, dict(root.value, context_projection=clone_json_value(projection)))
        root = working_node(store, tree.id, tree.root_id, readonly=True)
    value = root.value
    return clone_json_value({k: v for k, v in value.items() if k != TASK_STATE_KEY} if isinstance(value, dict) else value)


def _l(en: str, zh: str, **values: Any) -> str:
    return localized(en, zh, **values)


def _tool_call_correction_payload(
    details: Mapping[str, Any],
    attempt: int = 1,
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a content-free recovery instruction for malformed tool calls."""

    tool_calls: list[dict[str, Any]] = []
    diagnostics = details.get("stream_diagnostics")
    raw_calls = (
        diagnostics.get("tool_calls")
        if isinstance(diagnostics, Mapping)
        else None
    )
    for raw_call in raw_calls if isinstance(raw_calls, list) else ():
        if not isinstance(raw_call, Mapping):
            continue
        call: dict[str, Any] = {}
        index = raw_call.get("index")
        if isinstance(index, (str, int)):
            call["index"] = index
        name = str(raw_call.get("name") or "").strip()
        if name and len(name) <= 128 and all(
            character.isalnum() or character in "_.:-"
            for character in name
        ):
            call["name"] = name
        if raw_call.get("name_validation") == "invalid_format":
            call["name_validation"] = "invalid_format"
        validation = str(raw_call.get("arguments_validation") or "").strip()
        if validation in {"invalid_json", "not_object", "valid_object"}:
            call["arguments_validation"] = validation
        arguments_length = raw_call.get("arguments_length")
        if (
            isinstance(arguments_length, int)
            and not isinstance(arguments_length, bool)
            and 0 <= arguments_length <= 10_000_000
        ):
            call["arguments_length"] = arguments_length
        if call:
            tool_calls.append(call)
        if len(tool_calls) >= 32:
            break

    previous_attempt: dict[str, Any] = {
        "status": "rejected",
        "error_code": str(details.get("code") or "model_response_invalid"),
        "retry_scope": "different_arguments",
        "tool_calls_executed": False,
    }
    if tool_calls:
        previous_attempt["tool_calls"] = tool_calls
    instructions = [
        "Regenerate every required tool call with complete JSON object arguments.",
        "Match the available tool schema exactly.",
        "Keep every string argument within its schema length limit.",
        "Do not assume that any tool call from the rejected attempt ran.",
        "Preserve successful earlier tool results and file chunks; do not repeat completed writes.",
        "Return corrected tool calls instead of merely explaining the error.",
    ]
    if any(call.get("name_validation") == "invalid_format" for call in tool_calls):
        instructions.extend([
            "A tool name in the rejected batch contained an invalid protocol format.",
            "Use exact tool names from the current tool definitions; never include XML tags, protocol markup or whitespace in tool names.",
            "Regenerate the entire required tool-call batch; none of its calls were executed.",
        ])
    action: dict[str, Any] = {
        "action": "regenerate_tool_calls", "instructions": instructions,
    }
    if details.get("code") == "model_output_truncated":
        action["action"] = "reduce_output"
        instructions.extend([
            "The previous response exhausted its output budget. Produce a smaller complete response.",
            "For Write, emit only one complete chunk in this turn. Append subsequent chunks in separate turns; use overwrite only for the first chunk of a new file.",
        ])
        lengths = [call["arguments_length"] for call in tool_calls
                   if call.get("name") == "Write" and call.get("arguments_length", 0) > 0]
        previous_action = (previous or {}).get("required_action", {})
        previous_target = previous_action.get("target_content_chars") if isinstance(previous_action, Mapping) else None
        targets = [max(1, length // 2) for length in lengths]
        if isinstance(previous_target, int) and previous_target > 0:
            targets.append(max(1, previous_target // 2))
        if targets:
            target = min(targets)
            action["target_content_chars"] = target
            instructions.append(f"Aim for at most {target} content characters in this recovery chunk; this is a recovery target, not a tool schema limit.")
        else:
            instructions.append(f"Recovery attempt {attempt}: reduce output to at most 1/{2 ** attempt} of the attempted response and defer remaining work to later turns.")
    return {
        "type": _MODEL_TOOL_CALL_CORRECTION_TYPE,
        "version": 1,
        "previous_attempt": previous_attempt,
        "required_action": action,
    }



def _model_failure_projection(
    raw_details: Mapping[str, Any] | None,
) -> tuple[str, dict[str, Any]]:
    details = dict(raw_details or {})
    message = _l(
        str(details.get("message_en") or "The model call failed."),
        str(details.get("message_zh") or "模型调用失败。"),
    )
    metadata: dict[str, Any] = {
        "failure_kind": str(details.get("code") or "model_call_failed"),
        "detail_key": str(
            details.get("detail_key") or "workbenchChat.error.modelCallFailed"
        ),
        "detail_params": dict(details.get("detail_params") or {}),
        "retryable": bool(details.get("retryable", True)),
    }
    if metadata["failure_kind"] == "model_rate_limited" and details.get("retry_at") is not None:
        metadata["retry_at"] = details["retry_at"]
    retry_scope = str(details.get("retry_scope") or "").strip()
    if retry_scope:
        metadata["retry_scope"] = retry_scope
    status_code = int(details.get("status_code") or 0)
    if status_code:
        metadata["status_code"] = status_code
    return message, metadata

AgentEventType = Literal[
    "session.state",
    "input.accepted",
    "input.answered",
    "guidance.applied",
    "assistant.tool_calls",
    "assistant.pre_tool_reply",
    "hook.message",
    "permission.reviewed",
    "tool.completed",
    "tools.completed",
    "assistant.completed",
    "assistant.stream.started",
    "assistant.stream.delta",
    "assistant.stream.done",
    "assistant.stream.cancelled",
    "assistant.reasoning.started",
    "assistant.reasoning.delta",
    "assistant.reasoning.done",
    "run.failed",
    "run.cancelled",
]


@dataclass(frozen=True, slots=True)
class AgentSessionEvent:
    """One serializable observation emitted by :class:`AgentSession`."""

    sequence: int
    type: AgentEventType
    tree_id: str
    run_id: str
    time: datetime
    node_id: str | None = None
    data: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "type": self.type,
            "tree_id": self.tree_id,
            "run_id": self.run_id,
            "node_id": self.node_id,
            "time": self.time.isoformat(),
            "data": clone_json_value(dict(self.data)),
        }


AgentEventListener = Callable[[AgentSessionEvent], None]






@dataclass(frozen=True, slots=True)
class _PreparedModelInput:
    """One internally consistent projection used by a model transition."""

    trigger_id: str
    registry_sync_token: tuple[int, int, int, int]
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    message_tokens: int
    tool_tokens: int
    compaction_tokens: int
    routing_tokens: int
    services: dict[str, Any]
    tool_results_shrunk: bool = False
    surface_tokens: int = 0
    token_baseline: str = "estimated"
    anchor: UsageAnchor | None = None


class AgentSession:
    """One tree whose passive trigger nodes advance the Agent state machine."""

    _stored_context_mounts = staticmethod(stored_context_mounts)
    _unique_context_mounts = staticmethod(unique_context_mounts)
    _contribution_mounts = staticmethod(contribution_mounts)
    _json_value = staticmethod(json_value)
    _decoded_plugin_value = staticmethod(decoded_plugin_value)
    _question_options = staticmethod(question_options)
    _stored_result = staticmethod(stored_result)
    _restored_result = staticmethod(restored_result)

    def __init__(
        self,
        data_directory: str | Path,
        workspace: str | Path,
        plugin_directory: str | Path,
        *,
        model_plugin: str = "MiniMax",
        max_model_calls: int | None = None,
        tree_id: str = "agent-session",
        registry: PluginRegistry | None = None,
        host_context: Mapping[str, Any] | None = None,
        plugin_context_data: Mapping[str, Any] | None = None,
        plugin_services: Mapping[str, Any] | None = None,
        application_scope: ApplicationPluginScope | None = None,
        inherit_application_scope: bool = True,
        initial_root_value: Any = _DEFAULT_INITIAL_ROOT,
        agent_id: str = "main",
        parent_agent_id: str = "",
        extra_direct_tool_names: Sequence[str] = (),
        load_plugins: bool = True,
        permission_user_request: str | None = None,
        event_listener: AgentEventListener | None = None,
        resume_on_restore: bool = True,
        store: ContextStoreRouter | None = None,
    ) -> None:
        self.data_directory = Path(data_directory).expanduser().resolve()
        self.plugin_directory = Path(plugin_directory).expanduser().resolve()
        self.workspace = Path(workspace).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.agent_id = str(agent_id or "main").strip() or "main"
        self.parent_agent_id = str(parent_agent_id or "").strip()
        self._extra_direct_tool_names = tuple(
            dict.fromkeys(
                str(name or "").strip()
                for name in extra_direct_tool_names
                if str(name or "").strip()
            )
        )
        context_values = {
            **dict(host_context or {}),
            **dict(plugin_context_data or {}),
        }
        run_context = context_values.get("run_context")
        self._read_only = bool(
            context_values.get("read_only") is True
            or (
                isinstance(run_context, Mapping)
                and run_context.get("read_only") is True
            )
        )
        self._permission_user_request = (
            None
            if permission_user_request is None
            else str(permission_user_request)
        )
        self.registry = registry or PluginRegistry()
        failures = (
            self.registry.load_directory(self.plugin_directory)
            if load_plugins
            else ()
        )
        if failures:
            logger.warning(
                "Some optional Plugin contributions failed to load: %s",
                "; ".join(
                    f"{failure.path.name}: {failure.error}" for failure in failures
                ),
            )
        self._initial_plugin_load_failures = failures
        self._model_tools: tuple[dict[str, Any], ...] = ()
        self._tool_defs_cache: tuple[Any, tuple[dict[str, Any], ...], int] | None = None
        self._last_messages_meta = threading.local()
        model = self.registry.resolve(model_plugin)
        if model.kind != "model":
            raise ValueError(f"Plugin is not a model component: {model_plugin}")
        self.model_plugin = model_plugin
        self.runtime = PluginRuntime(self.registry)
        self.batch = PluginBatchRunner(self.runtime)
        self._plugin_context_data = context_values
        self._plugin_service_values = dict(plugin_services or {})
        self._application_scope = application_scope or (application_plugin_scope() if inherit_application_scope else None)
        if "model" not in self._plugin_service_values:
            from .plugin.model import RuntimeModelGateway

            self._plugin_service_values["model"] = RuntimeModelGateway(
                self.runtime,
                self.model_plugin,
            )
        self._session_start_build_lock = threading.Lock()
        self._plugins = SessionPlugins(
            registry=self.registry, plugin_directory=self.plugin_directory,
            services=self._plugin_service_values, application_scope=self._application_scope,
            failures=failures, setup_context=self._session_setup_context,
            get_hooks=lambda: self.hooks, tree_id=lambda: self.tree.id,
            is_closed=lambda: self._transitions.closed,
            worker_alive=lambda: self._transitions.thread.is_alive(),
        )
        self.store = store if store is not None else ContextStoreRouter(self.data_directory / "context")
        if store is not None:
            fast_state(self)["borrowed_store"] = True
        self._tree_id_hint = str(tree_id or "agent-session")
        self._state_lock = threading.RLock()
        self._context_event_deferral = threading.local()
        self._status = "idle"
        self._detail = _l("Ready", "就绪")
        self._leaf_id = "root"
        self._current_user_request = ""
        self._current_run_id = ""
        self._run_permission_user_request = ""
        self._permission_grants = PermissionGrants(self._state_lock)
        self._explicit_delegation_quotes: set[str] = set()
        self._explicit_delegation_batches: dict[str, tuple[tuple[str, ...], int]] = {}
        if "permission" in self._plugin_service_values:
            raise ValueError("Plugin service name is reserved: permission")
        self._plugin_service_values["permission"] = self
        self._cancelled_run_ids: set[str] = set()
        self._failed_run_ids: set[str] = set()
        self._checked_stopped_runs: set[str] = set()
        self._model_calls = 0
        self._max_model_calls = (
            None if max_model_calls is None else max(1, int(max_model_calls))
        )
        self._streamed_transition_keys: set[str] = set()
        self._stream_source_ids: dict[str, str] = {}
        self._stream_attempts: dict[str, int] = {}
        self._run_read_scope: Any = None
        self._transitions = TransitionDriver(tree_id, TransitionCallbacks(
            key=self._transition_key, run_id=self._node_run_id,
            cancelled=self._is_run_terminated, coroutine=self._transition_coroutine,
            failure=self._transition_failure, idle=self._transitions_idle,
            snapshot=lambda: {"status": self._status, "leaf_id": self._leaf_id},
        ))

        permission = PermissionReviewPlugin(
            self._permission_model,
            user_request=lambda _event: self.permission_user_request,
            conversation_context=self._permission_conversation_context,
            policy=self._permission_requirement,
            on_review=self._record_permission_review,
        )
        self._permission_review_plugin = permission
        normalized_tree_id = self._tree_id_hint
        try:
            self.tree = self.store.get_tree(normalized_tree_id)
        except TreeNotFoundError:
            root_value = (
                {
                    "role": "system",
                    "content": "",
                }
                if initial_root_value is _DEFAULT_INITIAL_ROOT
                else clone_json_value(initial_root_value)
            )
            self.tree = self.store.create_tree(
                root_value,
                tree_id=normalized_tree_id,
                root_id=self._leaf_id,
                initial_hooks=(
                    HookRegistration(
                        event=CONTEXT_CHANGE,
                        plugin_id="cyrene.core.session.context_mount",
                        plugin=self._context_mount_changed,
                        hook_id="agent-session-context-mount",
                    ),
                    HookRegistration(
                        event=CONTEXT_CHANGE,
                        plugin_id="cyrene.core.session.transition",
                        plugin=self._context_changed,
                        hook_id="agent-session-transition",
                    ),
                    permission.registration(),
                ),
            )
        self._events = SessionEvents(
            self.tree.id, self.events, AgentSessionEvent, logger, event_listener,
        )
        self._transitions.tree_id = self.tree.id
        self._initial_root_value = _initial_root_value(self.store, self.tree, context_values.get("context_projection"))
        self._leaf_id = self.tree.root_id
        self.task_contexts = TaskContexts(self)
        self.task_contexts.initialize()
        self._plugin_service_values["task_contexts"] = self.task_contexts
        self.hook_actions = HookActionStore(
            self.store.tree_database_path(self.tree.id), router=self.store, tree_id=self.tree.id,
        )
        self.hooks = self.store.hooks_for(self.tree.id)
        existing_hooks = {hook.id for hook in self.hooks.list()}
        for registration in (
            HookRegistration(
                event=CONTEXT_CHANGE,
                plugin_id="cyrene.core.session.context_mount",
                plugin=self._context_mount_changed,
                hook_id="agent-session-context-mount",
            ),
            HookRegistration(
                event=CONTEXT_CHANGE,
                plugin_id="cyrene.core.session.transition",
                plugin=self._context_changed,
                hook_id="agent-session-transition",
            ),
            permission.registration(),
        ):
            if registration.hook_id in existing_hooks:
                self.hooks.bind_plugin(
                    registration.plugin_id,
                    registration.plugin,
                    replace=True,
                )
            else:
                self.hooks.register(
                    registration.event,
                    registration.plugin,
                    plugin_id=registration.plugin_id,
                    hook_id=registration.hook_id,
                    root_only=registration.root_only,
                    matcher=registration.matcher,
                    failure_policy=registration.failure_policy,
                    config=registration.config,
                    enabled=registration.enabled,
                )
        self._attach_plugin_packs()
        self.hooks.set_before_dispatch(self.reconcile_plugins)
        self._events.initialize_sequence(durable_event_node_count(self.store, self.tree.id))
        self._unsubscribe_context_events = self.store.subscribe(
            self._context_output_changed,
            tree_id=self.tree.id,
        )
        with model_read_scope(self.store, self.tree.id):
            self.task_contexts.recover_compaction()
            if resume_on_restore:
                self._restore()
            else:
                self._restore(resume=False)
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "cyrene.core.session",
                "initialize",
                phase="completed",
                tree_id=self.tree.id,
                root_id=self.tree.root_id,
                workspace=self.workspace,
                model_plugin=self.model_plugin,
                max_model_calls=self._max_model_calls,
                plugin_directory=self.plugin_directory,
                plugin_count=len(self.registry.list_plugins()),
                restored_status=self._status,
                restored_leaf_id=self._leaf_id,
                restored_run_id=self._current_run_id,
            )
        self._transitions.thread.start()
        if self._plugins.owns_driver:
            self._plugins.driver.attach()

    @property
    def current_user_request(self) -> str:
        with self._state_lock:
            return self._current_user_request

    @property
    def current_run_id(self) -> str:
        with self._state_lock:
            return self._current_run_id

    @property
    def is_idle(self) -> bool:
        with self._state_lock:
            return self._status == "idle"

    @property
    def is_awaiting_user(self) -> bool:
        with self._state_lock:
            return self._status == "awaiting_user"

    @property
    def max_model_calls(self) -> int | None:
        return self._max_model_calls

    @property
    def permission_user_request(self) -> str:
        if self._permission_user_request is not None:
            return self._permission_user_request
        with self._state_lock:
            return self._run_permission_user_request or self._current_user_request

    _permission_fingerprint = staticmethod(PermissionGrants.fingerprint)

    def _consume_permission_grant(
        self, fingerprint: str, session_fingerprint: str = "",
    ) -> bool:
        return self._permission_grants.consume(fingerprint, session_fingerprint)

    def _permission_requirement(self, event: HookEvent) -> PermissionRequirement:
        """Apply the 0.7.13 boundary/mode rules inside the review Plugin."""

        payload = event.payload if isinstance(event.payload, Mapping) else {}
        raw_request = payload.get("permission")
        if not isinstance(raw_request, Mapping):
            return PermissionRequirement(
                "allow",
                "The Plugin reported no permission boundary.",
            )
        request = dict(raw_request)
        tool = payload.get("tool") if isinstance(payload, Mapping) else None
        tool = tool if isinstance(tool, Mapping) else {}
        tool_name = str(tool.get("name") or "")
        arguments = tool.get("arguments")
        arguments = arguments if isinstance(arguments, Mapping) else {}
        session_fingerprint = PermissionGrants.session_fingerprint(tool_name, request)
        if self._permission_grants.has_session_grant(session_fingerprint):
            return PermissionRequirement(
                "allow",
                "A user-approved session grant covers this operation.",
            )
        fingerprint = self._permission_fingerprint(tool_name, arguments, request)
        if self._consume_permission_grant(fingerprint):
            return PermissionRequirement(
                "allow",
                "A user-approved permission grant covers this operation.",
            )

        run_context = self._plugin_context_data.get("run_context")
        run_context = run_context if isinstance(run_context, Mapping) else {}
        context_agent_id = str(run_context.get("agent_id") or "").strip()
        agent_id = (
            str(self.agent_id or "main")
            if self.agent_id != "main"
            else context_agent_id or "main"
        )
        operation = str(request.get("operation") or "受限操作")
        if agent_id != "main":
            return PermissionRequirement(
                "deny",
                f"Subagent 无权申请权限提升：{operation}。"
                "请仅在工作区内使用 Read/Edit/Write/Glob/Grep，避免在 Bash 中使用命令替换（$() 或反引号）或写删操作；"
                "如需提权或访问工作区外路径，请直接汇报给主 Agent 处理，勿重复尝试。",
            )
        if bool(run_context.get("system_initiated")) or agent_id == "scheduler":
            return PermissionRequirement(
                "deny",
                f"系统发起的后台轮次不能申请用户权限：{operation}",
            )

        mode = str(run_context.get("permission_mode") or "default").strip().lower()
        kind = str(request.get("kind") or "scope_elevation")
        always_human_kinds = {
            "external_upload_confirmation",
            "self_configuration_confirmation",
            "host_lifecycle_confirmation",
        }
        if "requires_human" in request:
            requires_human = (
                bool(request.get("requires_human")) or kind in always_human_kinds
            )
        else:
            requires_human = (
                kind in always_human_kinds or kind == "destructive_confirmation"
            )
        always_review = bool(request.get("always_review")) or kind == "extension_change"
        if bool(run_context.get("bounded_remote_authorization")) and not requires_human:
            return PermissionRequirement(
                "allow",
                "A bounded remote authorization covers this exact invocation.",
            )
        global_full_path_access = False
        if kind in {"read_elevation", "write_permission_request"}:
            try:
                from cyrene.platform.settings_store import get_write_permission_mode

                global_full_path_access = get_write_permission_mode() == "full_access"
            except Exception:
                global_full_path_access = False
        if (
            self._plugin_context_data.get("assistant_owner_session_id")
            and kind == "destructive_confirmation"
        ):
            return PermissionRequirement(
                "deny",
                "Task permission request denied by default. Do not ask the user for approval "
                "or retry the same action through another tool. Continue using permitted alternatives; "
                "skip optional cleanup and preserve existing files. Only if the requested result "
                "cannot be completed within current permissions, report the blocked action, denial "
                "reason, alternatives tried and remaining work to the parent assistant. "
                f"Blocked operation: {operation}. Reason: {request.get('reason', '')}",
            )
        if run_has_full_access(run_context):
            return PermissionRequirement("allow", "Full-access mode authorizes this operation.")
        if global_full_path_access:
            return PermissionRequirement(
                "allow",
                "The configured full-path-access mode covers this file boundary.",
            )
        if (mode == "auto" or always_review) and not requires_human:
            return PermissionRequirement("review")

        if self._plugin_context_data.get("assistant_owner_session_id"):
            return PermissionRequirement(
                "deny",
                "Task permission request denied by default. Do not ask the user for approval "
                "or retry the same action through another tool. Continue using permitted alternatives; "
                "skip optional cleanup and preserve existing files. Only if the requested result "
                "cannot be completed within current permissions, report the blocked action, denial "
                "reason, alternatives tried and remaining work to the parent assistant. "
                f"Blocked operation: {operation}. Reason: {request.get('reason', '')}",
            )

        question = permission_question(
            request, tool_name=tool_name, operation=operation, kind=kind,
            requires_human=requires_human, fingerprint=fingerprint,
            session_fingerprint=session_fingerprint,
            round_id=str(run_context.get("round_id") or self._current_run_id),
            client_request_id=str(run_context.get("client_request_id") or ""),
        )
        return PermissionRequirement(
            "confirm",
            "This boundary requires an exact user decision.",
            question,
        )

    def request_permission(
        self,
        *,
        tool_name: str,
        arguments: Mapping[str, Any],
        request: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Resolve a dynamic Plugin boundary discovered inside its handler."""

        requirement = self._permission_requirement(HookEvent(
            PRE_TOOL_USE,
            self.tree.id,
            datetime.now(timezone.utc),
            payload={
                "tool": {
                    "name": str(tool_name or ""),
                    "arguments": dict(arguments),
                },
                "permission": dict(request),
            },
        ))
        if requirement.action == "allow":
            return None
        if requirement.action == "confirm":
            return dict(requirement.question or {})
        if requirement.action == "deny":
            return {
                "status": "denied",
                "error": requirement.rationale or "Permission denied.",
            }
        raise RuntimeError(
            "Dynamic permission requests requiring automatic review must be "
            "awaited through request_dynamic_permission."
        )

    async def request_dynamic_permission(
        self,
        *,
        tool_name: str,
        arguments: Mapping[str, Any],
        request: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Resolve a handler-discovered boundary, including auto review."""

        event = HookEvent(
            PRE_TOOL_USE,
            self.tree.id,
            datetime.now(timezone.utc),
            payload={
                "tool": {
                    "name": str(tool_name or ""),
                    "arguments": dict(arguments),
                },
                "permission": dict(request),
            },
        )
        output = (await self._permission_review_plugin.review_batch((event,)))[0]
        decision = str(output.get("decision") or "block").strip().lower()
        if decision == "allow":
            return None
        if decision == "ask":
            question = output.get("question")
            return dict(question) if isinstance(question, Mapping) else {
                "status": "denied",
                "error": "Permission confirmation payload was invalid.",
            }
        return {
            "status": "denied",
            "error": str(output.get("reason") or "Permission denied."),
        }

    def explicit_delegation_status(
        self,
        *,
        quote_identity: str,
        batch_id: str,
        operation_keys: Sequence[str],
        current_operation_key: str,
    ) -> str:
        """Return whether an exact 0.7.13-style delegation batch can advance."""

        keys = tuple(str(item or "").strip() for item in operation_keys)
        quote_key = str(quote_identity or "").strip()
        normalized_batch_id = str(batch_id or "").strip()
        current_key = str(current_operation_key or "").strip()
        if not quote_key or not normalized_batch_id or not keys or any(not key for key in keys):
            return "invalid"
        with self._state_lock:
            record = self._explicit_delegation_batches.get(normalized_batch_id)
            if record is None:
                if quote_key in self._explicit_delegation_quotes or current_key != keys[0]:
                    return "invalid"
                return "missing"
            recorded_keys, next_index = record
            if recorded_keys != keys or next_index >= len(keys):
                return "invalid"
            return "ready" if keys[next_index] == current_key else "invalid"

    def consume_explicit_delegation(
        self,
        *,
        quote_identity: str,
        batch_id: str,
        operation_keys: Sequence[str],
        current_operation_key: str,
        approve_new: bool = False,
    ) -> int:
        """Mint or consume one ordered, argument-bound delegation position."""

        keys = tuple(str(item or "").strip() for item in operation_keys)
        quote_key = str(quote_identity or "").strip()
        normalized_batch_id = str(batch_id or "").strip()
        current_key = str(current_operation_key or "").strip()
        if not quote_key or not normalized_batch_id or not keys or any(not key for key in keys):
            return 0
        with self._state_lock:
            record = self._explicit_delegation_batches.get(normalized_batch_id)
            if record is None:
                if (
                    not approve_new
                    or quote_key in self._explicit_delegation_quotes
                    or current_key != keys[0]
                ):
                    return 0
                self._explicit_delegation_quotes.add(quote_key)
                record = (keys, 0)
            recorded_keys, next_index = record
            if (
                recorded_keys != keys
                or next_index >= len(keys)
                or recorded_keys[next_index] != current_key
            ):
                return 0
            position = next_index + 1
            self._explicit_delegation_batches[normalized_batch_id] = (
                recorded_keys,
                position,
            )
            return position

    @property
    def initial_root_value(self) -> Any:
        return clone_json_value(self._initial_root_value)

    @property
    def session_driver(self) -> Any:
        """Return the optional generic coordinator contributed by a Plugin pack."""

        return self._plugins.driver

    @property
    def plugin_context_data(self) -> dict[str, Any]:
        """Return the host data included in every Plugin invocation."""

        return dict(self._plugin_context_data)

    @property
    def plugin_services(self) -> dict[str, Any]:
        """Return host-owned services inherited by child Agent sessions."""

        return {
            name: service
            for name, service in self._plugin_service_values.items()
            if name != "permission"
        }

    def application_plugin_services(self) -> dict[str, Any]:
        """Return reconciled services after enforcing required session packs."""

        return self._plugin_services()

    @property
    def application_scope(self) -> ApplicationPluginScope | None:
        """Return the explicit process scope shared with child sessions."""

        return self._application_scope

    async def build_session_context(
        self,
        details: Mapping[str, Any] | None = None,
    ) -> str:
        """Return the conversation's stable, cached SessionStart context."""

        mounts = await self.build_session_mounts(details)
        return "\n\n".join(str(mount["content"]) for mount in mounts)

    def _graph_mount_overrides(self, mounts, lifecycle, *, root=None):
        if root is None:
            root = working_node(self.store, self.tree.id, self.tree.root_id, readonly=True)
        overrides = root.value.get("context_graph_overrides", {})
        result = [dict(m) for m in mounts]
        by_kind = {m.get("kind"): m for m in result}
        for kind, override in overrides.items():
            if override.get("lifecycle", "session") != lifecycle:
                continue
            mount = by_kind.get(kind)
            if mount is None:
                mount = {"kind": kind, "lifecycle": lifecycle}
                result.append(mount)
            mount.update(content=str(override.get("content", "")), source="context_graph_override")
        return tuple(result)

    async def build_session_mounts(
        self,
        details: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, str], ...]:
        """Build SessionStart once and durably reuse its byte-stable mounts."""

        self.reconcile_plugins()
        self._ensure_required_session_packs()
        if not self._session_start_build_lock.acquire(blocking=False):
            await asyncio.to_thread(self._session_start_build_lock.acquire)
        try:
            fingerprint = await self._session_start_fingerprint(details)
            root = working_node(self.store, self.tree.id, self.tree.root_id, readonly=True)
            cached = self._cached_session_start_mounts(root, fingerprint)
            if cached is not None:
                return self._graph_mount_overrides(cached, "session", root=root)
            contributions = await self.hooks.session_start_mounts(dict(details or {}))
            mounts = self._contribution_mounts(
                contributions,
                system_kind="system_prompt",
                ordinary_kind="plugin_session",
                system_source="SessionStart",
                ordinary_source="SessionStart",
                lifecycle="session",
            )
            with self._linearized_context_commit():
                root = working_node(self.store, self.tree.id, self.tree.root_id)
                state = {
                    "session_start_complete": True,
                    "fingerprint": fingerprint,
                    "session_start_mounts": mounts,
                }
                root_value = with_plugin_session_state(
                    root.value,
                    _AGENT_LIFECYCLE_STATE_ID,
                    state,
                )
                root = self.store.update_node(self.tree.id, root.id, root_value, _working=True)
            return self._graph_mount_overrides(mounts, "session", root=root)
        finally:
            self._session_start_build_lock.release()

    async def build_turn_mounts(
        self,
        details: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, str], ...]:
        """Build the dynamic context suffix for one user turn."""

        self.reconcile_plugins()
        self._ensure_required_session_packs()
        contributions = await self.hooks.turn_start_mounts(dict(details or {}))
        return self._graph_mount_overrides(self._contribution_mounts(
            contributions,
            system_kind="turn_system_prompt",
            ordinary_kind="turn_context",
            system_source="TurnStart",
            ordinary_source="TurnStart",
            lifecycle="turn",
        ), "turn")

    async def build_model_context(
        self,
        details: Mapping[str, Any] | None = None,
    ) -> str:
        """Return stable SessionStart followed by this call's TurnStart suffix."""

        mounts = await self.build_model_mounts(details)
        return "\n\n".join(
            mount["content"] for mount in mounts if mount["content"]
        )

    async def build_model_mounts(
        self,
        details: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, str], ...]:
        """Return stable mounts first and dynamic mounts second."""

        stable = await self.build_session_mounts(details)
        dynamic = await self.build_turn_mounts(details)
        return tuple(self._unique_context_mounts([*stable, *dynamic]))

    def _cached_session_start_mounts(
        self,
        root: ContextNode,
        fingerprint: str | None = None,
    ) -> list[dict[str, str]] | None:
        state = plugin_session_state(root.value, _AGENT_LIFECYCLE_STATE_ID)
        if state.get("session_start_complete") is not True:
            return None
        if fingerprint is not None and str(state.get("fingerprint") or "") != fingerprint:
            return None
        return self._stored_context_mounts(state.get("session_start_mounts"))

    async def _session_start_fingerprint(
        self,
        details: Mapping[str, Any] | None = None,
    ) -> str:
        """Hash only explicit inputs that can alter the stable prompt prefix."""

        hooks = self.hooks.list(SESSION_START)
        hook_ids = {hook.id for hook in hooks}
        pack_versions = []
        for pack_id, attachment in sorted(self._plugins.attachments.items()):
            if not hook_ids.intersection(attachment.hooks):
                continue
            pack_versions.append({
                "id": pack_id,
                "source": attachment.source,
                "setup": attachment.setup_fingerprint,
                "version": attachment.pack.metadata.get("version"),
            })

        hook_dependencies = await self.hooks.session_start_fingerprints(details)

        payload = {
            "schema": 1,
            "hooks": [
                {
                    "id": hook.id,
                    "plugin_id": hook.plugin_id,
                    "root_only": hook.root_only,
                    "matcher": hook.matcher,
                    "failure_policy": hook.failure_policy,
                    "config": dict(hook.config),
                    "enabled": hook.enabled,
                }
                for hook in hooks
            ],
            "packs": pack_versions,
            "hook_dependencies": hook_dependencies,
        }
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _plugin_data(self, *, run_id: str = "", **details: Any) -> dict[str, Any]:
        data = dict(self._plugin_context_data)
        raw_run_context = data.get("run_context")
        inherited_language = (
            raw_run_context.get("language")
            if isinstance(raw_run_context, Mapping)
            else ""
        )
        data["language"] = (
            normalize_language(data.get("language") or inherited_language)
            or system_language()
        )
        caller = "main_agent"
        if self.agent_id != "main":
            caller = f"subagent_{self.agent_id}"
            data["agent_id"] = self.agent_id
            data["parent_agent_id"] = self.parent_agent_id
            data["caller"] = caller
        if run_id:
            data["run_id"] = run_id
        data["permission_user_request"] = self.permission_user_request
        if isinstance(raw_run_context, Mapping):
            run_context = dict(raw_run_context)
            run_context["agent_id"] = self.agent_id
            run_context["caller"] = caller
            if run_id:
                run_context["round_id"] = run_id
            run_context["language"] = data["language"]
            run_context["permission_user_request"] = self.permission_user_request
            data["run_context"] = run_context
        data.update(details)
        return data

    def _has_context_provider(self) -> bool:
        return bool(
            self.hooks.list(SESSION_START)
            or self.hooks.list(TURN_START)
            or self._cached_session_start_mounts(working_node(self.store, self.tree.id, self.tree.root_id, readonly=True)) is not None
        )

    def _model_stream_sink(
        self,
        *,
        run_id: str,
        trigger_id: str,
        transition_key: str,
    ) -> Callable[[Mapping[str, Any]], Any]:
        """Translate Provider chunks with an identity shared by the final node."""

        stream_attempt = self._stream_attempts.get(transition_key, 0)
        self._stream_attempts[transition_key] = stream_attempt + 1
        stream_id = self._stable_id("assistant", transition_key)
        if stream_attempt:
            stream_id += f":attempt:{stream_attempt}"
        self._stream_source_ids[transition_key] = stream_id

        event_types = {
            "reply_start": "assistant.stream.started",
            "reply_delta": "assistant.stream.delta",
            "reply_done": "assistant.stream.done",
            "stream_cancelled": "assistant.stream.cancelled",
            "reasoning_start": "assistant.reasoning.started",
            "reasoning_delta": "assistant.reasoning.delta",
            "reasoning_done": "assistant.reasoning.done",
        }

        marked_streamed = False
        reply_chunks: list[str] = []

        async def publish(event: Mapping[str, Any]) -> None:
            nonlocal marked_streamed
            source_type = str(event.get("type") or "")
            event_type = event_types.get(source_type)
            if event_type is None or self._is_cancelled(run_id):
                return
            if not marked_streamed and source_type.startswith("reply_"):
                marked_streamed = True
                with self._state_lock:
                    self._streamed_transition_keys.add(transition_key)
            if source_type == "reply_delta":
                delta_text = str(event.get("delta") or "")
                if delta_text:
                    reply_chunks.append(delta_text)
            payload = {
                key: clone_json_value(value)
                for key, value in event.items()
                if key != "type"
            }
            payload["sourceId"] = stream_id
            self._emit_event(
                event_type,
                run_id=run_id,
                node_id=trigger_id,
                data=payload,
                _owned_data=True,
            )

        publish.buffered_reply = lambda: "".join(reply_chunks)
        publish.stream_source_id = stream_id
        return publish

    def _attach_plugin_packs(self) -> None:
        """Attach the initially available session contributions."""

        self.reconcile_plugins(force=True)

    def _session_setup_context(self, tracker):
        self._plugin_service_values["agent_session"] = self
        return PluginSetupContext(
            data_directory=self.data_directory, plugin_directory=self.plugin_directory,
            workspace=self.workspace, tree=self.store, tree_id=self.tree.id,
            root_id=self.tree.root_id, hooks=tracker, data=self._plugin_data(),
            services=self._plugin_service_values, agent_id=self.agent_id,
            parent_agent_id=self.parent_agent_id,
        )

    def reconcile_plugins(self, *, force: bool = False) -> None:
        self._plugins.reconcile_plugins(force=force)

    def _ensure_required_session_packs(self) -> None:
        self._plugins._ensure_required_session_packs()

    def record_hook_actions(self, event, hook_id, effects):
        if not effects:
            return
        payload = event.payload if isinstance(event.payload, Mapping) else {}
        run_id = str(payload.get("run_id") or self.current_run_id)
        stamp = event.time.isoformat()
        occurrence = payload.get("event_id") or payload.get("hook_invocation_id") or stamp
        identity = json.dumps([event.name, event.node_id, occurrence, hook_id, payload.get("tool")], sort_keys=True)
        entries = [(self._stable_id("hook", f"{identity}:{i}"), target, body, run_id, stamp)
                   for i, (target, body) in enumerate(effects)]
        fresh = self.hook_actions.record(entries)
        save = self._plugin_service_values.get("save_hook_message")
        if save:
            for key, target, body, run, timestamp in entries:
                if target == "message":
                    save(self.tree.id, key, run, timestamp, body)
        for key, target, body, run, _ in fresh:
            if target == "message":
                self._emit_event("hook.message", run_id=run, node_id=key, time=event.time, data=body)

    def review_hook_question(self, event, tool, result):
        arguments = result.get("arguments", tool.get("arguments", {}))
        question = result["question"]
        identity = json.dumps([self.current_run_id, tool.get("name"), arguments, question], sort_keys=True)
        key = self._stable_id("hook_ask", identity)
        if self.pending_hook_actions(key, event):
            return {"decision": "modify", "arguments": arguments}
        return {**result, "question": {**question, "hook_resume_key": key,
                                       "requested_tool": tool.get("name"), "requested_arguments": arguments}}

    def pending_hook_actions(self, target, event):
        tool = event.payload.get("tool", {}) if isinstance(event.payload, Mapping) else {}
        occurrence = event.payload.get("hook_invocation_id") if isinstance(event.payload, Mapping) else None
        key = json.dumps([occurrence or event.time.isoformat(), tool], sort_keys=True)
        return self.hook_actions.take(target, key)

    def _plugin_services(self) -> dict[str, Any]:
        self.reconcile_plugins()
        self._ensure_required_session_packs()
        return dict(self._plugin_service_values)

    def subscribe(
        self, listener: AgentEventListener, *, replay: bool = False, after_sequence: int = 0,
    ) -> Callable[[], None]:
        """Subscribe to structured output without coupling the Agent to Workbench."""
        return self._events.subscribe(listener, replay=replay, after_sequence=after_sequence)

    def _emit_event(
        self,
        event_type: AgentEventType,
        *,
        run_id: str = "",
        node_id: str | None = None,
        time: datetime | None = None,
        data: Mapping[str, Any] | None = None,
        _owned_data: bool = False,
    ) -> AgentSessionEvent:
        return self._events.emit(
            event_type,
            run_id=run_id,
            node_id=node_id,
            time=time,
            data=data,
            _owned_data=_owned_data,
        )

    @staticmethod
    def _event_for_node(
        node: ContextNode,
        *,
        sequence: int,
    ) -> AgentSessionEvent | None:
        value = node.value if isinstance(node.value, Mapping) else {}
        role = str(value.get("role") or "")
        event_type: AgentEventType
        if role == "user":
            event_type = (
                "guidance.applied"
                if value.get("runtime_guidance") is True
                else "input.accepted"
            )
        elif role == "tool_results":
            event_type = "tools.completed"
        elif role == "assistant" and value.get("cancelled") is True:
            event_type = "run.cancelled"
        elif role == "assistant" and value.get("error") is True:
            event_type = "run.failed"
        elif role == "assistant" and value.get("tool_calls"):
            event_type = "assistant.tool_calls"
        elif role == "assistant":
            event_type = "assistant.completed"
        else:
            return None
        return AgentSessionEvent(
            sequence=sequence,
            type=event_type,
            tree_id=node.tree_id,
            run_id=str(value.get("run_id") or ""),
            node_id=node.id,
            time=node.created_at,
            data=clone_json_value(dict(value)),
        )

    def events(self, *, after_sequence: int = 0, run_id: str | None = None) -> tuple[AgentSessionEvent, ...]:
        """Rebuild durable output events from the Context Tree.

        Transient ``session.state`` and per-tool progress events are deliberately
        omitted; a reconnect receives the durable node projection plus
        :meth:`snapshot` for the current state.
        """

        events: list[AgentSessionEvent] = []
        nodes = (self.store.get_subtree(self.tree.id, self.tree.root_id) if run_id is None
                 else run_nodes(self.store, self.tree.id, run_id))
        for node in nodes:
            event = self._event_for_node(node, sequence=len(events) + 1)
            if event is not None:
                events.append(event)
            value = node.value if isinstance(node.value, Mapping) else {}
            for receipt in value.get("pre_tool_replies", ()):
                if receipt["content"]:
                    events.append(AgentSessionEvent(
                        sequence=len(events) + 1, type="assistant.pre_tool_reply",
                        tree_id=node.tree_id, run_id=str(value.get("run_id") or ""),
                        node_id=receipt["id"], time=datetime.fromisoformat(receipt["time"]),
                        data={"content": receipt["content"]},
                    ))
            stored_reviews = value.get("permission_reviews")
            reviews = stored_reviews if isinstance(stored_reviews, list) else ()
            for raw_review in reviews:
                if not isinstance(raw_review, Mapping):
                    continue
                review = clone_json_value(dict(raw_review))
                raw_time = str(review.get("created_at") or "")
                try:
                    review_time = datetime.fromisoformat(raw_time)
                except ValueError:
                    review_time = node.updated_at
                if review_time.tzinfo is None:
                    review_time = review_time.replace(tzinfo=timezone.utc)
                events.append(AgentSessionEvent(
                    sequence=len(events) + 1,
                    type="permission.reviewed",
                    tree_id=node.tree_id,
                    run_id=str(value.get("run_id") or ""),
                    node_id=node.id,
                    time=review_time,
                    data=review,
                ))
        notices = self.hook_actions.messages(run_id=run_id)
        if notices:
            for key, run_id, stamp, body in notices:
                events.append(AgentSessionEvent(sequence=0, type="hook.message", tree_id=self.tree.id,
                              run_id=run_id, node_id=key, time=datetime.fromisoformat(stamp), data=body))
            events.sort(key=lambda e: e.time)
            events = [replace(event, sequence=i) for i, event in enumerate(events, 1)]
        result = tuple(event for event in events if event.sequence > int(after_sequence))
        log_operation(
            logger,
            "cyrene.core.session",
            "events",
            phase="completed",
            tree_id=self.tree.id,
            after_sequence=after_sequence,
            count=len(result),
            event_types=[event.type for event in result],
        )
        return result

    def _context_output_changed(self, change: ContextChange) -> None:
        if change.action != "mount":
            return
        pending = getattr(self._context_event_deferral, "changes", None)
        if pending is not None:
            pending.append(change)
            return
        self._publish_context_output(change)

    def _publish_context_output(self, change: ContextChange) -> None:
        try:
            node = working_node(self.store, change.tree_id, change.node_id, readonly=True)
        except Exception:
            return
        value = node.value if isinstance(node.value, Mapping) else {}
        run_id = str(value.get("run_id") or "")
        if (
            run_id
            and value.get("cancelled") is not True
            and self._is_cancelled(run_id)
        ):
            return
        projected = self._event_for_node(node, sequence=0)
        if projected is None:
            return
        self._emit_event(
            projected.type,
            run_id=projected.run_id,
            node_id=node.id,
            time=change.time,
            data=projected.data,
        )

    @contextmanager
    def _linearized_context_commit(self):
        """Serialize a durable run commit with cancellation.

        ContextStore publishes committed mounts synchronously.  Deferring this
        session's node projection until after ``_state_lock`` is released keeps
        output listeners from re-entering cancellation in the middle of a
        commit while retaining ContextStore's normal publication semantics.
        """

        pending = getattr(self._context_event_deferral, "changes", None)
        outermost = pending is None
        if outermost:
            self._context_event_deferral.changes = []
        try:
            with self._state_lock, model_read_scope(self.store, self.tree.id):
                yield
        finally:
            if outermost:
                changes = tuple(self._context_event_deferral.changes)
                del self._context_event_deferral.changes
                for change in changes:
                    self._publish_context_output(change)

    def _set_state_locked(
        self,
        status: str,
        detail: str,
        *,
        leaf_id: str | None = None,
    ) -> tuple[str, str, str, str]:
        self._status = status
        self._detail = detail
        if leaf_id is not None:
            self._leaf_id = leaf_id
            if status in {"idle", "awaiting_user"}:
                self.task_contexts.sync()
        return status, detail, self._current_run_id, self._leaf_id

    def _emit_state_snapshot(self, snapshot: tuple[str, str, str, str]) -> None:
        status, detail, run_id, leaf_id = snapshot
        with self._state_lock:
            if (
                self._status != status
                or self._detail != detail
                or self._current_run_id != run_id
                or self._leaf_id != leaf_id
            ):
                return
        self._emit_event(
            "session.state",
            run_id=run_id,
            node_id=leaf_id,
            data={"status": status, "detail": detail, "leaf_id": leaf_id},
        )

    def _set_state(self, status: str, detail: str, *, leaf_id: str | None = None) -> None:
        with self._state_lock:
            snapshot = self._set_state_locked(status, detail, leaf_id=leaf_id)
        self._emit_state_snapshot(snapshot)

    @staticmethod
    def _stable_id(prefix: str, key: str) -> str:
        digest = hashlib.sha256(str(key).encode("utf-8")).hexdigest()[:32]
        return f"{prefix}_{digest}"

    @staticmethod
    def _transition_key(node: ContextNode) -> str:
        return f"{node.id}:{node.updated_at.isoformat()}"

    def _node_run_id(self, node: ContextNode) -> str:
        value = node.value if isinstance(node.value, Mapping) else {}
        run_id = str(value.get("run_id") or "")
        if run_id:
            return run_id
        try:
            path = self.store.get_path(node.tree_id, node.id)
        except Exception:
            return ""
        for ancestor in reversed(path):
            ancestor_value = ancestor.value if isinstance(ancestor.value, Mapping) else {}
            run_id = str(ancestor_value.get("run_id") or "")
            if run_id:
                return run_id
        return ""

    def _permission_conversation_context(self, event: HookEvent) -> list[dict[str, str]]:
        """Give the reviewer the proposal preceding the latest user reply on this branch."""
        return permission_conversation_context(self.store, event.tree_id, event.node_id)

    def _permission_request_for_run(self, run_id: str) -> str:
        target_run_id = str(run_id or "")
        if not target_run_id:
            return ""
        fallback = ""
        authorizations: list[str] = []
        for node in run_authorization_nodes(self.store, self.tree.id, target_run_id):
            value = node.value if isinstance(node.value, Mapping) else {}
            if (
                value.get("role") not in {"user", "context_reflection"}
                or str(value.get("run_id") or "") != target_run_id
            ):
                continue
            authorization = str(value.get("authorization_request") or "")
            if authorization and authorization not in authorizations:
                authorizations.append(authorization)
            metadata = value.get("metadata")
            metadata = metadata if isinstance(metadata, Mapping) else {}
            if (str(metadata.get("source") or "") != "agent_inbox"
                    and not metadata.get("agent_originated") and not fallback):
                fallback = str(metadata.get("authorization_text") or "") if metadata.get("contains_agent_messages") else str(value.get("content") or "")
        return "\n\n".join(authorizations) or fallback

    def _append_clarification_authorization(
        self,
        run_id: str,
        answer: str,
    ) -> str:
        """Persist original request + user-authored clarification for one run."""

        normalized_answer = str(answer or "").strip()
        current = self._permission_request_for_run(run_id).strip()
        if not normalized_answer:
            return current
        marker = f"用户随后澄清：{normalized_answer}"
        updated = current if marker in current else (
            f"{current}\n\n{marker}" if current else normalized_answer
        )
        nodes = run_authorization_nodes(self.store, self.tree.id, run_id)
        for user_node in nodes:
            value = user_node.value if isinstance(user_node.value, Mapping) else {}
            if (
                value.get("role") != "user"
                or str(value.get("run_id") or "") != str(run_id or "")
            ):
                continue
            stored = dict(value)
            stored["authorization_request"] = updated
            self.store.update_node(self.tree.id, user_node.id, stored)
            break
        with self._state_lock:
            self._run_permission_user_request = updated
        return updated

    def _guidance_service(self) -> Any | None:
        service = self._plugin_services().get("guidance")
        if service is None or not bool(getattr(service, "enabled", False)):
            return None
        return service

    async def _collect_guidance(self, *, terminal: bool = False) -> list[dict[str, Any]]:
        service = self._guidance_service()
        if service is None:
            return []
        collect = service.collect_or_seal if terminal else service.collect
        return list(await collect())

    async def _mount_guidance(
        self,
        parent: ContextNode,
        events: list[dict[str, Any]],
        *,
        run_id: str,
    ) -> ContextNode | None:
        """Durably splice accepted guidance into the active Context branch."""

        if not events:
            return None
        service = self._guidance_service()
        if service is None:
            return None
        event_ids = [str(event.get("event_id") or "") for event in events]
        node_key = ":".join(event_ids) or json.dumps(
            events, ensure_ascii=False, sort_keys=True, default=str
        )
        node_id = self._stable_id("guidance", f"{run_id}:{node_key}")
        already_mounted = False
        try:
            node_value = dict(service.node_value(events, run_id=run_id))
            node_value["caused_by"] = node_key
            with self._linearized_context_commit():
                if self._transitions.closed or self._is_cancelled(run_id):
                    service.requeue(events)
                    return None
                try:
                    guidance = self.store.get_node(self.tree.id, node_id)
                except NodeNotFoundError:
                    guidance = self.store.mount(
                        self.tree.id,
                        parent.id,
                        node_value,
                        node_id=node_id,
                    )
                else:
                    parent_path = self.store.get_path(self.tree.id, parent.id)
                    already_mounted = guidance.id in {
                        path_node.id for path_node in parent_path
                    }
                    if not already_mounted:
                        raise RuntimeError(
                            "Recovered guidance belongs to a different Context branch"
                        )
                if already_mounted:
                    guidance_state = None
                else:
                    metadata = (
                        node_value.get("metadata")
                        if isinstance(node_value.get("metadata"), Mapping)
                        else {}
                    )
                    raw_guidance = str(metadata.get("raw_guidance") or "").strip()
                    if raw_guidance and raw_guidance not in self._current_user_request:
                        self._current_user_request = "\n\n".join(
                            part
                            for part in (self._current_user_request, raw_guidance)
                            if part
                        )
                    authorization = str(
                        node_value.get("authorization_request") or ""
                    ).strip()
                    if (
                        authorization
                        and authorization not in self._run_permission_user_request
                    ):
                        self._run_permission_user_request = "\n\n".join(
                            part
                            for part in (
                                self._run_permission_user_request,
                                authorization,
                            )
                            if part
                        )
                    guidance_state = self._set_state_locked(
                        "queued",
                        _l("Applying user guidance", "正在应用用户引导"),
                        leaf_id=guidance.id,
                    )
            if guidance_state is not None:
                self._emit_state_snapshot(guidance_state)
        except Exception:
            service.requeue(events)
            raise

        try:
            await service.acknowledge(events)
        except Exception:
            logger.exception("Failed to acknowledge mounted runtime guidance")
            service.requeue(events)
        try:
            await service.fan_out(events)
        except Exception:
            logger.exception("Failed to fan runtime guidance out to child Agents")
        return None if already_mounted else guidance

    def _mount_interrupted_assistant_prefix(
        self,
        trigger: ContextNode,
        stream_sink: Any,
        guidance_events: Sequence[Mapping[str, Any]],
        *,
        run_id: str,
        transition_key: str,
    ) -> ContextNode:
        """Persist the exact user-perceived prefix before splicing preemption guidance."""
        watermark: Mapping[str, Any] | None = None
        generation = 0
        for event in reversed(guidance_events):
            payload = event.get("payload") if isinstance(event, Mapping) else None
            if not isinstance(payload, Mapping):
                continue
            raw_wm = payload.get("spoken_watermark")
            if isinstance(raw_wm, Mapping) and raw_wm:
                watermark = raw_wm
                generation = int(payload.get("generation") or raw_wm.get("generation") or 0)
                break
        if watermark is None:
            return trigger
        buffered_fn = getattr(stream_sink, "buffered_reply", None)
        buffered = str(buffered_fn() if callable(buffered_fn) else "")
        explicit_kept = watermark.get("kept_text")
        if isinstance(explicit_kept, str):
            delivered_prefix = explicit_kept
        else:
            raw_chars = next(
                (
                    watermark[key]
                    for key in ("display_chars", "rendered_chars", "played_chars")
                    if key in watermark and watermark[key] is not None
                ),
                None,
            )
            if raw_chars is not None:
                try:
                    limit = max(0, int(raw_chars))
                except (TypeError, ValueError):
                    limit = len(buffered)
                delivered_prefix = buffered[:limit]
            elif watermark.get("preserve_partial_prefix") is True:
                delivered_prefix = buffered
            else:
                delivered_prefix = ""
        if not delivered_prefix:
            return trigger
        partial_key = f"{transition_key}:partial:{generation}:{len(delivered_prefix)}"
        node_id = self._stable_id("assistant_partial", partial_key)
        with self._linearized_context_commit():
            if self._transitions.closed or self._is_cancelled(run_id):
                return trigger
            try:
                return self.store.get_node(self.tree.id, node_id)
            except NodeNotFoundError:
                return self.store.mount(
                    self.tree.id,
                    trigger.id,
                    {
                        "role": "assistant",
                        "content": delivered_prefix,
                        "partial": True,
                        "interrupted": True,
                        "intermediate": True,
                        "answer_complete": False,
                        "trigger_model": False,
                        "spoken_chars": len(delivered_prefix),
                        "generation": generation,
                        "caused_by": transition_key,
                        "run_id": run_id,
                        "task_context_id": self.task_contexts.field("active"),
                        "stream_source_id": str(getattr(stream_sink, "stream_source_id", "") or ""),
                    },
                    node_id=node_id,
                )

    def _mark_assistant_intermediate(self, assistant: ContextNode) -> ContextNode:
        with self._linearized_context_commit():
            current = self.store.get_node(self.tree.id, assistant.id)
            value = dict(current.value) if isinstance(current.value, Mapping) else {}
            if value.get("intermediate") is not True:
                value["intermediate"] = True
                value["answer_complete"] = False
                value.pop("session_end_complete", None)
                value.pop("session_end_status", None)
                current = self.store.update_node(self.tree.id, current.id, value)
            return current

    def _restore_stopped_run_locked(self, run_id: str) -> None:
        if not run_id or run_id in self._checked_stopped_runs:
            return
        cancelled, failed = stopped_run(self.store, self.tree.id, run_id)
        if cancelled:
            self._cancelled_run_ids.add(run_id)
        if failed:
            self._failed_run_ids.add(run_id)
        self._checked_stopped_runs.add(run_id)

    def _restore_stopped_run(self, run_id):
        with self._state_lock:
            self._restore_stopped_run_locked(run_id)

    def _is_cancelled(self, run_id: str) -> bool:
        if not run_id:
            return False
        with self._state_lock:
            if run_id not in self._checked_stopped_runs:
                self._restore_stopped_run_locked(run_id)
            return run_id in self._cancelled_run_ids

    def _is_run_terminated(self, run_id: str) -> bool:
        if not run_id:
            return False
        with self._state_lock:
            if run_id not in self._checked_stopped_runs:
                self._restore_stopped_run_locked(run_id)
            return run_id in self._cancelled_run_ids or run_id in self._failed_run_ids

    @staticmethod
    def _latest_user_node(
        nodes: Sequence[ContextNode],
        *,
        run_id: str | None = None,
    ) -> ContextNode | None:
        target_run_id = None if run_id is None else str(run_id)
        for node in reversed(nodes):
            value = node.value
            if (
                isinstance(value, Mapping)
                and value.get("role") == "user"
                and value.get("runtime_guidance") is not True
                and (
                    target_run_id is None
                    or str(value.get("run_id") or "") == target_run_id
                )
            ):
                return node
        return None

    def _turn_user_context(
        self, run_id: str
    ) -> tuple[Mapping[str, Any], ContextNode | None]:
        try:
            turn_path = self.store.get_path(self.tree.id, self._leaf_id)
        except Exception:
            turn_path = []
        turn_user = self._latest_user_node(turn_path, run_id=run_id)
        if (
            turn_user is not None
            and isinstance(turn_user.value, Mapping)
            and isinstance(turn_user.value.get("metadata"), Mapping)
        ):
            return turn_user.value["metadata"], turn_user
        return {}, turn_user

    def _pending_question_from_results(
        self,
        calls: list[Any],
        results: tuple[PluginCallResult, ...],
        *,
        run_id: str,
    ) -> dict[str, Any] | None:
        calls_by_id = {
            str(call.get("id") or ""): call
            for call in calls
            if isinstance(call, Mapping) and str(call.get("id") or "")
        }
        for result in results:
            if not result.success:
                continue
            call = calls_by_id.get(str(result.call_id), {})
            arguments = call.get("arguments") if isinstance(call, Mapping) else {}
            arguments = arguments if isinstance(arguments, Mapping) else {}
            tool_name = str(result.name or call.get("name") or "")
            payload = self._decoded_plugin_value(result.value)
            if (
                isinstance(payload, Mapping)
                and str(payload.get("operation") or "") == "invoke"
            ):
                tool_name = str(
                    payload.get("name") or arguments.get("name") or tool_name
                )
                nested_arguments = arguments.get("arguments")
                arguments = (
                    nested_arguments
                    if isinstance(nested_arguments, Mapping)
                    else {}
                )
                payload = self._decoded_plugin_value(payload.get("result"))
            if (
                not isinstance(payload, Mapping)
                or str(payload.get("status") or "") != "awaiting_user"
            ):
                continue
            turn_metadata, turn_user = self._turn_user_context(run_id)
            kind = str(payload.get("kind") or "").strip()
            text = str(payload.get("text") or arguments.get("text") or "").strip()
            raw_options = payload.get("options")
            if not isinstance(raw_options, list):
                raw_options = arguments.get("options")
            allow_custom = (
                bool(payload.get("allow_custom"))
                if isinstance(payload.get("allow_custom"), bool)
                else True
            )
            kind = kind or "clarification"
            text = text or "请补充继续处理所需的信息。"
            question: dict[str, Any] = {
                "status": "awaiting_user",
                "id": str(payload.get("question_id") or payload.get("id") or "").strip()
                or f"question_{str(result.call_id)[:24]}",
                "text": text,
                "options": self._question_options(raw_options),
                "allow_custom": allow_custom,
                "kind": kind,
                "round_id": str(payload.get("round_id") or run_id),
                "client_request_id": str(payload.get("client_request_id") or ""),
                "asked_at": result.time.isoformat(),
                "call_id": str(result.call_id),
                "tool_name": tool_name,
                "retry": turn_metadata.get("retry") is True,
                "boost_active": turn_metadata.get("boost_active") is True,
                "turn_id": str(turn_metadata.get("turn_id") or ""),
                "original_user_message": str(
                    turn_metadata.get("public_user_message")
                    or (
                        turn_user.value.get("content")
                        if turn_user is not None
                        and isinstance(turn_user.value, Mapping)
                        else ""
                    )
                    or ""
                ),
            }
            if kind == "hook" and isinstance(payload.get("hook_resume_key"), str):
                question["hook_resume_key"] = payload["hook_resume_key"]
            plan = payload.get("plan")
            if isinstance(plan, (Mapping, list)):
                question["plan"] = self._json_value(plan)
            permission = payload.get("permission")
            if isinstance(permission, Mapping):
                question["permission"] = self._json_value(dict(permission))
            return question
        return None

    @staticmethod
    def _pending_from_node(node: ContextNode) -> dict[str, Any] | None:
        value = node.value if isinstance(node.value, Mapping) else {}
        pending = value.get("pending_question")
        if (
            value.get("role") != "tool_results"
            or value.get("trigger_model") is not False
            or not isinstance(pending, Mapping)
            or str(pending.get("status") or "awaiting_user") != "awaiting_user"
        ):
            return None
        return clone_json_value(dict(pending))

    def pending_output(self) -> dict[str, Any] | None:
        """Return the newest unanswered question stored in the ContextTree."""

        from .context.turn_reads import pending_nodes
        for node in pending_nodes(self.store, self.tree.id):
            pending = self._pending_from_node(node)
            if pending is not None:
                return {"node_id": node.id, **pending}
        return None

    def _transition_assistant(self, trigger: ContextNode) -> ContextNode | None:
        key = self._transition_key(trigger)
        for child in self.store.get_children(self.tree.id, trigger.id):
            value = child.value if isinstance(child.value, Mapping) else {}
            if value.get("role") == "assistant" and value.get("caused_by") == key:
                return child
        return None

    def _batch_result_node(self, assistant: ContextNode) -> ContextNode | None:
        batch_key = str(
            (assistant.value if isinstance(assistant.value, Mapping) else {}).get(
                "batch_key"
            )
            or ""
        )
        for child in self.store.get_children(self.tree.id, assistant.id):
            value = child.value if isinstance(child.value, Mapping) else {}
            if (
                value.get("role") in {"tool_results", "context_reflection"}
                and value.get("caused_by") == batch_key
            ):
                return child
        return None

    def _enqueue_transition(self, kind: str, node: ContextNode) -> None:
        self._transitions.enqueue(kind, node)
    async def _transition_coroutine(self, kind: str, node: ContextNode):
        from .retry import RUNTIME_RETRY_LIMIT, retry_runtime_operation

        run_id = self._node_run_id(node)

        async def retrying(attempt: int) -> None:
            key = self._transition_key(node)
            with self._state_lock:
                streamed = key in self._streamed_transition_keys
                self._streamed_transition_keys.discard(key)
                state = self._set_state_locked(
                    self._status,
                    _l("Retrying after an internal error ({attempt}/{limit})",
                       "内部错误，正在重试（{attempt}/{limit}）",
                       attempt=attempt, limit=RUNTIME_RETRY_LIMIT),
                )
            if streamed:
                self._emit_event("assistant.stream.started", run_id=run_id,
                                 node_id=node.id, data={"reset": True,
                                 "sourceId": self._stream_source_ids.get(key, ""),
                                 "recovery": "agent_transition_failed", "attempt": attempt})
            self._emit_event("agent.runtime.retry", run_id=run_id, node_id=node.id,
                             data={"attempt": attempt, "limit": RUNTIME_RETRY_LIMIT, "stage": kind})
            self._emit_state_snapshot(state)

        await retry_runtime_operation(
            lambda: self._transition_attempt(kind, node),
            should_retry=lambda: not self._transitions.closed and not self._is_cancelled(run_id),
            on_retry=retrying,
        )

    def _acquire_run_read_scope(self) -> None:
        with self._state_lock:
            if self._run_read_scope is not None or self._transitions.closed:
                return
            scope = model_read_scope(self.store, self.tree.id)
            scope.__enter__()
            self._run_read_scope = scope

    def _release_run_read_scope(self) -> None:
        with self._state_lock:
            scope = self._run_read_scope
            self._run_read_scope = None
        if scope is not None:
            try:
                scope.__exit__(None, None, None)
            except Exception:
                logger.debug("Failed to release run model_read_scope", exc_info=True)

    def _transition_attempt(self, kind: str, node: ContextNode):
        if kind in {"context", "advance", "tools"}:
            self._acquire_run_read_scope()
        if kind == "context":
            return self._mount_turn_context(node)
        if kind == "advance":
            return self._advance(node)
        if kind == "tools":
            return self._continue_tools(node)
        if kind == "finish":
            return self._finish_success(node)
        raise RuntimeError(f"unsupported Agent transition: {kind}")

    async def _transition_failure(self, node: ContextNode, run_id: str, exc: BaseException | None = None, kind: str = ""):
        try:
            failure = self._transition_failure_node(node, run_id, exc, kind)
            if failure is not None:
                await self._finish_terminal(failure, status="failed")
        except BaseException:
            # Even broken persistence/lifecycle hooks must not strand drain().
            # Recovery is exhausted; do not retry terminal failure publication.
            settled = None
            with self._state_lock:
                if self._current_run_id == run_id and self._status not in {"idle", "awaiting_user"}:
                    settled = self._set_state_locked("idle", _l("Agent transition failed", "Agent 状态转换失败"))
            if settled is not None:
                self._emit_state_snapshot(settled)
            raise

    def _transition_failure_node(self, node, run_id, exc, kind):
        # Keep content-free failure provenance even when host logging is absent.
        import traceback
        diagnostic = {"failure_kind": "agent_transition_failed", "failure_stage": kind,
                      "exception_type": type(exc).__name__ if exc is not None else "",
                      "failure_frames": [{"module": Path(frame.filename).name, "line": frame.lineno,
                                          "function": frame.name}
                                         for frame in traceback.extract_tb(exc.__traceback__)[-12:]] if exc is not None else []}
        failure = self._mount_assistant(
            node.id, _l("The Agent transition failed.", "Agent 状态转换失败。"),
            error=True, caused_by=self._transition_key(node), run_id=run_id, metadata=diagnostic,
        )
        return failure

    def _transitions_idle(self, run_id: str) -> None:
        with self._state_lock:
            if (run_id and self._is_cancelled(run_id)
                and self._current_run_id == run_id and self._status == "cancelling"):
                cancelled_state = self._set_state_locked("idle", _l("Cancelled", "已取消"))
            else:
                cancelled_state = None
            settled = (
                self._status in {"idle", "awaiting_user"}
                or self._transitions.closed
                or (bool(run_id) and self._is_run_terminated(run_id))
            )
        if settled:
            self._release_run_read_scope()
        if cancelled_state is not None:
            self._emit_state_snapshot(cancelled_state)
    def _wait_for_transitions(self) -> None:
        self._transitions.wait()
    def _restore_run_context(self, leaf: ContextNode) -> None:
        owner = self._node_run_id(leaf)
        path = request_path(self.store, self.tree.id, leaf.id, owner=owner)
        latest_user = self._latest_user_node(path)
        self._current_run_id = owner
        request_parts: list[str] = []
        for request_node in path:
            request_value = (
                request_node.value
                if isinstance(request_node.value, Mapping)
                else {}
            )
            if (
                request_value.get("role") != "user"
                or str(request_value.get("run_id") or "") != self._current_run_id
            ):
                continue
            if request_value.get("runtime_guidance") is True:
                request_metadata = request_value.get("metadata")
                request_metadata = (
                    request_metadata
                    if isinstance(request_metadata, Mapping)
                    else {}
                )
                request_text = str(request_metadata.get("raw_guidance") or "")
            else:
                request_metadata = request_value.get("metadata") or {}
                request_text = "" if request_metadata.get("agent_originated") else str(request_value.get("content") or "")
            if request_text and request_text not in request_parts:
                request_parts.append(request_text)
        self._current_user_request = "\n\n".join(request_parts)
        self._run_permission_user_request = self._permission_request_for_run(
            self._current_run_id
        )
        if latest_user is not None:
            user_position = path.index(latest_user)
            self._model_calls = sum(
                1 + len(node.value.get("pre_tool_replies", ()))
                for node in path[user_position + 1:]
                if isinstance(node.value, Mapping)
                and node.value.get("role") == "assistant"
                and node.value.get("caused_by")
            )
        if self._current_run_id:
            for node in path:
                node_value = node.value if isinstance(node.value, Mapping) else {}
                if (
                    node_value.get("role") != "tool_results"
                    or str(node_value.get("run_id") or "") != self._current_run_id
                ):
                    continue
                for raw_result in node_value.get("results") or ():
                    if not isinstance(raw_result, Mapping):
                        continue
                    raw_failure = raw_result.get("failure")
                    if isinstance(raw_failure, Mapping):
                        self.runtime.restore_circuit(
                            str(raw_result.get("name") or ""),
                            self._current_run_id,
                            raw_failure,
                            agent_id=self.agent_id,
                        )

    def _restore(self, *, resume: bool = True) -> None:
        log_operation(
            logger,
            "cyrene.core.session",
            "restore",
            phase="started",
            tree_id=self.tree.id,
            root_id=self.tree.root_id,
        )
        from .context.paths import select_context_leaf
        nodes, committed = checkpoint_inputs(self.store, self.tree.id)
        root = working_node(self.store, self.tree.id, self.tree.root_id, readonly=True)
        self._permission_grants.restore(root.value if isinstance(root.value, Mapping) else {})
        leaf = self.store.get_node(self.tree.id, select_context_leaf(nodes, committed).id)
        self._restore_stopped_run(self._node_run_id(leaf))
        self._leaf_id = leaf.id
        self._restore_run_context(leaf)
        value = leaf.value if isinstance(leaf.value, Mapping) else {}
        def log_restore(leaf, node_count, *, outcome, **details):
            log_operation(
                logger, "cyrene.core.session", "restore", phase="completed",
                tree_id=self.tree.id, run_id=self._current_run_id,
                leaf_id=leaf.id, outcome=outcome, node_count=node_count,
                model_calls=self._model_calls, **details,
            )

        decision = select_restore_action(
            value,
            pending=lambda: self._pending_from_node(leaf),
            has_assistant=lambda: self._transition_assistant(leaf) is not None,
            has_tool_result=lambda: self._batch_result_node(leaf) is not None,
            has_context_provider=self._has_context_provider,
        )
        if decision.action == "cancelled":
            self._current_user_request = ""
            self._set_state(
                "idle", _l("Restored cancelled run", "已恢复取消的运行"), leaf_id=leaf.id
            )
            log_restore(leaf, len(nodes), outcome='cancelled')
            return
        pending = decision.pending
        if decision.action == "awaiting_user":
            self._set_state(
                "awaiting_user",
                str(pending.get("text") or _l("Waiting for user answer", "正在等待用户答复")),
                leaf_id=leaf.id,
            )
            log_restore(leaf, len(nodes), outcome='awaiting_user', question_id=str(pending.get('id') or ''))
            return
        if not resume and decision.action not in {"idle", "tools_complete"}:
            # Retry must cancel the restored run before any old model, tool,
            # context, or SessionEnd transition is scheduled. Keep it non-idle
            # so the normal cancellation protocol persists a terminal marker.
            self._transitions.pause_run(self._current_run_id)
            self._set_state("queued", _l("Restored paused run", "已恢复暂停的运行"), leaf_id=leaf.id)
            log_restore(leaf, len(nodes), outcome="paused")
            return
        if decision.action == "rewrite":
            if value.get("role") == "context_reflection":
                model_context = value.get("model_context")
                model_context = (
                    model_context if isinstance(model_context, Mapping) else {}
                )
                reflection = model_context.get("reflection")
                reflection = reflection if isinstance(reflection, Mapping) else {}
                self._current_user_request = str(reflection.get("goal") or "")
            if value.get("resume_model") is True and self._transition_assistant(leaf) is None:
                self._set_state(
                    "queued",
                    _l(
                        "Resuming model after context rewrite",
                        "正在重写上下文后恢复模型",
                    ),
                    leaf_id=leaf.id,
                )
                self._enqueue_transition("advance", leaf)
                outcome = "resume_compacted_model"
            else:
                self._current_user_request = ""
                self._set_state(
                    "idle",
                    _l("Restored rewritten context", "已恢复重写后的上下文"),
                    leaf_id=leaf.id,
                )
                outcome = "compacted_idle"
            log_restore(leaf, len(nodes), outcome=outcome)
            return
        if decision.action in {"resume_tools", "tools_complete"}:
            if decision.action == "resume_tools":
                self._set_state(
                    "queued", _l("Resuming tool batch", "正在恢复工具批次"), leaf_id=leaf.id
                )
                self._enqueue_transition("tools", leaf)
                log_restore(leaf, len(nodes), outcome='resume_tools')
            return
        if decision.action == "resume_context_source":
            self._set_state(
                "queued",
                _l("Resuming context mount", "正在恢复上下文挂载"),
                leaf_id=leaf.id,
            )
            source_id = str(value.get("source_node_id") or "")
            try:
                source = self.store.get_node(self.tree.id, source_id)
            except (NodeNotFoundError, ValueError):
                resumed_value = dict(value)
                resumed_value["trigger_model"] = True
                self.store.update_node(self.tree.id, leaf.id, resumed_value)
            else:
                source_value = (
                    dict(source.value)
                    if isinstance(source.value, Mapping)
                    else {}
                )
                self.store.update_node(self.tree.id, source.id, source_value)
            log_restore(leaf, len(nodes), outcome='resume_context_mount')
            return
        if decision.action == "resume_user_context":
            self._set_state(
                "queued",
                _l("Resuming context mount", "正在恢复上下文挂载"),
                leaf_id=leaf.id,
            )
            self.store.update_node(self.tree.id, leaf.id, dict(value))
            log_restore(leaf, len(nodes), outcome='resume_context_mount')
            return
        if decision.action == "resume_session_end":
            self._set_state(
                "queued",
                _l("Resuming SessionEnd hooks", "正在恢复 SessionEnd Hook"),
                leaf_id=leaf.id,
            )
            self._enqueue_transition("finish", leaf)
            log_restore(leaf, len(nodes), outcome='resume_session_end')
            return
        if decision.action == "resume_model":
            self._set_state(
                "queued",
                _l("Resuming model transition", "正在恢复模型状态转换"),
                leaf_id=leaf.id,
            )
            self._enqueue_transition("advance", leaf)
            log_restore(leaf, len(nodes), outcome='resume_model')
            return
        self._set_state("idle", _l("Restored", "已恢复"), leaf_id=leaf.id)
        if value.get("role") == "assistant":
            self._current_user_request = ""
        log_restore(leaf, len(nodes), outcome='idle')

    def submit(
        self,
        text: str,
        *,
        run_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        node_id: str | None = None,
        permission_user_request: str | None = None,
    ) -> ContextNode:
        self.reconcile_plugins()
        self._ensure_required_session_packs()
        content = str(text or "").strip()
        if not content:
            raise ValueError(_l("Message cannot be empty.", "消息不能为空。"))
        normalized_run_id = str(run_id or f"run_{uuid4().hex}").strip()
        if not normalized_run_id:
            raise ValueError(_l("run_id cannot be empty.", "run_id 不能为空。"))
        normalized_metadata = clone_json_value(dict(metadata or {}))
        public_request = str(
            normalized_metadata.get("public_user_message") or content
        ).strip()
        if normalized_metadata.get("agent_originated"):
            authorization_request = self._permission_request_for_run(normalized_run_id)
        elif self._permission_user_request is not None:
            authorization_request = self._permission_user_request
        elif permission_user_request is not None:
            authorization_request = str(permission_user_request)
        else:
            with self._state_lock:
                current_run_id = self._current_run_id
                current_authorization = self._run_permission_user_request
            authorization_request = (
                current_authorization
                if normalized_run_id == current_run_id and current_authorization
                else self._permission_request_for_run(normalized_run_id) or public_request
            )
        has_session_context = self._has_context_provider()
        with self._linearized_context_commit():
            if self._transitions.closed:
                raise RuntimeError(_l("The Agent session is closed.", "Agent 会话已关闭。"))
            if self._status != "idle":
                raise RuntimeError(_l(
                    "The Agent is still processing the previous message.",
                    "Agent 仍在处理上一条消息。",
                ))
            # Recheck the indexed flags on admission, including writes since
            # an earlier transition checked this run on the same session.
            self._checked_stopped_runs.discard(normalized_run_id)
            if self._is_run_terminated(normalized_run_id):
                raise RunTerminatedError(f"Run {normalized_run_id!r} has ended; start a new run.")
            parent_id = self._leaf_id
            self._status = "queued"
            self._detail = _l("User context mounted", "用户上下文已挂载")
            self._current_user_request = "" if normalized_metadata.get("agent_originated") else content
            self._current_run_id = normalized_run_id
            self._run_permission_user_request = authorization_request
            self._model_calls = 0
            log_operation(
                logger,
                "cyrene.core.session",
                "submit",
                phase="started",
                tree_id=self.tree.id,
                run_id=normalized_run_id,
                parent_id=parent_id,
                content=content,
                metadata=dict(metadata or {}),
            )
            try:
                node = self.store.mount(
                    self.tree.id,
                    parent_id,
                    {
                        "role": "user",
                        "content": content,
                        # Context providers get the first transition. Their Hook
                        # mounts durable child nodes and only the final child
                        # triggers the model, so Hook ordering is irrelevant even
                        # for trees created before the provider was registered.
                        "trigger_model": not has_session_context,
                        "run_id": normalized_run_id,
                        "authorization_request": authorization_request,
                        "metadata": normalized_metadata,
                    },
                    node_id=node_id,
                )
            except Exception as exc:
                log_operation(
                    logger,
                    "cyrene.core.session",
                    "submit",
                    phase="failed",
                    level=logging.ERROR,
                    exc_info=True,
                    tree_id=self.tree.id,
                    run_id=normalized_run_id,
                    parent_id=parent_id,
                    error=exc,
                )
                self._set_state("idle", _l("Mount failed", "挂载失败"))
                raise
            self._set_state(
                "queued",
                _l("Waiting for ContextChange hook", "正在等待 ContextChange Hook"),
                leaf_id=node.id,
            )
            log_operation(
                logger,
                "cyrene.core.session",
                "submit",
                phase="completed",
                tree_id=self.tree.id,
                run_id=normalized_run_id,
                parent_id=parent_id,
                node_id=node.id,
            )
            return node

    def answer(self, question_id: str, answer: str) -> ContextNode:
        """Resolve one durable pending Plugin result and continue the same run."""

        return self._answer(question_id, answer, resume=True)

    def reject_pending_answer(self, question_id: str) -> ContextNode:
        """Record denial without scheduling the old run's next model call."""

        return self._answer(question_id, "deny", resume=False)

    def _answer(self, question_id: str, answer: str, *, resume: bool) -> ContextNode:

        self.reconcile_plugins()
        normalized_question_id = str(question_id or "").strip()
        normalized_answer = str(answer or "").strip()
        if not normalized_question_id or not normalized_answer:
            raise ValueError(_l(
                "question_id and answer are required.",
                "必须提供 question_id 和 answer。",
            ))
        with self._linearized_context_commit():
            if self._transitions.closed:
                raise RuntimeError(_l("The Agent session is closed.", "Agent 会话已关闭。"))
            if self._status != "awaiting_user":
                raise RuntimeError(_l(
                    "The Agent session is not awaiting a user answer.",
                    "Agent 会话当前并未等待用户答复。",
                ))
            node = self.store.get_node(self.tree.id, self._leaf_id)
            value = dict(node.value) if isinstance(node.value, Mapping) else {}
            pending = self._pending_from_node(node)
            if pending is None or str(pending.get("id") or "") != normalized_question_id:
                raise ValueError(_l(
                    "No matching pending question was found.",
                    "未找到匹配的待处理问题。",
                ))
            run_id = str(value.get("run_id") or self._current_run_id)
            if not run_id or self._is_cancelled(run_id):
                raise RuntimeError(_l(
                    "The pending Agent run was cancelled.",
                    "待处理的 Agent 运行已取消。",
                ))
            permission = pending.get("permission")
            approved = False
            if isinstance(permission, Mapping):
                approved = self._permission_grants.record_answer(
                    pending, normalized_answer, self.store, self.tree, bound_to_call=True,
                )
            elif resume and str(pending.get("kind") or "") == "clarification":
                self._append_clarification_authorization(run_id, normalized_answer)

            matched = "hook_model_actions" in value
            updated_results: list[Any] = []
            for raw in value.get("results") if isinstance(value.get("results"), list) else ():
                if not isinstance(raw, Mapping):
                    updated_results.append(raw)
                    continue
                stored = dict(raw)
                if str(stored.get("call_id") or "") == str(pending.get("call_id") or ""):
                    decoded = self._decoded_plugin_value(stored.get("value"))
                    wrapper: dict[str, Any] | None = None
                    if (
                        isinstance(decoded, Mapping)
                        and str(decoded.get("operation") or "") == "invoke"
                    ):
                        wrapper = dict(decoded)
                        decoded = self._decoded_plugin_value(wrapper.get("result"))
                    payload = dict(decoded) if isinstance(decoded, Mapping) else {}
                    payload.update(
                        {
                            "status": "answered",
                            "question_id": normalized_question_id,
                            "answer": normalized_answer,
                        }
                    )
                    if wrapper is not None:
                        wrapper["result"] = payload
                        stored["value"] = wrapper
                    else:
                        stored["value"] = payload
                    matched = True
                updated_results.append(stored)
            if not matched:
                raise RuntimeError(_l(
                    "The pending tool result is no longer available.",
                    "待处理的工具结果已不可用。",
                ))

            value["results"] = updated_results
            value["pending_question"] = {
                **pending,
                "status": "answered",
                "answer": normalized_answer,
                "answered_at": datetime.now(timezone.utc).isoformat(),
            }
            value["trigger_model"] = resume
            denied_review: dict[str, Any] | None = None
            denied_assistant_id = ""
            denied_reviewed_at: datetime | None = None
            if approved and resume:
                # Persist the continuation with the answer so recovery does not depend
                # on the model requesting the same operation or on an in-memory grant.
                grants = list(value.get("replay_grants") or ())
                grants.append(permission["fingerprint"])
                value["replay_grants"] = grants
                value["resume_permission_call"] = normalized_question_id
            elif resume and isinstance(permission, Mapping):
                value.pop("replay_grants", None)
                self._select_remaining_question(node, value)
                parent_id = str(node.parent_id or "")
                if parent_id:
                    try:
                        parent = self.store.get_node(self.tree.id, parent_id)
                    except NodeNotFoundError:
                        parent = None
                    parent_value = (
                        dict(parent.value)
                        if parent is not None and isinstance(parent.value, Mapping)
                        else {}
                    )
                    if parent is not None and parent_value.get("role") == "assistant":
                        denied_reviewed_at = datetime.now(timezone.utc)
                        review_id = self._stable_id(
                            "permission_review",
                            f"{parent.id}:{normalized_question_id}",
                        )
                        stored_reviews = parent_value.get("permission_reviews")
                        reviews = list(stored_reviews) if isinstance(stored_reviews, list) else []
                        if not any(
                            isinstance(item, Mapping) and str(item.get("id") or "") == review_id
                            for item in reviews
                        ):
                            tool_name = str(
                                permission.get("tool_name")
                                or pending.get("tool_name")
                                or ""
                            ).strip()
                            call_id = str(pending.get("call_id") or "").strip()
                            rationale_parts = [
                                " ".join(str(permission.get(field) or "").split())
                                for field in ("operation", "path_hint", "reason")
                                if str(permission.get(field) or "").strip()
                            ]
                            rationale = (
                                " · ".join(rationale_parts)
                                if rationale_parts
                                else _l("Denied by user.", "用户已拒绝。")
                            )
                            denied_review = {
                                "id": review_id,
                                "approved": False,
                                "approved_count": 0,
                                "denied_count": 1,
                                "decisions": [{
                                    "index": 0,
                                    "tool": tool_name,
                                    "tool_call_id": call_id,
                                    "approved": False,
                                    "rationale": rationale,
                                }],
                                "created_at": denied_reviewed_at.isoformat(),
                            }
                            reviews.append(denied_review)
                            parent_value["permission_reviews"] = reviews
                            self.store.update_node(self.tree.id, parent.id, parent_value)
                            denied_assistant_id = parent.id
            node = self.store.update_node(self.tree.id, node.id, value)
            if resume and pending.get("kind") == "hook" and pending.get("hook_resume_key"):
                self.hook_actions.record([(pending["hook_resume_key"] + normalized_question_id, pending["hook_resume_key"],
                                           {"answered": True}, run_id, node.updated_at.isoformat())])
            answered_state = self._set_state_locked(
                "queued" if value["trigger_model"] or not resume else "awaiting_user",
                _l("Executing approved operation", "正在执行已批准的操作") if approved
                else (_l("User answer received", "已收到用户答复") if value["trigger_model"] or not resume
                      else value["pending_question"]["text"]),
                leaf_id=node.id,
            )
        self._emit_event(
            "input.answered",
            run_id=run_id,
            node_id=node.id,
            data={
                "question_id": normalized_question_id,
                "answer": normalized_answer,
            },
        )
        if denied_review is not None and denied_assistant_id and denied_reviewed_at is not None:
            self._emit_event(
                "permission.reviewed",
                run_id=run_id,
                node_id=denied_assistant_id,
                time=denied_reviewed_at,
                data=denied_review,
            )
        self._emit_state_snapshot(answered_state)
        return node

    async def _context_mount_changed(self, event: HookEvent) -> None:
        """Mount pending turn context before allowing the model transition."""

        change = event.payload
        if getattr(change, "action", "") not in {"mount", "update"}:
            return
        try:
            source = working_node(self.store, event.tree_id, str(change.node_id), readonly=True)
        except NodeNotFoundError:
            return
        except Exception:
            # Reading a pending context is run work too. Retry the read under
            # the transition owner so a database error cannot silently ack the
            # only wake-up for a queued user turn.
            source = ContextNode(str(change.node_id), event.tree_id, change.parent_id,
                {"role": "user", "trigger_model": False, "run_id": self.current_run_id},
                change.time, change.time)
        value = source.value if isinstance(source.value, Mapping) else {}
        if value.get("role") != "user" or value.get("trigger_model") is not False:
            return
        self._enqueue_transition("context", source)

    async def _mount_turn_context(self, source: ContextNode) -> None:
        """Context construction is a run transition, not fire-and-forget Hook work."""
        source = self.store.get_node(self.tree.id, source.id)
        value = source.value if isinstance(source.value, Mapping) else {}
        if (value.get("role") != "user" or value.get("trigger_model") is not False
            or self._transition_assistant(source) is not None):
            return
        # Mounting updates the source before writing its children, so queued
        # deliveries can carry a newer version than the failed transition.
        # A terminal failure belongs to the turn, not just that node version.
        if any(isinstance(child.value, Mapping) and child.value.get("error") is True
               for child in self.store.get_children(self.tree.id, source.id)):
            return
        metadata = value.get("metadata")
        metadata = metadata if isinstance(metadata, Mapping) else {}
        run_id = self._node_run_id(source)
        with self._state_lock:
            if self._transitions.closed or self._is_cancelled(run_id):
                return
        details = {
            "run_id": run_id,
            "agent_id": self.agent_id,
            "parent_agent_id": self.parent_agent_id,
            "user_request": str(value.get("content") or ""),
            "user_node_id": source.id,
            "metadata": clone_json_value(dict(metadata)),
        }
        if value.get("turn_start_complete") is True:
            mounts = self._stored_context_mounts(value.get("context_mounts"))
            if not mounts:
                if self.store.has_child(self.tree.id, source.id):
                    cursor = source
                    while True:
                        children = self.store.get_children(self.tree.id, cursor.id)
                        ctx_child = next(
                            (
                                child
                                for child in children
                                if isinstance(child.value, Mapping)
                                and child.value.get("role") == "context"
                                and child.value.get("source_node_id") == source.id
                            ),
                            None,
                        )
                        if ctx_child is None:
                            break
                        cursor = ctx_child
                    if cursor.id != source.id:
                        self._leaf_id = cursor.id
                        return
                elif value.get("trigger_model") is True:
                    self._leaf_id = source.id
                    return
                else:
                    stable_mounts = await self.build_session_mounts(details)
                    turn_mounts = await self.build_turn_mounts(details)
                    mounts = self._unique_context_mounts([*stable_mounts, *turn_mounts])
        elif value.get("session_start_complete") is True:
            # Compatibility with turns frozen by builds where SessionStart was
            # incorrectly used as TurnStart. Finish that exact turn without
            # rerunning any provider; the next turn adopts the new lifecycle.
            mounts = self._stored_context_mounts(value.get("session_start_mounts"))
            if not mounts:
                session_context = str(value.get("session_start_context") or "").strip()
                if session_context:
                    mounts = [{
                        "kind": "plugin_session",
                        "content": session_context,
                        "source": "SessionStart",
                    }]
        else:
            stable_mounts = await self.build_session_mounts(details)
            turn_mounts = await self.build_turn_mounts(details)
            # Stable mounts always lead. A changing per-turn suffix therefore
            # cannot invalidate the provider cache for the stable prefix.
            mounts = self._unique_context_mounts([*stable_mounts, *turn_mounts])
        with self._linearized_context_commit():
            if self._transitions.closed or self._is_cancelled(run_id):
                return
            source_value = dict(value)
            if value.get("turn_start_complete") is not True:
                source_value["turn_start_complete"] = True
                # Freeze the request owner with its turn context so preparing the
                # model input does not have to rewrite the task catalog.
                owner = self.task_contexts.field("active")
                if owner and not source_value.get("task_context_id"):
                    source_value["task_context_id"] = owner
            if not mounts:
                source_value["trigger_model"] = True
            if source_value != value:
                self.store.update_node(self.tree.id, source.id, source_value)
            if not mounts:
                self._leaf_id = source.id
                return

            self._mount_context_nodes(source, run_id, mounts)

    def _mount_context_nodes(
        self,
        source: Any,
        run_id: str,
        mounts: list[dict[str, str]],
    ) -> None:
        if not mounts:
            self._leaf_id = source.id
            return
        last_index = len(mounts) - 1
        if len(mounts) > 1 and not self.store.has_child(self.tree.id, source.id):
            items = [
                (
                    {
                        "role": "context",
                        "content": mount["content"],
                        "context_kind": mount["kind"],
                        "context_source": mount["source"],
                        "context_lifecycle": str(mount.get("lifecycle") or ""),
                        "source_node_id": source.id,
                        "context_index": index,
                        "metadata": {"source": mount["source"]},
                        "run_id": run_id,
                        "trigger_model": index == last_index,
                    },
                    self._stable_id("context", f"{source.id}:{index}:{mount['kind']}"),
                )
                for index, mount in enumerate(mounts)
            ]
            try:
                mounted = self.store.mount_many(self.tree.id, source.id, items)
            except ContextError:
                pass
            else:
                self._leaf_id = mounted[-1].id
                return
        parent = source
        for index, mount in enumerate(mounts):
            node_id = self._stable_id(
                "context",
                f"{source.id}:{index}:{mount['kind']}",
            )
            try:
                child = self.store.get_node(self.tree.id, node_id)
            except NodeNotFoundError:
                child = self.store.mount(
                    self.tree.id,
                    parent.id,
                    {
                        "role": "context",
                        "content": mount["content"],
                        "context_kind": mount["kind"],
                        "context_source": mount["source"],
                        "context_lifecycle": str(mount.get("lifecycle") or ""),
                        "source_node_id": source.id,
                        "context_index": index,
                        "metadata": {"source": mount["source"]},
                        "run_id": run_id,
                        "trigger_model": index == last_index,
                    },
                    node_id=node_id,
                )
            else:
                child_value = (
                    dict(child.value)
                    if isinstance(child.value, Mapping)
                    else {}
                )
                should_trigger = index == last_index
                changed = False
                if child_value.get("trigger_model") is not should_trigger:
                    child_value["trigger_model"] = should_trigger
                    changed = True
                lifecycle = str(mount.get("lifecycle") or "")
                if str(child_value.get("context_lifecycle") or "") != lifecycle:
                    child_value["context_lifecycle"] = lifecycle
                    changed = True
                if changed:
                    child = self.store.update_node(
                        self.tree.id,
                        child.id,
                        child_value,
                    )
            parent = child
        self._leaf_id = parent.id

    def _configured_compaction_limit(self) -> int:
        resolver = self._plugin_service_values.get("model_context_limit")
        if not callable(resolver):
            return 0
        try:
            return max(
                0,
                int(
                    resolver(
                        self.tree.id,
                        route="primary",
                    )
                    or 0
                ),
            )
        except Exception:
            logger.debug(
                "Could not resolve the configured context limit for %s",
                self.tree.id,
                exc_info=True,
            )
            return 0

    def _direct_model_tool_definitions_and_tokens(
        self,
    ) -> tuple[tuple[dict[str, Any], ...], int]:
        """Cached direct + session-local tool definitions with precomputed token cost.

        Tool definitions stay byte-stable across a run even when a plugin circuit
        opens; PluginRuntime enforces open circuits at execution time without
        mutating tools[] and invalidating the prompt cache from token 0.
        """

        cache_key = (
            self.registry.sync_token,
            self.agent_id,
            self._read_only,
            self._extra_direct_tool_names,
        )
        cached = self._tool_defs_cache
        if cached is not None and cached[0] == cache_key:
            return cached[1], cached[2]

        definitions = list(
            self.registry.direct_tool_definitions(
                agent_id=self.agent_id,
                read_only=self._read_only,
            )
        )
        seen = {
            str((definition.get("function") or {}).get("name") or "")
            for definition in definitions
            if isinstance(definition, Mapping)
            and isinstance(definition.get("function"), Mapping)
        }
        for name in self._extra_direct_tool_names:
            if name in seen:
                continue
            plugin = self.registry.resolve(name, agent_id=self.agent_id)
            if plugin.kind != "tool":
                raise ValueError(f"Session direct Plugin is not a tool: {name}")
            if self._read_only and not plugin.permits_read_only():
                raise ValueError(
                    f"Session direct Plugin is unavailable in read-only mode: {name}"
                )
            definitions.append(
                plugin.tool_definition(
                    allow_resource_reveal=self.agent_id == "main",
                )
            )
            seen.add(name)
        frozen_definitions = tuple(definitions)
        tool_tokens = estimate_tool_definitions_tokens(definitions)
        self._tool_defs_cache = (cache_key, frozen_definitions, tool_tokens)
        return frozen_definitions, tool_tokens

    def _direct_model_tool_definitions(self) -> tuple[dict[str, Any], ...]:
        """Return ordinary direct tools plus explicit session-local tools.

        Session-local tools let a product workflow expose a hidden control
        protocol without adding it to every Agent conversation or Toolbox.
        Activation and Agent-scope checks still go through the registry.
        """

        definitions, _tool_tokens = self._direct_model_tool_definitions_and_tokens()
        return definitions

    def _prepare_model_input(self, trigger: ContextNode) -> _PreparedModelInput:
        """Build the sole messages/tools/token snapshot for one transition."""

        with operation(
            logger,
            "cyrene.core.session",
            "prepare_model_input",
            tree_id=self.tree.id,
            node_id=trigger.id,
        ) as op:
            self.reconcile_plugins()
            self._ensure_required_session_packs()
            self._model_tools, tool_tokens = (
                self._direct_model_tool_definitions_and_tokens()
            )
            tools = clone_json_value(list(self._model_tools))
            # Establish the initial catalog before calling the model, and record
            # new requests in the active context without changing that catalog.
            self.task_contexts.ensure(trigger.id, create_after_unload=False)
            self._last_messages_meta.value = None
            messages = self._messages(trigger.id)
            meta = getattr(self._last_messages_meta, "value", None)
            if meta is not None and meta[0] == trigger.id:
                path, tool_results_shrunk = meta[1], meta[2]
            else:
                path, tool_results_shrunk = (), True
            latest_trigger = (
                path[-1]
                if path and path[-1].id == trigger.id
                else self.store.get_node(self.tree.id, trigger.id)
            )
            latest_value = (
                latest_trigger.value
                if isinstance(latest_trigger.value, Mapping)
                else {}
            )
            raw_retry_state = latest_value.get(_MODEL_RESPONSE_RETRY_STATE_KEY)
            retry_state = (
                raw_retry_state
                if isinstance(raw_retry_state, Mapping)
                else {}
            )
            correction = retry_state.get("correction")
            if isinstance(correction, Mapping):
                messages.append({
                    "role": "user",
                    "content": json.dumps(
                        dict(correction),
                        ensure_ascii=False,
                        separators=(",", ":"),
                        sort_keys=True,
                    ),
                })
            active_tc = str(self.task_contexts.field("active") or "").strip()
            raw_identity = self._plugin_context_data.get("model_identity")
            expected_candidate_id = (
                str(raw_identity.get("candidateId") or "").strip()
                if isinstance(raw_identity, Mapping)
                else ""
            )
            expected_model = (
                str(raw_identity.get("model") or "").strip()
                if isinstance(raw_identity, Mapping)
                else ""
            )
            from .context.tool_results import result_session_id

            anchor = extract_usage_anchor(
                path,
                active_task_context_id=active_tc,
                tool_result_service=self._plugin_service_values.get("tool_results"),
                session_id=result_session_id(self._plugin_context_data, self.tree.id),
                context_limit_tokens=self._configured_compaction_limit() or None,
            )
            measurement = measure_context_tokens(
                messages,
                tool_tokens=tool_tokens,
                anchor=anchor,
                active_task_context_id=active_tc,
                expected_model=expected_model,
                expected_candidate_id=expected_candidate_id,
            )
            prepared = _PreparedModelInput(
                trigger_id=trigger.id,
                registry_sync_token=self.registry.sync_token,
                messages=messages,
                tools=tools,
                message_tokens=measurement.message_tokens,
                tool_tokens=measurement.tool_tokens,
                surface_tokens=measurement.surface_tokens,
                compaction_tokens=measurement.tokens,
                routing_tokens=measurement.tokens,
                token_baseline=measurement.baseline,
                anchor=anchor if measurement.baseline == "usage" else None,
                services=dict(self._plugin_service_values),
                tool_results_shrunk=tool_results_shrunk,
            )
            op.finish(
                message_count=len(messages),
                tool_count=len(tools),
                message_tokens=measurement.message_tokens,
                tool_tokens=measurement.tool_tokens,
                surface_tokens=measurement.surface_tokens,
                routing_tokens=prepared.routing_tokens,
                token_baseline=measurement.baseline,
                registry_sync_token=prepared.registry_sync_token,
            )
            return prepared

    @staticmethod
    def _mechanical_compaction_summary(
        messages: list[dict[str, Any]],
    ) -> str:
        for message in messages:
            if message.get("compacted_block") is not True:
                continue
            content = str(message.get("content") or "").strip()
            if content.startswith(COMPACT_BLOCK_PREFIX):
                content = content[len(COMPACT_BLOCK_PREFIX) :].lstrip("\n")
            return content
        return ""

    async def _distill_compacted_messages(
        self,
        messages: list[dict[str, Any]],
        *,
        context_limit: int,
        reserved_tokens: int,
        run_id: str,
        node_id: str,
    ) -> tuple[list[dict[str, Any]], bool, str]:
        mechanical = self._mechanical_compaction_summary(messages)
        if not mechanical:
            return messages, False, "mechanical summary is empty"
        gateway = self._plugin_services().get("model")
        complete = getattr(gateway, "complete", None)
        if not callable(complete):
            return messages, False, "model gateway is unavailable"
        try:
            output = await complete(
                [
                    {
                        "role": "system",
                        "content": (
                            "Distill the mechanically compacted conversation into "
                            "a terse continuation record. Preserve user goals, "
                            "constraints, decisions, concrete file paths, errors, "
                            "and material tool outcomes. Omit bulky raw output and "
                            "do not invent facts. Return only the continuation record."
                        ),
                    },
                    {"role": "user", "content": mechanical},
                ],
                max_tokens=min(
                    8_192,
                    max(1_024, int(max(1, context_limit) * 0.1)),
                ),
                temperature=0.1,
                # Inherit the session route/identity, just like a normal turn.
                # The router defaults to primary and honors its model selection.
                caller="context_compactor",
                session_id=self.tree.id,
                context=PluginContext(
                    workspace=self.workspace,
                    tree=self.store,
                    tree_id=self.tree.id,
                    node_id=node_id,
                    data=self._plugin_data(
                        run_id=run_id,
                        model_call_kind="compaction",
                        user_request=self.current_user_request,
                    ),
                    services=self._plugin_services(),
                ),
            )
            summary = str(output.get("content") or "").strip()
            if not summary:
                return messages, False, "model returned an empty summary"
            distilled = replace_compacted_summary(messages, summary)
            mechanical_tokens = messages_token_estimate(messages) + reserved_tokens
            distilled_tokens = messages_token_estimate(distilled) + reserved_tokens
            if distilled_tokens >= mechanical_tokens:
                return messages, False, "model summary was not smaller"
            return distilled, True, ""
        except Exception as exc:
            failure = getattr(exc, "failure", None)
            detail = str(getattr(failure, "message", "") or exc)
            logger.warning(
                "Context distillation failed for %s; keeping mechanical summary: %s",
                self.tree.id,
                detail,
            )
            return messages, False, detail[:500]

    async def _compact_at_node(self, trigger, **kwargs):
        async with self.task_contexts.serial():
            if not self.task_contexts.field("active"):
                return None, {"compacted": False, "reason": "no_active_context", "before": 0, "after": 0}
            return await self._compact_task_at_node(trigger, **kwargs)

    async def _compact_task_at_node(
        self,
        trigger: ContextNode,
        *,
        context_limit: int,
        force: bool,
        reason: str,
        resume_model: bool,
        prepared: _PreparedModelInput | None = None,
    ) -> tuple[ContextNode | None, dict[str, Any]]:
        limit = max(0, int(context_limit or 0))
        prepared = prepared or self._prepare_model_input(trigger)
        messages, reserved_tokens, before = self._compaction_input(trigger, prepared)
        base_result: dict[str, Any] = {
            "compacted": False,
            "before": before,
            "after": before,
            "limit": limit,
            "reason": reason,
            "node_id": "",
            "distilled": False,
        }
        if not limit and not force:
            base_result["reason"] = "context_limit_unavailable"
            return None, base_result

        # A task body is replaceable even without tool episodes. The current
        # request remains exact while older task-local dialogue may be compacted.
        compact_input = messages
        if len(messages) == 1 and messages[0].get("role") == "user":
            compact_input = [*messages, {"role": "assistant", "content": ""}]
        trigger_ratio = resolve_compaction_trigger_ratio(self._plugin_context_data)
        compacted = compact_messages(
            compact_input, context_limit=limit, force=force, reserved_tokens=reserved_tokens,
            before_tokens=before if compact_input is messages else None,
            trigger_tokens=prepared.compaction_tokens, trigger_ratio=trigger_ratio,
        )
        if not compacted.compacted:
            below_trigger = not force and prepared.compaction_tokens <= int(limit * trigger_ratio)
            base_result["reason"] = "below_trigger" if below_trigger else "nothing_to_compact"
            # A fresh leaf has no compaction to replay. Hash the task document
            # only when a matching child could already exist.
            if not self.store.has_child(self.tree.id, trigger.id) or not any(
                isinstance(child.value, Mapping) and child.value.get("role") == "context_compaction"
                for child in self.store.get_children(self.tree.id, trigger.id)
            ):
                return None, base_result

        compaction_key = self._stable_id(
            "context_compaction",
            ":".join(
                (
                    trigger.id,
                    trigger.updated_at.isoformat(),
                    json.dumps(self.task_contexts.document(), sort_keys=True, ensure_ascii=False),
                    str(limit),
                    reason,
                )
            ),
        )
        try:
            existing = self.store.get_node(self.tree.id, compaction_key)
        except NodeNotFoundError:
            existing = None
        if existing is not None:
            stored = existing.value if isinstance(existing.value, Mapping) else {}
            with self._state_lock:
                self._leaf_id = existing.id
            return existing, {
                "compacted": True,
                "before": int(stored.get("before_tokens") or before),
                "after": int(stored.get("after_tokens") or before),
                "limit": int(stored.get("context_limit") or limit),
                "reason": str(stored.get("reason") or reason),
                "node_id": existing.id,
                "distilled": bool(stored.get("distilled")),
            }

        if not compacted.compacted:
            return None, base_result

        projected = [dict(message) for message in compacted.messages
                     if message.get("role") != "assistant" or message.get("content") or message.get("tool_calls")]
        distilled = False
        distillation_error = ""
        active_ctx = self.task_contexts.field("active")
        if should_distill_compaction(
            self, needs_distillation=compacted.needs_distillation, active_id=active_ctx,
            before=before, message_count=len(messages), limit=limit, force=force,
        ):
            projected, distilled, distillation_error = await self._distill_compacted_messages(
                projected, context_limit=limit, reserved_tokens=reserved_tokens,
                run_id=self._node_run_id(trigger), node_id=trigger.id,
            )
        after = messages_token_estimate(projected) + reserved_tokens
        if after >= before:
            record_distillation_outcome(self, succeeded=False, active_id=active_ctx, before=before, message_count=len(messages), force=force)
            base_result.update(after=after, reason=distillation_error or "compaction_not_smaller", distilled=distilled)
            return None, base_result
        record_distillation_outcome(self, succeeded=True, active_id=active_ctx, before=before, message_count=len(messages), force=force)
        run_id = self._node_run_id(trigger)
        with self._linearized_context_commit():
            if self._transitions.closed or self._is_cancelled(run_id):
                return None, {
                    **base_result,
                    "reason": "cancelled",
                }
            try:
                node = self.store.get_node(self.tree.id, compaction_key)
            except NodeNotFoundError:
                payload: dict[str, Any] = {
                    "role": "context_compaction",
                    "run_id": run_id,
                    "source_node_id": trigger.id,
                    "caused_by": compaction_key,
                    "trigger_model": False,
                    "resume_model": bool(resume_model),
                    "reason": reason,
                    "context_limit": limit,
                    "trigger_tokens": int(limit * trigger_ratio),
                    "reserved_tokens": reserved_tokens,
                    "before_tokens": before,
                    "after_tokens": after,
                    "distilled": distilled,
                    "task_context_id": self.task_contexts.field("active"),
                }
                state = self.task_contexts.read()
                state.pop("catalog_prefix", None)
                doc = state["documents"][state["active"]]
                path = self.store.get_path(self.tree.id, trigger.id)
                doc["covered"] = list(dict.fromkeys([*doc["covered"], *(n.id for n in task_nodes(path, state, state["active"]))]))
                doc["body"] = [{"message": {**m, "role": "user"} if m.get("compacted_block") else m}
                               for m in projected]
                if distillation_error:
                    payload["distillation_error"] = distillation_error
                state["pending_compaction"] = {"node_id": compaction_key, "parent_id": trigger.id, "value": payload}
                self.task_contexts.write(state)
                node = self.task_contexts.recover_compaction()
            self._leaf_id = node.id
        return node, {
            "compacted": True,
            "before": before,
            "after": after,
            "limit": limit,
            "reason": reason,
            "node_id": node.id,
            "distilled": distilled,
        }

    def _compaction_input(
        self,
        trigger: ContextNode,
        prepared: _PreparedModelInput | None,
    ) -> tuple[list[dict[str, Any]], int, int]:
        model_input = prepared or self._prepare_model_input(trigger)
        if model_input.trigger_id != trigger.id:
            raise ValueError("prepared model input does not match compaction trigger")
        path = working_path(self.store, self.tree.id, trigger.id)
        state = path[0].value[TASK_STATE_KEY]
        active = state["active"]
        selected = task_messages(path, state, active, live=True) if active else []
        tool_result_service = self._plugin_services().get("tool_results")
        if tool_result_service is not None and selected:
            from .context.tool_results import project_tool_messages, result_session_id

            selected = project_tool_messages(
                selected,
                service=tool_result_service,
                session_id=result_session_id(self._plugin_context_data, self.tree.id),
                context_limit_tokens=self._configured_compaction_limit(),
            )
        selected_tokens = messages_token_estimate(selected)
        reserved = model_input.tool_tokens + max(0, model_input.message_tokens - selected_tokens)
        return selected, reserved, selected_tokens + reserved

    async def compact_context(
        self,
        *,
        context_limit: int,
    ) -> dict[str, Any]:
        """Force one durable compaction while the Agent is fully idle."""

        with self._transitions.condition:
            transitions_pending = bool(self._transitions.pending)
        with self._state_lock:
            if self._transitions.closed:
                raise RuntimeError(_l("The Agent session is closed.", "Agent 会话已关闭。"))
            if self._status == "awaiting_user":
                raise RuntimeError(_l(
                    "Cannot compact while awaiting a user answer.",
                    "等待用户答复时无法压缩上下文。",
                ))
            if self._status != "idle" or transitions_pending:
                raise RuntimeError(_l(
                    "Manual context compaction requires an idle Agent.",
                    "手动压缩上下文要求 Agent 处于空闲状态。",
                ))
            leaf = self.store.get_node(self.tree.id, self._leaf_id)
            compacting_state = self._set_state_locked(
                "compacting",
                _l("Compacting durable context", "正在压缩持久上下文"),
            )
        self._emit_state_snapshot(compacting_state)
        node: ContextNode | None = None
        try:
            node, result = await self._compact_at_node(
                leaf,
                context_limit=context_limit,
                force=True,
                reason="manual",
                resume_model=False,
            )
        finally:
            with self._state_lock:
                idle_state = self._set_state_locked(
                    "idle",
                    _l("Context compacted", "上下文已压缩")
                    if node
                    else _l("Ready", "就绪"),
                    leaf_id=(node.id if node else leaf.id),
                )
                self._current_user_request = ""
            self._emit_state_snapshot(idle_state)
        return result

    def prepare_retry(self) -> dict[str, str]:
        """Move the in-process leaf before the latest user turn.

        Retrying creates a new ContextTree branch instead of deleting the
        completed branch.  The next :meth:`submit` mounts a fresh user node
        below the previous turn's parent, so a crash before that mount leaves
        the durable conversation untouched and a crash afterwards restores the
        newer branch by timestamp.
        """

        with self._transitions.condition:
            transitions_pending = bool(self._transitions.pending)
        with self._state_lock:
            if self._transitions.closed:
                raise RuntimeError(_l("The Agent session is closed.", "Agent 会话已关闭。"))
            if self._status == "awaiting_user":
                raise RuntimeError(_l(
                    "Cannot retry while awaiting a user answer.",
                    "等待用户答复时无法重试。",
                ))
            if self._status != "idle" or transitions_pending:
                raise RuntimeError(_l(
                    "Retry requires an idle Agent.",
                    "重试要求 Agent 处于空闲状态。",
                ))
            path = self.store.get_path(self.tree.id, self._leaf_id)
            latest_user = self._latest_user_node(path)
            if latest_user is None or latest_user.parent_id is None:
                raise RuntimeError(_l(
                    "The conversation has no user turn to retry.",
                    "会话中没有可重试的用户轮次。",
                ))
            previous_run_id = str(latest_user.value.get("run_id") or "")
            parent_id = str(latest_user.parent_id)
            committed_leaf_id, _ = self.store.committed_state(self.tree.id)
            if not committed_leaf_id and self._leaf_id != self.tree.root_id:
                # Trees created before the commit-pointer migration still have
                # one public branch.  Capture it before creating the first
                # post-migration retry sibling.
                current_run_id = self._node_run_id(path[-1])
                if current_run_id:
                    self.store.commit_state(
                        self.tree.id,
                        self._leaf_id,
                        current_run_id,
                    )
            state = self._set_state_locked(
                "idle",
                _l("Ready to retry", "已准备重试"),
                leaf_id=parent_id,
            )
            self._current_user_request = ""
            self._current_run_id = ""
            self._run_permission_user_request = ""
            self._model_calls = 0
        self._emit_state_snapshot(state)
        return {
            "user_node_id": latest_user.id,
            "parent_node_id": parent_id,
            "previous_run_id": previous_run_id,
        }

    def commit_result(self, leaf_id: str, run_id: str) -> None:
        """Mark a terminal/pending branch as accepted by the public host."""

        self.store.commit_state(self.tree.id, leaf_id, run_id)

    async def _context_changed(self, event: HookEvent) -> None:
        change = event.payload
        if getattr(change, "action", "") not in {"mount", "update"}:
            return
        node_id = str(change.node_id)
        if node_id in fast_state(self)["inline_model_starts"]:
            fast_state(self)["inline_model_starts"].discard(node_id)
            return
        try:
            node = working_node(self.store, event.tree_id, node_id, readonly=True)
        except Exception:
            return
        value = node.value if isinstance(node.value, Mapping) else {}
        if value.get("trigger_model") is not True:
            return
        if self._is_run_terminated(self._node_run_id(node)):
            return
        try:
            node = working_node(self.store, event.tree_id, str(change.node_id))
        except Exception:
            return
        self._enqueue_transition("advance", node)

    async def _automatic_compaction(
        self,
        trigger: ContextNode,
        prepared: _PreparedModelInput,
        run_id: str,
    ) -> tuple[ContextNode, _PreparedModelInput, str]:
        with operation(
            logger,
            "cyrene.core.session",
            "compaction_gate",
            tree_id=self.tree.id,
            run_id=run_id,
            node_id=trigger.id,
            before_tokens=prepared.compaction_tokens,
        ) as op:
            limit = self._configured_compaction_limit()
            if not limit:
                op.finish(compacted=False, reason="context_limit_unavailable", limit=0)
                return trigger, prepared, run_id
            trigger_ratio = resolve_compaction_trigger_ratio(self._plugin_context_data)
            if (
                prepared.compaction_tokens + 16 <= int(limit * trigger_ratio)
                and not self.store.has_child(self.tree.id, trigger.id)
            ):
                op.finish(compacted=False, reason="below_trigger", limit=limit)
                return trigger, prepared, run_id
            compacted_node, result = await self._compact_at_node(
                trigger,
                context_limit=limit,
                force=False,
                reason=f"automatic_{int(round(trigger_ratio * 100))}_percent",
                resume_model=True,
                prepared=prepared,
            )
            op.finish(
                compacted=compacted_node is not None,
                reason=str(result.get("reason") or ""),
                limit=int(result.get("limit") or 0),
            )
        if compacted_node is None:
            return trigger, prepared, run_id
        return compacted_node, self._prepare_model_input(compacted_node), self._node_run_id(compacted_node)

    async def _finish_model_failure(
        self,
        trigger: ContextNode,
        result: PluginCallResult,
        run_id: str,
    ) -> None:
        logger.error("Model Plugin call failed: %s", result.error)
        public_message, failure_metadata = _model_failure_projection(
            result.error_details
        )
        failure = self._mount_assistant(
            trigger.id,
            public_message,
            error=True,
            caused_by=self._transition_key(trigger),
            run_id=run_id,
            metadata=failure_metadata,
        )
        if failure is not None:
            await self._finish_terminal(failure, status="failed")

    async def _retry_invalid_model_response(
        self,
        trigger: ContextNode,
        result: PluginCallResult,
        run_id: str,
        transition_key: str,
    ) -> bool:
        """Recover transient/invalid model results through bounded ContextChange Hooks.

        Updating the original trigger gives the retry a new transition key and
        lets the durable ``agent-session-transition`` Hook schedule it.  The
        retry marker lives on that node so restarts and duplicate deliveries
        cannot turn a malformed Provider response into an unbounded loop.
        """

        details = (
            result.error_details
            if isinstance(result.error_details, Mapping)
            else {}
        )
        retry_scope = str(details.get("retry_scope") or "")
        if (
            str(details.get("code") or "") not in {"model_response_invalid", "model_output_truncated", "model_response_incomplete", "model_service_unavailable"}
            or details.get("retryable") is False
            or retry_scope not in {"immediate", "different_arguments"}
        ):
            return False

        with self._linearized_context_commit():
            if self._transitions.closed or self._is_cancelled(run_id):
                return False
            latest = self.store.get_node(self.tree.id, trigger.id)
            if self._transition_key(latest) != transition_key:
                # Another ContextChange already superseded this attempt.  Its
                # Hook delivery owns the next transition, so do not mount a
                # terminal failure for the stale result.
                return True
            value = dict(latest.value) if isinstance(latest.value, Mapping) else {}
            raw_state = value.get(_MODEL_RESPONSE_RETRY_STATE_KEY)
            state = dict(raw_state) if isinstance(raw_state, Mapping) else {}
            try:
                attempts = max(0, int(state.get("attempts") or 0))
            except (TypeError, ValueError):
                attempts = 0
            if attempts >= _MODEL_RESPONSE_INVALID_RETRY_LIMIT:
                return False
            attempt = attempts + 1
            retry_state: dict[str, Any] = {
                "code": str(details.get("code") or "model_response_invalid"),
                "attempts": attempt,
                "limit": _MODEL_RESPONSE_INVALID_RETRY_LIMIT,
                "retry_scope": retry_scope,
            }
            if retry_scope == "different_arguments":
                retry_state["correction"] = _tool_call_correction_payload(
                    details, attempt, state.get("correction")
                )
            value[_MODEL_RESPONSE_RETRY_STATE_KEY] = retry_state
            retrying_state = self._set_state_locked(
                "queued",
                _l(
                    "Retrying model response ({attempt}/{limit})",
                    "正在重试模型响应（{attempt}/{limit}）",
                    attempt=attempt,
                    limit=_MODEL_RESPONSE_INVALID_RETRY_LIMIT,
                ),
                leaf_id=latest.id,
            )
            streamed = transition_key in self._streamed_transition_keys
            self._streamed_transition_keys.discard(transition_key)
            self.store.update_node(self.tree.id, latest.id, value)
        if streamed:
            self._emit_event(
                "assistant.stream.started",
                run_id=run_id,
                node_id=trigger.id,
                data={
                    "reset": True,
                    "sourceId": self._stream_source_ids.get(transition_key, ""),
                    "recovery": str(details.get("code") or "model_response_invalid"),
                    "attempt": attempt,
                },
            )
        self._emit_state_snapshot(retrying_state)
        log_operation(
            logger,
            "cyrene.core.session",
            "retry_model_response",
            phase="queued",
            tree_id=self.tree.id,
            run_id=run_id,
            node_id=trigger.id,
            failure_kind=str(details.get("code") or "model_response_invalid"),
            retry_scope=retry_scope,
            attempt=attempt,
            limit=_MODEL_RESPONSE_INVALID_RETRY_LIMIT,
        )
        return True

    def _assistant_model_value(
        self, output: Mapping[str, Any], calls: list[Any], *,
        streamed: bool, transition_key: str, run_id: str, batch_key: str,
        prepared: _PreparedModelInput | None = None,
        task_context_id: str | None = None,
    ) -> dict[str, Any]:
        model_name = str(output.get("model") or self.model_plugin)
        model_identity = self._json_value(
            output.get("model_identity") or {}
        )
        usage = self._json_value(output.get("usage") or {})
        payload: dict[str, Any] = {
            "role": "assistant",
            "content": str(output.get("content") or ""),
            "reasoning": str(output.get("reasoning") or ""),
            "reasoning_details": output.get("reasoning_details") or [],
            "tool_calls": calls,
            "model": model_name,
            "model_identity": model_identity,
            "usage": usage,
            "model_observation_id": str(
                output.get("observation_node_id") or ""
            ),
            "model_latency_ms": self._json_value(
                output.get("latency_ms") or 0.0
            ),
            "finish_reason": str(output.get("finish_reason") or ""),
            "response_id": str(output.get("response_id") or ""),
            "streamed": streamed,
            "stream_source_id": self._stream_source_ids.get(transition_key, ""),
            "run_id": run_id,
            "caused_by": transition_key,
            "batch_key": batch_key,
        }
        if prepared is not None:
            candidate_id = (
                str(model_identity.get("candidateId") or "").strip()
                if isinstance(model_identity, Mapping)
                else ""
            )
            payload["token_meter_sample"] = build_token_meter_sample(
                usage,
                message_tokens=prepared.message_tokens,
                tool_tokens=prepared.tool_tokens,
                model=model_name,
                candidate_id=candidate_id,
                task_context_id=str(task_context_id or ""),
            )
        return payload

    async def _prepare_hook_model_actions(self, trigger, run_id, prepared):
        previous = trigger.value.get("hook_model_actions", [])
        actions = [*previous, *self.hook_actions.take("model", trigger.id)]
        if not actions and "hook_model_actions" not in trigger.value:
            return prepared
        gate = combine_decisions(actions)
        if gate.get("decision") == "block":
            terminal = self._mount_assistant(trigger.id, gate["reason"], error=True,
                                             caused_by=self._transition_key(trigger), run_id=run_id)
            if terminal is not None:
                await self._finish_terminal(terminal, status="failed")
            return None
        if gate.get("decision") == "ask":
            question_id = self._stable_id("question", trigger.id)
            question = {
                **gate["question"], "id": question_id, "round_id": run_id,
                "original_user_message": self.current_user_request,
            }
            # Reuse the normal durable user-question flow without inventing a
            # model tool call. Resume the same operation with its reviewed edits.
            with self._linearized_context_commit():
                if self._is_cancelled(run_id):
                    return None
                node = self.store.mount(self.tree.id, trigger.id, {
                    "role": "tool_results", "run_id": run_id, "results": [],
                    "trigger_model": False, "pending_question": question,
                    "hook_model_actions": [a for a in actions if a.get("decision") != "ask"],
                    "task_context_id": trigger.value.get("task_context_id"),
                }, node_id=self._stable_id("hook_question", trigger.id))
                state = self._set_state_locked("awaiting_user", question["text"], leaf_id=node.id)
            self._emit_state_snapshot(state)
            return None
        patch = gate.get("arguments", {})
        messages = list(patch.get("messages", prepared.messages))
        tools = list(patch.get("tools", prepared.tools))
        # Hooks may narrow the visible tool catalog; tool authority still comes
        # from the runtime registry and its normal permission review.
        if any(tool not in prepared.tools for tool in tools):
            raise ValueError("Hook model tools must belong to the current model tool catalog")
        for action in actions:
            if action.get("context"):
                messages.append({"role": "user", "content": action["context"]})
        pending = trigger.value.get("pending_question", {})
        if "hook_model_actions" in trigger.value and pending.get("answer"):
            messages.append({"role": "user", "content": pending["text"] + "\n" + pending["answer"]})
        message_tokens = messages_token_estimate(messages)
        tool_tokens = estimate_tool_definitions_tokens(tools)
        measurement = project_anchored_tokens(
            message_tokens=message_tokens,
            tool_tokens=tool_tokens,
            anchor=prepared.anchor,
        )
        return replace(prepared, messages=messages, tools=tools, message_tokens=measurement.message_tokens,
                       tool_tokens=measurement.tool_tokens, surface_tokens=measurement.surface_tokens,
                       compaction_tokens=measurement.tokens, routing_tokens=measurement.tokens,
                       token_baseline=measurement.baseline,
                       anchor=prepared.anchor if measurement.baseline == "usage" else None)

    async def _prepare_advance_input(self, trigger, run_id):
        with model_read_scope(self.store, self.tree.id):
            prepared = self._prepare_model_input(trigger)
            model_start_runtime = {
                "prepared_model_input": prepared,
                "trigger_node": trigger,
                "resuming_hook_question": "hook_model_actions" in trigger.value,
            }
            contributions = await self.hooks.model_start_mounts({
                "node_id": trigger.id, "run_id": run_id,
            }, runtime=model_start_runtime)
            mounts = self._contribution_mounts(
                contributions, system_kind="model_system", ordinary_kind="model_context",
                system_source="ModelStart", ordinary_source="ModelStart", lifecycle="model",
            )
            # Plugins may replace the prepared snapshot after offloading task data.
            prepared = model_start_runtime["prepared_model_input"]
            if mounts:
                if can_inline_model_start(mounts):
                    trigger, prepared = apply_inline_model_start(self, trigger, run_id, prepared, mounts)
                else:
                    self._mount_context_nodes(trigger, run_id, mounts)
                    return None
            trigger_value = trigger.value if isinstance(trigger.value, Mapping) else {}
            if trigger_value.get("role") not in {
                "context_compaction",
                "context_reflection",
            }:
                trigger, prepared, run_id = await self._automatic_compaction(
                    trigger, prepared, run_id
                )
            return trigger, prepared, run_id

    async def _race_with_guidance(
        self,
        work_task: asyncio.Task[Any],
        guidance_service: Any | None,
    ) -> tuple[bool, Any]:
        """Race one async task against loop-neutral guidance wakeup.

        Returns ``(interrupted_by_guidance, result)``. When interrupted, ``work_task``
        is already cancelled and awaited before returning.
        """

        if guidance_service is None:
            try:
                return False, await work_task
            except BaseException:
                if not work_task.done():
                    work_task.cancel()
                    await asyncio.gather(work_task, return_exceptions=True)
                raise
        wait_task: asyncio.Task[bool] = asyncio.create_task(guidance_service.wait())
        try:
            await asyncio.wait(
                (work_task, wait_task),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if wait_task.done() and bool(wait_task.result()) and not work_task.done():
                work_task.cancel()
                await asyncio.gather(work_task, return_exceptions=True)
                return True, None
            if not wait_task.done():
                wait_task.cancel()
                await asyncio.gather(wait_task, return_exceptions=True)
            return False, await work_task
        except BaseException:
            pending_tasks = [
                task
                for task in (work_task, wait_task)
                if not task.done()
            ]
            for task in pending_tasks:
                task.cancel()
            if pending_tasks:
                await asyncio.gather(*pending_tasks, return_exceptions=True)
            raise

    def _select_remaining_question(self, node, value):
        """Surface the next unanswered result of the original batch, if any."""
        results = value["results"]
        if not results:
            return
        parent = self.store.get_node(self.tree.id, node.parent_id)
        now = datetime.now(timezone.utc).isoformat()
        pending = self._pending_question_from_results(
            parent.value.get("tool_calls", []),
            tuple(self._restored_result({**item, "time": item.get("time") or now})
                  for item in results),
            run_id=self._node_run_id(node),
        )
        if pending:
            value["pending_question"] = pending
            value["trigger_model"] = False

    async def _resume_permission_call(self, trigger: ContextNode) -> None:
        node = self.store.get_node(self.tree.id, trigger.id)
        value = dict(node.value)
        receipt = trigger.value["resume_permission_call"]
        if value.get("resume_permission_call") != receipt:
            return
        run_id = self._node_run_id(node)
        answered = value["pending_question"]
        assistant = self.store.get_node(self.tree.id, node.parent_id)
        source = next(call for call in assistant.value["tool_calls"] if call["id"] == answered["call_id"])
        call = self._plugin_call_from_record(source)
        saved = self.store.effect_results(self.tree.id, node.id).get(receipt)
        if saved is None:
            async def pre_tool_context(contributions):
                await self._apply_pre_tool_context(assistant, contributions)

            context = PluginContext(
                workspace=self.workspace, tree=self.store, tree_id=self.tree.id, node_id=assistant.id,
                hooks=self.hooks, data=self._plugin_data(run_id=run_id, model_call_kind="tool",
                                                         user_request=self.current_user_request),
                services={**self._plugin_services(), "pre_tool_context": pre_tool_context},
            )
            self._set_state("tools", _l("Executing approved operation", "正在执行已批准的操作"), leaf_id=node.id)
            with self._permission_grants.for_resumed_call(value["replay_grants"]):
                results = await self.batch.run(
                    (call,), context,
                    before_execute=lambda item: self._claim_effect(node.id, item, receipt_id=receipt),
                )
            result = results[0]
            saved = self._stored_result(result)
            self.store.save_effect_result(self.tree.id, node.id, receipt, saved)
        else:
            result = self._restored_result(saved)

        stored = self._tool_result_values(assistant.id, {call.id: source}, (result,))[0]
        with self._linearized_context_commit():
            if self._transitions.closed or self._is_cancelled(run_id):
                return
            value["results"] = [
                stored if item["call_id"] == call.id else item for item in value["results"]
            ]
            del value["resume_permission_call"]
            self._select_remaining_question(node, value)
            if value["trigger_model"] or value["pending_question"]["call_id"] != call.id:
                del value["replay_grants"]
            self.store.update_node(self.tree.id, node.id, value)
            state = self._set_state_locked(
                "queued" if value["trigger_model"] else "awaiting_user",
                _l("Tool result ready", "工具执行结果已就绪") if value["trigger_model"]
                else value["pending_question"]["text"], leaf_id=node.id,
            )
        self._emit_event("tool.completed", run_id=run_id, node_id=assistant.id,
                         time=result.time, data={**saved, **stored})
        self._emit_state_snapshot(state)

    async def _advance(self, trigger: ContextNode) -> None:
        run_id = self._node_run_id(trigger)
        if self._is_cancelled(run_id):
            return
        if trigger.value.get("resume_permission_call"):
            await self._resume_permission_call(trigger)
            return
        existing = self._transition_assistant(trigger)
        if existing is not None:
            calls = (
                existing.value.get("tool_calls")
                if isinstance(existing.value, Mapping)
                else None
            )
            if calls:
                await self._continue_tools(existing)
            else:
                await self._finish_success(existing)
            return
        guidance_service = self._guidance_service()
        if (
            guidance_service is not None
            and bool(guidance_service.has_pending)
        ):
            guidance_events = await self._collect_guidance()
            if guidance_events:
                mounted_guidance = await self._mount_guidance(
                    trigger,
                    guidance_events,
                    run_id=run_id,
                )
                if mounted_guidance is not None:
                    return
        model_input = await self._prepare_advance_input(trigger, run_id)
        if model_input is None:
            return
        trigger, prepared, run_id = model_input
        prepared = await self._prepare_hook_model_actions(trigger, run_id, prepared)
        if prepared is None:
            return
        if self._is_cancelled(run_id):
            return
        with self._state_lock:
            if self._transitions.closed or self._is_cancelled(run_id):
                return
            self._model_calls += 1
            count = self._model_calls
        if self._max_model_calls is not None and count > self._max_model_calls:
            failure = self._mount_assistant(
                trigger.id,
                "Stopped because the model-call limit for this user turn was reached.",
                error=True,
                caused_by=self._transition_key(trigger),
                run_id=run_id,
            )
            if failure is not None:
                await self._finish_terminal(failure, status="failed")
            return

        with self._state_lock:
            if self._transitions.closed or self._is_cancelled(run_id):
                return
            if self._max_model_calls is None:
                detail = _l(
                    "Calling {model} (call {count})",
                    "正在调用 {model}（第 {count} 次）",
                    model=self.model_plugin,
                    count=count,
                )
            else:
                detail = _l(
                    "Calling {model} ({count}/{limit})",
                    "正在调用 {model}（{count}/{limit}）",
                    model=self.model_plugin,
                    count=count,
                    limit=self._max_model_calls,
                )
            model_state = self._set_state_locked("model", detail)
        self._emit_state_snapshot(model_state)
        arguments = {
            "messages": prepared.messages,
            "tools": prepared.tools,
        }
        transition_key = self._transition_key(trigger)
        model_services = {
            **prepared.services,
            "model_stream": self._model_stream_sink(
                run_id=run_id,
                trigger_id=trigger.id,
                transition_key=transition_key,
            ),
        }
        model_context = PluginContext(
            workspace=self.workspace,
            tree=self.store,
            tree_id=self.tree.id,
            node_id=trigger.id,
            data=self._plugin_data(
                run_id=run_id,
                model_call_kind="agent",
                user_request=self.current_user_request,
                prepared_request_tokens=prepared.routing_tokens,
            ),
            services=model_services,
        )
        self._emit_event(
            "model.requested",
            run_id=run_id,
            node_id=trigger.id,
            data={"model": self.model_plugin, "call": count},
        )
        model_task = asyncio.create_task(
            self.runtime.call(
                self.model_plugin,
                arguments,
                model_context,
                _owned_arguments=True,
            )
        )
        try:
            interrupted, result = await self._race_with_guidance(
                model_task, guidance_service
            )
            if interrupted:
                # Guidance cancels this model attempt, not the run or its
                # tools. Close its visible output before mounting guidance.
                await model_services["model_stream"]({
                    "type": "stream_cancelled", "reason": "user_guidance",
                })
                with self._state_lock:
                    self._streamed_transition_keys.discard(transition_key)
                guidance_events = await self._collect_guidance()
                if guidance_events:
                    guidance_parent = self._mount_interrupted_assistant_prefix(
                        trigger,
                        model_services["model_stream"],
                        guidance_events,
                        run_id=run_id,
                        transition_key=transition_key,
                    )
                    mounted_guidance = await self._mount_guidance(
                        guidance_parent,
                        guidance_events,
                        run_id=run_id,
                    )
                    if mounted_guidance is not None:
                        return
                result = await self.runtime.call(
                    self.model_plugin,
                    arguments,
                    model_context,
                    _owned_arguments=True,
                )
        except BaseException:
            with self._state_lock:
                self._streamed_transition_keys.discard(transition_key)
            raise
        if self._is_cancelled(run_id):
            return
        if not result.success or not isinstance(result.value, Mapping):
            if await self._retry_invalid_model_response(
                trigger,
                result,
                run_id,
                transition_key,
            ):
                return
            await self._finish_model_failure(trigger, result, run_id)
            return
        output = dict(result.value)
        calls = output.get("tool_calls")
        invalid_calls = calls is not None and not isinstance(calls, list)
        ids: set[str] = set()
        for call in calls if isinstance(calls, list) else []:
            if (not isinstance(call, Mapping)
                or not isinstance(call.get("id"), str) or not call["id"]
                or call["id"] in ids
                or not isinstance(call.get("name"), str) or not call["name"]
                or not isinstance(call.get("arguments", {}), Mapping)):
                invalid_calls = True
                break
            ids.add(call["id"])
        if invalid_calls:
            invalid = replace(result, success=False, value=None,
                error="Invalid tool calls: require unique nonempty IDs, names and object arguments.",
                error_details={"code": "model_response_invalid", "retryable": True, "retry_scope": "different_arguments"},
                failure=PluginFailure(error_code="model_response_invalid",
                    message="Invalid tool call batch; no tools were executed.",
                    retryable=True, retry_scope="different_arguments", circuit_scope="none"))
            if not await self._retry_invalid_model_response(trigger, invalid, run_id, transition_key):
                await self._finish_model_failure(trigger, invalid, run_id)
            return
        calls = self._prepare_resource_tool_calls(
            calls if isinstance(calls, list) else []
        )
        with self._state_lock:
            streamed = transition_key in self._streamed_transition_keys
            self._streamed_transition_keys.discard(transition_key)
        batch_key = self._stable_id(
            "batch",
            transition_key
            + json.dumps(calls, ensure_ascii=False, sort_keys=True, default=str),
        )
        control_batch = (
            (bool(calls) and all(call.get("name") in TASK_CONTEXT_TOOLS for call in calls))
            or any(call.get("name") in STANDALONE_CONTEXT_TOOLS for call in calls)
            or self._reflection_call(calls) is not None
        )
        with model_read_scope(self.store, self.tree.id):
            active_owner = self.task_contexts.field("active")
            idle_reply = (
                not calls
                and active_owner is None
                and self.task_contexts.field("idle_after_unload_run_id") == run_id
            )
            owner = (active_owner if (control_batch or idle_reply)
                     else self.task_contexts.ensure(transition_key))
            with self._linearized_context_commit():
                if self._transitions.closed or self._is_cancelled(run_id):
                    return
                assistant = self.store.mount(
                    self.tree.id,
                    trigger.id,
                    {**self._assistant_model_value(
                        output, calls, streamed=streamed, transition_key=transition_key,
                        run_id=run_id, batch_key=batch_key, prepared=prepared,
                        task_context_id=owner,
                    ), "task_context_id": owner, "task_control": control_batch,
                        "answer_complete": not calls},
                    node_id=self._stable_id("assistant", transition_key),
                )
                assistant_state = self._set_state_locked(
                    "tools" if calls else "finalizing",
                    _l("Executing tools", "正在执行工具")
                    if calls
                    else _l("Running SessionEnd hooks", "正在运行 SessionEnd Hook"),
                    leaf_id=assistant.id,
                )
        self._emit_state_snapshot(assistant_state)
        if not calls:
            await self._finish_success(assistant)
            return

        await self._continue_tools(assistant)

    async def _finish_success(self, assistant: ContextNode) -> None:
        """Dispatch terminal lifecycle Hooks exactly once for a successful run."""

        value = assistant.value if isinstance(assistant.value, Mapping) else {}
        await self._finish_terminal(
            assistant,
            status="failed" if value.get("error") is True else "completed",
        )

    async def _finish_terminal(
        self,
        assistant: ContextNode,
        *,
        status: str,
    ) -> None:
        """Dispatch terminal lifecycle Hooks exactly once for any settled run."""

        value = dict(assistant.value) if isinstance(assistant.value, Mapping) else {}
        run_id = str(value.get("run_id") or self.current_run_id)
        terminal_status = str(
            value.get("session_end_status") or status or "completed"
        )
        with self._state_lock:
            if self._transitions.closed or self._is_cancelled(run_id):
                return
            if terminal_status == "failed":
                self._failed_run_ids.add(run_id)
        guidance_service = self._guidance_service()
        driver = self._plugins.driver if self._plugins.owns_driver else None
        # A failed owner cannot consume child results or user guidance in this
        # run. Stop its children before publishing the settled session state;
        # otherwise drain() can turn the failure into an intermediate answer.
        if terminal_status == "failed" and driver is not None:
            driver.request_cancel_all("parent_run_failed")
            await driver.cancel_all("parent_run_failed")
        driver_pending = bool(driver is not None and driver.has_pending_work)
        if terminal_status != "failed" and guidance_service is not None and value.get("intermediate") is not True:
            guidance_events: list[dict[str, Any]] = []
            if driver_pending:
                if bool(guidance_service.has_pending):
                    guidance_events = await self._collect_guidance()
            else:
                guidance_events = await self._collect_guidance(terminal=True)
            if guidance_events:
                mounted_guidance = await self._mount_guidance(
                    assistant,
                    guidance_events,
                    run_id=run_id,
                )
                if mounted_guidance is not None:
                    self._mark_assistant_intermediate(assistant)
                    return
                if not driver_pending:
                    await self._finish_terminal(assistant, status=status)
                    return
        # The answer is already durable. Post-processing has its own receipts
        # and cannot replace that answer with a generic transition error.
        try:
            await self._postprocess_terminal(assistant, terminal_status, run_id)
        except Exception as exc:
            logger.exception("SessionEnd post-processing remains unresolved")
            self._emit_event("session.postprocess_pending", run_id=run_id,
                node_id=assistant.id, data={"stage": "session_end", "error_type": type(exc).__name__})
            self._set_state("idle", _l("Answer saved; post-processing pending", "回答已保存；后处理待恢复"),
                leaf_id=assistant.id)

    async def _postprocess_terminal(self, assistant: ContextNode, terminal_status: str, run_id: str) -> None:
        value = dict(assistant.value)
        if value.get("session_end_complete") is not True:
            receipts = self.store.effect_results(self.tree.id, assistant.id)
            unresolved: set[str] = set()

            def checkpoint(hook_id: str, phase: str) -> bool:
                key = "session_end:" + hook_id
                if phase == "started":
                    previous = receipts.get(key)
                    if previous is not None:
                        if previous.get("phase") != "completed":
                            unresolved.add(hook_id)
                        return False
                    if not self.store.claim_effect(self.tree.id, assistant.id, key, {"phase": "started"}):
                        unresolved.add(hook_id)
                        return False
                else:
                    self.store.save_effect_result(self.tree.id, assistant.id, key, {"phase": phase})
                    if phase != "completed":
                        unresolved.add(hook_id)
                return True

            user_value: Mapping[str, Any] = {}
            user_node_id = ""
            path = request_path(self.store, self.tree.id, assistant.id)
            for node in reversed(path):
                candidate = node.value if isinstance(node.value, Mapping) else {}
                if (
                    candidate.get("role") == "user"
                    and str(candidate.get("run_id") or "") == run_id
                    and candidate.get("runtime_guidance") is not True
                ):
                    user_value = candidate
                    user_node_id = node.id
                    break
                if (
                    candidate.get("role") == "context_reflection"
                    and str(candidate.get("run_id") or "") == run_id
                ):
                    model_context = candidate.get("model_context")
                    model_context = (
                        model_context
                        if isinstance(model_context, Mapping)
                        else {}
                    )
                    reflected_users = model_context.get("user_messages")
                    reflected_users = (
                        reflected_users
                        if isinstance(reflected_users, list)
                        else []
                    )
                    reflected_user = next(
                        (
                            item
                            for item in reversed(reflected_users)
                            if isinstance(item, Mapping)
                            and str(item.get("round_id") or "") == run_id
                        ),
                        None,
                    )
                    if isinstance(reflected_user, Mapping):
                        public_content = str(reflected_user.get("content") or "")
                        user_value = {
                            "content": public_content,
                            "metadata": {
                                "public_user_message": public_content,
                            },
                        }
                        user_node_id = node.id
                        break
            metadata = user_value.get("metadata")
            metadata = metadata if isinstance(metadata, Mapping) else {}
            with self._state_lock:
                if self._transitions.closed or self._is_cancelled(run_id):
                    return
            await self.hooks.session_end(
                {
                    "status": terminal_status,
                    "run_id": run_id,
                    "agent_id": self.agent_id,
                    "parent_agent_id": self.parent_agent_id,
                    "user_request": self.current_user_request
                    or str(user_value.get("content") or ""),
                    "user_node_id": user_node_id,
                    "assistant_node_id": assistant.id,
                    "assistant_text": str(value.get("content") or ""),
                    "model": str(value.get("model") or ""),
                    "model_identity": clone_json_value(dict(value.get("model_identity") or {})),
                    "usage": clone_json_value(dict(value.get("usage") or {})),
                    "metadata": clone_json_value(dict(metadata)),
                },
                checkpoint=checkpoint,
            )
            if unresolved:
                raise RuntimeError("SessionEnd hooks require reconciliation: " + ", ".join(sorted(unresolved)))
        with self._linearized_context_commit():
            if self._transitions.closed or self._is_cancelled(run_id):
                return
            current = self.store.get_node(self.tree.id, assistant.id)
            completed = (
                dict(current.value) if isinstance(current.value, Mapping) else value
            )
            if completed.get("session_end_complete") is not True:
                completed["session_end_complete"] = True
                completed["session_end_status"] = terminal_status
                assistant = self.store.update_node(
                    self.tree.id,
                    assistant.id,
                    completed,
                )
            else:
                assistant = current
            completed_state = self._set_state_locked(
                "idle",
                _l("Complete", "已完成")
                if terminal_status == "completed"
                else _l("Failed", "失败"),
                leaf_id=assistant.id,
            )
            self._current_user_request = ""
        self._emit_state_snapshot(completed_state)



    def _resource_presentation(
        self,
        call: Mapping[str, Any] | None,
        *,
        phase: Literal["started", "completed"],
    ) -> dict[str, Any]:
        if not isinstance(call, Mapping):
            return {}
        try:
            name = str(call.get("resource_plugin_name") or call.get("name") or "")
            self.registry.registered(name)
            plugin = self.registry.resolve(name, agent_id=self.agent_id)
        except Exception:
            return {}
        project_id = str(self._plugin_context_data.get("project_id") or "")
        if not plugin.resource_effects or not project_id:
            return {}
        try:
            locations = workspace_resource_locations(
                plugin.resource_effects,
                dict(call.get("resource_arguments") or call.get("arguments") or {}),
                workspace=self.workspace,
                project_id=project_id,
                phase=phase,
            )
        except Exception:
            logger.warning("Resource presentation unavailable", exc_info=True)
            return {}
        if not locations:
            return {}
        return {
            "locations": list(locations),
            "reveal": bool(call.get("resource_reveal")) and self.agent_id == "main",
            "phase": phase,
        }

    def _prepare_resource_tool_calls(self, calls: Sequence[Any]) -> list[Any]:
        """Persist the Runtime's canonical call and host-only resource metadata."""

        prepared: list[Any] = []
        if not calls:
            return prepared
        prepare_context = PluginContext(
            workspace=self.workspace,
            tree=self.store,
            tree_id=self.tree.id,
            data=self._plugin_data(
                model_call_kind="tool_prepare",
                user_request=self.current_user_request,
            ),
            services=self._plugin_services(),
        )
        for raw in calls:
            if not isinstance(raw, Mapping):
                prepared.append(raw)
                continue
            call = dict(raw)
            provider_arguments_normalized = bool(
                call.pop("arguments_normalized", False)
            )
            provider_nested_arguments_normalized = bool(
                call.pop("nested_arguments_normalized", False)
            )
            call.pop("_arguments_normalized", None)
            call.pop("_nested_arguments_normalized", None)
            call.pop("argument_repairs", None)
            try:
                normalized = self.runtime.normalize_call(
                    PluginCall(
                        name=str(call.get("name") or ""),
                        arguments=dict(call.get("arguments") or {}),
                        id=str(call.get("id") or f"call_{uuid4().hex}"),
                        arguments_normalized=provider_arguments_normalized,
                        nested_arguments_normalized=(
                            provider_nested_arguments_normalized
                        ),
                    ),
                    prepare_context,
                )
                arguments = dict(normalized.arguments)
                argument_repairs = list(normalized.argument_repairs)
                resource_plugin = normalized.effective_plugin
                resource_arguments = dict(normalized.effective_arguments)
                if (
                    normalized.plugin.name == TOOLBOX_PLUGIN_NAME
                    and str(arguments.get("operation") or "") == "invoke"
                ):
                    resource_arguments, reveal = split_resource_reveal(
                        resource_arguments,
                        effects=resource_plugin.resource_effects,
                        allow_reveal=self.agent_id == "main",
                    )
                    arguments["arguments"] = resource_arguments
                else:
                    arguments, reveal = split_resource_reveal(
                        arguments,
                        effects=normalized.plugin.resource_effects,
                        allow_reveal=self.agent_id == "main",
                    )
                    resource_arguments = arguments
            except Exception:
                prepared.append(call)
                continue
            call["arguments"] = arguments
            call["_arguments_normalized"] = True
            call["_nested_arguments_normalized"] = (
                normalized.call.nested_arguments_normalized
            )
            if argument_repairs:
                call["argument_repairs"] = argument_repairs
            if resource_plugin.resource_effects:
                call["resource_plugin_name"] = resource_plugin.name
                call["resource_arguments"] = resource_arguments
                call["resource_reveal"] = reveal
                presentation = self._resource_presentation(call, phase="started")
                if presentation:
                    call["presentation"] = presentation
            prepared.append(call)
        return prepared

    def _claim_effect(self, assistant_id: str, call: PluginCall, *, receipt_id: str = "") -> PluginCallResult | None:
        failure = PluginFailure("tool_execution_unknown",
            "A previous execution started but has no durable result. Do not replay; reconcile external state.",
            retryable=False, retry_scope="never", circuit_scope="none")
        unknown = PluginCallResult(call.id, call.name, False, None, failure.message,
            datetime.now(timezone.utc), failure,
            {"code": failure.error_code, "retryable": False, "retry_scope": "never", "replay_safe": False})
        if self.store.claim_effect(self.tree.id, assistant_id, receipt_id or call.id, self._stored_result(unknown)):
            return None
        return unknown

    def _tool_result_origin(self, result: PluginCallResult, assistant_id: str) -> dict[str, Any]:
        if not result.pack_id:
            return {}
        return {"plugin_origin": {
            "pack_id": result.pack_id,
            "project_id": str(self._plugin_context_data.get("project_id") or ""),
            "instance_id": self._stable_id("tool", json.dumps([self.tree.id, assistant_id, result.call_id])),
        }}

    def _persist_effect_result(
        self,
        assistant_id: str,
        result: PluginCallResult,
        *,
        source_call: Mapping[str, Any] | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        if source_call is None or run_id is None:
            with self._state_lock:
                node = self.store.get_node(self.tree.id, assistant_id)
                value = dict(node.value) if isinstance(node.value, Mapping) else {}
                calls = value.get("tool_calls")
                calls = calls if isinstance(calls, list) else []
                if source_call is None:
                    source_call = next(
                        (
                            call
                            for call in calls
                            if isinstance(call, Mapping)
                            and str(call.get("id") or "") == result.call_id
                        ),
                        None,
                    )
                if run_id is None:
                    run_id = str(value.get("run_id") or "")
        stored_result = self._stored_result(result)
        stored_result.update(self._tool_result_origin(result, assistant_id))
        presentation = self._resource_presentation(
            source_call,
            phase="completed",
        )
        if presentation:
            stored_result["presentation"] = presentation
        with self._state_lock:
            self.store.save_effect_result(
                self.tree.id,
                assistant_id,
                result.call_id,
                stored_result,
            )
        self._emit_event(
            "tool.completed",
            run_id=run_id,
            node_id=assistant_id,
            time=result.time,
            data=stored_result,
        )
        return stored_result

    def _reflection_call(
        self,
        calls: list[Any],
    ) -> Mapping[str, Any] | None:
        """Return the first Plugin-declared context-reflection control call."""

        for raw_call in calls:
            if not isinstance(raw_call, Mapping):
                continue
            try:
                name = str(raw_call.get("name") or "")
                self.registry.registered(name)
                plugin = self.registry.resolve(name, agent_id=self.agent_id)
            except Exception:
                continue
            if str(plugin.metadata.get("session_transition") or "") == (
                "deep_reflection"
            ):
                return raw_call
        return None

    def _context_control_error(self, assistant, calls, message):
        self.store.update_node(self.tree.id, assistant.id, {**assistant.value, "task_control": True})
        node = self.store.mount(self.tree.id, assistant.id, {
            "role": "tool_results", "run_id": self._node_run_id(assistant),
            "trigger_model": True, "task_control": True,
            "task_context_id": assistant.value.get("task_context_id"),
            "results": [{"call_id": c.get("id"), "name": c.get("name"),
                         "success": False, "error": message, "value": None} for c in calls],
        }, node_id=self._stable_id("tool_results", str(assistant.value.get("batch_key"))))
        self._set_state("model", message, leaf_id=node.id)

    async def _continue_reflection(self, assistant, call):
        """Use the existing reflection service, replacing only the active document."""
        from dataclasses import replace
        async with self.task_contexts.serial():
            state = self.task_contexts.read()
            active = state["active"]
            if not active:
                self._context_control_error(assistant, [call], "No active task context to reflect")
                return
            run_id = self._node_run_id(assistant)
            path = self.store.get_path(self.tree.id, assistant.id)
            from .context.tasks import archived_calls, historical_assistant
            owned = task_nodes(path, state, active)
            current_user = next((n.id for n in reversed(path) if n.value.get('role') == 'user'), None)
            source = [n for n in path if n in owned or n.id == current_user]
            archived = archived_calls(path, state['documents'][active])
            source = [replace(n, value=historical_assistant(n.value))
                      if n.value.get('role') == 'assistant' and n.id in archived else n
                      for n in source
                      if n.value.get('role') != 'tool_results' or n.parent_id not in archived]
            doc = state["documents"][active]
            task_text = json.dumps(task_messages(path, state, active), ensure_ascii=False)
            source.append(replace(assistant, id=assistant.id + ":task-data", value={
                "role": "assistant", "content": "[Current task data]\n" + task_text}))
            services = self._plugin_services()
            service = services.get("deep_reflection")
            self._set_state("reflecting", _l("Reflecting on task context", "正在反思任务上下文"), leaf_id=assistant.id)
            receipt = "reflect:" + assistant.id
            if receipt not in state["receipts"]:
                try:
                    if not callable(getattr(service, "reflect", None)):
                        raise RuntimeError("deep_reflect Plugin service is unavailable")
                    pack = await service.reflect(source, dict(call.get("arguments") or {}), PluginContext(
                        workspace=self.workspace, tree=self.store, tree_id=self.tree.id,
                        node_id=assistant.id, hooks=self.hooks,
                        data={**self._plugin_data(run_id=run_id, model_call_kind="deep_reflection",
                                                 user_request=self.current_user_request), "task_context_id": active},
                        services=services))
                    if (not isinstance(pack, Mapping)
                        or not isinstance(pack.get("rendered_model_context"), str)
                        or not pack["rendered_model_context"].strip()):
                        raise ValueError("deep_reflect returned an empty or invalid context pack")
                except (Exception, asyncio.CancelledError) as exc:
                    task = asyncio.current_task()
                    if self._is_cancelled(run_id) or (isinstance(exc, asyncio.CancelledError)
                                                     and task is not None and task.cancelling()):
                        raise
                    logger.warning("deep_reflect failed; preserving task context", exc_info=True)
                    self._context_control_error(assistant, [call],
                        "deep_reflect failed; original task context is unchanged. "
                        "Continue with the existing context or retry reflection. " + str(exc))
                    return
                if self._is_cancelled(run_id):
                    return
                from .context.body import text_entry
                doc["body"] = [text_entry(str(pack.get("rendered_model_context") or ""))]
                doc["covered"] = list(dict.fromkeys([*doc["covered"], *(n.id for n in task_nodes(path, state, active))]))
                state["receipts"][receipt] = {"context_id": active}
                self.task_contexts.write(state)
                self._persist_auxiliary_model_usage(assistant.id, {"usage": pack.get("reflection_usage", {})})
            # Keep an ordinary tool handshake; never replace the public tree.
            updated = self.store.get_node(self.tree.id, assistant.id)
            self.store.update_node(self.tree.id, assistant.id, {**updated.value, "task_control": True})
            node = self.store.mount(self.tree.id, assistant.id, {
                "role": "tool_results", "run_id": run_id, "trigger_model": True,
                "task_control": True, "task_context_id": active,
                "results": [{"call_id": call.get("id"), "name": call.get("name"),
                             "success": True, "value": {"context_id": active, "reflected": True}, "error": ""}],
            }, node_id=self._stable_id("tool_results", str(assistant.value.get("batch_key"))))
            self._set_state("model", _l("Task reflection saved", "任务反思已保存"), leaf_id=node.id)

    async def _apply_pre_tool_context(
        self, assistant: ContextNode, contributions: list[dict[str, Any]],
    ) -> None:
        run_id = self._node_run_id(assistant)
        if self._is_cancelled(run_id):
            raise asyncio.CancelledError()
        node = self.store.get_node(self.tree.id, assistant.id)
        receipts = node.value.get("pre_tool_replies", ())
        handled = {key for receipt in receipts for key in receipt["keys"]}
        pending = []
        keys = []
        for item in contributions:
            key = self._stable_id("pre_tool", json.dumps(item, sort_keys=True, ensure_ascii=False))
            if key not in handled:
                pending.append(item)
                keys.append(key)
        if not pending:
            return

        # Project the same active conversation, leaving out the unanswered tool
        # call. Providers require each tool call to be followed by its results.
        messages = self._messages(assistant.parent_id or self.tree.root_id)
        if node.value.get("content"):
            messages.append({"role": "assistant", "content": node.value["content"]})
        for receipt in receipts:
            messages.append({"role": "user", "content": receipt["prompt"]})
            if receipt["content"]:
                messages.append({"role": "assistant", "content": receipt["content"]})
        prompt = "PreToolUse instructions for these calls:\n" + json.dumps(pending, ensure_ascii=False)
        messages.append({
            "role": "user",
            "content": prompt + "\nApply these instructions now. The runtime handles the tool calls. "
                       "Return only the text to say to the user before execution. "
                       "Leave the reply empty if no user-facing text is needed.",
        })
        with self._state_lock:
            if self._max_model_calls is not None and self._model_calls >= self._max_model_calls:
                raise RuntimeError("PreToolUse context reached the model-call limit before tool execution.")
            self._model_calls += 1
        result = await self.runtime.call(
            self.model_plugin, {"messages": messages, "tools": []},
            PluginContext(workspace=self.workspace, tree=self.store, tree_id=self.tree.id,
                          node_id=node.id, services=self._plugin_services(),
                          data=self._plugin_data(run_id=run_id, model_call_kind="pre_tool_context",
                                                 user_request=self.current_user_request)),
        )
        if self._is_cancelled(run_id):
            raise asyncio.CancelledError()
        if not result.success or not isinstance(result.value, Mapping):
            raise RuntimeError(f"PreToolUse context model failed: {result.error}")
        if result.value.get("tool_calls"):
            raise ValueError("PreToolUse context requires a text reply before executing the pending tools.")
        content = str(result.value.get("content") or "").strip()
        when = datetime.now(timezone.utc)
        receipt_id = self._stable_id("pre_tool_reply", node.id + "|".join(keys))
        with self._linearized_context_commit():
            if self._transitions.closed or self._is_cancelled(run_id):
                raise asyncio.CancelledError()
            latest = dict(self.store.get_node(self.tree.id, node.id).value)
            latest["pre_tool_replies"] = [*latest.get("pre_tool_replies", ()), {
                "keys": keys, "id": receipt_id, "time": when.isoformat(),
                "prompt": prompt, "content": content,
            }]
            self.store.update_node(self.tree.id, node.id, latest)
        self._persist_auxiliary_model_usage(node.id, result.value, kind="pre_tool_context")
        if content:
            self._emit_event("assistant.pre_tool_reply", run_id=run_id, node_id=receipt_id,
                             time=when, data={"content": content})

    @staticmethod
    def _plugin_call_from_record(call: Mapping[str, Any]) -> PluginCall:
        return PluginCall(
            name=str(call.get("name") or ""),
            arguments=dict(call.get("arguments") or {}),
            id=str(call.get("id") or f"call_{uuid4().hex}"),
            arguments_normalized=bool(call.get("_arguments_normalized")),
            nested_arguments_normalized=bool(
                call.get("_nested_arguments_normalized")
            ),
            argument_repairs=tuple(
                dict(repair)
                for repair in (call.get("argument_repairs") or ())
                if isinstance(repair, Mapping)
            ),
        )

    async def _continue_tools(self, assistant: ContextNode) -> None:
        run_id = self._node_run_id(assistant)
        if self._is_cancelled(run_id):
            return
        existing_result = self._batch_result_node(assistant)
        if existing_result is not None:
            pending = self._pending_from_node(existing_result)
            with self._state_lock:
                if self._transitions.closed or self._is_cancelled(run_id):
                    return
                if pending is not None:
                    restored_state = self._set_state_locked(
                        "awaiting_user",
                        str(
                            pending.get("text")
                            or _l("Waiting for user answer", "正在等待用户答复")
                        ),
                        leaf_id=existing_result.id,
                    )
                else:
                    restored_state = self._set_state_locked(
                        "model",
                        _l(
                            "Tool results restored; waiting for model",
                            "工具结果已恢复，正在等待模型",
                        ),
                        leaf_id=existing_result.id,
                    )
            self._emit_state_snapshot(restored_state)
            if pending is None and self._transition_assistant(existing_result) is None:
                self._enqueue_transition("advance", existing_result)
            return

        value = assistant.value if isinstance(assistant.value, Mapping) else {}
        calls = value.get("tool_calls")
        calls = calls if isinstance(calls, list) else []

        reflection_call = self._reflection_call(calls)
        if len(calls) != 1 and (reflection_call is not None or any(c.get("name") in STANDALONE_CONTEXT_TOOLS for c in calls)):
            self._context_control_error(assistant, calls, "Context management and deep_reflect must be called alone; no tools in this batch were executed.")
            return
        if reflection_call is not None:
            await self._continue_reflection(assistant, reflection_call)
            return

        plugin_calls = tuple(
            self._plugin_call_from_record(call)
            for call in calls
            if isinstance(call, Mapping)
        )
        if not plugin_calls:
            failure = self._mount_assistant(
                assistant.id,
                _l(
                    "The model returned no valid tool calls.",
                    "模型未返回有效的工具调用。",
                ),
                error=True,
                caused_by=str(value.get("batch_key") or ""),
                run_id=run_id,
            )
            if failure is not None:
                await self._finish_terminal(failure, status="failed")
            return
        completed: dict[str, PluginCallResult] = {}
        persisted_effects = dict(value.get("effect_results") or {})
        persisted_effects.update(
            self.store.effect_results(self.tree.id, assistant.id)
        )
        for call_id, raw in persisted_effects.items():
            if not isinstance(raw, Mapping):
                continue
            try:
                result = self._restored_result(raw)
            except (TypeError, ValueError):
                continue
            if result.call_id == str(call_id):
                completed[str(call_id)] = result
        with self._state_lock:
            if self._transitions.closed or self._is_cancelled(run_id):
                return
            tools_state = self._set_state_locked(
                "tools",
                _l("Reviewing and executing tools", "正在审核并执行工具"),
                leaf_id=assistant.id,
            )
        self._emit_state_snapshot(tools_state)
        pre_tool_lock = asyncio.Lock()

        async def deliver_pre_tool_context(contributions: list[dict[str, Any]]) -> None:
            async with pre_tool_lock:
                await self._apply_pre_tool_context(assistant, contributions)

        call_by_id = {
            str(call.get("id") or ""): call
            for call in calls
            if isinstance(call, Mapping)
        }
        persisted_results: dict[str, dict[str, Any]] = {}

        def on_tool_result(result: PluginCallResult) -> None:
            persisted_results[result.call_id] = self._persist_effect_result(
                assistant.id,
                result,
                source_call=call_by_id.get(result.call_id),
                run_id=run_id,
            )

        baseline_ready = self._plugin_service_values.get("workspace_baseline_ready")
        if callable(baseline_ready):
            await baseline_ready()
            if self._transitions.closed or self._is_cancelled(run_id):
                return

        results = await self.batch.run(
            plugin_calls,
            PluginContext(
                workspace=self.workspace,
                tree=self.store,
                tree_id=self.tree.id,
                node_id=assistant.id,
                hooks=self.hooks,
                data=self._plugin_data(
                    run_id=run_id,
                    model_call_kind="tool",
                    user_request=self.current_user_request,
                ),
                services={**self._plugin_services(), "pre_tool_context": deliver_pre_tool_context},
            ),
            completed=completed,
            on_result=on_tool_result,
            before_execute=lambda call: self._claim_effect(assistant.id, call),
        )
        if self._transitions.closed or self._is_cancelled(run_id):
            return
        batch_key = str(value.get("batch_key") or self._stable_id("batch", assistant.id))
        guidance_service = self._guidance_service()
        guidance_events = (
            await self._collect_guidance()
            if guidance_service is not None and bool(guidance_service.has_pending)
            else []
        )
        pending_question = (
            None
            if guidance_events
            else self._pending_question_from_results(
                calls,
                results,
                run_id=run_id,
            )
        )
        result_values = self._tool_result_values(
            assistant.id,
            call_by_id,
            results,
            cached_stored=persisted_results,
        )
        with self._linearized_context_commit():
            if self._transitions.closed or self._is_cancelled(run_id):
                return
            tool_node = self.store.mount(
                self.tree.id,
                assistant.id,
                {
                    "role": "tool_results",
                    "trigger_model": pending_question is None and not guidance_events,
                    "run_id": run_id,
                    "caused_by": batch_key,
                    "results": result_values,
                    "task_context_id": value.get("task_context_id"),
                    "task_control": value.get("task_control", False),
                    **(
                        {"pending_question": pending_question}
                        if pending_question is not None
                        else {}
                    ),
                },
                node_id=self._stable_id("tool_results", batch_key),
            )
            # Retain execution receipts as the replay fence/audit trail. Their
            # lifetime follows the assistant node (ON DELETE CASCADE), not a
            # fallible cleanup operation on the completion path.
            if pending_question is not None:
                tool_state = self._set_state_locked(
                    "awaiting_user",
                    str(
                        pending_question.get("text")
                        or _l("Waiting for user answer", "正在等待用户答复")
                    ),
                    leaf_id=tool_node.id,
                )
            else:
                tool_state = self._set_state_locked(
                    "model",
                    _l(
                        "Tool results mounted; waiting for model",
                        "工具结果已挂载，正在等待模型",
                    ),
                    leaf_id=tool_node.id,
                )
        self._emit_state_snapshot(tool_state)
        if guidance_events:
            await self._mount_guidance(
                tool_node,
                guidance_events,
                run_id=run_id,
            )

    def _tool_result_values(
        self,
        assistant_id: str,
        call_by_id: Mapping[str, Mapping[str, Any]],
        results: Sequence[PluginCallResult],
        *,
        cached_stored: Mapping[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        values: list[dict[str, Any]] = []
        for item in results:
            cached = cached_stored.get(item.call_id) if cached_stored else None
            if cached is not None:
                stored: dict[str, Any] = {
                    k: v for k, v in cached.items() if k != "time"
                }
            else:
                stored = {
                    **self._tool_result_origin(item, assistant_id),
                    "call_id": item.call_id,
                    "name": item.name,
                    "success": item.success,
                    "value": self._json_value(item.value),
                    "error": item.error,
                    **(
                        {"failure": item.failure.as_dict()}
                        if item.failure is not None
                        else {}
                    ),
                }
                presentation = self._resource_presentation(
                    call_by_id.get(item.call_id),
                    phase="completed",
                )
                if presentation:
                    stored["presentation"] = presentation
            self.task_contexts.reference(stored, call_by_id.get(item.call_id))
            values.append(stored)
        return values

    def _mount_assistant(
        self,
        parent_id: str,
        content: str,
        *,
        error: bool,
        caused_by: str = "",
        run_id: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ContextNode | None:
        node_id = self._stable_id("assistant_error", caused_by) if caused_by else None
        with self._linearized_context_commit():
            effective_run_id = str(run_id or self._current_run_id)
            if self._transitions.closed or self._is_cancelled(effective_run_id):
                return None
            existing = None
            if node_id is not None:
                try:
                    existing = self.store.get_node(self.tree.id, node_id)
                except Exception:
                    pass
            if existing is None:
                value = {
                    "role": "assistant",
                    "content": str(content),
                    "error": bool(error),
                    "run_id": effective_run_id,
                    "caused_by": caused_by,
                }
                if metadata:
                    value.update(clone_json_value(dict(metadata)))
                node = self.store.mount(
                    self.tree.id,
                    parent_id,
                    value,
                    node_id=node_id,
                )
            else:
                node = existing
            terminal_state = self._set_state_locked(
                "finalizing",
                _l("Running SessionEnd hooks", "正在运行 SessionEnd Hook"),
                leaf_id=node.id,
            )
        self._emit_state_snapshot(terminal_state)
        return node

    def _mark_leaf_waiting_for_driver(self, leaf_id: str) -> None:
        # Discarding stale inbox messages can finish the driver without a new
        # turn. In that case the current answer is still the final answer.
        with self._state_lock:
            if self._leaf_id == leaf_id:
                return
        node = self.store.get_node(self.tree.id, leaf_id)
        value = dict(node.value) if isinstance(node.value, Mapping) else {}
        if (
            value.get("role") != "assistant"
            or value.get("tool_calls")
            or value.get("intermediate") is True
        ):
            return
        value["intermediate"] = True
        metadata = getattr(self._plugins.driver, "waiting_metadata", {})
        if isinstance(metadata, Mapping):
            value.update(clone_json_value(dict(metadata)))
        self.store.update_node(self.tree.id, leaf_id, value)

    def _messages_with_path(
        self, node_id: str
    ) -> tuple[list[dict[str, Any]], Sequence[ContextNode], bool]:
        from .context.tool_results import project_tool_messages, result_session_id

        services = self._plugin_services()
        path = (
            working_path(self.store, self.tree.id, node_id)
            if isinstance(self.store, ContextStoreRouter)
            else model_path(self.store, self.tree.id, node_id)
        )
        root = path[0].value if path and isinstance(path[0].value, Mapping) else {}
        policy = root.get("context_projection") or {}
        if isinstance(self.store, ContextStoreRouter) and (
            TASK_STATE_KEY not in root or policy.get("task_context") is False
        ):
            # A plugin observation builder may consume mutable raw tool results.
            path = self.store.get_path(self.tree.id, node_id)
        observation_services = tuple(
            service
            for service in services.values()
            if callable(getattr(service, "build_observation_content", None))
        )
        raw_messages = project_model_messages(
            path,
            observation_services=observation_services,
        )
        tool_result_service = services.get("tool_results")
        if tool_result_service is None:
            return raw_messages, path, False
        projected = project_tool_messages(
            raw_messages,
            service=tool_result_service,
            session_id=result_session_id(self._plugin_context_data, self.tree.id),
            context_limit_tokens=self._configured_compaction_limit(),
        )
        shrunk = projected is not raw_messages and any(
            raw.get("role") == "tool"
            and len(str(proj.get("content") or "")) < len(str(raw.get("content") or ""))
            for raw, proj in zip(raw_messages, projected)
        )
        return projected, path, shrunk

    def _messages(self, node_id: str) -> list[dict[str, Any]]:
        messages, path, shrunk = AgentSession._messages_with_path(self, node_id)
        meta = getattr(self, "_last_messages_meta", None)
        if meta is not None:
            meta.value = (node_id, path, shrunk)
        return messages

    def _persist_auxiliary_model_usage(
        self,
        assistant_id: str,
        output: Mapping[str, Any],
        *, kind: str = "permission",
    ) -> None:
        entry = {
            "kind": kind,
            "usage": self._json_value(output.get("usage") or {}),
            "model": str(output.get("model") or self.model_plugin),
            "model_identity": self._json_value(output.get("model_identity") or {}),
            "response_id": str(output.get("response_id") or ""),
            "model_observation_id": str(output.get("observation_node_id") or ""),
            "model_latency_ms": self._json_value(output.get("latency_ms") or 0.0),
        }
        with self._state_lock:
            try:
                node = self.store.get_node(self.tree.id, assistant_id)
            except NodeNotFoundError:
                return
            value = dict(node.value) if isinstance(node.value, Mapping) else {}
            if value.get("role") != "assistant":
                return
            stored = value.get("auxiliary_usage")
            auxiliary_usage = list(stored) if isinstance(stored, list) else []
            auxiliary_usage.append(entry)
            value["auxiliary_usage"] = auxiliary_usage
            self.store.update_node(self.tree.id, assistant_id, value)

    def _record_permission_review(
        self,
        events: Sequence[HookEvent],
        decisions: Sequence[PermissionDecision],
    ) -> None:
        reviewed_events = tuple(events)
        reviewed_decisions = tuple(decisions)
        if not reviewed_events or len(reviewed_events) != len(reviewed_decisions):
            return
        reviewed_at = datetime.now(timezone.utc)
        with self._state_lock:
            assistant_id = self._leaf_id
            try:
                node = self.store.get_node(self.tree.id, assistant_id)
            except NodeNotFoundError:
                return
            value = dict(node.value) if isinstance(node.value, Mapping) else {}
            if value.get("role") != "assistant":
                return
            calls = value.get("tool_calls")
            calls = calls if isinstance(calls, list) else []
            matched_call_indices: set[int] = set()
            recorded_decisions: list[dict[str, Any]] = []
            for index, (hook_event, decision) in enumerate(
                zip(reviewed_events, reviewed_decisions)
            ):
                payload = (
                    hook_event.payload
                    if isinstance(hook_event.payload, Mapping)
                    else {}
                )
                tool = payload.get("tool") if isinstance(payload, Mapping) else None
                tool = tool if isinstance(tool, Mapping) else {}
                tool_name = str(tool.get("name") or "")
                tool_arguments = dict(tool.get("arguments") or {})
                matched_call: Mapping[str, Any] | None = None
                for call_index, raw_call in enumerate(calls):
                    if (
                        call_index in matched_call_indices
                        or not isinstance(raw_call, Mapping)
                    ):
                        continue
                    if (
                        str(raw_call.get("name") or "") == tool_name
                        and dict(raw_call.get("arguments") or {}) == tool_arguments
                    ):
                        matched_call = raw_call
                        matched_call_indices.add(call_index)
                        break
                if matched_call is None:
                    for call_index, raw_call in enumerate(calls):
                        if (
                            call_index in matched_call_indices
                            or not isinstance(raw_call, Mapping)
                            or str(raw_call.get("name") or "") != tool_name
                        ):
                            continue
                        matched_call = raw_call
                        matched_call_indices.add(call_index)
                        break
                recorded_decisions.append({
                    "index": index,
                    "tool": tool_name,
                    "tool_call_id": str(
                        (matched_call.get("id") or "")
                        if matched_call is not None
                        else ""
                    ),
                    "approved": bool(decision.approve),
                    "rationale": str(decision.rationale),
                })
            stored = value.get("permission_reviews")
            reviews = list(stored) if isinstance(stored, list) else []
            approved_count = sum(
                1 for decision in recorded_decisions if decision["approved"]
            )
            review = {
                "id": self._stable_id(
                    "permission_review",
                    f"{assistant_id}:{len(reviews)}",
                ),
                "approved": approved_count == len(recorded_decisions),
                "approved_count": approved_count,
                "denied_count": len(recorded_decisions) - approved_count,
                "decisions": recorded_decisions,
                "created_at": reviewed_at.isoformat(),
            }
            reviews.append(review)
            value["permission_reviews"] = reviews
            self.store.update_node(self.tree.id, assistant_id, value)
            run_id = str(value.get("run_id") or self._current_run_id)
        self._emit_event(
            "permission.reviewed",
            run_id=run_id,
            node_id=assistant_id,
            time=reviewed_at,
            data=review,
        )

    async def _permission_model(
        self,
        system_prompt: str,
        request: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        with self._state_lock:
            assistant_id = self._leaf_id
            run_id = self._current_run_id
            user_request = self._current_user_request
        decision_tool = (
            PERMISSION_BATCH_DECIDE_TOOL
            if isinstance(request.get("tools"), list)
            else PERMISSION_DECIDE_TOOL
        )
        plugin_data = self._plugin_data(
            run_id=run_id,
            model_call_kind="permission",
            user_request=user_request,
        )
        raw_identity = plugin_data.get("model_identity")
        if isinstance(raw_identity, Mapping):
            from cyrene.plugins.model_router import downgrade_reasoning_effort_to_lowest

            identity = dict(raw_identity)
            if identity.get("reasoningEffort"):
                identity["reasoningEffort"] = downgrade_reasoning_effort_to_lowest(
                    identity.get("reasoningEffort"),
                    identity,
                )
            plugin_data["model_identity"] = identity
        result = await self.runtime.call(
            self.model_plugin,
            {
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {
                        "role": "user",
                        "content": json.dumps(request, ensure_ascii=False, default=str),
                    },
                ],
                "tools": [decision_tool],
                "tool_choice": PERMISSION_DECIDE_TOOL_CHOICE,
            },
            PluginContext(
                workspace=self.workspace,
                tree=self.store,
                tree_id=self.tree.id,
                node_id=assistant_id,
                data=plugin_data,
                services=self._plugin_services(),
            ),
        )
        if not result.success or not isinstance(result.value, Mapping):
            logger.error("Permission model failed: %s", result.error)
            raise RuntimeError(_l(
                "The permission model failed.",
                "权限模型调用失败。",
            ))
        self._persist_auxiliary_model_usage(assistant_id, result.value)
        decisions = [
            call
            for call in result.value.get("tool_calls") or ()
            if isinstance(call, Mapping) and call.get("name") == "decide"
        ]
        if len(decisions) != 1:
            raise RuntimeError(_l(
                "The permission model returned an invalid decision count.",
                "权限模型返回了无效的决策数量。",
            ))
        arguments = decisions[0].get("arguments")
        if not isinstance(arguments, Mapping):
            raise RuntimeError(_l(
                "The permission model returned invalid decision arguments.",
                "权限模型返回了无效的决策参数。",
            ))
        return dict(arguments)

    def request_cancel(self, reason: str = "user_cancelled") -> bool:
        """Request cancellation from any thread and persist a terminal marker."""

        normalized_reason = str(reason or "user_cancelled")
        with self._state_lock:
            if self._transitions.closed:
                log_operation(
                    logger,
                    "cyrene.core.session",
                    "request_cancel",
                    phase="skipped",
                    tree_id=self.tree.id,
                    run_id=self._current_run_id,
                    status=self._status,
                    closed=True,
                    reason=normalized_reason,
                )
                return False
        driver = self._plugins.driver if self._plugins.owns_driver else None
        children_active = bool(driver is not None and driver.has_active)
        if children_active:
            driver.request_cancel_all(normalized_reason)
        with self._linearized_context_commit():
            if (
                self._transitions.closed
                or (self._status == "idle" and not children_active)
                or not self._current_run_id
            ):
                log_operation(
                    logger,
                    "cyrene.core.session",
                    "request_cancel",
                    phase="skipped",
                    tree_id=self.tree.id,
                    run_id=self._current_run_id,
                    status=self._status,
                    closed=self._transitions.closed,
                    reason=normalized_reason,
                    children_cancelled=children_active,
                )
                return children_active
            run_id = self._current_run_id
            parent_id = self._leaf_id
            cancel_id = self._stable_id("cancel", run_id)
            try:
                cancelled = self.store.get_node(self.tree.id, cancel_id)
            except Exception:
                cancelled = self.store.mount(
                    self.tree.id,
                    parent_id,
                    {
                        "role": "assistant",
                        "content": "",
                        "cancelled": True,
                        "cancel_reason": normalized_reason,
                        "run_id": run_id,
                        "caused_by": f"cancel:{run_id}",
                    },
                    node_id=cancel_id,
                )
            self._cancelled_run_ids.add(run_id)
            cancelling_state = self._set_state_locked(
                "cancelling",
                _l("Cancelling", "正在取消"),
                leaf_id=cancelled.id,
            )
            self._current_user_request = ""
        log_operation(
            logger,
            "cyrene.core.session",
            "request_cancel",
            phase="started",
            tree_id=self.tree.id,
            run_id=run_id,
            parent_id=parent_id,
            reason=normalized_reason,
        )
        self._emit_state_snapshot(cancelling_state)

        with self._transitions.condition:
            loop = self._transitions.loop
            task = self._transitions.active_task
            active_run_id = self._transitions.active_run_id
            has_pending = bool(self._transitions.pending)
        if (
            loop is not None
            and task is not None
            and not task.done()
            and active_run_id == run_id
        ):
            loop.call_soon_threadsafe(task.cancel)
            active_task_cancelled = True
        elif not has_pending:
            self._set_state("idle", _l("Cancelled", "已取消"), leaf_id=cancelled.id)
            active_task_cancelled = False
        else:
            active_task_cancelled = False
        log_operation(
            logger,
            "cyrene.core.session",
            "request_cancel",
            phase="completed",
            tree_id=self.tree.id,
            run_id=run_id,
            node_id=cancelled.id,
            reason=normalized_reason,
            active_task_cancelled=active_task_cancelled,
            pending_transitions=has_pending,
        )
        return True

    async def cancel(
        self,
        reason: str = "user_cancelled",
        *,
        timeout: float | None = None,
    ) -> bool:
        """Cancel the active run, notify Stop Hooks, and wait for it to settle."""

        with operation(
            logger,
            "cyrene.core.session",
            "cancel",
            tree_id=self.tree.id,
            run_id=self.current_run_id,
            reason=reason,
            timeout=timeout,
        ) as op:
            with self._state_lock:
                own_run_active = (
                    not self._transitions.closed
                    and self._status != "idle"
                    and bool(self._current_run_id)
                )
            driver = self._plugins.driver if self._plugins.owns_driver else None
            changed = self.request_cancel(reason)
            if not changed:
                op.finish(changed=False)
                return False

            if driver is not None:
                await driver.cancel_all(reason)

            async def settle() -> None:
                await self.hooks.stop(
                    reason,
                    {"run_id": self.current_run_id},
                )
                await asyncio.to_thread(self._wait_for_transitions)

            if own_run_active:
                if timeout is None:
                    await settle()
                else:
                    await asyncio.wait_for(
                        settle(),
                        timeout=max(0.0, float(timeout)),
                    )
                self._set_state("idle", _l("Cancelled", "已取消"))
            op.finish(changed=True, status="idle", leaf_id=self._leaf_id)
            return True

    def final_output(self, run_id: str | None = None) -> dict[str, Any] | None:
        """Return the latest terminal assistant payload for one run."""

        target_run_id = str(run_id or self.current_run_id)
        candidates = []
        for node in run_nodes(self.store, self.tree.id, target_run_id, roles=("assistant",)):
            value = node.value if isinstance(node.value, Mapping) else {}
            if (
                value.get("role") == "assistant"
                and str(value.get("run_id") or "") == target_run_id
                and not value.get("tool_calls")
                and value.get("intermediate") is not True
            ):
                candidates.append(node)
        if not candidates:
            log_operation(
                logger,
                "cyrene.core.session",
                "final_output",
                phase="completed",
                tree_id=self.tree.id,
                run_id=target_run_id,
                found=False,
            )
            return None
        node = max(candidates, key=lambda item: (item.created_at, item.id))
        result = {
            "node_id": node.id,
            **clone_json_value(dict(node.value)),
        }
        log_operation(
            logger,
            "cyrene.core.session",
            "final_output",
            phase="completed",
            tree_id=self.tree.id,
            run_id=target_run_id,
            node_id=node.id,
            found=True,
            output=result,
        )
        return result

    def snapshot(self, *, include_history: bool = True, run_id_filter: str | None = None) -> dict[str, Any]:
        if run_id_filter is not None:
            nodes = run_nodes(self.store, self.tree.id, run_id_filter, inherited=True)
        else:
            nodes = self.store.get_subtree(self.tree.id, self.tree.root_id) if include_history else ()
        with self._state_lock:
            status = self._status
            detail = self._detail
            leaf_id = self._leaf_id
            run_id = self._current_run_id
        event_sequence = self._events.sequence
        # Match drain(): a failed or cancelled leaf cannot drive pending inboxes.
        pending_driver = bool(
            not self._is_run_terminated(run_id)
            and self._plugins.owns_driver
            and self._plugins.driver is not None
            and self._plugins.driver.has_pending_work
        )
        public_status = "running" if status == "idle" and pending_driver else status
        public_detail = (
            str(
                getattr(
                    self._plugins.driver,
                    "pending_detail",
                    _l("Background work", "后台工作"),
                )
            )
            if pending_driver
            else detail
        )
        result = {
            "tree_id": self.tree.id,
            "root_id": self.tree.root_id,
            "agent_id": self.agent_id,
            "parent_agent_id": self.parent_agent_id,
            "leaf_id": leaf_id,
            "status": public_status,
            "detail": public_detail,
            "run_id": run_id,
            "event_sequence": event_sequence,
            "workspace": str(self.workspace),
            "taskContexts": context_catalog(self.task_contexts._stored_readonly()) if include_history else [],
            "nodes": [
                {
                    "id": node.id,
                    "parent_id": node.parent_id,
                    "created_at": node.created_at.isoformat(),
                    "updated_at": node.updated_at.isoformat(),
                    "value": node.value,
                }
                for node in nodes
            ],
        }
        if self._plugins.owns_driver and self._plugins.driver is not None:
            snapshot = self._plugins.driver.session_snapshot()
            if isinstance(snapshot, Mapping):
                result.update(clone_json_value(dict(snapshot)))
        if logger.isEnabledFor(logging.DEBUG):
            log_operation(
                logger,
                "cyrene.core.session",
                "snapshot",
                phase="completed",
                tree_id=self.tree.id,
                run_id=run_id,
                root_id=self.tree.root_id,
                leaf_id=leaf_id,
                status=public_status,
                detail=public_detail,
                event_sequence=event_sequence,
                node_count=len(nodes),
            )
        return result

    async def _drive_session_driver_with_guidance(
        self,
        guidance_service: Any | None,
    ) -> tuple[bool, list[dict[str, Any]]]:
        """Race child coordination against a loop-neutral guidance wakeup."""

        driver = self._plugins.driver
        if driver is None:
            return False, []
        drive_task = asyncio.create_task(driver.drive())
        interrupted, raw_drove = await self._race_with_guidance(
            drive_task, guidance_service
        )
        if interrupted:
            return False, await self._collect_guidance()
        drove = bool(raw_drove)
        if guidance_service is not None and bool(guidance_service.has_pending):
            return drove, await self._collect_guidance()
        return drove, []

    async def _mount_drain_guidance(
        self,
        leaf_id: str,
        guidance_events: list[dict[str, Any]],
        *,
        require_mounted: bool,
    ) -> bool:
        with self._state_lock:
            guidance_parent_id = self._leaf_id
            guidance_run_id = self._current_run_id
        guidance_parent = self.store.get_node(self.tree.id, guidance_parent_id)
        mounted_guidance = await self._mount_guidance(
            guidance_parent,
            guidance_events,
            run_id=guidance_run_id,
        )
        if require_mounted and mounted_guidance is None:
            return False
        self._mark_leaf_waiting_for_driver(leaf_id)
        return True

    def has_pending_drain_work(self) -> bool:
        with self._transitions.condition:
            if self._transitions.pending:
                return True
        with self._state_lock:
            if self._status not in {"idle", "awaiting_user"}:
                return True
        if (
            self._plugins.owns_driver
            and self._plugins.driver is not None
            and self._plugins.driver.has_pending_work
        ):
            return True
        return self.hooks.has_pending_work()

    async def drain(self) -> None:
        """Wait until queued Hooks and all resulting transitions are idle."""

        with operation(
            logger,
            "cyrene.core.session",
            "drain",
            tree_id=self.tree.id,
            run_id=self.current_run_id,
        ) as op:
            attempt = 0
            while True:
                attempt += 1
                if self.hooks.has_pending_work():
                    await asyncio.shield(self.hooks.drain())
                await asyncio.to_thread(self._wait_for_transitions)
                if self.hooks.has_pending_work():
                    await asyncio.shield(self.hooks.drain())
                with self._transitions.condition:
                    pending = bool(self._transitions.pending)
                with self._state_lock:
                    status = self._status
                if not pending and status in {"idle", "awaiting_user"}:
                    if status == "awaiting_user":
                        op.finish(
                            attempts=attempt,
                            status=status,
                            leaf_id=self._leaf_id,
                        )
                        return
                    # Failure is terminal even when an inbox still contains
                    # messages. Only successful answers may resume coordination.
                    with self._state_lock:
                        leaf_id = self._leaf_id
                    leaf = self.store.get_node(self.tree.id, leaf_id)
                    value = leaf.value if isinstance(leaf.value, Mapping) else {}
                    if value.get("error") is True or value.get("cancelled") is True:
                        op.finish(attempts=attempt, status=status, leaf_id=leaf_id)
                        return
                    if (
                        self._plugins.owns_driver
                        and self._plugins.driver is not None
                        and self._plugins.driver.has_pending_work
                    ):
                        guidance_service = self._guidance_service()
                        if (
                            guidance_service is not None
                            and bool(guidance_service.has_pending)
                        ):
                            guidance_events = await self._collect_guidance()
                            if guidance_events and await self._mount_drain_guidance(
                                leaf_id, guidance_events, require_mounted=False
                            ):
                                continue
                        drove, guidance_events = (
                            await self._drive_session_driver_with_guidance(
                                guidance_service
                            )
                        )
                        if guidance_events and await self._mount_drain_guidance(
                            leaf_id, guidance_events, require_mounted=True
                        ):
                            continue
                        if drove:
                            self._mark_leaf_waiting_for_driver(leaf_id)
                            continue
                    op.finish(attempts=attempt, status=self._status, leaf_id=self._leaf_id)
                    return

    def close(self) -> None:
        """Stop process-local workers while leaving unfinished tree state recoverable."""

        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        with self._transitions.condition:
            if self._transitions.closed:
                if debug_enabled:
                    log_operation(
                        logger,
                        "cyrene.core.session",
                        "close",
                        phase="skipped",
                        tree_id=self.tree.id,
                        reason="already_closed",
                    )
                return
            if debug_enabled:
                log_operation(
                    logger,
                    "cyrene.core.session",
                    "close",
                    phase="started",
                    tree_id=self.tree.id,
                    run_id=self._current_run_id,
                    status=self._status,
                    pending_transitions=len(self._transitions.pending),
                )
            self._transitions.stop_locked()
        self._transitions.join()
        self._release_run_read_scope()
        if self._plugins.owns_driver and self._plugins.driver is not None:
            self._plugins.driver.close()
        self._unsubscribe_context_events()
        self.hook_actions.close()
        close_session_store(self)
        # Break internal self-references and release cached context paths/tool defs
        # immediately rather than waiting for a Gen-2 cyclic GC sweep.
        self._plugin_service_values.clear()
        self._tool_defs_cache = None
        self._last_messages_meta = threading.local()
        if debug_enabled:
            log_operation(
                logger,
                "cyrene.core.session",
                "close",
                phase="completed",
                tree_id=self.tree.id,
                run_id=self._current_run_id,
                status=self._status,
            )

__all__ = [
    "AgentEventListener",
    "AgentSession",
    "AgentSessionEvent",
]
