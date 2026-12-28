"""Graceful teardown for Cyrene's cross-cutting background work."""

from __future__ import annotations


async def shutdown_background_work() -> None:
    """Flush host-owned background work after domain run managers stop.

    Workbench Chat, Task, and Goal Loop own their AgentSession bridges and are
    drained by the application lifespan before this cross-cutting cleanup is
    entered.  Keeping the retired global Agent coordinator here caused a
    graceful server shutdown to mutate an unrelated legacy session instead of
    preserving the Plugin ContextTrees that startup recovery reopens.
    """
    from cyrene.agents import get_acp_runtime_service
    from cyrene.agents.swarm_mcp import get_swarm_mcp_bridge

    await get_acp_runtime_service().close_all()
    await get_swarm_mcp_bridge().close()
