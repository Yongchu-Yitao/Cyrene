"""TurnStart branch context hook for independent side conversations."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from cyrene.core.context.graph_reads import latest_context_mount
from cyrene.core.hook import TURN_START, HookEvent
from cyrene.core.plugin import PluginSetupContext, application_plugin_service
from cyrene.localization import app_language, localized
from cyrene.plugins.native_runtime import run_context_value

_HOOK_ID = "cyrene-side-chat-branch-context"
_PLUGIN_ID = "cyrene_side_chat.context"
_CONTEXT_KIND = "side_chat_branch"


def branch_context_prompt(
    quote: str = "",
    *,
    language: str = "",
    fallback_conversation: str = "",
) -> str:
    """Build the Turn 1 branch orientation block for a side conversation."""
    parts = [
        localized(
            "This is an independent side conversation branched from the main "
            "conversation at the moment it was created. Continue naturally as a "
            "separate branch without interrupting the main conversation.",
            "这是一个在创建时刻从主对话分叉出的独立侧边对话。"
            "请作为独立分支自然继续对话，不要假设主对话后续的新进展。",
            language=language,
        )
    ]
    cleaned_fallback = str(fallback_conversation or "").strip()
    if cleaned_fallback:
        parts.append(
            f"<main_conversation>\n{cleaned_fallback}\n</main_conversation>"
        )
    cleaned_quote = str(quote or "").strip()
    if cleaned_quote:
        parts.append(
            localized(
                "The user started this side conversation focused on the following passage:\n"
                "<selected_quote>\n{quote}\n</selected_quote>",
                "用户围绕以下选中内容发起了这次侧边对话：\n"
                "<selected_quote>\n{quote}\n</selected_quote>",
                language=language,
                quote=cleaned_quote,
            )
        )
    return "\n\n".join(parts)


def _unregister_if_present(context: PluginSetupContext) -> None:
    existing = {hook.id for hook in context.hooks.list()}
    if _HOOK_ID in existing:
        context.hooks.unregister(_HOOK_ID)


def setup_side_chat_context(context: PluginSetupContext) -> None:
    """Mount branch orientation once on the first user turn of a side chat."""
    if context.agent_id != "main":
        return
    service = context.services.get("side_chat") or application_plugin_service("side_chat")
    if service is None:
        _unregister_if_present(context)
        return
    session_id = str(context.tree_id or run_context_value(context, "session_id") or "").strip()
    if not session_id:
        _unregister_if_present(context)
        return
    metadata = service.metadata_for_session(session_id)
    if metadata is None:
        _unregister_if_present(context)
        return

    async def mount(event: HookEvent) -> dict[str, str]:
        payload: Mapping[str, Any] = event.payload if isinstance(event.payload, Mapping) else {}
        user_node_id = str(payload.get("user_node_id") or "").strip()
        if user_node_id and latest_context_mount(
            context.tree, context.tree_id, user_node_id, kind=_CONTEXT_KIND
        ) is not None:
            return {}
        latest = service.metadata_for_session(session_id) or metadata
        quote = str(latest.get("sourceQuote") or "").strip()
        fallback = ""
        if latest.get("contextBranched") is False:
            fallback = service.fallback_parent_transcript(str(latest.get("parentChatId") or ""))
        return {
            "context": branch_context_prompt(
                quote,
                language=app_language(),
                fallback_conversation=fallback,
            ),
            "context_kind": _CONTEXT_KIND,
            "context_source": "cyrene_side_chat",
        }

    existing = {hook.id for hook in context.hooks.list()}
    if _HOOK_ID in existing:
        context.hooks.bind_plugin(_PLUGIN_ID, mount, replace=True)
        return
    context.hooks.register(
        TURN_START,
        mount,
        plugin_id=_PLUGIN_ID,
        hook_id=_HOOK_ID,
        root_only=True,
        failure_policy="open",
    )


__all__ = ["branch_context_prompt", "setup_side_chat_context"]
