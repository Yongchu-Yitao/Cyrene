"""Official ACP (Agent Client Protocol) SDK stdio transport for Cyrene.

Built directly on top of the official ``agent-client-protocol`` Python SDK:
* :class:`CyreneAcpClient` implements :class:`acp.Client` to receive typed
  official ``session/update``, ``session/request_permission``,
  ``elicitation/create``, and workspace-jailed ``fs/*`` calls.
* :class:`AcpStdioTransport` spawns a bare-command validated child process
  with an allowlisted environment, bounded stderr capture, bounded frame
  enforcement, finite stdin write deadlines, and attaches an official
  :class:`acp.client.connection.ClientSideConnection` to it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import urllib.parse
import uuid
from collections import deque
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

from acp import schema as acp_schema
from acp._jsonrpc import decode_message, error_response
from acp.client.connection import ClientSideConnection
from acp.exceptions import RequestError as AcpRequestError

from cyrene.agents.acp_protocol import (
    ACP_METHOD_AUTH_STATUS_UPDATE,
    ACP_METHOD_ELICITATION_CREATE,
    ACP_METHOD_QUOTA_STATUS_UPDATE,
    ACP_METHOD_REQUEST_PERMISSION,
    ACP_METHOD_SESSION_UPDATE,
    ACP_PROTOCOL_VERSION,
    JsonRpcError,
    frame_kind,
)
from cyrene.agents.errors import AgentRuntimeError

logger = logging.getLogger(__name__)

_BARE_COMMAND_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

DEFAULT_REQUEST_TIMEOUT_SECONDS = 120.0
DEFAULT_INITIALIZE_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_FRAME_BYTES = 16 * 1_048_576  # 16 MiB per JSON-RPC frame
DEFAULT_STDERR_LIMIT_BYTES = 65_536  # 64 KiB captured stderr
DEFAULT_SHUTDOWN_GRACE_SECONDS = 5.0
DEFAULT_KILL_GRACE_SECONDS = 3.0
_MAX_PROTOCOL_ERRORS = 8
_NOTIFICATION_QUEUE_MAX = 10_000
_EOF_SENTINEL: dict[str, Any] = {"__cyrene_eof__": True}

# Allowlisted base environment variables passed to external ACP child processes.
# Cyrene credentials are never inherited. External ACPs authenticate natively
# via their own local config directories (XDG_*, HOME) or OAuth.
SAFE_BASE_ENV_KEYS = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE",
    "LC_MESSAGES", "LC_NUMERIC", "LC_TIME", "TMPDIR", "TMP", "TERM",
    "NO_COLOR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    "CLICOLOR", "CLICOLOR_FORCE", "FORCE_COLOR",
    # Windows equivalents for native CLI auth/config resolution.
    "APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "SYSTEMROOT", "COMSPEC", "PATHEXT",
})

_PROXY_SCHEMES = frozenset({"http", "https", "socks5", "socks5h"})

PermissionEvaluator = Callable[
    [dict[str, Any], list[dict[str, Any]]],
    str | None | Awaitable[str | None],
]


def _safe_proxy_url(value: object) -> str:
    candidate = str(value or "").strip()
    if not candidate:
        return ""
    try:
        parsed = urllib.parse.urlsplit(candidate)
        if (
            parsed.scheme.lower() not in _PROXY_SCHEMES
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            return ""
        _ = parsed.port
    except ValueError:
        return ""
    return candidate


def safe_proxy_environment(
    base: dict[str, str] | None = None,
) -> dict[str, str]:
    """Validate an explicitly supplied, credential-free proxy environment."""
    source = os.environ if base is None else base
    result: dict[str, str] = {}
    for upper in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        value = _safe_proxy_url(source.get(upper) or source.get(upper.lower()))
        if value:
            result[upper] = value
            result[upper.lower()] = value
    no_proxy = str(source.get("NO_PROXY") or source.get("no_proxy") or "").strip()
    if no_proxy:
        result["NO_PROXY"] = no_proxy
        result["no_proxy"] = no_proxy
    return result


def is_valid_bare_command(command: str) -> bool:
    """True only for a bare executable name without path or arguments."""
    return isinstance(command, str) and bool(_BARE_COMMAND_PATTERN.fullmatch(command.strip()))


def build_safe_env(
    *,
    base: dict[str, str] | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Construct the child environment from an allowlist plus explicit extras."""
    source = base if isinstance(base, dict) else os.environ
    env = {key: str(source[key]) for key in SAFE_BASE_ENV_KEYS if key in source}
    if isinstance(extra, dict):
        for key, value in extra.items():
            if isinstance(key, str) and key.strip() and isinstance(value, str):
                env[key.strip()] = value
    return env


def _dump_model(model: Any) -> dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump(by_alias=True, exclude_none=True)
    return dict(model) if isinstance(model, dict) else {}


def _dump_session_update(update: Any) -> dict[str, Any]:
    if (isinstance(update, (acp_schema.AgentMessageChunk, acp_schema.AgentThoughtChunk))
            and update.message_id is None and update.field_meta is None
            and isinstance(update.content, acp_schema.TextContentBlock)
            and update.content.annotations is None and update.content.field_meta is None):
        return {"sessionUpdate": update.session_update, "content": {"type": "text", "text": update.content.text}}
    return _dump_model(update)


def _signal_queue_eof(q: asyncio.Queue[dict[str, Any]]) -> None:
    with contextlib.suppress(asyncio.QueueFull):
        q.put_nowait(_EOF_SENTINEL)


def _cyrene_version() -> str:
    try:
        from importlib.metadata import version

        return version("cyrene")
    except Exception:
        return "0.9.3"


class AcpTransportError(AgentRuntimeError):
    """Transport-level failure normalized to a stable ``failureKind``."""


class _BoundedStdioTransport:
    """Official ``acp._transport.Transport`` over subprocess stdio with hard bounds.

    Enforces ``max_frame_bytes`` on stdout reads, finite ``write_timeout`` on
    stdin drains, protocol-error thresholds, and triggers ``on_eof`` /
    ``on_protocol_failure`` so :class:`AcpStdioTransport` observes crashes
    immediately.
    """

    def __init__(
        self,
        owner: "AcpStdioTransport",
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        self._owner = owner
        self._reader = reader
        self._writer = writer
        self._write_lock = asyncio.Lock()
        self._closed = False
        self._error_send_failed = False

    async def send(self, message: dict[str, Any]) -> None:
        if self._closed or self._owner._closed:
            raise ConnectionError("ACP transport is closed")
        encoded = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        async with self._write_lock:
            if self._closed or self._owner._closed:
                raise ConnectionError("ACP transport is closed")
            try:
                async with asyncio.timeout(self._owner.write_timeout):
                    self._writer.write(encoded)
                    await self._writer.drain()
            except (TimeoutError, asyncio.CancelledError) as exc:
                error = AcpTransportError(
                    "agent_crashed",
                    "ACP stdin write did not settle",
                    detail={"kind": "write_interrupted", "timeout": self._owner.write_timeout},
                    retryable=False,
                )
                self._owner._fail_transport(error)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise ConnectionError(str(error)) from exc
            except (BrokenPipeError, ConnectionResetError, RuntimeError, OSError) as exc:
                self._owner._on_eof_or_error()
                raise ConnectionError(f"failed to write to ACP stdin: {exc}") from exc

    async def receive(self) -> dict[str, Any] | None:
        while not self._closed and not self._owner._closed:
            try:
                line = await self._read_bounded_line()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._owner._record_protocol_error("reader_error", str(exc))
                self._owner._on_eof_or_error()
                return None
            if line is None:
                self._owner._on_eof_or_error()
                return None
            if len(line) > self._owner.max_frame_bytes:
                self._owner._record_protocol_error(
                    "frame_too_large",
                    f"stdout frame exceeded {self._owner.max_frame_bytes} bytes",
                )
                continue
            stripped = line.strip()
            if not stripped:
                continue
            try:
                message = decode_message(stripped)
            except AcpRequestError as error:
                self._owner._record_protocol_error("invalid_json", stripped[:200].decode("utf-8", errors="replace"))
                if not self._error_send_failed and not self._owner._closed:
                    try:
                        await self.send(error_response(error))
                    except ConnectionError:
                        self._error_send_failed = True
                continue
            if message is not None:
                return message
        return None

    async def _read_bounded_line(self) -> bytes | None:
        chunks: list[bytes] = []
        total = 0
        limit = self._owner.max_frame_bytes
        while True:
            try:
                part = await self._reader.readuntil(b"\n")
            except asyncio.LimitOverrunError as exc:
                chunk = await self._reader.readexactly(exc.consumed)
                total += len(chunk)
                if total <= limit:
                    chunks.append(chunk)
                else:
                    # Drain until newline without retaining unbounded memory.
                    await self._drain_until_newline()
                    return b"x" * (limit + 1)
            except asyncio.IncompleteReadError as exc:
                if not exc.partial and not chunks:
                    return None
                chunks.append(exc.partial)
                return b"".join(chunks)
            else:
                total += len(part)
                if total > limit:
                    return b"x" * (limit + 1)
                chunks.append(part)
                return b"".join(chunks)

    async def _drain_until_newline(self) -> None:
        while True:
            try:
                await self._reader.readuntil(b"\n")
                return
            except asyncio.LimitOverrunError as exc:
                await self._reader.readexactly(exc.consumed)
            except asyncio.IncompleteReadError:
                return

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            if not self._writer.is_closing():
                self._writer.close()


class CyreneAcpClient:
    """Official ``acp.Client`` implementation wired into :class:`AcpStdioTransport`."""

    def __init__(self, transport: "AcpStdioTransport") -> None:
        self._transport = transport
        self._pending_permissions: dict[str, asyncio.Future[acp_schema.RequestPermissionResponse]] = {}
        self._pending_elicitations: dict[str, asyncio.Future[Any]] = {}

    def on_connect(self, conn: Any) -> None:
        return None

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        self._transport._queue_notification({
            "jsonrpc": "2.0",
            "method": ACP_METHOD_SESSION_UPDATE,
            "params": {"sessionId": str(session_id or ""), "update": _dump_session_update(update)},
        })

    async def request_permission(
        self,
        session_id: str,
        tool_call: acp_schema.ToolCallUpdate,
        options: list[acp_schema.PermissionOption],
        **kwargs: Any,
    ) -> acp_schema.RequestPermissionResponse:
        tool_dict = _dump_model(tool_call)
        option_dicts = [_dump_model(opt) for opt in (options or [])]

        # Allow per-connection / per-task PermissionPolicy to auto-approve
        # safe requests without interrupting the user.
        evaluator = self._transport.permission_evaluator
        if callable(evaluator):
            try:
                decision = evaluator(tool_dict, option_dicts)
                if asyncio.iscoroutine(decision) or isinstance(decision, Awaitable):
                    decision = await decision
            except Exception:
                logger.warning("Permission policy evaluator failed; escalating to user", exc_info=True)
                decision = None
            if isinstance(decision, str) and decision.strip():
                option_id = decision.strip()
                if any(str(opt.get("optionId") or "") == option_id for opt in option_dicts):
                    return acp_schema.RequestPermissionResponse(
                        outcome=acp_schema.AllowedOutcome(outcome="selected", option_id=option_id)
                    )

        request_id = f"perm_{uuid.uuid4().hex[:12]}"
        loop = asyncio.get_running_loop()
        future: asyncio.Future[acp_schema.RequestPermissionResponse] = loop.create_future()
        self._pending_permissions[request_id] = future
        frame = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": ACP_METHOD_REQUEST_PERMISSION,
            "params": {
                "sessionId": str(session_id or ""),
                "toolCall": tool_dict,
                "options": option_dicts,
            },
        }
        self._transport._queue_notification(frame)
        try:
            return await future
        except asyncio.CancelledError:
            return acp_schema.RequestPermissionResponse(
                outcome=acp_schema.DeniedOutcome(outcome="cancelled")
            )
        finally:
            self._pending_permissions.pop(request_id, None)

    async def create_elicitation(
        self,
        message: str,
        mode: Any,
        **kwargs: Any,
    ) -> Any:
        request_id = f"elic_{uuid.uuid4().hex[:12]}"
        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()
        self._pending_elicitations[request_id] = future
        params: dict[str, Any] = {"message": str(message or "")}
        mode_dict = _dump_model(mode)
        if mode_dict:
            params.update(mode_dict)
        if kwargs:
            params.update({k: v for k, v in kwargs.items() if v is not None})
        frame = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": ACP_METHOD_ELICITATION_CREATE,
            "params": params,
        }
        self._transport._queue_notification(frame)
        try:
            return await future
        except asyncio.CancelledError:
            return acp_schema.CancelElicitationResponse(action="cancel")
        finally:
            self._pending_elicitations.pop(request_id, None)

    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None:
        return None

    async def auth_status_update(
        self,
        state: str,
        accounts: list[Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._transport._queue_notification({
            "jsonrpc": "2.0",
            "method": ACP_METHOD_AUTH_STATUS_UPDATE,
            "params": {
                "state": str(state or ""),
                "accounts": [_dump_model(acc) for acc in (accounts or [])],
            },
        })

    async def quota_status_update(self, pools: list[Any], **kwargs: Any) -> None:
        self._transport._queue_notification({
            "jsonrpc": "2.0",
            "method": ACP_METHOD_QUOTA_STATUS_UPDATE,
            "params": {
                "pools": [_dump_model(pool) for pool in (pools or [])],
            },
        })

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: int | None = None,
        limit: int | None = None,
        **kwargs: Any,
    ) -> acp_schema.ReadTextFileResponse:
        target = self._resolve_jailed_path(path)
        if not target.is_file():
            raise AcpRequestError.resource_not_found(str(path))
        content = await asyncio.to_thread(target.read_text, encoding="utf-8", errors="replace")
        if line is not None or limit is not None:
            lines = content.splitlines(keepends=True)
            start = max(0, int(line or 1) - 1)
            end = start + max(1, int(limit)) if limit is not None else len(lines)
            content = "".join(lines[start:end])
        return acp_schema.ReadTextFileResponse(content=content)

    async def write_text_file(
        self,
        session_id: str,
        path: str,
        content: str,
        **kwargs: Any,
    ) -> acp_schema.WriteTextFileResponse:
        target = self._resolve_jailed_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_text, str(content or ""), encoding="utf-8")
        return acp_schema.WriteTextFileResponse()

    def _resolve_jailed_path(self, raw_path: str) -> Path:
        root_raw = str(self._transport.cwd or "").strip()
        if not root_raw:
            raise AcpRequestError.invalid_params({"path": "workspace root is not set"})
        root = Path(root_raw).resolve()
        candidate = Path(str(raw_path or ""))
        target = (candidate if candidate.is_absolute() else root / candidate).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise AcpRequestError.invalid_params(
                {"path": "path escapes session workspace boundary"}
            ) from exc
        return target

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise AcpRequestError.method_not_found(method)

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        logger.debug("ignoring unknown ACP extension notification %r", method)

    # ------------------------------------------------------------------
    # Pending interaction resolution (called by AcpConnection)
    # ------------------------------------------------------------------

    def resolve_permission(self, request_id: str, option_id: str) -> bool:
        future = self._pending_permissions.pop(str(request_id or ""), None)
        if future is None or future.done():
            return False
        future.set_result(
            acp_schema.RequestPermissionResponse(
                outcome=acp_schema.AllowedOutcome(outcome="selected", option_id=str(option_id))
            )
        )
        return True

    def cancel_permission(self, request_id: str) -> bool:
        future = self._pending_permissions.pop(str(request_id or ""), None)
        if future is None or future.done():
            return False
        future.set_result(
            acp_schema.RequestPermissionResponse(
                outcome=acp_schema.DeniedOutcome(outcome="cancelled")
            )
        )
        return True

    def cancel_all_permissions(self) -> None:
        for future in list(self._pending_permissions.values()):
            if not future.done():
                future.set_result(
                    acp_schema.RequestPermissionResponse(
                        outcome=acp_schema.DeniedOutcome(outcome="cancelled")
                    )
                )
        self._pending_permissions.clear()

    def resolve_elicitation(self, request_id: str, value: object) -> bool:
        future = self._pending_elicitations.pop(str(request_id or ""), None)
        if future is None or future.done():
            return False
        if isinstance(value, dict):
            content = value
        else:
            content = {"text": str(value or "")}
        future.set_result(acp_schema.AcceptElicitationResponse(action="accept", content=content))
        return True

    def cancel_all_elicitations(self) -> None:
        for future in list(self._pending_elicitations.values()):
            if not future.done():
                future.set_result(acp_schema.CancelElicitationResponse(action="cancel"))
        self._pending_elicitations.clear()

    def has_pending_permission(self, request_id: str) -> bool:
        future = self._pending_permissions.get(str(request_id or ""))
        return future is not None and not future.done()

    def has_pending_elicitation(self, request_id: str) -> bool:
        future = self._pending_elicitations.get(str(request_id or ""))
        return future is not None and not future.done()


class AcpStdioTransport:
    """Official ACP v1 stdio transport backed by ``acp.ClientSideConnection``."""

    def __init__(
        self,
        command: str,
        args: tuple[str, ...] = (),
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        which_fn: Callable[[str], str | None] | None = None,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
        initialize_timeout: float = DEFAULT_INITIALIZE_TIMEOUT_SECONDS,
        max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES,
        stderr_limit_bytes: int = DEFAULT_STDERR_LIMIT_BYTES,
        shutdown_grace_seconds: float = DEFAULT_SHUTDOWN_GRACE_SECONDS,
        kill_grace_seconds: float = DEFAULT_KILL_GRACE_SECONDS,
        notification_limit: int = _NOTIFICATION_QUEUE_MAX,
        write_timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        self.command = str(command or "").strip()
        self.args = tuple(str(arg) for arg in (args or ()))
        self.env = dict(env) if isinstance(env, dict) else None
        self.cwd = cwd
        self._which = which_fn or (
            lambda cmd: shutil.which(cmd, path=(self.env or {}).get("PATH"))
        )
        self.request_timeout = float(request_timeout)
        self.initialize_timeout = float(initialize_timeout)
        self.max_frame_bytes = int(max_frame_bytes)
        self.stderr_limit = int(stderr_limit_bytes)
        self.shutdown_grace = float(shutdown_grace_seconds)
        self.kill_grace = float(kill_grace_seconds)
        self.notification_limit = max(1, int(notification_limit))
        self.write_timeout = float(write_timeout)
        if self.write_timeout <= 0:
            raise ValueError("write_timeout must be positive")

        self.process: asyncio.subprocess.Process | None = None
        self.client = CyreneAcpClient(self)
        self.connection: ClientSideConnection | None = None
        self._sdk_transport: _BoundedStdioTransport | None = None
        self.permission_evaluator: PermissionEvaluator | None = None

        self.negotiated_protocol_version: int = 0
        self.agent_capabilities: dict[str, Any] = {}
        self.auth_methods: list[dict[str, Any]] = []
        self.agent_info: dict[str, Any] = {}
        self.initialized: bool = False

        self._notifications: asyncio.Queue[dict[str, Any]] = asyncio.Queue(
            maxsize=self.notification_limit
        )
        self._terminal_error: AcpTransportError | None = None
        self._dropped_notifications = 0
        self._stderr_lines: deque[str] = deque()
        self._stderr_bytes = 0
        self._stderr_truncated = False
        self._protocol_errors: list[dict[str, Any]] = []
        self._closing = False
        self._closed = False
        self._started = False
        self._stderr_task: asyncio.Task[Any] | None = None
        self._close_lock: asyncio.Lock | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Validate bare command, spawn subprocess, and bind official ACP SDK."""
        if self._started:
            return
        if not is_valid_bare_command(self.command):
            raise AcpTransportError(
                "dependency_missing",
                f"ACP command {self.command!r} is not a bare executable name",
            )
        resolved = self._which(self.command)
        if not resolved:
            raise AcpTransportError(
                "dependency_missing",
                f"ACP command {self.command!r} not found on PATH",
                detail={"command": self.command},
            )
        env = build_safe_env(base=None, extra=self.env)
        try:
            self.process = await asyncio.create_subprocess_exec(
                resolved,
                *self.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=self.cwd,
                limit=max(65_536, min(self.max_frame_bytes + 1, 16 * 1_048_576)),
            )
        except (OSError, ValueError) as exc:
            raise AcpTransportError(
                "dependency_missing",
                f"failed to start ACP command {self.command!r}: {exc}",
                detail={"command": self.command},
            ) from exc
        assert self.process.stdin is not None and self.process.stdout is not None
        self._started = True
        self._close_lock = asyncio.Lock()
        self._sdk_transport = _BoundedStdioTransport(self, self.process.stdout, self.process.stdin)
        self.connection = ClientSideConnection(
            self.client,
            self._sdk_transport,
            use_unstable_protocol=True,
        )
        self._stderr_task = asyncio.create_task(self._drain_stderr())

    # ------------------------------------------------------------------
    # Official ACP Client -> Agent RPC surface
    # ------------------------------------------------------------------

    async def _call_sdk(
        self,
        method_label: str,
        coro: Awaitable[Any],
        *,
        timeout: float | None = None,
    ) -> Any:
        self._ensure_running()
        effective_timeout = self.request_timeout if timeout is None else float(timeout)
        try:
            async with asyncio.timeout(effective_timeout if effective_timeout > 0 else None):
                return await coro
        except asyncio.TimeoutError:
            raise AcpTransportError(
                "agent_crashed",
                f"ACP request {method_label!r} timed out after {effective_timeout:g}s",
                detail={"method": method_label, "timeout": effective_timeout, "kind": "timeout"},
                retryable=not self._closed,
            ) from None
        except AcpRequestError as exc:
            rpc_error = JsonRpcError(int(exc.code), str(getattr(exc, "message", "") or exc), data=exc.data)
            raise AcpTransportError(
                "protocol_mismatch",
                f"ACP method {method_label!r} failed: {rpc_error}",
                detail={
                    "method": method_label,
                    "jsonrpc": rpc_error.to_dict(),
                    "methodNotFound": rpc_error.is_method_not_found,
                },
            ) from exc
        except AcpTransportError:
            raise
        except ConnectionError as exc:
            if self._terminal_error is not None:
                raise self._terminal_error from exc
            raise AcpTransportError(
                "agent_crashed",
                f"ACP connection failed during {method_label!r}: {exc}",
                detail={"method": method_label},
                retryable=True,
            ) from exc
        except Exception as exc:
            if self._terminal_error is not None:
                raise self._terminal_error from exc
            raise AcpTransportError(
                "protocol_mismatch",
                f"ACP call {method_label!r} failed: {exc}",
                detail={"method": method_label},
            ) from exc

    async def initialize(self) -> dict[str, Any]:
        """Perform official ACP v1 ``initialize`` handshake."""
        self._ensure_running()
        assert self.connection is not None
        client_caps = acp_schema.ClientCapabilities(
            fs=acp_schema.FileSystemCapabilities(
                read_text_file=False,
                write_text_file=False,
            ),
            terminal=False,
            session=acp_schema.ClientSessionCapabilities(
                config_options=acp_schema.SessionConfigOptionsCapabilities(
                    boolean=acp_schema.BooleanConfigOptionCapabilities()
                ),
                notices=acp_schema.NoticeCapabilities(),
            ),
        )
        client_info = acp_schema.Implementation(
            name="cyrene",
            title="Cyrene",
            version=_cyrene_version(),
        )
        resp = await self._call_sdk(
            "initialize",
            self.connection.initialize(
                protocol_version=ACP_PROTOCOL_VERSION,
                client_capabilities=client_caps,
                client_info=client_info,
            ),
            timeout=self.initialize_timeout,
        )
        self.negotiated_protocol_version = max(int(getattr(resp, "protocol_version", 0) or 0), 0)
        self.agent_capabilities = _dump_model(getattr(resp, "agent_capabilities", None))
        raw_auth = getattr(resp, "auth_methods", None) or []
        self.auth_methods = [_dump_model(item) for item in raw_auth]
        self.agent_info = _dump_model(getattr(resp, "agent_info", None))
        self.initialized = True
        return {
            "protocolVersion": self.negotiated_protocol_version,
            "agentCapabilities": self.agent_capabilities,
            "authMethods": self.auth_methods,
            "agentInfo": self.agent_info,
        }

    async def authenticate(self, method_id: str) -> dict[str, Any]:
        self._ensure_running()
        assert self.connection is not None
        resp = await self._call_sdk(
            "authenticate",
            self.connection.authenticate(method_id=str(method_id)),
        )
        return _dump_model(resp)

    async def logout(self) -> dict[str, Any]:
        self._ensure_running()
        assert self.connection is not None
        resp = await self._call_sdk("logout", self.connection.logout())
        return _dump_model(resp)

    async def new_session(
        self,
        *,
        cwd: str,
        mcp_servers: list[Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_running()
        assert self.connection is not None
        resp = await self._call_sdk(
            "session/new",
            self.connection.new_session(
                cwd=str(cwd or "/"),
                mcp_servers=list(mcp_servers or []),
            ),
        )
        return _dump_model(resp)

    async def load_session(
        self,
        *,
        session_id: str,
        cwd: str,
        mcp_servers: list[Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_running()
        assert self.connection is not None
        resp = await self._call_sdk(
            "session/load",
            self.connection.load_session(
                cwd=str(cwd or "/"),
                session_id=str(session_id),
                mcp_servers=list(mcp_servers or []),
            ),
        )
        return _dump_model(resp)

    async def set_session_mode(self, *, session_id: str, mode_id: str) -> dict[str, Any]:
        self._ensure_running()
        assert self.connection is not None
        resp = await self._call_sdk(
            "session/set_mode",
            self.connection.set_session_mode(
                session_id=str(session_id),
                mode_id=str(mode_id),
            ),
        )
        return _dump_model(resp)

    async def set_config_option(self, *, session_id: str, config_id: str, value: str | bool) -> dict[str, Any]:
        self._ensure_running()
        assert self.connection is not None
        resp = await self._call_sdk("session/set_config_option", self.connection.set_config_option(config_id=str(config_id), session_id=str(session_id), value=value))
        return _dump_model(resp)

    async def prompt(self, *, session_id: str, blocks: list[Any]) -> dict[str, Any]:
        self._ensure_running()
        assert self.connection is not None
        resp = await self._call_sdk("session/prompt", self.connection.prompt(session_id=str(session_id), prompt=blocks), timeout=0)
        return _dump_model(resp)

    async def cancel(self, *, session_id: str) -> None:
        self._ensure_running()
        assert self.connection is not None
        self.client.cancel_all_permissions()
        self.client.cancel_all_elicitations()
        await self._call_sdk("session/cancel", self.connection.cancel(session_id=str(session_id)), timeout=10.0)

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Any:
        """Low-level JSON-RPC request via the underlying official SDK Connection."""
        self._ensure_running()
        assert self.connection is not None
        return await self._call_sdk(
            method,
            self.connection._conn.send_request(method, params),
            timeout=timeout,
        )

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        """Low-level JSON-RPC notification via the underlying official SDK Connection."""
        self._ensure_running()
        assert self.connection is not None
        await self._call_sdk(
            method,
            self.connection._conn.send_notification(method, params),
            timeout=10.0,
        )

    # ------------------------------------------------------------------
    # Event queue & replay filtering
    # ------------------------------------------------------------------

    def notifications(self) -> AsyncIterator[dict[str, Any]]:
        return self._notification_iterator()

    @property
    def notifications_pending(self) -> bool:
        return not self._notifications.empty()

    async def discard_notifications_until_quiet(
        self,
        *,
        quiet_seconds: float = 0.05,
        max_wait_seconds: float = 0.5,
    ) -> int:
        """Discard ``session/load`` history replay notifications while preserving peer requests."""
        quiet = max(0.0, float(quiet_seconds))
        deadline = asyncio.get_running_loop().time() + max(quiet, float(max_wait_seconds))
        discarded = 0
        requests: list[dict[str, Any]] = []
        try:
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    return discarded
                try:
                    frame = await asyncio.wait_for(
                        self._notifications.get(),
                        timeout=min(quiet, remaining) if quiet > 0 else 0,
                    )
                except (asyncio.TimeoutError, asyncio.QueueEmpty):
                    return discarded
                if frame is _EOF_SENTINEL:
                    requests.append(frame)
                    return discarded
                if frame_kind(frame) == "request":
                    requests.append(frame)
                    if len(requests) >= self.notification_limit:
                        return discarded
                else:
                    discarded += 1
        finally:
            queued = []
            while not self._notifications.empty():
                queued.append(self._notifications.get_nowait())
            for frame in (*requests, *queued):
                self._queue_notification(frame)

    async def _notification_iterator(self) -> AsyncIterator[dict[str, Any]]:
        while True:
            if self._closed and self._notifications.empty():
                if self._terminal_error is not None:
                    raise self._terminal_error
                return
            frame = await self._notifications.get()
            if frame is _EOF_SENTINEL:
                continue
            yield frame

    def _queue_notification(self, frame: dict[str, Any]) -> None:
        try:
            self._notifications.put_nowait(frame)
        except asyncio.QueueFull:
            self._fail_transport(
                AcpTransportError(
                    "agent_crashed",
                    "ACP event consumer exceeded the lossless queue capacity",
                    detail={"kind": "event_overflow", "limit": self.notification_limit},
                    retryable=False,
                )
            )

    def _fail_transport(self, error: AcpTransportError) -> None:
        if self._closed:
            return
        self._terminal_error = error
        self._closed = True
        _signal_queue_eof(self._notifications)
        self.client.cancel_all_permissions()
        self.client.cancel_all_elicitations()
        if self.connection is not None:
            self.connection._conn._reject_all_outgoing(ConnectionError(str(error)))
        if self._process_is_alive():
            try:
                assert self.process is not None
                self.process.terminate()
            except ProcessLookupError:
                pass

    # ------------------------------------------------------------------
    # Stderr & protocol errors
    # ------------------------------------------------------------------

    async def _drain_stderr(self) -> None:
        process = self.process
        if process is None or process.stderr is None:
            return
        try:
            while True:
                chunk = await process.stderr.read(4096)
                if not chunk:
                    break
                self._capture_stderr(chunk)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover
            logger.debug("ACP stderr capture interrupted (%s)", exc)

    def _capture_stderr(self, chunk: bytes) -> None:
        if self.stderr_limit <= 0:
            return
        text = chunk.decode("utf-8", errors="replace")
        self._stderr_lines.append(text)
        total = self._stderr_bytes + len(text)
        while total > self.stderr_limit and self._stderr_lines:
            dropped = self._stderr_lines.popleft()
            total -= len(dropped)
            self._stderr_truncated = True
        self._stderr_bytes = total

    def _record_protocol_error(self, code: str, message: str) -> None:
        self._protocol_errors.append({"code": code, "message": str(message)[:300]})
        if len(self._protocol_errors) >= _MAX_PROTOCOL_ERRORS:
            self._fail_transport(
                AcpTransportError(
                    "agent_crashed",
                    "ACP transport failed: too many protocol errors",
                    detail={"errors": list(self._protocol_errors)},
                    retryable=True,
                )
            )

    def _on_eof_or_error(self) -> None:
        if self._closed:
            return
        exit_code = self.process.returncode if self.process is not None else None
        detail: dict[str, Any] = {
            "exitCode": exit_code,
            "protocolErrors": list(self._protocol_errors),
            "stderrTruncated": self._stderr_truncated,
        }
        message = "ACP process exited unexpectedly"
        if self._protocol_errors:
            last = self._protocol_errors[-1]
            message = f"ACP protocol stream failed ({last.get('code')}): {last.get('message')}"
        if not self._closing:
            logger.warning("%s; exit_code=%s", message, exit_code)
            self._terminal_error = AcpTransportError(
                "agent_crashed",
                message,
                detail=detail,
                retryable=True,
            )
        self._closed = True
        _signal_queue_eof(self._notifications)
        self.client.cancel_all_permissions()
        self.client.cancel_all_elicitations()

    def _ensure_running(self) -> None:
        if self._closed:
            raise AcpTransportError("agent_crashed", "ACP transport is closed", retryable=True)
        if not self._started or self.process is None or self.process.returncode is not None:
            raise AcpTransportError(
                "agent_crashed",
                "ACP transport is not running",
                detail={"started": self._started},
                retryable=True,
            )

    def _process_is_alive(self) -> bool:
        return self.process is not None and self.process.returncode is None

    # ------------------------------------------------------------------
    # Graceful teardown
    # ------------------------------------------------------------------

    async def close(self) -> None:
        """Graceful shutdown: close SDK connection, stdin EOF, wait, terminate, kill."""
        lock = self._close_lock
        if lock is not None:
            async with lock:
                if self._closed and not self._process_is_alive():
                    return
                await self._do_close()
        elif not self._closed or self._process_is_alive():
            await self._do_close()

    async def _do_close(self) -> None:
        self._closing = True
        self._closed = True
        _signal_queue_eof(self._notifications)
        self.client.cancel_all_permissions()
        self.client.cancel_all_elicitations()
        if self.connection is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.connection.close(), timeout=min(self.shutdown_grace, 2.0))
        process = self.process
        if process is not None:
            stdin = process.stdin
            if stdin is not None and not stdin.is_closing():
                with contextlib.suppress(Exception):
                    stdin.close()
            if process.returncode is None:
                try:
                    await asyncio.wait_for(process.wait(), timeout=self.shutdown_grace)
                except asyncio.TimeoutError:
                    with contextlib.suppress(ProcessLookupError):
                        process.terminate()
                    try:
                        await asyncio.wait_for(process.wait(), timeout=self.kill_grace)
                    except asyncio.TimeoutError:
                        with contextlib.suppress(ProcessLookupError):
                            process.kill()
                        with contextlib.suppress(asyncio.TimeoutError):
                            await asyncio.wait_for(process.wait(), timeout=self.kill_grace)
        if self._stderr_task is not None and not self._stderr_task.done():
            self._stderr_task.cancel()
            with contextlib.suppress(Exception):
                await asyncio.gather(self._stderr_task, return_exceptions=True)

    async def abort(self) -> None:
        """Force-kill the process without the graceful window."""
        process = self.process
        if process is not None and process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(process.wait(), timeout=self.kill_grace)
        await self.close()

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------

    def stderr_snapshot(self, *, max_chars: int = 4000) -> dict[str, Any]:
        text = "".join(self._stderr_lines)
        return {
            "bytes": self._stderr_bytes,
            "truncated": self._stderr_truncated,
            "tail": text[-max_chars:] if max_chars > 0 else text,
        }

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def dropped_notifications(self) -> int:
        return self._dropped_notifications


__all__ = [
    "AcpStdioTransport", "AcpTransportError", "CyreneAcpClient",
    "DEFAULT_INITIALIZE_TIMEOUT_SECONDS", "DEFAULT_KILL_GRACE_SECONDS",
    "DEFAULT_MAX_FRAME_BYTES", "DEFAULT_REQUEST_TIMEOUT_SECONDS",
    "DEFAULT_SHUTDOWN_GRACE_SECONDS", "DEFAULT_STDERR_LIMIT_BYTES",
    "PermissionEvaluator", "SAFE_BASE_ENV_KEYS", "build_safe_env",
    "is_valid_bare_command", "safe_proxy_environment",
]
