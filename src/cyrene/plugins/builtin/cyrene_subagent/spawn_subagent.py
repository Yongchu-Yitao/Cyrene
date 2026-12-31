"""Tool implementation for spawn_subagent."""

from __future__ import annotations

from typing import Any

from cyrene.core.plugin import PluginContext
from cyrene.plugins.native_runtime import plugin_localized

from ._service import current_agent_id, current_effect_key, subagent_manager
from .definitions import get_native_tool_def
from .policy import current_spawn_policy

TOOL_NAME = 'spawn_subagent'
TOOL_DEF = get_native_tool_def(TOOL_NAME)


async def _tool_spawn_subagent(
    args: dict[str, Any],
    context: PluginContext,
) -> str:
    """Spawn a sub-agent to handle a specific task."""
    agent_id = str(args.get("agent_id", ""))
    task = str(args.get("task", ""))
    if not agent_id or not task:
        return plugin_localized(
            context,
            "Error: agent_id and task are required.",
            "错误：必须提供 agent_id 和 task。",
        )
    requester_id = current_agent_id(context)
    if requester_id != "main":
        return plugin_localized(
            context,
            "Only the main agent can spawn subagents.",
            "只有主 Agent 可以创建子 Agent。",
        )
    if current_spawn_policy() == "off":
        return plugin_localized(
            context,
            "Subagent spawning is disabled by the current spawn policy "
            "(`off`). Continue in single-Agent mode unless the user changes "
            "this setting.",
            "当前生成策略为 `off`，已禁用子 Agent 创建。请继续以单 Agent "
            "模式执行，除非用户更改此设置。",
        )

    await subagent_manager(context).spawn(
        requester_id,
        agent_id,
        task,
        mode=str(args.get("mode") or "execution"),
        success_criteria=args.get("success_criteria"),
        discussion_max_messages=args.get("max_messages"),
        discussion_id=str(args.get("discussion_id") or ""),
        use_secondary=bool(args.get("use_secondary")),
        role=str(args.get("role") or ""),
        effect_key=current_effect_key(),
    )
    return plugin_localized(
        context,
        "Sub-agent '{agent_id}' started. Task: {task}\n"
        "Do not poll or write the final answer yet: end your current turn once "
        "delegation is done, and the runtime will wait for all active subagents "
        "and wake you once with all results together.",
        "子 Agent '{agent_id}' 已启动。任务：{task}\n"
        "无需轮询，也不要提前给出最终回答：派发完子任务后结束当前轮即可，"
        "系统会自动等待所有子 Agent 完成，并一次性把全部结果汇总唤醒你。",
        agent_id=agent_id,
        task=task[:80],
    )


handler = _tool_spawn_subagent

__all__ = ["TOOL_NAME", "TOOL_DEF", "handler", "_tool_spawn_subagent"]
