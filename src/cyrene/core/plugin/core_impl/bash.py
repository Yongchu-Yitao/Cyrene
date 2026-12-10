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


async def _drain_stream(
    stream: asyncio.StreamReader | None,
    chunks: list[bytes],
) -> None:
    if stream is None:
        return
    while True:
        chunk = await stream.read(8192)
        if not chunk:
            return
        chunks.append(chunk)


async def _run_and_collect(
    process: asyncio.subprocess.Process,
    stdout_chunks: list[bytes],
    stderr_chunks: list[bytes],
) -> None:
    await asyncio.gather(
        _drain_stream(process.stdout, stdout_chunks),
        _drain_stream(process.stderr, stderr_chunks),
        process.wait(),
    )


def _tail_text(chunks: list[bytes], limit: int = _TIMEOUT_PARTIAL_PREVIEW_CHARS) -> str:
    if not chunks:
        return ""
    text = b"".join(chunks).decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return f"...[truncated {len(text) - limit} chars]\n{text[-limit:]}"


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
    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    try:
        await asyncio.wait_for(
            _run_and_collect(process, stdout_chunks, stderr_chunks),
            timeout=timeout_ms / 1000,
        )
    except asyncio.TimeoutError:
        await _kill_process_tree(process)
        details: dict[str, Any] = {"timeout_ms": timeout_ms}
        partial_stdout = _tail_text(stdout_chunks)
        partial_stderr = _tail_text(stderr_chunks)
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
    stdout = b"".join(stdout_chunks)
    stderr = b"".join(stderr_chunks)
    result = {
        "exit_code": int(process.returncode or 0),
        "stdout": stdout.decode("utf-8", errors="replace"),
        "stderr": stderr.decode("utf-8", errors="replace"),
    }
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
