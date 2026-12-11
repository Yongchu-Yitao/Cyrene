"""Native CLI installation and tree-local Hook Plugin pack."""

from __future__ import annotations

from cyrene.core.hook import (
    POST_TOOL_USE,
    PRE_TOOL_USE,
    SESSION_END,
    SESSION_START,
    STOP,
    TURN_START,
    with_hook_prefilter,
    with_session_start_cache_fingerprint,
)
from cyrene.plugins.context import PluginApplicationContext
from cyrene.core.plugin import Plugin, PluginPack, PluginSetupContext

from .hooks import CLI_HOOK_EVENTS
from .tools import definitions


def application_setup(context: PluginApplicationContext) -> None:
    from .application import setup_application

    setup_application(context)


def setup(context: PluginSetupContext) -> None:
    """Attach CLI dispatchers to the current tree's native HookSet."""

    service = context.services.get("cli")
    hooks_service = getattr(service, "hooks", None)
    if hooks_service is None or context.hooks is None:
        return
    session = context.services.get("agent_session")
    existing = {hook.id for hook in context.hooks.list()}
    for event in CLI_HOOK_EVENTS:
        slug = {
            PRE_TOOL_USE: "pre-tool-use",
            POST_TOOL_USE: "post-tool-use",
            SESSION_START: "session-start",
            TURN_START: "turn-start",
            SESSION_END: "session-end",
            STOP: "stop",
            "ContextChange": "context-change",
            "ContextUsed": "context-used",
            "ModelStart": "model-start",
            "ConversationTurnCommitted": "conversation-turn-committed",
        }[event]
        hook_id = f"cyrene-cli-{slug}"
        plugin_id = f"cyrene_cli.{slug.replace('-', '_')}"

        async def dispatch(hook_event, *, _hooks=hooks_service):
            if hook_event.name == "ModelStart" and (hook_event.runtime or {}).get("resuming_hook_question"):
                return {}
            if session is None:
                return await _hooks.dispatch(hook_event)
            return await _hooks.dispatch(hook_event, session=session)

        if event in {PRE_TOOL_USE, POST_TOOL_USE}:
            # A TurnStart/ModelStart CLI hook can queue a pending tool/result
            # action applied at PreToolUse/PostToolUse, so only skip when no CLI
            # hook is enabled for any lifecycle event.
            dispatch = with_hook_prefilter(
                dispatch,
                lambda _hook_event, *, _hooks=hooks_service: any(
                    _hooks.has_enabled_event(ev) for ev in CLI_HOOK_EVENTS
                ),
            )
        else:
            dispatch = with_hook_prefilter(
                dispatch,
                lambda _hook_event, *, _hooks=hooks_service, _event=event: _hooks.has_enabled_event(_event),
            )

        if event == SESSION_START:
            def cache_fingerprint(_event, *, _hooks=hooks_service):
                return [
                    hook
                    for hook in _hooks.list()
                    if str(hook.get("event") or "") == SESSION_START
                    and hook.get("enabled", True) is not False
                ]

            with_session_start_cache_fingerprint(dispatch, cache_fingerprint)

        if hook_id in existing:
            context.hooks.bind_plugin(plugin_id, dispatch, replace=True)
        else:
            context.hooks.register(
                event,
                dispatch,
                plugin_id=plugin_id,
                hook_id=hook_id,
                root_only=event in {SESSION_START, TURN_START, SESSION_END},
                failure_policy="open",
                **({"config": {"include_node_tokens": False}} if event == "ContextUsed" else {}),
            )


plugin_pack = PluginPack(
    id="cyrene_cli",
    description="Install CLI tools and connect approved commands through tree-local Hooks.",
    plugins=tuple(
        Plugin(
            name=str(definition["function"]["name"]),
            description=str(definition["function"].get("description") or ""),
            input_schema=dict(definition["function"].get("parameters") or {}),
            handler=handler,
            allow_parallel=read_only,
            metadata={
                "read_only": read_only,
                "resource_keys": ("cli:catalog",) if read_only else ("cli:global",),
                "main_only": not read_only,
            },
        )
        for definition, handler, read_only in definitions()
    ),
    setup=setup,
    application_setup=application_setup,
    metadata={
        "i18n": {
            "en": {
                "name": "CLI Plugins",
                "description": "Install CLI tools and connect approved commands through tree-local Hooks.",
            },
            "zh": {
                "name": "CLI 插件",
                "description": "安装命令行工具，并通过树级 Hook 接入已批准的命令。",
            },
        }
    },
)


__all__ = ["application_setup", "plugin_pack", "setup"]
