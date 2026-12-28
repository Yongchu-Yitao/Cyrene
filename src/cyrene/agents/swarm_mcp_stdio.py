"""Stdio MCP server launched by external ACP Agents for Cyrene Swarm orchestration.

Invoked automatically via official ACP ``session/new`` ``mcpServers``
(``McpServerStdio``): ``python -m cyrene.agents.swarm_mcp_stdio``.
Exposes role-scoped MCP tools (Commander or Worker) and proxies each call over
loopback HTTP to :class:`cyrene.agents.swarm_mcp.SwarmMcpBridge`.
"""

from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

_COMMANDER_TOOL_DEFS: list[Tool] = [
    Tool(
        name="swarm_list_executors",
        description="List available runnable agents (Cyrene built-in and installed external ACP agents) that can be assigned to tasks.",
        inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
    Tool(
        name="swarm_dispatch",
        description=(
            "Create and launch a Boost task group with one or more parallel/DAG subtasks. "
            "Assign each task any available executor via executor_id (e.g. 'cyrene', 'codex-acp', 'gemini', 'opencode', 'pi-acp'). "
            "Coding tasks automatically get isolated Git worktrees; review tasks can set inspect_worktree_of to inspect a coding task's worktree."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 200},
                "contract": {"type": "string", "maxLength": 30000},
                "concurrency": {"type": "integer", "minimum": 1, "maximum": 12},
                "tasks": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": {"type": "string"},
                            "name": {"type": "string"},
                            "role": {"type": "string", "enum": ["api", "ui", "metrics", "verify", "general"]},
                            "executor_id": {"type": "string"},
                            "permission_policy": {"type": "string", "enum": ["ask_user", "auto_read_only", "auto_in_worktree", "auto_all"]},
                            "inspect_worktree_of": {"type": "string"},
                            "goal": {"type": "string"},
                            "files": {"type": "array", "items": {"type": "string"}},
                            "deliverable": {"type": "string"},
                            "criteria": {"type": "string"},
                            "depends_on": {"type": "array", "items": {"type": "string"}},
                            "brief": {"type": "string"},
                        },
                        "required": ["name", "goal"],
                    },
                },
            },
            "required": ["title", "tasks"],
        },
    ),
    Tool(
        name="swarm_steer",
        description="Send a targeted instruction, answer, ruling, or @all shared constraint to existing task(s) in an active group.",
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string"},
                "targets": {"type": "array", "items": {"type": "string"}},
                "message": {"type": "string"},
                "kind": {"type": "string", "enum": ["instruction", "constraint", "answer", "ruling"]},
            },
            "required": ["group_id", "targets", "message"],
        },
    ),
    Tool(
        name="swarm_inspect",
        description="Inspect current status, summaries, worktree diffs, and messages of a task group or a specific task.",
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string"},
                "task_key": {"type": "string"},
            },
            "required": ["group_id"],
        },
    ),
    Tool(
        name="swarm_control",
        description=(
            "Control tasks in a group: retry a failed task, add_task, stop_task, stop_group, "
            "merge a reviewed task's worktree branch, or reassign a task to a different agent (executor_id)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string"},
                "action": {"type": "string", "enum": ["retry", "add_task", "stop_task", "stop_group", "merge", "reassign"]},
                "task_key": {"type": "string"},
                "executor_id": {"type": "string"},
                "message": {"type": "string"},
                "task": {"type": "object"},
            },
            "required": ["group_id", "action"],
        },
    ),
    Tool(
        name="swarm_deliver",
        description="Mark the task group completed and deliver the final summary to the user.",
        inputSchema={
            "type": "object",
            "properties": {
                "group_id": {"type": "string"},
                "summary": {"type": "string"},
            },
            "required": ["group_id", "summary"],
        },
    ),
]

_WORKER_TOOL_DEFS: list[Tool] = [
    Tool(
        name="swarm_ask",
        description="Ask the commander or a sibling task a clarifying question about contracts, requirements, or blockers.",
        inputSchema={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "'commander' or a sibling task_key"},
                "question": {"type": "string"},
            },
            "required": ["target", "question"],
        },
    ),
]


def _post_bridge(bridge_url: str, token: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps({"tool": tool_name, "arguments": arguments}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{bridge_url.rstrip('/')}/call",
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
            return {"ok": False, "error": parsed.get("error") or body}
        except Exception:
            return {"ok": False, "error": body or str(exc)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


async def _run_stdio_server() -> None:
    bridge_url = os.environ.get("CYRENE_SWARM_BRIDGE_URL", "").strip()
    token = os.environ.get("CYRENE_SWARM_TOKEN", "").strip()
    role = os.environ.get("CYRENE_SWARM_ROLE", "commander").strip().lower()

    server = Server("cyrene-swarm")
    tool_defs = _WORKER_TOOL_DEFS if role == "worker" else _COMMANDER_TOOL_DEFS

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return list(tool_defs)

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any] | None) -> list[TextContent]:
        payload = await asyncio.to_thread(
            _post_bridge,
            bridge_url,
            token,
            name,
            dict(arguments or {}),
        )
        if not payload.get("ok"):
            raise RuntimeError(str(payload.get("error") or "Swarm tool failed"))
        return [TextContent(type="text", text=json.dumps(payload.get("result") or {}, ensure_ascii=False))]

    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> None:
    asyncio.run(_run_stdio_server())


if __name__ == "__main__":
    main()
