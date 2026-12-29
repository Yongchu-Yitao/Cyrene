"""Explicit tool exposure for the personal assistant entry point.

Core tools (including dynamic task contexts) are supplied by AgentSession.
This profile adds capabilities per session, never through global visibility.
"""

from dataclasses import replace
from cyrene.core.plugin.tool_scope import PluginToolScope

from cyrene.plugins.builtin.session_management import TOOL_NAMES
from cyrene.plugins.builtin.cyrene_cards import TOOL_NAMES as ASSISTANT_CARD_TOOL_NAMES
from cyrene.plugins.builtin.cyrene_duplex import TOOL_NAMES as ASSISTANT_DUPLEX_TOOL_NAMES
from .conversation_runtime import ConversationConfig

ASSISTANT_SCHEDULE_TOOL_NAMES = tuple(
    f"schedule.{action}" for action in ("create", "list", "edit", "pause", "resume", "cancel", "runs")
)
ASSISTANT_DIRECT_TOOL_NAMES = (*TOOL_NAMES, *ASSISTANT_SCHEDULE_TOOL_NAMES, *ASSISTANT_CARD_TOOL_NAMES, *ASSISTANT_DUPLEX_TOOL_NAMES, "SearchKnowledge", "SearchLibrary", "ask_user", "send_message", "send_file", "WebSearch")


ASSISTANT_EXCLUDED_TOOL_MESSAGES = (
    (
        "Bash",
        "Bash is not available to the personal assistant. Delegate shell commands, scripts, workspace checks, or execution work to a task using task_start (or task_update for an existing task).",
        "个人助理不能调用 Bash。请使用 task_start（或对已有任务使用 task_update）派发执行任务来完成命令行、脚本、工作区检查或具体执行工作。",
    ),
)

ASSISTANT_TASK_EXCLUDED_TOOL_MESSAGES = tuple(
    (
        name,
        "Conversation cards belong to the main assistant conversation and are not available inside background tasks. Return structured results or HTML artifact paths in your reply so the parent assistant can present cards to the user.",
        "卡片属于主助理对话，后台任务中不能直接操作卡片。请在回复中直接返回结构化数据或 HTML 产物路径，由主助理在主对话中呈现卡片。",
    )
    for name in ASSISTANT_CARD_TOOL_NAMES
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


def assistant_task_config(config: ConversationConfig) -> ConversationConfig:
    """Apply on background assistant-task runs to keep card authoring in the main assistant."""
    return replace(
        config,
        tool_scope=PluginToolScope(
            include_all_tools=True,
            excluded_tool_names=frozenset(ASSISTANT_CARD_TOOL_NAMES),
            excluded_tool_messages=ASSISTANT_TASK_EXCLUDED_TOOL_MESSAGES,
        ),
    )


def assistant_context_data(config: ConversationConfig, personal_assistant: bool) -> dict[str, object]:
    """Build assistant plugin context data, enabling high-water compaction when duplex is active."""
    from cyrene.core.context.compaction import DUPLEX_COMPACT_TRIGGER_RATIO
    from cyrene.core.plugin import application_plugin_service

    data: dict[str, object] = {
        "personal_assistant": personal_assistant,
        "assistant_home_owner": config.assistant_home_owner,
    }
    if personal_assistant and application_plugin_service("duplex") is not None:
        data["compaction_trigger_ratio"] = DUPLEX_COMPACT_TRIGGER_RATIO
    return data
