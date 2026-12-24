"""Fixed Bash Plugin."""

from __future__ import annotations

import asyncio
import os
import signal
from pathlib import Path
from typing import Any

from cyrene.platform.subprocess_environment import external_process_environment

from ..context import plugin_localized
from ..plugin import Plugin, PluginContext, PluginExecutionError, PluginFailure
from .permission_boundaries import bash_boundary
from .bash_checks import FILE_CHECKS_SCHEMA, inspect_file_checks, prepare_file_checks


async def _kill_process_tree(process: asyncio.subprocess.Process) -> None:
    """Stop descendants as well as the shell, including inherited output pipes."""
    if os.name == "nt":
        killer = await asyncio.create_subprocess_exec(
            "taskkill", "/PID", str(process.pid), "/T", "/F",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await killer.wait()
        if process.returncode is None:
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    await process.wait()


_TIMEOUT_PARTIAL_PREVIEW_CHARS = 2000
_MAX_STREAM_CAPTURE_BYTES = 8 * 1024 * 1024
_MAX_PERSISTED_STREAM_CHARS = 64_000
_STREAM_PREVIEW_HEAD_CHARS = 30_000
_STREAM_PREVIEW_TAIL_CHARS = 30_000


class _BoundedStreamBuffer:
    """Capture bounded head+tail bytes without letting runaway output OOM."""

    __slots__ = ("_limit", "_head_limit", "_tail_limit", "_head", "_head_len", "_tail", "total_bytes")

    def __init__(self, limit: int = _MAX_STREAM_CAPTURE_BYTES) -> None:
        self._limit = max(1024, int(limit))
        self._head_limit = self._limit // 2
        self._tail_limit = self._limit - self._head_limit
        self._head: list[bytes] = []
        self._head_len = 0
        self._tail = bytearray()
        self.total_bytes = 0

    def append(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.total_bytes += len(chunk)
        if self._head_len < self._head_limit:
            take = min(len(chunk), self._head_limit - self._head_len)
            self._head.append(chunk[:take])
            self._head_len += take
            chunk = chunk[take:]
            if not chunk:
                return
        if len(chunk) >= self._tail_limit:
            self._tail = bytearray(chunk[-self._tail_limit:])
        else:
            self._tail.extend(chunk)
            excess = len(self._tail) - self._tail_limit
            if excess > 0:
                del self._tail[:excess]

    @property
    def truncated(self) -> bool:
        return self.total_bytes > self._limit

    def to_bytes(self) -> bytes:
        if not self._tail:
            return b"".join(self._head)
        if not self.truncated:
            return b"".join(self._head) + bytes(self._tail)
        omitted = self.total_bytes - self._head_len - len(self._tail)
        marker = f"\n...[truncated {omitted} bytes during capture]...\n".encode("utf-8")
        return b"".join(self._head) + marker + bytes(self._tail)

    def tail_bytes(self, limit: int) -> bytes:
        combined = bytes(self._tail) if self._tail else b"".join(self._head)
        if len(combined) >= limit or not self._tail:
            return combined[-limit:]
        return (b"".join(self._head) + combined)[-limit:]


async def _drain_stream(
    stream: asyncio.StreamReader | None,
    buffer: _BoundedStreamBuffer,
) -> None:
    if stream is None:
        return
    while True:
        chunk = await stream.read(8192)
        if not chunk:
            return
        buffer.append(chunk)


async def _run_and_collect(
    process: asyncio.subprocess.Process,
    stdout_buffer: _BoundedStreamBuffer,
    stderr_buffer: _BoundedStreamBuffer,
) -> None:
    await asyncio.gather(
        _drain_stream(process.stdout, stdout_buffer),
        _drain_stream(process.stderr, stderr_buffer),
        process.wait(),
    )


def _tail_text(buffer: _BoundedStreamBuffer, limit: int = _TIMEOUT_PARTIAL_PREVIEW_CHARS) -> str:
    if buffer.total_bytes == 0:
        return ""
    if buffer.total_bytes <= limit * 4 and not buffer.truncated:
        text = buffer.to_bytes().decode("utf-8", errors="replace").strip()
        if not text:
            return ""
        if len(text) <= limit:
            return text
        return f"...[truncated {len(text) - limit} chars]\n{text[-limit:]}"
    text = buffer.tail_bytes(limit * 4).decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    if len(text) > limit:
        text = text[-limit:]
    return f"...[truncated {max(1, buffer.total_bytes - len(text))} bytes]\n{text}"


def _bound_persisted_stream(
    text: str,
    *,
    stream_name: str,
    capture_truncated: bool,
    total_bytes: int,
    context: PluginContext,
) -> tuple[str, dict[str, Any]]:
    if not capture_truncated and len(text) <= _MAX_PERSISTED_STREAM_CHARS:
        return text, {}
    content_ref: str | None = None
    tool_results = context.services.get("tool_results") if isinstance(context.services, dict) or hasattr(context.services, "get") else None
    store = getattr(tool_results, "store", None)
    if callable(store):
        from ...context.tool_results import result_session_id

        session_id = result_session_id(context.data, str(context.tree_id or ""))
        if session_id:
            try:
                content_ref = store(text, session_id=session_id)
            except Exception:
                content_ref = None
    if len(text) <= _MAX_PERSISTED_STREAM_CHARS:
        bounded = text
    else:
        head = text[:_STREAM_PREVIEW_HEAD_CHARS]
        tail = text[-_STREAM_PREVIEW_TAIL_CHARS:]
        omitted = len(text) - len(head) - len(tail)
        ref_note = (
            f"; full captured output stored at {content_ref} (inspect with read_tool_result)"
            if content_ref
            else ""
        )
        bounded = f"{head}\n...[truncated {omitted} chars of {stream_name}{ref_note}]...\n{tail}"
    extra: dict[str, Any] = {
        f"{stream_name}_truncated": True,
        f"{stream_name}_total_chars": len(text),
    }
    if capture_truncated:
        extra[f"{stream_name}_total_bytes"] = total_bytes
    if content_ref:
        extra[f"{stream_name}_ref"] = content_ref
    return bounded, extra


async def bash(arguments: dict[str, Any], context: PluginContext) -> dict[str, Any]:
    command = str(arguments.get("command") or "").strip()
    if not command:
        raise ValueError("command cannot be empty")
    timeout_ms = int(arguments.get("timeout_ms", 120_000))
    if timeout_ms <= 0:
        raise ValueError("timeout_ms must be greater than zero")
    file_checks = prepare_file_checks(arguments, context)
    workspace = (
        Path(context.workspace).expanduser().resolve()
        if context.workspace is not None
        else Path.cwd()
    )
    # Optional packs may extend the child PATH through a generic service port.
    # The fixed Bash tool remains usable when that pack is absent or disabled.
    extension_service = context.services.get("extensions")
    environment_builder = getattr(extension_service, "process_environment", None)
    environment = (
        environment_builder()
        if callable(environment_builder)
        else dict(os.environ)
    )
    environment = external_process_environment(environment)

    process = await asyncio.create_subprocess_shell(
        command,
        cwd=str(workspace),
        env=environment,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **({"start_new_session": True} if os.name != "nt" else {}),
    )
    stdout_buffer = _BoundedStreamBuffer()
    stderr_buffer = _BoundedStreamBuffer()
    try:
        await asyncio.wait_for(
            _run_and_collect(process, stdout_buffer, stderr_buffer),
            timeout=timeout_ms / 1000,
        )
    except asyncio.TimeoutError:
        await _kill_process_tree(process)
        details: dict[str, Any] = {"timeout_ms": timeout_ms}
        partial_stdout = _tail_text(stdout_buffer)
        partial_stderr = _tail_text(stderr_buffer)
        if partial_stdout:
            details["partial_stdout"] = partial_stdout
        if partial_stderr:
            details["partial_stderr"] = partial_stderr
        if file_checks:
            details.update(await asyncio.to_thread(inspect_file_checks, file_checks))
            details.update(command_status="timed_out", recovery_action="inspect_state_before_retry")
        seconds = timeout_ms / 1000
        message = plugin_localized(
            context,
            "Bash command timed out after {seconds:g} seconds.",
            "Bash 命令在 {seconds:g} 秒后超时。",
            seconds=seconds,
        )
        if partial_stdout or partial_stderr:
            parts = [message]
            if partial_stdout:
                parts.append(f"Partial stdout:\n{partial_stdout}")
            if partial_stderr:
                parts.append(f"Partial stderr:\n{partial_stderr}")
            message = "\n\n".join(parts)
        raise PluginExecutionError(PluginFailure(
            error_code="plugin_timeout",
            message=message,
            retryable=True,
            retry_scope="different_arguments",
            # A command deadline does not make the shell executor unavailable.
            circuit_scope="none",
            details=details,
        )) from None
    except asyncio.CancelledError:
        await asyncio.shield(_kill_process_tree(process))
        raise
    stdout_text = stdout_buffer.to_bytes().decode("utf-8", errors="replace")
    stderr_text = stderr_buffer.to_bytes().decode("utf-8", errors="replace")
    stdout_text, stdout_meta = _bound_persisted_stream(
        stdout_text,
        stream_name="stdout",
        capture_truncated=stdout_buffer.truncated,
        total_bytes=stdout_buffer.total_bytes,
        context=context,
    )
    stderr_text, stderr_meta = _bound_persisted_stream(
        stderr_text,
        stream_name="stderr",
        capture_truncated=stderr_buffer.truncated,
        total_bytes=stderr_buffer.total_bytes,
        context=context,
    )
    result: dict[str, Any] = {
        "exit_code": int(process.returncode or 0),
        "stdout": stdout_text,
        "stderr": stderr_text,
    }
    result.update(stdout_meta)
    result.update(stderr_meta)
    if file_checks:
        result.update(await asyncio.to_thread(inspect_file_checks, file_checks))
        result["command_status"] = "completed" if process.returncode == 0 else "failed"
        if process.returncode != 0 or result["verification_status"] != "passed":
            result["recovery_action"] = "inspect_state_before_retry"
    return result


BASH_PLUGIN = Plugin(
    name="Bash",
    description=(
        "Run a shell command in the workspace. Shell file-printing output does "
        "not satisfy a request to open or show a named file in the workspace UI. "
        "For moves or other file changes with known paths, include file_checks "
        "to verify source/destination in this call. Command and verification "
        "statuses are separate; neither stderr nor a failed check proves a mutation did not occur."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "command": {"type": "string"},
            "file_checks": FILE_CHECKS_SCHEMA,
            "timeout_ms": {"type": "integer", "minimum": 1, "description": "Command timeout in milliseconds; defaults to 120000. Longer explicit timeouts are honored."},
        },
        "required": ["command"],
        "additionalProperties": False,
    },
    handler=bash,
    permission_boundary=bash_boundary,
    allow_parallel=True,
    # The command owns its deadline; a second plugin timer would override it.
    timeout_seconds=None,
)


__all__ = ["BASH_PLUGIN", "bash"]
