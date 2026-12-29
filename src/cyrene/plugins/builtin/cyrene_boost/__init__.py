"""Cyrene Boost: parallel task-group orchestration over the assistant task system."""

from __future__ import annotations

from collections.abc import Mapping

from cyrene.core.context.graph_reads import latest_context_mount
from cyrene.core.hook import PRE_TOOL_USE, TURN_START, HookEvent, with_hook_prefilter
from cyrene.core.plugin import Plugin, PluginInputValidationError, PluginPack, PluginSetupContext, application_plugin_service
from cyrene.core.plugin.execution import current_plugin_execution
from cyrene.plugins.native_runtime import run_context_value

from .guard import WRITE_TOOL_NAMES, review_worker_tool
from .prompts import commander_prompt, worker_prompt
from .routes import register_routes
from .service import BoostGroupService, DEFAULT_MAX_CONCURRENCY, MAX_CONCURRENCY, MIN_CONCURRENCY

BOOST_COMMANDER_TOOL_NAMES = (
    "boost_dispatch",
    "boost_steer",
    "boost_inspect",
    "boost_control",
    "boost_deliver",
)
BOOST_WORKER_TOOL_NAMES = ("boost_ask",)
ALL_BOOST_TOOL_NAMES = (*BOOST_COMMANDER_TOOL_NAMES, *BOOST_WORKER_TOOL_NAMES)

_ID = {"type": "string", "minLength": 1, "maxLength": 160}
_TASK_SCHEMA = {
    "type": "object",
    "properties": {
        "key": {"type": "string", "minLength": 1, "maxLength": 48},
        "name": {"type": "string", "minLength": 1, "maxLength": 120},
        "role": {"type": "string", "enum": ["api", "ui", "metrics", "verify", "general"]},
        "executor_id": {"type": "string", "minLength": 1, "maxLength": 64},
        "permission_policy": {"type": "string", "enum": ["ask_user", "auto_read_only", "auto_in_worktree", "auto_all"]},
        "inspect_worktree_of": {"type": "string", "minLength": 1, "maxLength": 48},
        "goal": {"type": "string", "maxLength": 10000},
        "files": {"type": "array", "maxItems": 100, "items": {"type": "string", "minLength": 1, "maxLength": 512}},
        "deliverable": {"type": "string", "maxLength": 10000},
        "criteria": {"type": "string", "maxLength": 10000},
        "depends_on": {"type": "array", "maxItems": 20, "items": {"type": "string", "minLength": 1, "maxLength": 48}},
        "brief": {"type": "string", "maxLength": 50000},
    },
    "required": ["name", "goal"],
    "additionalProperties": False,
}


def _caller(context) -> tuple[str, str]:
    owner = str(run_context_value(context, "session_id") or context.tree_id or "").strip()
    if not owner:
        raise ValueError("An active session is required for Boost tools")
    execution = current_plugin_execution()
    effect = f"{context.node_id}:{execution.call.id}" if execution else str(context.node_id)
    return owner, effect


def _boost_service(context) -> BoostGroupService:
    svc = context.services.get("boost") or application_plugin_service("boost")
    if svc is None:
        raise ValueError("Cyrene Boost service is not available")
    return svc


async def _handle_dispatch(args, context):
    try:
        owner, effect = _caller(context)
        svc = _boost_service(context)
        run_id = str(run_context_value(context, "run_id") or "")
        return await svc.dispatch(owner, args, effect=effect, workspace=str(context.workspace), trigger_run_id=run_id)
    except ValueError as exc:
        raise PluginInputValidationError(str(exc), path="arguments", reason=str(exc)) from exc


async def _handle_steer(args, context):
    try:
        owner, effect = _caller(context)
        svc = _boost_service(context)
        return await svc.steer(owner, args, effect=effect, workspace=str(context.workspace))
    except ValueError as exc:
        raise PluginInputValidationError(str(exc), path="arguments", reason=str(exc)) from exc


async def _handle_inspect(args, context):
    try:
        owner, _ = _caller(context)
        svc = _boost_service(context)
        return await svc.inspect(owner, args)
    except ValueError as exc:
        raise PluginInputValidationError(str(exc), path="arguments", reason=str(exc)) from exc


async def _handle_control(args, context):
    try:
        owner, effect = _caller(context)
        svc = _boost_service(context)
        return await svc.control(owner, args, effect=effect, workspace=str(context.workspace))
    except ValueError as exc:
        raise PluginInputValidationError(str(exc), path="arguments", reason=str(exc)) from exc


async def _handle_deliver(args, context):
    try:
        owner, effect = _caller(context)
        svc = _boost_service(context)
        return await svc.deliver(owner, args, effect=effect)
    except ValueError as exc:
        raise PluginInputValidationError(str(exc), path="arguments", reason=str(exc)) from exc


async def _handle_ask(args, context):
    try:
        session_id, effect = _caller(context)
        svc = _boost_service(context)
        return await svc.ask(session_id, str(args.get("target") or "commander"), str(args.get("question") or ""), effect=effect)
    except ValueError as exc:
        raise PluginInputValidationError(str(exc), path="arguments", reason=str(exc)) from exc


def _make_tool(name: str, description: str, properties: dict, required: list[str], handler, *, read_only: bool = False) -> Plugin:
    return Plugin(
        name=name,
        description=description,
        input_schema={"type": "object", "properties": properties, "required": required, "additionalProperties": False},
        handler=handler,
        allow_parallel=False,
        metadata={"main_only": True, "model_visible": False, "requires_order": not read_only, "read_only": read_only},
    )


def _is_write_tool_event(event: HookEvent) -> bool:
    payload = event.payload if isinstance(event.payload, Mapping) else {}
    tool = payload.get("tool") if isinstance(payload, Mapping) else {}
    return isinstance(tool, Mapping) and str(tool.get("name") or "") in WRITE_TOOL_NAMES


def _bind_or_register(context: PluginSetupContext, existing: set[str], event_name: str, cb, hook_id: str, plugin_id: str, policy: str, root_only: bool) -> None:
    if hook_id in existing:
        context.hooks.bind_plugin(plugin_id, cb, replace=True)
    else:
        context.hooks.register(event_name, cb, hook_id=hook_id, plugin_id=plugin_id, root_only=root_only, failure_policy=policy)


def _unchanged_branch_mount(context: PluginSetupContext, event: HookEvent, kind: str, content: str) -> bool:
    payload = event.payload if isinstance(event.payload, Mapping) else {}
    user_node_id = str(payload.get("user_node_id") or "").strip()
    if not user_node_id:
        return False
    prev = latest_context_mount(context.tree, context.tree_id, user_node_id, kind=kind, newest_created=True, root_id=context.root_id)
    return prev is not None and str(prev.get("content") or "") == content


def setup(context: PluginSetupContext) -> None:
    """Mount Boost worker prompt + file-ownership guard, or commander prompt when Boost is active."""
    if context.agent_id != "main":
        return
    svc = context.services.get("boost") or application_plugin_service("boost")
    if svc is None:
        return

    session_id = str(run_context_value(context, "session_id") or context.tree_id or "").strip()
    if not session_id:
        return

    # 1. Worker session: mount assignment prompt + prefiltered file-ownership guard
    worker_task = svc.store.find_task_by_session(session_id)
    if worker_task is not None:
        group_id = worker_task["group_id"]
        task_key = worker_task["task_key"]

        async def mount_worker_prompt(event: HookEvent) -> dict[str, str]:
            group = svc.store.get_group_snapshot(group_id, include_messages=False)
            task = next((t for t in (group or {}).get("tasks", ()) if t["task_key"] == task_key), None)
            if not group or not task:
                return {}
            text = worker_prompt(group, task)
            if _unchanged_branch_mount(context, event, "boost_worker_assignment", text):
                return {}
            return {
                "context": text,
                "context_position": "system",
                "context_kind": "boost_worker_assignment",
                "context_source": "cyrene_boost",
            }

        async def guard_write(event: HookEvent) -> Mapping[str, object]:
            payload = event.payload if isinstance(event.payload, Mapping) else {}
            tool = payload.get("tool") if isinstance(payload, Mapping) else {}
            tool_name = str(tool.get("name") or "") if isinstance(tool, Mapping) else ""
            if tool_name not in WRITE_TOOL_NAMES:
                return {"decision": "allow"}
            group = svc.store.get_group_snapshot(group_id, include_messages=False)
            task = next((t for t in (group or {}).get("tasks", ()) if t["task_key"] == task_key), None)
            if not group or not task:
                return {"decision": "allow"}
            arguments = tool.get("arguments")
            arguments = arguments if isinstance(arguments, Mapping) else {}
            return review_worker_tool(group, task, tool_name, arguments, context.workspace)

        prefiltered_guard = with_hook_prefilter(guard_write, _is_write_tool_event)
        existing = {h.id for h in context.hooks.list()}
        _bind_or_register(context, existing, TURN_START, mount_worker_prompt, "cyrene-boost-worker-prompt", "cyrene_boost.worker.prompt", "open", True)
        _bind_or_register(context, existing, PRE_TOOL_USE, prefiltered_guard, "cyrene-boost-worker-file-guard", "cyrene_boost.worker.file_guard", "block", False)
        return

    # 2. Commander session: mount Boost commander instructions on TurnStart when boost_active or active groups exist
    hook_id = "cyrene-boost-commander-prompt"
    plugin_id = "cyrene_boost.commander.prompt"
    existing = {h.id for h in context.hooks.list()}
    boost_active = bool(context.data.get("boost_active"))
    active_groups = svc.store.list_groups_for_owner(session_id, active_only=True, include_messages=False)
    if not boost_active and not active_groups:
        if hook_id in existing:
            context.hooks.unregister(hook_id)
        return

    is_pa = bool(context.data.get("personal_assistant"))
    allow_external = bool(context.data.get("boost_allow_external_agents"))

    async def mount_commander_prompt(event: HookEvent) -> dict[str, str]:
        from cyrene.agents.executor_pool import list_executors

        groups = svc.store.list_groups_for_owner(session_id, active_only=True, include_messages=False)
        group_allows = any(bool(g.get("allow_external_agents")) for g in groups)
        effective_allow = allow_external or group_allows
        executors = (
            [ex.to_public_dict() for ex in list_executors(include_external=True)]
            if effective_allow
            else []
        )
        text = commander_prompt(
            is_personal_assistant=is_pa,
            active_groups=groups,
            allow_external_agents=effective_allow,
            available_executors=executors,
        )
        if _unchanged_branch_mount(context, event, "boost_commander_policy", text):
            return {}
        return {
            "context": text,
            "context_position": "system",
            "context_kind": "boost_commander_policy",
            "context_source": "cyrene_boost",
        }

    _bind_or_register(context, existing, TURN_START, mount_commander_prompt, hook_id, plugin_id, "open", True)


def application_setup(context) -> None:
    from cyrene.platform.settings_service import PluginSettingsContribution, plugin_setting_spec

    context.expose_frontend("boost")
    service = BoostGroupService(
        context.data_directory / "plugin_data" / "cyrene_boost",
        lambda: application_plugin_service("session_management"),
    )
    register_routes(context, service)
    context.provide("boost", service)

    def _attach_observer():
        sm = application_plugin_service("session_management")
        if sm is not None and hasattr(sm, "add_task_event_observer"):
            sm.add_task_event_observer(service.handle_task_event)

    def _detach_observer():
        sm = application_plugin_service("session_management")
        if sm is not None and hasattr(sm, "remove_task_event_observer"):
            sm.remove_task_event_observer(service.handle_task_event)

    async def _on_startup():
        await service.start()
        _attach_observer()

    async def _on_shutdown():
        _detach_observer()
        await service.stop()

    context.on_startup(_on_startup)
    context.on_shutdown(_on_shutdown)
    _attach_observer()

    context.provide(
        "boost_settings",
        PluginSettingsContribution(
            specs=(
                plugin_setting_spec(
                    "boost_max_concurrency",
                    "integer",
                    DEFAULT_MAX_CONCURRENCY,
                    tab="agents",
                    minimum=MIN_CONCURRENCY,
                    maximum=MAX_CONCURRENCY,
                ),
                plugin_setting_spec(
                    "boost_allow_external_agents_default",
                    "boolean",
                    False,
                    tab="external-agents",
                ),
                plugin_setting_spec(
                    "boost_worktree_isolation_enabled",
                    "boolean",
                    True,
                    tab="external-agents",
                ),
            ),
        ),
    )


plugin_pack = PluginPack(
    id="cyrene_boost",
    description="Parallel task-group orchestration and command group for Cyrene Boost mode.",
    plugins=(
        _make_tool(
            "boost_dispatch",
            "Create a Boost task group and submit all parallel/dependent task cards in one call. "
            "Tasks without dependencies start immediately up to min(concurrency, user_limit); dependent tasks wait until upstream deliverables complete. "
            "Whenever deliverables include a page, component, or visual UI, always include a dedicated role='ui' task.",
            {
                "title": {"type": "string", "minLength": 1, "maxLength": 200},
                "contract": {"type": "string", "maxLength": 30000},
                "concurrency": {"type": "integer", "minimum": 1, "maximum": 12},
                "workspace_path": {"type": "string", "maxLength": 4096},
                "allow_external_agents": {"type": "boolean"},
                "self_work": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "minLength": 1, "maxLength": 48},
                        "name": {"type": "string", "minLength": 1, "maxLength": 120},
                        "role": {"type": "string", "enum": ["api", "ui", "metrics", "verify", "general"]},
                        "goal": {"type": "string", "maxLength": 10000},
                        "files": {"type": "array", "maxItems": 100, "items": {"type": "string", "minLength": 1, "maxLength": 512}},
                        "deliverable": {"type": "string", "maxLength": 10000},
                        "criteria": {"type": "string", "maxLength": 10000},
                        "brief": {"type": "string", "maxLength": 50000},
                        "depends_on": {"type": "array", "maxItems": 12, "items": {"type": "string", "minLength": 1, "maxLength": 48}},
                    },
                    "required": ["name"],
                    "additionalProperties": False,
                },
                "tasks": {"type": "array", "minItems": 1, "maxItems": 12, "items": _TASK_SCHEMA},
            },
            ["title", "tasks"],
            _handle_dispatch,
        ),
        _make_tool(
            "boost_steer",
            "Send a targeted instruction, answer, conflict ruling, or @all shared constraint in the Boost command group. "
            "Wakes only targeted tasks (reusing their existing sessions) or updates pinned @all constraints.",
            {
                "group_id": _ID,
                "targets": {"type": "array", "minItems": 1, "maxItems": 12, "items": {"type": "string", "minLength": 1, "maxLength": 48}},
                "message": {"type": "string", "minLength": 1, "maxLength": 50000},
                "kind": {"type": "string", "enum": ["instruction", "constraint", "ruling", "answer", "handoff"]},
                "mark_self_completed": {"type": "boolean"},
            },
            ["group_id", "targets", "message"],
            _handle_steer,
        ),
        _make_tool(
            "boost_inspect",
            "Inspect Boost task groups, live task statuses, constraints, recent command-group messages, or a task's latest result/evidence.",
            {
                "group_id": {"type": "string", "maxLength": 160},
                "task_key": {"type": "string", "maxLength": 48},
                "view": {"type": "string", "enum": ["summary", "latest_result", "directory", "content"]},
            },
            [],
            _handle_inspect,
            read_only=True,
        ),
        _make_tool(
            "boost_control",
            "Control tasks inside a Boost group: retry a single failed task (preserving all completed work), "
            "add a follow-up task, stop one task, stop the entire group, merge a reviewed task branch, "
            "or reassign a task to another Agent.",
            {
                "group_id": _ID,
                "action": {"type": "string", "enum": ["retry", "add_task", "stop_task", "stop_group", "merge", "reassign"]},
                "task_key": {"type": "string", "maxLength": 48},
                "executor_id": {"type": "string", "maxLength": 64},
                "message": {"type": "string", "maxLength": 20000},
                "task": _TASK_SCHEMA,
            },
            ["group_id", "action"],
            _handle_control,
        ),
        _make_tool(
            "boost_deliver",
            "Mark a Boost task group as verified and delivered once all tasks satisfy the latest requirements and shared constraints.",
            {
                "group_id": _ID,
                "summary": {"type": "string", "minLength": 1, "maxLength": 20000},
            },
            ["group_id", "summary"],
            _handle_deliver,
        ),
        _make_tool(
            "boost_ask",
            "Ask a sibling task (by task key) or the commander ('commander') a concise question in the Boost command group. "
            "Use this to clarify data contracts, fields, or cross-file dependencies without modifying sibling-owned files.",
            {
                "target": {"type": "string", "minLength": 1, "maxLength": 48},
                "question": {"type": "string", "minLength": 1, "maxLength": 20000},
            },
            ["target", "question"],
            _handle_ask,
        ),
    ),
    setup=setup,
    application_setup=application_setup,
    metadata={"i18n": {"en": {"name": "Cyrene Boost"}, "zh": {"name": "Cyrene Boost 并行任务组"}}},
)
