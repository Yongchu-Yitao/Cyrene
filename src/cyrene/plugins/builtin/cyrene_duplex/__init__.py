"""Cyrene Duplex: personal-assistant pseudo-full-duplex control plane plugin pack."""

from __future__ import annotations

from collections.abc import Mapping
import json
import logging

from cyrene.core.hook import PRE_TOOL_USE, TURN_START, HookEvent
from cyrene.core.plugin import Plugin, PluginPack, PluginSetupContext, application_plugin_service
from cyrene.plugins.context import PluginApplicationContext
from cyrene.plugins.native_runtime import run_context_value
from cyrene.workbench.projects.assistant import ASSISTANT_ID

from .arbitrator import ParallelArbitrator
from .coordinator import DuplexCoordinator
from .recall_tools import TalkRecallRegistry
from .routes import register_duplex_routes
from .side_responder import SideResponder
from .store import DuplexStore
from .voice_adapters import CyreneApiVoiceEgress, CyreneApiVoiceIngress
from .workbench_host import (
    WorkbenchDuplexHostPort,
    inspect_assistant_task_read_only,
    read_assistant_schedules,
    search_assistant_context_read_only,
    search_assistant_knowledge,
    side_model_responder,
    tier1_model_classifier,
    unified_talk_arbiter_stream,
)

logger = logging.getLogger(__name__)

TOOL_NAMES = ("exit_voice_mode",)


def _exit_voice_mode_tool() -> Plugin:
    async def handler(args, context):
        coordinator = context.services.get("duplex") or application_plugin_service("duplex")
        if coordinator is None:
            return {"exited": False, "voice_mode": False, "error": "Voice duplex service is unavailable."}
        session_id = str(run_context_value(context, "session_id") or context.tree_id or ASSISTANT_ID).strip() or ASSISTANT_ID
        reason = str((args or {}).get("reason") or "assistant_tool").strip() or "assistant_tool"
        if not coordinator.is_voice_mode_active(session_id):
            return {"exited": False, "already_inactive": True, "voice_mode": False, "reason": reason}
        result = await coordinator.set_voice_mode(
            session_id,
            enabled=False,
            wake_agent=False,
            reason=reason,
        )
        return {
            "exited": bool(result.get("ok", True)),
            "voice_mode": False,
            "reason": reason,
            "generation": result.get("generation"),
        }

    return Plugin(
        name="exit_voice_mode",
        description=(
            "End the active live full-duplex voice conversation mode and release the microphone. "
            "Use this whenever the user asks to exit, close, leave, or turn off voice mode or voice chat."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "reason": {
                    "type": "string",
                    "maxLength": 200,
                    "description": "Optional brief reason for exiting voice mode.",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
        handler=handler,
        allow_parallel=False,
        metadata={"main_only": True, "model_visible": "assistant", "requires_order": True, "read_only": False},
    )


def setup(context: PluginSetupContext) -> None:
    """Attach PreToolUse SideEffectBarrier and TurnStart TaskLedger mount for personal assistant."""
    if context.agent_id != "main" or not context.data.get("personal_assistant"):
        return
    coordinator = context.services.get("duplex") or application_plugin_service("duplex")
    if coordinator is None:
        return
    session_id = str(run_context_value(context, "session_id") or context.tree_id or "").strip()
    if session_id != ASSISTANT_ID:
        return
    coordinator.ensure_observers_attached()

    async def gate_mutating_tool(event: HookEvent) -> Mapping[str, object]:
        coordinator.ensure_observers_attached()
        payload = event.payload if isinstance(event.payload, Mapping) else {}
        tool = payload.get("tool") if isinstance(payload, Mapping) else {}
        tool = tool if isinstance(tool, Mapping) else {}
        tool_name = str(tool.get("name") or "")
        coordinator.on_tool_preparing(session_id, tool_name)
        return await coordinator.barrier.gate_tool(
            session_id,
            tool_name,
            observed_generation=coordinator.active_turn_generation(session_id),
        )

    async def mount_duplex_ledger(_event: HookEvent) -> dict[str, str]:
        coordinator.ensure_observers_attached()
        coordinator.on_turn_started(session_id)
        tasks = coordinator.store.list_tasks(session_id, active_only=True)
        side_exchanges = coordinator.consume_unsynced_side_exchanges(session_id, limit=8)
        if not tasks and not side_exchanges:
            return {}
        sections: list[str] = []
        if tasks:
            summary = [
                {
                    "task_id": t.task_id,
                    "title": t.title,
                    "status": t.status,
                    "task_generation": t.task_generation,
                    "origin_context_id": t.origin_context_id,
                    "last_milestone": t.last_milestone,
                }
                for t in tasks[:8]
            ]
            sections.append(
                "[Duplex active task ledger]\n"
                "Current live background tasks managed by the full-duplex harness "
                "(read-only coordination snapshot; do not expose internal IDs to the user):\n"
                + json.dumps(summary, ensure_ascii=False)
            )
        if side_exchanges:
            exchanges_summary = [
                {
                    "user": str(item.get("request_text") or "")[:300],
                    "assistant": str(item.get("reply_text") or "")[:400],
                }
                for item in side_exchanges
            ]
            sections.append(
                "[Recent parallel conversation while you were working]\n"
                "You also had the following parallel side conversation with the user while your "
                "previous work was running. Continue seamlessly from this shared context without "
                "re-introducing internal channels:\n"
                + json.dumps(exchanges_summary, ensure_ascii=False)
            )
        return {
            "context": "\n\n".join(sections),
            "context_kind": "duplex_task_ledger",
            "context_source": "cyrene_duplex",
            "context_lifecycle": "turn",
        }

    existing = {hook.id for hook in context.hooks.list()}
    for event_name, cb, hook_id, plugin_id, policy, root_only in (
        (PRE_TOOL_USE, gate_mutating_tool, "cyrene-duplex-side-effect-barrier", "cyrene_duplex.barrier", "open", False),
        (TURN_START, mount_duplex_ledger, "cyrene-duplex-task-ledger", "cyrene_duplex.ledger", "open", True),
    ):
        if hook_id in existing:
            context.hooks.unregister(hook_id)
        context.hooks.register(
            event_name,
            cb,
            hook_id=hook_id,
            plugin_id=plugin_id,
            root_only=root_only,
            failure_policy=policy,
        )


def _build_recall_registry(store: DuplexStore, chat_application_port, sm_getter) -> TalkRecallRegistry:
    def _state_root():
        port = chat_application_port()
        runtime = getattr(getattr(port, "run_manager", None), "conversation_runtime", None)
        if runtime is None:
            return None
        root = getattr(runtime, "state_root", None)
        if root is not None:
            return root() if callable(root) else root
        state_root_fn = getattr(runtime, "_state_root", None)
        return state_root_fn() if callable(state_root_fn) else None

    return TalkRecallRegistry(
        store=store,
        context_searcher=lambda sid, query, limit: search_assistant_context_read_only(_state_root, sid, query, limit),
        knowledge_searcher=search_assistant_knowledge,
        schedule_reader=read_assistant_schedules,
        task_inspector=lambda sid, query: inspect_assistant_task_read_only(sm_getter, sid, query),
    )


def application_setup(context: PluginApplicationContext) -> None:
    from cyrene.platform.settings_service import PluginSettingsContribution, plugin_setting_spec
    from cyrene.workbench.application.app_services import chat_application_port

    store = DuplexStore(context.data_directory / "plugin_data" / "cyrene_duplex" / "duplex.sqlite3")
    def sm_getter():
        return application_plugin_service("session_management")
    host = WorkbenchDuplexHostPort(chat_application_port, sm_getter)
    recall_registry = _build_recall_registry(store, chat_application_port, sm_getter)
    coordinator = DuplexCoordinator(
        store,
        host,
        arbitrator=ParallelArbitrator(tier1_classifier=tier1_model_classifier, tier1_timeout_s=2.5),
        side_responder=SideResponder(
            model_call=side_model_responder,
            recall_registry=recall_registry,
        ),
        unified_stream_call=unified_talk_arbiter_stream,
        voice_ingress=CyreneApiVoiceIngress(),
        voice_egress=CyreneApiVoiceEgress(),
    )

    attached_sm: list[object] = []

    async def _on_task_event(owner, target, event, chat) -> bool:
        if str(owner or "") != ASSISTANT_ID:
            return False
        # Leave Boost worker events to BoostGroupService's own observer!
        if isinstance(chat, Mapping) and chat.get("boostGroupId"):
            return False
        return await coordinator.handle_task_event(owner, target, event)

    def _on_task_lifecycle(operation, owner, target, details) -> None:
        if str(owner or "") != ASSISTANT_ID:
            return
        coordinator.on_task_lifecycle(operation, owner, target, details)

    def _attach_observers() -> bool:
        sm = application_plugin_service("session_management")
        if sm is None:
            return False
        if attached_sm and attached_sm[0] is sm:
            return True
        if hasattr(sm, "add_task_event_observer"):
            sm.add_task_event_observer(_on_task_event)
        if hasattr(sm, "add_task_lifecycle_observer"):
            sm.add_task_lifecycle_observer(_on_task_lifecycle)
        attached_sm[:] = [sm]
        return True

    def _detach_observers() -> None:
        sm = attached_sm[0] if attached_sm else application_plugin_service("session_management")
        attached_sm.clear()
        if sm is None:
            return
        if hasattr(sm, "remove_task_event_observer"):
            sm.remove_task_event_observer(_on_task_event)
        if hasattr(sm, "remove_task_lifecycle_observer"):
            sm.remove_task_lifecycle_observer(_on_task_lifecycle)

    coordinator.set_observer_attacher(_attach_observers)

    async def _on_startup() -> None:
        _attach_observers()

    async def _on_shutdown() -> None:
        _detach_observers()
        await coordinator.shutdown()

    register_duplex_routes(context.router, coordinator)
    context.provide("duplex", coordinator)
    context.expose_frontend("duplex")
    context.on_startup(_on_startup)
    context.on_shutdown(_on_shutdown)
    _attach_observers()

    context.provide(
        "duplex_settings",
        PluginSettingsContribution(
            specs=(
                plugin_setting_spec(
                    "duplex_arbitrator_model",
                    "string",
                    "",
                    tab="agents",
                ),
            ),
        ),
    )


plugin_pack = PluginPack(
    id="cyrene_duplex",
    description=(
        "Pseudo-full-duplex control plane for Cyrene's personal assistant: optimistic execution, "
        "parallel arbitration, side-effect commit barrier, generation-fenced deliveries, and "
        "API-only voice extension ports."
    ),
    plugins=(_exit_voice_mode_tool(),),
    setup=setup,
    application_setup=application_setup,
    metadata={
        "i18n": {
            "en": {
                "name": "Full-Duplex Harness",
                "description": (
                    "Personal assistant pseudo-full-duplex control plane with parallel steering "
                    "arbitration, side replies, generation-fenced task deliveries, and API voice ports."
                ),
            },
            "zh": {
                "name": "全双工交互控制面",
                "description": (
                    "面向个人助理的伪全双工 Harness：乐观先干、并行监听裁决、副作用微闸门、"
                    "防幽灵回包围栏与纯 API 语音预留接口。"
                ),
            },
        },
    },
)


__all__ = ["TOOL_NAMES", "application_setup", "plugin_pack", "setup"]
