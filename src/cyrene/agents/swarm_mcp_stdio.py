"""Zero-dependency stdlib stdio MCP server for Cyrene Swarm orchestration.

Invoked automatically via official ACP ``session/new`` ``mcpServers``
(``McpServerStdio``): ``python -m cyrene.agents.swarm_mcp_stdio``.
Exposes role-scoped MCP tools (Commander or Worker) and proxies each call over
a persistent keep-alive loopback HTTP/1.1 connection to
:class:`cyrene.agents.swarm_mcp.SwarmMcpBridge`.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import urllib.parse
from typing import Any

_COMMANDER_TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "swarm_list_executors",
        "description": "List available runnable agents (Cyrene built-in and installed external ACP agents) that can be assigned to tasks.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "swarm_dispatch",
        "description": (
            "Create and launch a Boost task group with one or more parallel/DAG subtasks. "
            "Assign each task any available executor via executor_id (e.g. 'cyrene', 'codex-acp', 'gemini', 'opencode', 'pi-acp'). "
            "Coding tasks automatically get isolated Git worktrees; review tasks can set inspect_worktree_of to inspect a coding task's worktree."
        ),
        "inputSchema": {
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
    },
    {
        "name": "swarm_steer",
        "description": "Send a targeted instruction, answer, ruling, or @all shared constraint to existing task(s) in an active group.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "group_id": {"type": "string"},
                "targets": {"type": "array", "items": {"type": "string"}},
                "message": {"type": "string"},
                "kind": {"type": "string", "enum": ["instruction", "constraint", "answer", "ruling"]},
            },
            "required": ["group_id", "targets", "message"],
        },
    },
    {
        "name": "swarm_inspect",
        "description": "Inspect current status, summaries, worktree diffs, and messages of a task group or a specific task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "group_id": {"type": "string"},
                "task_key": {"type": "string"},
            },
            "required": ["group_id"],
        },
    },
    {
        "name": "swarm_control",
        "description": (
            "Control tasks in a group: retry a failed task, add_task, stop_task, stop_group, "
            "merge a reviewed task's worktree branch, or reassign a task to a different agent (executor_id)."
        ),
        "inputSchema": {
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
    },
    {
        "name": "swarm_deliver",
        "description": "Mark the task group completed and deliver the final summary to the user.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "group_id": {"type": "string"},
                "summary": {"type": "string"},
            },
            "required": ["group_id", "summary"],
        },
    },
]

_WORKER_TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "swarm_ask",
        "description": "Ask the commander or a sibling task a clarifying question about contracts, requirements, or blockers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "'commander' or a sibling task_key"},
                "question": {"type": "string"},
            },
            "required": ["target", "question"],
        },
    },
]


def tool_defs_for_role(role: str) -> list[dict[str, Any]]:
    return list(_WORKER_TOOL_DEFS if str(role or "").strip().lower() == "worker" else _COMMANDER_TOOL_DEFS)


class _KeepAliveBridgeClient:
    def __init__(self, bridge_url: str, token: str) -> None:
        parsed = urllib.parse.urlsplit(bridge_url)
        self._host = parsed.hostname or "127.0.0.1"
        self._port = parsed.port or 80
        self._path = parsed.path.rstrip("/") + "/call"
        self._headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "Connection": "keep-alive",
        }
        self._conn: http.client.HTTPConnection | None = None

    def _connect(self) -> http.client.HTTPConnection:
        if self._conn is None:
            self._conn = http.client.HTTPConnection(self._host, self._port, timeout=180.0)
        return self._conn

    def _reset(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def call(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps({"tool": tool_name, "arguments": arguments}, ensure_ascii=False).encode("utf-8")
        for attempt in range(2):
            try:
                conn = self._connect()
                conn.request("POST", self._path, body=body, headers=self._headers)
                resp = conn.getresponse()
                raw = resp.read().decode("utf-8", errors="replace")
                if resp.getheader("connection", "").lower() == "close":
                    self._reset()
                try:
                    parsed = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    parsed = {"ok": False, "error": raw or f"HTTP {resp.status}"}
                if resp.status >= 400 and isinstance(parsed, dict):
                    return {"ok": False, "error": parsed.get("error") or raw or f"HTTP {resp.status}"}
                return parsed if isinstance(parsed, dict) else {"ok": False, "error": str(parsed)}
            except (http.client.HTTPException, OSError) as exc:
                self._reset()
                if attempt == 1:
                    return {"ok": False, "error": str(exc)}
        return {"ok": False, "error": "Swarm bridge unreachable"}

    def close(self) -> None:
        self._reset()


def _handle_request(
    req: dict[str, Any],
    tool_defs: list[dict[str, Any]],
    client: _KeepAliveBridgeClient,
) -> dict[str, Any] | None:
    req_id = req.get("id")
    if req_id is None:
        return None
    method = str(req.get("method") or "")
    params = req.get("params") if isinstance(req.get("params"), dict) else {}
    if method == "initialize":
        protocol = str(params.get("protocolVersion") or "2024-11-05")
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": protocol,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "cyrene-swarm", "version": "1.0.0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tool_defs}}
    if method == "tools/call":
        name = str(params.get("name") or "").strip()
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        payload = client.call(name, arguments)
        if not payload.get("ok"):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": str(payload.get("error") or "Swarm tool failed")}], "isError": True},
            }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": json.dumps(payload.get("result") or {}, ensure_ascii=False)}], "isError": False},
        }
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> None:
    bridge_url = os.environ.get("CYRENE_SWARM_BRIDGE_URL", "").strip()
    token = os.environ.get("CYRENE_SWARM_TOKEN", "").strip()
    role = os.environ.get("CYRENE_SWARM_ROLE", "commander").strip().lower()
    tool_defs = tool_defs_for_role(role)
    client = _KeepAliveBridgeClient(bridge_url, token)
    out = sys.stdout.buffer
    try:
        for raw_line in sys.stdin.buffer:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(req, dict):
                continue
            resp = _handle_request(req, tool_defs, client)
            if resp is not None:
                out.write((json.dumps(resp, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
                out.flush()
    finally:
        client.close()


if __name__ == "__main__":
    main()
