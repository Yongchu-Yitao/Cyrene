"""Local loopback Orchestration MCP Bridge for external ACP Commanders & Workers.

External ACP agents (OpenCode, Codex ACP, Pi ACP, Gemini CLI) receive an
official ACP ``McpServerStdio`` entry in ``session/new`` / ``session/load``
pointing at :mod:`cyrene.agents.swarm_mcp_stdio`.  That tiny stdio MCP server
authenticates with a short-lived session-scoped token against this in-process
loopback bridge (bound strictly to ``127.0.0.1:0``), which dispatches tool
calls straight into Cyrene's Boost orchestration service.

Role isolation:
* ``commander`` scope: ``swarm_list_executors``, ``swarm_dispatch``,
  ``swarm_steer``, ``swarm_inspect``, ``swarm_control``, ``swarm_deliver``.
* ``worker`` scope: ``swarm_ask`` only (workers cannot dispatch sub-swarms).
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import sys
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from cyrene.agents.executor_pool import list_executors

logger = logging.getLogger(__name__)

COMMANDER_TOOLS = frozenset({
    "swarm_list_executors",
    "swarm_dispatch",
    "swarm_steer",
    "swarm_inspect",
    "swarm_control",
    "swarm_deliver",
})
WORKER_TOOLS = frozenset({"swarm_ask"})


@dataclass(frozen=True)
class SwarmMcpScope:
    token: str
    role: str  # "commander" | "worker"
    owner_session_id: str
    session_id: str
    workspace_path: str = ""
    group_id: str = ""
    task_key: str = ""
    allow_external_agents: bool = True
    trigger_run_id: str = ""


class SwarmMcpBridge:
    """In-process loopback HTTP JSON bridge backing ``swarm_mcp_stdio``."""

    def __init__(self, *, boost_service_provider: Callable[[], Any] | None = None) -> None:
        self._boost_provider = boost_service_provider
        self._scopes: dict[str, SwarmMcpScope] = {}
        self._server: asyncio.AbstractServer | None = None
        self._port: int = 0
        self._start_lock: asyncio.Lock | None = None

    def _get_boost_service(self) -> Any:
        if callable(self._boost_provider):
            svc = self._boost_provider()
            if svc is not None:
                return svc
        from cyrene.core.plugin import application_plugin_service

        svc = application_plugin_service("boost")
        if svc is None:
            raise RuntimeError("Cyrene Boost orchestration service is unavailable")
        return svc

    async def ensure_started(self) -> str:
        if self._server is not None and self._port > 0:
            return f"http://127.0.0.1:{self._port}"
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            if self._server is not None and self._port > 0:
                return f"http://127.0.0.1:{self._port}"
            self._server = await asyncio.start_server(
                self._handle_client,
                host="127.0.0.1",
                port=0,
            )
            sock = self._server.sockets[0]
            self._port = int(sock.getsockname()[1])
            logger.info("Swarm MCP loopback bridge listening on 127.0.0.1:%d", self._port)
            return f"http://127.0.0.1:{self._port}"

    async def close(self) -> None:
        self._scopes.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            self._port = 0

    def issue_scope(
        self,
        *,
        role: str,
        owner_session_id: str,
        session_id: str = "",
        workspace_path: str = "",
        group_id: str = "",
        task_key: str = "",
        allow_external_agents: bool = True,
        trigger_run_id: str = "",
    ) -> SwarmMcpScope:
        normalized_role = "worker" if str(role or "").strip().lower() == "worker" else "commander"
        token = f"cyswarm_{secrets.token_urlsafe(24)}"
        scope = SwarmMcpScope(
            token=token,
            role=normalized_role,
            owner_session_id=str(owner_session_id or ""),
            session_id=str(session_id or owner_session_id or ""),
            workspace_path=str(workspace_path or ""),
            group_id=str(group_id or ""),
            task_key=str(task_key or ""),
            allow_external_agents=bool(allow_external_agents),
            trigger_run_id=str(trigger_run_id or ""),
        )
        self._scopes[token] = scope
        return scope

    def revoke_scope(self, token: str) -> None:
        self._scopes.pop(str(token or ""), None)

    async def build_mcp_server_spec(self, scope: SwarmMcpScope) -> dict[str, Any]:
        """Return an official ACP ``McpServerStdio`` specification dict."""
        base_url = await self.ensure_started()
        return {
            "type": "stdio",
            "name": "cyrene-swarm",
            "command": sys.executable,
            "args": ["-m", "cyrene.agents.swarm_mcp_stdio"],
            "env": [
                {"name": "CYRENE_SWARM_BRIDGE_URL", "value": base_url},
                {"name": "CYRENE_SWARM_TOKEN", "value": scope.token},
                {"name": "CYRENE_SWARM_ROLE", "value": scope.role},
            ],
        }

    async def call_tool(self, token: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        scope = self._scopes.get(str(token or ""))
        if scope is None:
            raise PermissionError("Invalid or expired Cyrene Swarm token")
        allowed = COMMANDER_TOOLS if scope.role == "commander" else WORKER_TOOLS
        if tool_name not in allowed:
            raise PermissionError(f"Tool '{tool_name}' is not permitted for role '{scope.role}'")

        args = dict(arguments) if isinstance(arguments, dict) else {}
        if tool_name == "swarm_list_executors":
            executors = list_executors(include_external=scope.allow_external_agents)
            return {"executors": [ex.to_public_dict() for ex in executors]}

        svc = self._get_boost_service()
        effect = f"mcp:{scope.role}:{uuid.uuid4().hex[:12]}"

        if tool_name == "swarm_dispatch":
            args.setdefault("allow_external_agents", scope.allow_external_agents)
            return await svc.dispatch(
                scope.owner_session_id,
                args,
                effect=effect,
                workspace=scope.workspace_path,
                trigger_run_id=scope.trigger_run_id,
            )
        if tool_name == "swarm_steer":
            return await svc.steer(
                scope.owner_session_id,
                args,
                effect=effect,
                workspace=scope.workspace_path,
            )
        if tool_name == "swarm_inspect":
            return await svc.inspect(scope.owner_session_id, args)
        if tool_name == "swarm_control":
            return await svc.control(
                scope.owner_session_id,
                args,
                effect=effect,
                workspace=scope.workspace_path,
            )
        if tool_name == "swarm_deliver":
            return await svc.deliver(scope.owner_session_id, args, effect=effect)
        if tool_name == "swarm_ask":
            return await svc.ask(
                scope.session_id,
                str(args.get("target") or "commander"),
                str(args.get("question") or ""),
                effect=effect,
            )
        raise ValueError(f"Unknown tool: {tool_name}")

    # ------------------------------------------------------------------
    # Minimal loopback HTTP/1.1 JSON handler (POST /call)
    # ------------------------------------------------------------------

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=15.0)
            header_lines = raw_head.decode("utf-8", errors="replace").split("\r\n")
            request_line = header_lines[0].split(" ")
            method = request_line[0] if request_line else ""
            path = request_line[1] if len(request_line) > 1 else ""
            headers: dict[str, str] = {}
            for line in header_lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            content_len = min(int(headers.get("content-length") or 0), 4 * 1024 * 1024)
            body_bytes = await asyncio.wait_for(reader.readexactly(content_len), timeout=15.0) if content_len > 0 else b"{}"

            if method != "POST" or path != "/call":
                await self._write_json(writer, 404, {"ok": False, "error": "not_found"})
                return

            auth = headers.get("authorization", "")
            token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            payload = json.loads(body_bytes.decode("utf-8"))
            tool_name = str(payload.get("tool") or "").strip()
            arguments = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}

            try:
                result = await self.call_tool(token, tool_name, arguments)
                await self._write_json(writer, 200, {"ok": True, "result": result})
            except PermissionError as exc:
                await self._write_json(writer, 403, {"ok": False, "error": str(exc)})
            except ValueError as exc:
                await self._write_json(writer, 400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                logger.exception("Swarm MCP bridge tool call failed: %s", tool_name)
                await self._write_json(writer, 500, {"ok": False, "error": str(exc)})
        except Exception:
            try:
                await self._write_json(writer, 400, {"ok": False, "error": "invalid_request"})
            except Exception:
                pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    @staticmethod
    async def _write_json(writer: asyncio.StreamWriter, status: int, data: dict[str, Any]) -> None:
        reason = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found", 500: "Internal Server Error"}.get(status, "OK")
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        resp = (
            f"HTTP/1.1 {status} {reason}\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("utf-8") + body
        writer.write(resp)
        await writer.drain()


_DEFAULT_SWARM_MCP_BRIDGE: SwarmMcpBridge | None = None


def get_swarm_mcp_bridge() -> SwarmMcpBridge:
    global _DEFAULT_SWARM_MCP_BRIDGE
    if _DEFAULT_SWARM_MCP_BRIDGE is None:
        _DEFAULT_SWARM_MCP_BRIDGE = SwarmMcpBridge()
    return _DEFAULT_SWARM_MCP_BRIDGE


__all__ = [
    "COMMANDER_TOOLS",
    "SwarmMcpBridge",
    "SwarmMcpScope",
    "WORKER_TOOLS",
    "get_swarm_mcp_bridge",
]
