"""Branched side conversations plugin pack."""

from __future__ import annotations

from cyrene.core.plugin import ExtensionContribution, PluginPack, PluginSetupContext
from cyrene.plugins import WORKBENCH_SLASH_COMMAND, WorkbenchSlashCommandContribution
from cyrene.plugins.context import PluginApplicationContext

from .context import setup_side_chat_context
from .routes import register_side_chat_routes
from .service import SideChatService


def setup(context: PluginSetupContext) -> None:
    setup_side_chat_context(context)


def application_setup(context: PluginApplicationContext) -> None:
    from cyrene.workbench.application.app_services import chat_application_port

    service = SideChatService(chat_application_port)
    context.provide("side_chat", service)
    context.expose_frontend("side_chat")
    register_side_chat_routes(context.router, service)


plugin_pack = PluginPack(
    id="cyrene_side_chat",
    description=(
        "Independent side conversations branched from the active chat context, "
        "opened from selected text or /side."
    ),
    plugins=(),
    setup=setup,
    application_setup=application_setup,
    contributions=(
        ExtensionContribution(
            WORKBENCH_SLASH_COMMAND,
            WorkbenchSlashCommandContribution(
                id="side",
                title="Side chat",
                description="Open a new side conversation branched from the current chat.",
                execution="client",
                client_action="open_side_chat",
                i18n={
                    "zh": {
                        "title": "侧边对话",
                        "description": "基于当前对话上下文新开一个侧边分支对话。",
                    }
                },
            ),
        ),
    ),
    metadata={
        "i18n": {
            "en": {
                "name": "Side chat",
                "description": (
                    "Independent side conversations branched from the active chat context, "
                    "opened from selected text or /side."
                ),
            },
            "zh": {
                "name": "侧边对话",
                "description": "基于当前对话上下文分叉出的独立侧边对话，可通过划词或 /side 调出。",
            },
        },
    },
)


__all__ = ["application_setup", "plugin_pack", "setup"]
