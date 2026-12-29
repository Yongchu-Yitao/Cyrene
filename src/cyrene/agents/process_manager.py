"""Multi-instance concurrent ACP stdio process pool.

Manages warm ACP stdio transports keyed by ``(installation_id, session_key)``
so multiple instances of the same external ACP (e.g., parallel Codex or
OpenCode workers running in isolated Git worktrees) execute concurrently
without blocking one another.

Lifecycle properties:
* Re-validates the installation record before every spawn.
* Supports official ACP registry arguments for curated agents (``opencode``,
  ``codex-acp``, ``pi-acp``, ``gemini``) plus validated flag-only manifest args.
* Keeps idle processes warm up to ``idle_ttl_seconds`` and enforces an LRU cap
  (``max_instances``) to prevent runaway background processes.
* Automatically replaces crashed transports or transports whose spawn
  signature (command, args, cwd, env) changed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from cyrene.agents.acp_transport import (
    AcpStdioTransport,
    build_safe_env,
    is_valid_bare_command,
)
from cyrene.agents.errors import AgentRuntimeError
from cyrene.localization import localized

logger = logging.getLogger(__name__)

ACP_STDIO_DRIVER = "acp_stdio"

# Curated official ACP stdio invocation arguments.
BUILTIN_PROFILE_ARGS: dict[str, tuple[str, ...]] = {
    "opencode": ("acp",),
    "codex-acp": (),
    "pi-acp": (),
    "gemini": ("--acp",),
}

# Safe CLI argument token pattern for reviewed official ACP registry manifests.
_SAFE_ARG_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:=/-]{1,80}$")

DEFAULT_IDLE_TTL_SECONDS = 180.0
DEFAULT_MAX_POOL_INSTANCES = 12


@dataclass
class _PoolEntry:
    pool_key: tuple[str, str]
    installation_id: str
    session_key: str
    transport: AcpStdioTransport
    signature: str
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    in_use: bool = False
    last_used_at: float = field(default_factory=time.monotonic)


def configured_agent_proxy_environment() -> dict[str, str]:
    """Return the explicit HTTP proxy selected in Settings, or nothing."""
    from cyrene.platform.network_proxy import proxy_environment

    return proxy_environment()


def profile_args_for(agent_id: str) -> tuple[str, ...]:
    return BUILTIN_PROFILE_ARGS.get(str(agent_id or "").strip(), ())


def _safe_manifest_args(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    tokens: list[str] = []
    for item in raw[:8]:
        token = str(item or "").strip()
        if not token or not _SAFE_ARG_TOKEN_RE.fullmatch(token):
            return ()
        if token.startswith("/") or ".." in token:
            return ()
        tokens.append(token)
    return tuple(tokens)


_MANAGED_BIN_CHECKED = False
_MANAGED_BIN_RESULT: str | None = None


def _managed_runtime_bin_dir() -> str | None:
    """Bin directory holding the managed Node.js/npm runtime, if resolvable."""
    global _MANAGED_BIN_CHECKED, _MANAGED_BIN_RESULT
    if _MANAGED_BIN_CHECKED:
        return _MANAGED_BIN_RESULT
    try:
        from cyrene.core.plugin import application_plugin_service

        service = application_plugin_service("extensions")
        provider = getattr(service, "managed_runtime_bin_directory", None)
        managed_bin = str(provider() or "") if callable(provider) else ""
    except Exception:
        logger.debug("managed npm runtime unavailable for ACP PATH injection", exc_info=True)
        managed_bin = ""
    _MANAGED_BIN_CHECKED = True
    _MANAGED_BIN_RESULT = managed_bin or None
    return _MANAGED_BIN_RESULT


def agent_child_path_dirs(installation: dict[str, Any]) -> list[str]:
    """Extra PATH directories to prepend for an ACP child process."""
    dirs: list[str] = []
    managed_path = str(installation.get("managed_path") or "").strip()
    if managed_path:
        shim_dir = Path(managed_path).parent.resolve()
        if shim_dir.is_dir() and str(shim_dir) not in dirs:
            dirs.append(str(shim_dir))
    managed_bin = _managed_runtime_bin_dir()
    if managed_bin and managed_bin not in dirs:
        dirs.append(managed_bin)
    return dirs


def prepend_path_dirs(path: str, dirs: list[str]) -> str:
    """Return ``path`` with ``dirs`` prepended, order preserved and deduped."""
    from cyrene.platform.user_path import merge_path_entries

    return merge_path_entries(*dirs, path)


def agent_child_path(installation: dict[str, Any]) -> str:
    """Return the effective PATH used to validate and spawn an Agent."""
    return prepend_path_dirs(
        os.environ.get("PATH", ""),
        agent_child_path_dirs(installation),
    )


def _make_which_fn(
    installation: dict[str, Any],
    command: str,
    path_env: str | None,
    custom_which: Callable[[str], str | None] | None,
) -> Callable[[str], str | None]:
    if custom_which is not None:
        return custom_which
    managed_path = str(installation.get("managed_path") or "").strip()

    def _resolve(name: str) -> str | None:
        if managed_path and name == command and Path(managed_path).is_file():
            return managed_path
        return shutil.which(name, path=path_env)

    return _resolve


class AcpProcessManager:
    """Multi-instance warm ACP stdio process pool keyed by ``(installation_id, session_key)``."""

    def __init__(
        self,
        *,
        transport_factory: Callable[..., AcpStdioTransport] | None = None,
        which_fn: Callable[[str], str | None] | None = None,
        idle_ttl_seconds: float = DEFAULT_IDLE_TTL_SECONDS,
        max_instances: int = DEFAULT_MAX_POOL_INSTANCES,
    ) -> None:
        self._entries: dict[tuple[str, str], _PoolEntry] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._lock_refs: dict[tuple[str, str], int] = {}
        self._global_lock = asyncio.Lock()
        self._transport_factory = transport_factory or AcpStdioTransport
        self._which_fn = which_fn
        self._idle_ttl_seconds = max(0.0, float(idle_ttl_seconds))
        self._max_instances = max(1, int(max_instances))

    # ------------------------------------------------------------------
    # Validation (stable AgentRuntimeError kinds)
    # ------------------------------------------------------------------

    def validate_installation(self, installation: dict[str, Any] | None) -> None:
        if not isinstance(installation, dict):
            raise AgentRuntimeError(
                "dependency_missing",
                localized("agent installation record is missing", "缺少智能体安装记录"),
            )
        driver = str(installation.get("driver") or "").strip()
        if driver and driver != ACP_STDIO_DRIVER:
            raise AgentRuntimeError(
                "protocol_mismatch",
                localized(
                    f"installation driver {driver!r} is not {ACP_STDIO_DRIVER!r}",
                    f"安装驱动 {driver!r} 不是 {ACP_STDIO_DRIVER!r}",
                ),
                detail={"driver": driver, "expected": ACP_STDIO_DRIVER},
            )
        if installation.get("enabled") is False:
            raise AgentRuntimeError(
                "agent_disabled",
                localized(
                    "agent is disabled; enable it before connecting",
                    "智能体已停用，请先启用再连接",
                ),
                detail={"installationId": installation.get("installation_id")},
            )
        install_state = str(installation.get("install_state") or "installed")
        if install_state != "installed":
            raise AgentRuntimeError(
                "dependency_missing",
                localized(
                    f"agent is not installed (install_state={install_state!r})",
                    f"智能体尚未安装（install_state={install_state!r}）",
                ),
                detail={"install_state": install_state},
            )
        runtime_state = str(installation.get("runtime_state") or "").strip().lower()
        if runtime_state in {"error", "crashed", "failed"}:
            raise AgentRuntimeError(
                "agent_crashed",
                localized(
                    f"agent runtime is in a failed state ({runtime_state!r}); restart the agent",
                    f"智能体运行时处于失败状态（{runtime_state!r}），请重启智能体",
                ),
                detail={"runtime_state": runtime_state},
                retryable=True,
            )
        command = str(installation.get("command") or "").strip()
        if not is_valid_bare_command(command):
            raise AgentRuntimeError(
                "dependency_missing",
                localized(
                    "agent command is not a bare executable name",
                    "智能体命令不是有效的可执行文件名",
                ),
                detail={"command": command},
            )
        managed_path = str(installation.get("managed_path") or "").strip()
        search_path = agent_child_path(installation)
        managed_command_available = bool(managed_path and Path(managed_path).is_file())
        path_command = (
            self._which(command, search_path)
            if managed_path and not managed_command_available
            else None
        )
        if managed_path and not managed_command_available and not path_command:
            raise AgentRuntimeError(
                "dependency_missing",
                localized(
                    f"Agent executable {command!r} is unavailable in its managed install and on PATH",
                    f"智能体可执行文件 {command!r} 在托管安装目录和 PATH 中均不可用",
                ),
                detail={"command": command},
            )
        raw_dependencies = installation.get("runtime_dependencies")
        dependencies = raw_dependencies if isinstance(raw_dependencies, list) else []
        for raw_dependency in dependencies:
            dependency_bin = str(raw_dependency or "").strip()
            if not is_valid_bare_command(dependency_bin):
                raise AgentRuntimeError(
                    "dependency_missing",
                    localized(
                        "Agent runtime dependency is not a bare executable name",
                        "智能体运行时依赖不是有效的可执行文件名",
                    ),
                    detail={"command": command, "dependency": dependency_bin},
                )
            shim_name = dependency_bin + (".cmd" if os.name == "nt" else "")
            managed_dependency_available = bool(
                managed_path and (Path(managed_path).parent / shim_name).is_file()
            )
            if not managed_dependency_available and not self._which(dependency_bin, search_path):
                raise AgentRuntimeError(
                    "dependency_missing",
                    localized(
                        f"Agent runtime dependency {dependency_bin!r} is unavailable in its managed install and on PATH",
                        f"智能体运行时依赖 {dependency_bin!r} 在托管安装目录和 PATH 中均不可用",
                    ),
                    detail={"command": command, "dependency": dependency_bin},
                )

    def _which(self, command: str, search_path: str) -> str | None:
        if self._which_fn is not None:
            return self._which_fn(command)
        return shutil.which(command, path=search_path)

    def resolve_args(self, installation: dict[str, Any]) -> tuple[str, ...]:
        """Return invocation args for an ACP agent.

        Known recommended agents use their curated profile args.  Other
        verified installations may supply validated safe flag tokens from their
        manifest.
        """
        agent_id = str(installation.get("agent_id") or "").strip()
        if agent_id in BUILTIN_PROFILE_ARGS:
            return BUILTIN_PROFILE_ARGS[agent_id]
        raw_args = installation.get("args")
        if raw_args is None:
            manifest = installation.get("manifest")
            if isinstance(manifest, dict):
                raw_args = manifest.get("args")
                if raw_args is None and isinstance(manifest.get("drivers"), list):
                    for driver in manifest["drivers"]:
                        if isinstance(driver, dict) and str(driver.get("kind") or "") == ACP_STDIO_DRIVER:
                            raw_args = driver.get("args")
                            break
        if raw_args:
            safe = _safe_manifest_args(raw_args)
            if safe:
                return safe
            logger.warning("ignoring unsafe manifest args for agent %r: %r", agent_id, raw_args)
        return ()

    # ------------------------------------------------------------------
    # Transport lifecycle (multi-instance warm pool)
    # ------------------------------------------------------------------

    @staticmethod
    def _spawn_signature(
        *,
        command: str,
        args: tuple[str, ...],
        env: dict[str, str],
        cwd: str | None,
    ) -> str:
        payload = json.dumps(
            {
                "command": command,
                "args": list(args),
                "cwd": cwd or "",
                "env": sorted((key, value) for key, value in env.items() if key != "PATH"),
            },
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    async def evict_idle(self, *, force_to_limit: bool = False) -> int:
        """Close idle entries past TTL or exceeding ``max_instances``."""
        now = time.monotonic()
        to_close: list[_PoolEntry] = []
        async with self._global_lock:
            for key, entry in list(self._entries.items()):
                if entry.transport.is_closed:
                    self._entries.pop(key, None)
                    continue
                if not entry.in_use and self._idle_ttl_seconds > 0 and (now - entry.last_used_at) >= self._idle_ttl_seconds:
                    self._entries.pop(key, None)
                    to_close.append(entry)
            if force_to_limit and len(self._entries) >= self._max_instances:
                idle_entries = sorted(
                    (e for e in self._entries.values() if not e.in_use),
                    key=lambda e: e.last_used_at,
                )
                while len(self._entries) >= self._max_instances and idle_entries:
                    victim = idle_entries.pop(0)
                    self._entries.pop(victim.pool_key, None)
                    to_close.append(victim)
            for key in [k for k, lk in self._locks.items() if k not in self._entries and not lk.locked()]:
                self._locks.pop(key, None)
        if to_close:
            await asyncio.gather(*(entry.transport.close() for entry in to_close), return_exceptions=True)
        return len(to_close)

    async def get_transport(
        self,
        installation: dict[str, Any],
        *,
        session_key: str = "default",
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        validated: bool = False,
    ) -> AcpStdioTransport:
        """Return or spawn a transport for ``(installation_id, session_key)``."""
        installation_id = str(installation.get("installation_id") or "")
        if not installation_id:
            raise AgentRuntimeError(
                "dependency_missing",
                localized(
                    "installation record has no installation_id",
                    "安装记录缺少 installation_id",
                ),
            )
        normalized_session = str(session_key or "default").strip() or "default"
        pool_key = (installation_id, normalized_session)
        if not validated:
            self.validate_installation(installation)
        args = self.resolve_args(installation)
        command = str(installation.get("command") or "").strip()
        child_env = build_safe_env(
            base=os.environ,
            extra={**configured_agent_proxy_environment(), **(env or {})},
        )
        child_env["PATH"] = prepend_path_dirs(
            child_env.get("PATH", ""),
            agent_child_path_dirs(installation),
        )
        signature = self._spawn_signature(
            command=command,
            args=args,
            env=child_env,
            cwd=cwd,
        )

        entry = self._entries.get(pool_key)
        if (
            entry is not None
            and not entry.transport.is_closed
            and entry.signature == signature
        ):
            entry.last_used_at = time.monotonic()
            return entry.transport

        await self.evict_idle(force_to_limit=True)

        stale_entry: _PoolEntry | None = None
        async with self._global_lock:
            entry = self._entries.get(pool_key)
            if entry is not None and not entry.transport.is_closed and entry.signature == signature:
                entry.last_used_at = time.monotonic()
                return entry.transport
            if entry is not None:
                stale_entry = self._entries.pop(pool_key, None)

        if stale_entry is not None:
            try:
                await stale_entry.transport.close()
            except Exception:
                logger.exception("Failed to replace stale ACP transport for %s", pool_key)

        transport = self._transport_factory(
            command,
            args,
            env=child_env,
            cwd=cwd,
            which_fn=_make_which_fn(installation, command, child_env.get("PATH"), self._which_fn),
        )
        await transport.start()

        winner: AcpStdioTransport | None = None
        async with self._global_lock:
            raced = self._entries.get(pool_key)
            if raced is not None and not raced.transport.is_closed and raced.signature == signature:
                raced.last_used_at = time.monotonic()
                winner = raced.transport
            else:
                self._entries[pool_key] = _PoolEntry(
                    pool_key=pool_key, installation_id=installation_id, session_key=normalized_session,
                    transport=transport, signature=signature,
                    lock=self._locks.setdefault(pool_key, asyncio.Lock()),
                    in_use=False, last_used_at=time.monotonic(),
                )
        if winner is not None:
            await self._safe_close(transport)
            return winner
        return transport

    @staticmethod
    async def _safe_close(transport: AcpStdioTransport) -> None:
        try:
            await transport.close()
        except Exception:
            pass

    async def acquire_transport(
        self,
        installation: dict[str, Any],
        *,
        session_key: str = "default",
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        keep_warm: bool = True,
        validated: bool = False,
    ) -> tuple[AcpStdioTransport, Callable[[], Awaitable[None]]]:
        """Lease a transport exclusively for ``(installation_id, session_key)``.

        Different ``session_key`` values for the same ``installation_id`` get
        independent subprocesses and run in parallel.  When ``keep_warm`` is
        True, releasing a healthy lease leaves the process warm in the pool
        until idle TTL or explicit release.
        """
        installation_id = str(installation.get("installation_id") or "")
        normalized_session = str(session_key or "default").strip() or "default"
        pool_key = (installation_id, normalized_session)
        lock = self._locks.get(pool_key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[pool_key] = lock
        self._lock_refs[pool_key] = self._lock_refs.get(pool_key, 0) + 1
        try:
            await lock.acquire()
        except BaseException:
            self._release_pool_lock(pool_key, lock, held=False)
            raise
        try:
            transport = await self.get_transport(
                installation,
                session_key=normalized_session,
                env=env,
                cwd=cwd,
                validated=validated,
            )
            entry = self._entries.get(pool_key)
            if entry is not None:
                entry.in_use = True
                entry.last_used_at = time.monotonic()
        except BaseException:
            self._release_pool_lock(pool_key, lock, held=True)
            raise

        released = False

        async def release_lease(*, force_close: bool = False) -> None:
            nonlocal released
            if released:
                return
            released = True
            try:
                entry_ref = self._entries.get(pool_key)
                if entry_ref is not None:
                    entry_ref.in_use = False
                    entry_ref.last_used_at = time.monotonic()
                if force_close or not keep_warm or transport.is_closed:
                    await self.release_session(installation_id, normalized_session)
            finally:
                self._release_pool_lock(pool_key, lock, held=True)

        return transport, release_lease

    def _evict_unused_lock(self, pool_key: tuple[str, str]) -> None:
        lock = self._locks.get(pool_key)
        if lock is not None and self._lock_refs.get(pool_key, 0) <= 0 and pool_key not in self._entries and not lock.locked():
            self._locks.pop(pool_key, None)
            self._lock_refs.pop(pool_key, None)

    def _release_pool_lock(self, pool_key: tuple[str, str], lock: asyncio.Lock, *, held: bool) -> None:
        try:
            if held and lock.locked():
                lock.release()
        finally:
            if self._locks.get(pool_key) is lock:
                remaining = self._lock_refs.get(pool_key, 1) - 1
                if remaining <= 0:
                    self._lock_refs.pop(pool_key, None)
                    if pool_key not in self._entries and not lock.locked():
                        self._locks.pop(pool_key, None)
                else:
                    self._lock_refs[pool_key] = remaining

    async def release_session(self, installation_id: str, session_key: str) -> None:
        """Close and forget one specific ``(installation_id, session_key)`` transport."""
        pool_key = (str(installation_id or ""), str(session_key or "default").strip() or "default")
        entry = self._entries.pop(pool_key, None)
        self._evict_unused_lock(pool_key)
        if entry is not None:
            try:
                await entry.transport.close()
            except Exception:
                logger.exception("Failed to close ACP transport for %s", pool_key)

    async def release(self, installation_id: str) -> None:
        """Close and forget all transports belonging to one installation."""
        target = str(installation_id or "")
        popped_keys = [key for key in list(self._entries) if key[0] == target]
        entries = [self._entries.pop(key) for key in popped_keys]
        for key in popped_keys:
            self._evict_unused_lock(key)
        if not entries:
            return
        results = await asyncio.gather(
            *(entry.transport.close() for entry in entries),
            return_exceptions=True,
        )
        for entry, result in zip(entries, results):
            if isinstance(result, Exception):
                logger.warning("Failed to close ACP transport %s: %s", entry.pool_key, result)

    async def close_all(self) -> None:
        """Gracefully shut down every managed transport."""
        entries = list(self._entries.values())
        self._entries.clear()
        for key in list(self._locks):
            self._evict_unused_lock(key)
        if not entries:
            return
        results = await asyncio.gather(
            *(entry.transport.close() for entry in entries),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, Exception):
                logger.warning("ACP transport close failed: %s", result)

    def active_count(self) -> int:
        return sum(1 for entry in self._entries.values() if not entry.transport.is_closed)

    def get(self, installation_id: str, *, session_key: str | None = None) -> AcpStdioTransport | None:
        target = str(installation_id or "")
        if session_key is not None:
            entry = self._entries.get((target, str(session_key or "default").strip() or "default"))
            if entry is not None and not entry.transport.is_closed:
                return entry.transport
            return None
        for key, entry in self._entries.items():
            if key[0] == target and not entry.transport.is_closed:
                return entry.transport
        return None


_DEFAULT_PROCESS_MANAGER: AcpProcessManager | None = None


def get_process_manager() -> AcpProcessManager:
    """Return the process-wide ACP process manager singleton."""
    global _DEFAULT_PROCESS_MANAGER
    if _DEFAULT_PROCESS_MANAGER is None:
        _DEFAULT_PROCESS_MANAGER = AcpProcessManager()
    return _DEFAULT_PROCESS_MANAGER
