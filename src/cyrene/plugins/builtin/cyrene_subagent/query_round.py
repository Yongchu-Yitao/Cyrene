"""Tool implementation for query_round."""

from __future__ import annotations

from typing import Any

from cyrene.core.plugin import PluginContext
from cyrene.plugins.native_runtime import plugin_localized

from ._service import current_agent_id, result_text, subagent_manager
from .definitions import get_native_tool_def

TOOL_NAME = 'query_round'
TOOL_DEF = get_native_tool_def(TOOL_NAME)


def _tool_query_round(
    args: dict[str, Any],
    context: PluginContext,
) -> str:
    """Query live round status for the main agent."""
    if current_agent_id(context) != "main":
        return plugin_localized(
            context,
            "Only the main agent can inspect live round status.",
            "只有主 Agent 可以查看实时轮次状态。",
        )
    result = dict(
        subagent_manager(context).query(
            round_id=str(args.get("round_id", "")).strip()
        )
    )
    subagents = result.get("subagents") or []
    has_pending = any(
        isinstance(item, dict)
        and (
            item.get("ready_for_delivery")
            or str(item.get("status") or "") not in {"done", "failed", "cancelled", "timeout", "incomplete"}
        )
        for item in subagents
    )
    if has_pending:
        result["waiting_note"] = plugin_localized(
            context,
            "Active or finished subagents deliver their results automatically in one batch "
            "after you end your current turn. Stop polling and yield without writing the "
            "final answer until all results arrive.",
            "运行中或已完成的子 Agent 会在你结束当前轮后一次性自动汇总投递结果。"
            "请停止轮询，不要提前写出最终回答，直接结束当前轮等待自动唤醒即可。",
        )
    return result_text(result)


handler = _tool_query_round

__all__ = ["TOOL_NAME", "TOOL_DEF", "handler", "_tool_query_round"]
