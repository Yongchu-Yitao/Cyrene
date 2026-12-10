"""Explicit tool exposure for the personal assistant entry point.

Core tools (including dynamic task contexts) are supplied by AgentSession.
This profile adds capabilities per session, never through global visibility.
"""

from dataclasses import replace
from cyrene.core.plugin.tool_scope import PluginToolScope

from cyrene.plugins.builtin.session_management import TOOL_NAMES
from cyrene.plugins.builtin.cyrene_cards import TOOL_NAMES as ASSISTANT_CARD_TOOL_NAMES
from .conversation_runtime import ConversationConfig

ASSISTANT_SCHEDULE_TOOL_NAMES = tuple(
    f"schedule.{action}" for action in ("create", "list", "edit", "pause", "resume", "cancel", "runs")
)
ASSISTANT_DIRECT_TOOL_NAMES = (*TOOL_NAMES, *ASSISTANT_SCHEDULE_TOOL_NAMES, *ASSISTANT_CARD_TOOL_NAMES, "SearchKnowledge", "SearchLibrary", "ask_user", "send_message", "send_file", "WebSearch")


ASSISTANT_EXCLUDED_TOOL_MESSAGES = (
    (
        "Bash",
        "Bash is not available to the personal assistant. Delegate shell commands, scripts, workspace checks, or execution work to a task using task_start (or task_update for an existing task).",
        "个人助理不能调用 Bash。请使用 task_start（或对已有任务使用 task_update）派发执行任务来完成命令行、脚本、工作区检查或具体执行工作。",
    ),
)


def personal_assistant_config(config: ConversationConfig) -> ConversationConfig:
    """Apply on every assistant run, including resume and notification wakes.

    The host must load session_management, cyrene_cards, ask_user, cyrene_delivery and
    cyrene_content with their application services. Task and ordinary chat
    entry points must use their own unmodified ConversationConfig.
    """
    return replace(
        config,
        extra_direct_tool_names=ASSISTANT_DIRECT_TOOL_NAMES,
        tool_scope=PluginToolScope(
            model_audience="assistant",
            tool_names=frozenset(ASSISTANT_DIRECT_TOOL_NAMES),
            excluded_tool_names=frozenset({"toolbox", "Bash"}),
            excluded_tool_messages=ASSISTANT_EXCLUDED_TOOL_MESSAGES,
        ),
    )
