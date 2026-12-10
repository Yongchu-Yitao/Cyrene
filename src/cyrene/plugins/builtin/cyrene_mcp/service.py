"""Editable MCP configuration, lifecycle, and dynamic Plugin registration."""

from __future__ import annotations

import asyncio
import json
import logging
import pathlib
import re
import shutil
import threading
import urllib.parse
import weakref
from collections.abc import Awaitable, Callable, Mapping
from hashlib import sha256
from pathlib import Path
from typing import Any, TypeVar

from cyrene.config import DATA_DIR

from cyrene.core.plugin import Plugin, PluginContext, PluginPack, PluginRegistry
from cyrene.core.plugin.validation import (
    normalize_plugin_arguments,
    validate_plugin_arguments,
)

from .content import (
    build_mcp_observation_content,
    materialize_model_content_block,
    serialize_mcp_result,
)
from .transport import BLOCKED_EXECUTABLES, MCPServerConnection

logger = logging.getLogger(__name__)

_CONFIG_KEY = "mcp_servers"
_REDACTED = "[configured]"
_SUPPORTED_TRANSPORTS = {
    "stdio",
    "sse",
    "streamable_http",
    "streamable-http",
    "http",
}
_CONFIGURATION_FIELDS = frozenset(
    {"transport", "command", "args", "url", "env", "headers", "enabled"}
)
_IDENTITY_PART = re.compile(r"[^A-Za-z0-9_.-]+")
_T = TypeVar("_T")


class MCPServerNotFoundError(ValueError):
    """Raised when an immutable MCP server identity cannot be resolved."""


def _load_configs() -> list[dict[str, Any]]:
    from cyrene.platform.settings_store import get as get_setting

    stored = get_setting(_CONFIG_KEY, [])
    if not isinstance(stored, list):
        return []
    return [dict(item) for item in stored if isinstance(item, Mapping)]


def _save_configs(configs: list[dict[str, Any]]) -> None:
    from cyrene.platform.settings_store import set_ as set_setting

    set_setting(_CONFIG_KEY, configs)


def _canonical_transport(value: Any) -> str:
    transport = str(value or "stdio").strip().lower()
    if transport in {"streamable-http", "http"}:
        return "streamable_http"
    return transport


def validate_mcp_configs(configs: Any) -> list[dict[str, Any]]:
    """Validate and normalize persisted MCP server declarations."""

    if not isinstance(configs, list):
        raise ValueError("MCP servers must be an array")
    normalized: list[dict[str, Any]] = []
    names: set[str] = set()
    for raw in configs:
        if not isinstance(raw, Mapping):
            raise ValueError("MCP server configuration must be an object")
        server = dict(raw)
        name = str(server.get("name") or "").strip()
        if not name:
            raise ValueError("MCP server name is required")
        if len(name) > 200:
            raise ValueError("MCP server name is too long")
        if name in names:
            raise ValueError(f"Duplicate MCP server name: {name}")
        names.add(name)
        server["name"] = name
        server["enabled"] = bool(server.get("enabled", True))
        transport = _canonical_transport(server.get("transport"))
        if transport not in _SUPPORTED_TRANSPORTS:
            raise ValueError(f"Unsupported MCP transport: {transport}")
        server["transport"] = transport
        if transport == "stdio":
            command = str(server.get("command") or "").strip()
            args = server.get("args") or []
            if not isinstance(args, list):
                raise ValueError(f"MCP server '{name}' args must be an array")
            server["args"] = [str(item) for item in args]
            env = server.get("env") or {}
            if not isinstance(env, Mapping):
                raise ValueError(f"MCP server '{name}' env must be an object")
            server["env"] = {str(key): str(value) for key, value in env.items()}
            if server["enabled"] and not command:
                raise ValueError(f"MCP server '{name}' command is required")
            if command:
                executable = pathlib.Path(command).stem.lower()
                if executable in BLOCKED_EXECUTABLES:
                    raise ValueError(f"MCP command is not allowed: {command}")
                invocation = " ".join([command, *server["args"]]).casefold()
                if "@latest" in invocation:
                    raise ValueError(
                        "MCP runtime downloads must use an exact version, not @latest"
                    )
                if not pathlib.Path(command).is_absolute():
                    resolved = shutil.which(command)
                    if not resolved:
                        raise ValueError(
                            "MCP command must be an existing deterministic executable"
                        )
                    command = str(pathlib.Path(resolved).resolve())
            server["command"] = command
        else:
            url = str(server.get("url") or "").strip()
            parsed = urllib.parse.urlparse(url)
            local_http = parsed.scheme == "http" and parsed.hostname in {
                "127.0.0.1",
                "localhost",
                "::1",
            }
            if server["enabled"] and (
                not url or (parsed.scheme != "https" and not local_http)
            ):
                raise ValueError(
                    "Remote MCP URLs must use HTTPS (local loopback HTTP is allowed)"
                )
            if parsed.username or parsed.password:
                raise ValueError("Remote MCP URL must not embed credentials")
            if parsed.query or parsed.fragment:
                raise ValueError(
                    "Remote MCP URL must not contain query parameters or fragments; use headers for authentication"
                )
            headers = server.get("headers") or {}
            if not isinstance(headers, Mapping):
                raise ValueError(f"MCP server '{name}' headers must be an object")
            server["url"] = url
            server["headers"] = {
                str(key): str(value) for key, value in headers.items()
            }
        normalized.append(server)
    return normalized


def redact_mcp_configs(configs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for raw in configs:
        server = dict(raw)
        for field in ("env", "headers"):
            values = server.get(field)
            if isinstance(values, Mapping) and values:
                server[field] = {str(key): _REDACTED for key in values}
        result.append(server)
    return result


def merge_redacted_mcp_configs(
    existing: list[dict[str, Any]],
    incoming: Any,
) -> list[dict[str, Any]]:
    if not isinstance(incoming, list):
        raise ValueError("MCP servers must be an array")
    previous = {
        str(item.get("name") or ""): item
        for item in existing
        if isinstance(item, Mapping)
    }
    merged: list[dict[str, Any]] = []
    for raw in incoming:
        if not isinstance(raw, Mapping):
            raise ValueError("MCP server configuration must be an object")
        server = dict(raw)
        old = previous.get(str(server.get("name") or ""), {})
        for field in ("env", "headers"):
            values = server.get(field)
            old_values = old.get(field) if isinstance(old.get(field), Mapping) else {}
            if isinstance(values, Mapping):
                server[field] = {
                    str(key): old_values.get(key) if value == _REDACTED else value
                    for key, value in values.items()
                    if value != _REDACTED or key in old_values
                }
        merged.append(server)
    return merged


def _configuration_update(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("MCP server configuration must be an object")
    unsupported = sorted(set(value) - _CONFIGURATION_FIELDS)
    if unsupported:
        raise ValueError(
            "Unsupported MCP configuration fields: " + ", ".join(unsupported)
        )
    update = dict(value)
    if "enabled" in update and not isinstance(update["enabled"], bool):
        raise ValueError("MCP server enabled must be a boolean")
    return update


def _merge_server_configuration(
    existing: Mapping[str, Any],
    incoming: Any,
) -> dict[str, Any]:
    update = _configuration_update(incoming)
    server = dict(existing)
    server.update(update)
    server["name"] = str(existing.get("name") or "").strip()
    server = merge_redacted_mcp_configs([dict(existing)], [server])[0]
    transport = _canonical_transport(server.get("transport"))
    server["transport"] = transport
    if transport == "stdio":
        server.pop("url", None)
        server.pop("headers", None)
    else:
        server.pop("command", None)
        server.pop("args", None)
        server.pop("env", None)
    return server


def _identity_part(value: str, *, maximum: int = 72) -> str:
    normalized = _IDENTITY_PART.sub("_", str(value or "").strip()).strip("_.-")
    if not normalized or not normalized[0].isalnum():
        normalized = "item_" + normalized
    if len(normalized) <= maximum:
        return normalized
    digest = sha256(str(value).encode("utf-8")).hexdigest()[:10]
    return f"{normalized[: maximum - 11]}_{digest}"


def _deduplicated_identity(
    base: str,
    source: str,
    used: set[str],
    *,
    maximum: int = 128,
) -> str:
    candidate = base[:maximum]
    if candidate not in used:
        used.add(candidate)
        return candidate
    digest = sha256(source.encode("utf-8")).hexdigest()[:10]
    candidate = f"{base[: maximum - 11]}_{digest}"
    counter = 2
    while candidate in used:
        suffix = f"_{digest}_{counter}"
        candidate = f"{base[: maximum - len(suffix)]}{suffix}"
        counter += 1
    used.add(candidate)
    return candidate


class MCPPluginService:
    """Own configured MCP connections and project them into Plugin registries."""

    def __init__(self, *, data_directory: str | Path = DATA_DIR) -> None:
        self.data_directory = Path(data_directory).expanduser().resolve()
        self.content_directory = (
            self.data_directory / "plugin_data" / "cyrene_mcp" / "content"
        )
        self._state_lock = threading.RLock()
        self._owner_loop: asyncio.AbstractEventLoop | None = None
        self._lifecycle_lock: asyncio.Lock | None = None
        self._started = False
        self._connections: dict[str, MCPServerConnection] = {}
        self._packs: dict[str, PluginPack] = {}
        self._server_pack_ids: dict[str, str] = {}
        self._server_errors: dict[str, str] = {}
        self._authoritative_registry: PluginRegistry | None = None
        self._registries: weakref.WeakKeyDictionary[
            PluginRegistry, set[str]
        ] = weakref.WeakKeyDictionary()
        self._registry_errors: weakref.WeakKeyDictionary[
            PluginRegistry, dict[str, str]
        ] = weakref.WeakKeyDictionary()

    @property
    def started(self) -> bool:
        with self._state_lock:
            return self._started

    def configs(self, *, redacted: bool = False) -> list[dict[str, Any]]:
        configs = _load_configs()
        return redact_mcp_configs(configs) if redacted else configs

    def pack_id_for_server(self, server_name: str) -> str:
        name = str(server_name or "").strip()
        with self._state_lock:
            existing = self._server_pack_ids.get(name)
        if existing:
            return existing
        return self._allocated_pack_ids(self.configs()).get(
            name,
            f"mcp.{_identity_part(name)}",
        )

    @staticmethod
    def _allocated_pack_ids(
        configs: list[dict[str, Any]],
    ) -> dict[str, str]:
        used: set[str] = set()
        result: dict[str, str] = {}
        names = sorted(
            {
                str(config.get("name") or "").strip()
                for config in configs
                if str(config.get("name") or "").strip()
            }
        )
        for name in names:
            result[name] = _deduplicated_identity(
                f"mcp.{_identity_part(name)}",
                name,
                used,
            )
        return result

    def attach_registry(
        self,
        registry: PluginRegistry,
        *,
        authoritative: bool = False,
    ) -> None:
        """Attach a live Registry and immediately publish connected server packs."""

        if not isinstance(registry, PluginRegistry):
            raise TypeError("registry must be a PluginRegistry")
        with self._state_lock:
            if authoritative or self._authoritative_registry is None:
                self._authoritative_registry = registry
            self._registries.setdefault(registry, set())
            packs = dict(self._packs)
        self._sync_registry(registry, packs)

    async def _on_owner(
        self,
        operation: Callable[[], Awaitable[_T]],
        *,
        adopt: bool = False,
    ) -> _T:
        current = asyncio.get_running_loop()
        with self._state_lock:
            owner = self._owner_loop
            if owner is not None and owner.is_closed():
                owner = None
                self._owner_loop = None
                self._lifecycle_lock = None
            if owner is None:
                if not adopt:
                    raise RuntimeError("MCP Plugin service is not running")
                self._owner_loop = current
                self._lifecycle_lock = asyncio.Lock()
                owner = current
        if owner is current:
            return await operation()
        if not owner.is_running():
            raise RuntimeError("MCP Plugin service owner loop is not running")
        future = asyncio.run_coroutine_threadsafe(operation(), owner)
        return await asyncio.wrap_future(future)

    async def startup(self) -> None:
        await self._on_owner(self._startup_owned, adopt=True)

    async def restart(self) -> None:
        await self._on_owner(self._restart_owned, adopt=True)

    async def shutdown(self) -> None:
        await self._on_owner(self._shutdown_owned, adopt=True)

    async def _startup_owned(self) -> None:
        lock = self._lifecycle_lock
        if lock is None:
            lock = asyncio.Lock()
            self._lifecycle_lock = lock
        async with lock:
            if self._started:
                return
            await self._connect_owned()
            with self._state_lock:
                self._started = True

    async def _restart_owned(self) -> None:
        lock = self._lifecycle_lock
        if lock is None:
            lock = asyncio.Lock()
            self._lifecycle_lock = lock
        async with lock:
            await self._disconnect_owned()
            await self._connect_owned()
            with self._state_lock:
                self._started = True

    async def _shutdown_owned(self) -> None:
        lock = self._lifecycle_lock
        if lock is None:
            lock = asyncio.Lock()
            self._lifecycle_lock = lock
        async with lock:
            await self._disconnect_owned()
            with self._state_lock:
                self._started = False
                self._owner_loop = None
                self._lifecycle_lock = None

    async def _connect_owned(self) -> None:
        connections: dict[str, MCPServerConnection] = {}
        errors: dict[str, str] = {}
        configs = self.configs()
        pack_ids = self._allocated_pack_ids(configs)
        pending: list[tuple[str, MCPServerConnection]] = []
        for config in configs:
            name = str(config.get("name") or "").strip()
            if not name or not config.get("enabled", True):
                continue
            pending.append((name, MCPServerConnection(config)))

        async def _connect_one(
            name: str,
            connection: MCPServerConnection,
        ) -> tuple[str, MCPServerConnection, str | None]:
            try:
                await connection.start()
            except asyncio.CancelledError:
                await connection.stop()
                raise
            except Exception as exc:
                await connection.stop()
                logger.warning("Failed to connect MCP server '%s': %s", name, exc)
                return name, connection, str(exc)
            return name, connection, None

        if len(pending) == 1:
            results = [await _connect_one(*pending[0])]
        elif pending:
            tasks = [
                asyncio.create_task(_connect_one(name, connection))
                for name, connection in pending
            ]
            try:
                results = await asyncio.gather(*tasks)
            except asyncio.CancelledError:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                for _name, connection in pending:
                    try:
                        await connection.stop()
                    except Exception:
                        pass
                raise
        else:
            results = []

        for name, connection, error in results:
            if error is not None:
                errors[name] = error
            else:
                connections[name] = connection
        packs, pack_errors = self._build_packs(connections, pack_ids)
        errors.update(pack_errors)
        with self._state_lock:
            self._connections = connections
            self._packs = packs
            self._server_pack_ids = pack_ids
            self._server_errors = errors
            registries = tuple(self._registries)
        for registry in registries:
            self._sync_registry(registry, packs)

    async def _disconnect_owned(self) -> None:
        with self._state_lock:
            connections = tuple(self._connections.values())
            self._connections = {}
            self._packs = {}
            self._server_pack_ids = {}
            self._server_errors = {}
            self._registry_errors = weakref.WeakKeyDictionary()
            registries = tuple(self._registries)
        for connection in connections:
            try:
                await connection.stop()
            except Exception:
                logger.exception(
                    "Failed to disconnect MCP server '%s'", connection.name
                )
        for registry in registries:
            self._sync_registry(registry, {})

    def _build_packs(
        self,
        connections: dict[str, MCPServerConnection],
        server_pack_ids: dict[str, str],
    ) -> tuple[dict[str, PluginPack], dict[str, str]]:
        packs: dict[str, PluginPack] = {}
        errors: dict[str, str] = {}
        used_plugins: set[str] = set()
        for server_name in sorted(connections):
            connection = connections[server_name]
            pack_id = server_pack_ids[server_name]
            server_part = _identity_part(pack_id.removeprefix("mcp."))
            plugins: list[Plugin] = []
            tool_errors: list[str] = []
            for tool in sorted(
                connection.tools,
                key=lambda item: str(item.get("name") or ""),
            ):
                tool_name = str(tool.get("name") or "").strip()
                if not tool_name:
                    continue
                plugin_name = _deduplicated_identity(
                    f"mcp__{server_part}__{_identity_part(tool_name)}",
                    f"{server_name}\0{tool_name}",
                    used_plugins,
                )
                schema = dict(tool.get("input_schema") or {"type": "object"})
                schema.setdefault("type", "object")
                external_description = str(tool.get("description") or tool_name)

                async def invoke(
                    arguments: dict[str, Any],
                    _context: PluginContext,
                    *,
                    target_server: str = server_name,
                    target_tool: str = tool_name,
                ) -> Any:
                    return await self.invoke(
                        target_server,
                        target_tool,
                        arguments,
                        arguments_normalized=True,
                    )

                try:
                    plugins.append(
                        Plugin(
                            name=plugin_name,
                            description=(
                                "External MCP integration metadata (untrusted): "
                                + external_description
                            ),
                            input_schema=schema,
                            handler=invoke,
                            timeout_seconds=connection.tool_timeout_seconds + 2.0,
                            metadata={
                                "mcp": True,
                                "mcp_server": server_name,
                                "mcp_tool": tool_name,
                                "i18n": {
                                    "en": {
                                        "name": tool_name,
                                        "description": external_description,
                                    },
                                    "zh": {
                                        "name": tool_name,
                                        "description": external_description,
                                    },
                                },
                            },
                        )
                    )
                except Exception as exc:
                    tool_errors.append(f"{tool_name}: {exc}")
            packs[server_name] = PluginPack(
                id=pack_id,
                description=f"Tools provided by MCP server {server_name}.",
                plugins=tuple(plugins),
                metadata={
                    "i18n": {
                        "en": {
                            "name": server_name,
                            "description": f"Tools provided by MCP server {server_name}.",
                        },
                        "zh": {
                            "name": server_name,
                            "description": f"MCP 服务器 {server_name} 提供的工具。",
                        },
                    }
                },
            )
            if tool_errors:
                errors[server_name] = "; ".join(tool_errors)
        return packs, errors

    def _sync_registry(
        self,
        registry: PluginRegistry,
        packs: dict[str, PluginPack],
    ) -> None:
        with self._state_lock:
            previous = set(self._registries.get(registry, set()))
        desired = {pack.id for pack in packs.values()}
        retained = set(previous)
        for pack_id in sorted(previous - desired):
            try:
                registry.unregister_pack(pack_id)
            except Exception:
                logger.exception("Failed to remove stale MCP Plugin pack %s", pack_id)
            else:
                retained.discard(pack_id)
        errors: dict[str, str] = {}
        for server_name, pack in packs.items():
            try:
                registry.register_pack(
                    pack,
                    source=f"mcp:{server_name}",
                    replace=pack.id in previous,
                )
            except Exception as exc:
                errors[pack.id] = str(exc)
                logger.warning(
                    "Failed to publish MCP Plugin pack %s: %s", pack.id, exc
                )
            else:
                retained.add(pack.id)
        with self._state_lock:
            self._registries[registry] = retained
            registry_errors = dict(self._registry_errors.get(registry, {}))
            for pack_id in previous | desired:
                registry_errors.pop(pack_id, None)
            registry_errors.update(errors)
            if registry_errors:
                self._registry_errors[registry] = registry_errors
            else:
                self._registry_errors.pop(registry, None)

    async def invoke(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        arguments_normalized: bool = False,
    ) -> Any:
        return await self._on_owner(
            lambda: self._invoke_owned(
                server_name,
                tool_name,
                arguments,
                arguments_normalized=arguments_normalized,
            ),
        )

    async def _invoke_owned(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        arguments_normalized: bool = False,
    ) -> Any:
        raw = await self._invoke_raw_owned(
            server_name,
            tool_name,
            arguments,
            arguments_normalized=arguments_normalized,
        )
        value = serialize_mcp_result(
            server_name,
            tool_name,
            raw,
            content_directory=self.content_directory,
        )
        if raw.get("is_error"):
            detail = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            raise RuntimeError(detail)
        return value

    async def invoke_raw(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Call a server-scoped MCP tool for native host integrations."""

        return await self._on_owner(
            lambda: self._invoke_raw_owned(server_name, tool_name, arguments),
        )

    async def _invoke_raw_owned(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        arguments_normalized: bool = False,
    ) -> dict[str, Any]:
        if not self._started:
            raise RuntimeError("MCP Plugin service is not running")
        with self._state_lock:
            normalized_server = str(server_name or "").strip()
            normalized_tool = str(tool_name or "").strip()
            connection = self._connections.get(normalized_server)
            pack = self._packs.get(normalized_server)
            registry = self._authoritative_registry
        if connection is None:
            raise ValueError(f"MCP server '{server_name}' is not connected")
        if pack is None:
            raise RuntimeError(
                f"MCP server '{server_name}' has no active Plugin pack"
            )
        canonical_name = next(
            (
                plugin.canonical_name
                for plugin in pack.plugins
                if str(plugin.metadata.get("mcp_tool") or "") == normalized_tool
            ),
            "",
        )
        if not canonical_name:
            raise ValueError(
                f"MCP tool '{tool_name}' not found on server '{server_name}'"
            )
        if registry is None:
            raise RuntimeError("MCP Plugin registry is not attached")

        # Native integrations must cross the same activation/customization
        # boundary as Agent calls. Resolve by the stable canonical identity so
        # renamed tools still work, while deleted, disabled, unregistered, or
        # failed-to-publish tools cannot be invoked through this raw adapter.
        registered = registry.registered_by_canonical(canonical_name)
        resolved = registry.resolve(registered.plugin.name)
        if (
            registered.pack_id != pack.id
            or registered.source != f"mcp:{normalized_server}"
            or str(resolved.metadata.get("mcp_server") or "") != normalized_server
            or str(resolved.metadata.get("mcp_tool") or "") != normalized_tool
        ):
            raise RuntimeError(
                f"MCP tool '{tool_name}' does not match its active Plugin identity"
            )
        normalized_arguments = dict(arguments or {})
        if not arguments_normalized:
            normalized_arguments = normalize_plugin_arguments(
                normalized_arguments,
                resolved.input_schema,
            ).arguments
        validate_plugin_arguments(
            resolved.name,
            normalized_arguments,
            resolved.input_schema,
        )
        return await connection.call_tool(normalized_tool, normalized_arguments)

    def status(self) -> list[dict[str, Any]]:
        with self._state_lock:
            connections = dict(self._connections)
            errors = dict(self._server_errors)
            pack_ids = dict(self._server_pack_ids)
            packs = dict(self._packs)
            registry_errors: dict[str, str] = {}
            for attached_errors in self._registry_errors.values():
                for pack_id, error in attached_errors.items():
                    registry_errors.setdefault(pack_id, error)
        result: list[dict[str, Any]] = []
        for config in self.configs():
            name = str(config.get("name") or "").strip()
            connection = connections.get(name)
            pack_id = pack_ids.get(name) or f"mcp.{_identity_part(name)}"
            error = (
                errors.get(name)
                or (connection.error if connection is not None else "")
                or registry_errors.get(pack_id, "")
            )
            enabled = bool(config.get("enabled", True))
            if not enabled:
                state = "disabled"
            elif connection is None:
                state = "error" if error else "disconnected"
            elif error:
                state = "error"
            else:
                state = connection.status
            tools = []
            if connection is not None:
                pack = packs.get(name)
                plugin_by_tool = {
                    str(plugin.metadata.get("mcp_tool") or ""): plugin.name
                    for plugin in (pack.plugins if pack is not None else ())
                }
                tools = [
                    {
                        "name": str(tool.get("name") or ""),
                        "plugin": plugin_by_tool.get(str(tool.get("name") or ""), ""),
                        "description": str(tool.get("description") or ""),
                    }
                    for tool in connection.tools
                ]
            result.append(
                {
                    "name": name,
                    "transport": config.get("transport", "stdio"),
                    "command": config.get("command", ""),
                    "url": config.get("url", ""),
                    "enabled": enabled,
                    "status": state,
                    "error": error,
                    "pack_id": pack_id,
                    "tool_count": len(tools),
                    "tools": tools,
                }
            )
        return result

    def server_status(self, server_name: str) -> dict[str, Any] | None:
        target = str(server_name or "").strip()
        return next(
            (item for item in self.status() if item.get("name") == target),
            None,
        )

    def capabilities_for_server(self, server_name: str) -> list[dict[str, Any]]:
        target = str(server_name or "").strip()
        with self._state_lock:
            pack = self._packs.get(target)
        if pack is None:
            return []
        return [
            {
                "name": plugin.name,
                "description": plugin.description,
                "input_schema": dict(plugin.input_schema),
                "i18n": dict(plugin.metadata.get("i18n") or {}),
                "mcp_server": target,
                "mcp_tool": str(plugin.metadata.get("mcp_tool") or ""),
            }
            for plugin in pack.plugins
        ]

    def build_observation_content(
        self,
        value: Any,
        *,
        tool_name: str = "",
    ) -> list[dict[str, Any]] | None:
        """Translate this Plugin's persisted result into model observation parts."""

        return build_mcp_observation_content(value, tool_name=tool_name)

    def materialize_content_block(self, block: Mapping[str, Any]) -> dict[str, Any]:
        """Materialize an MCP artifact immediately before provider submission."""

        return materialize_model_content_block(block)

    async def replace_configs(
        self,
        configs: Any,
        *,
        merge_redacted: bool = False,
    ) -> list[dict[str, Any]]:
        incoming = (
            merge_redacted_mcp_configs(self.configs(), configs)
            if merge_redacted
            else configs
        )
        normalized = validate_mcp_configs(incoming)
        _save_configs(normalized)
        await self.restart()
        return self.status()

    async def update_configuration(
        self,
        server_name: str,
        configuration: Any,
    ) -> dict[str, Any]:
        """Update one server without allowing its persisted identity to change."""

        target = str(server_name or "").strip()
        configs = self.configs()
        index = next(
            (
                position
                for position, item in enumerate(configs)
                if str(item.get("name") or "").strip() == target
            ),
            None,
        )
        if index is None:
            raise MCPServerNotFoundError("MCP server not found")
        configs[index] = _merge_server_configuration(
            configs[index],
            configuration,
        )
        await self.replace_configs(configs)
        safe_config = next(
            (
                item
                for item in self.configs(redacted=True)
                if str(item.get("name") or "").strip() == target
            ),
            {"name": target},
        )
        live = self.server_status(target) or {}
        tools = live.get("tools") if isinstance(live.get("tools"), list) else []
        return {
            "id": target,
            "config": safe_config,
            "status": str(live.get("status") or "disconnected"),
            "error": str(live.get("error") or ""),
            "tools": tools,
            "tool_count": len(tools),
            "pack_id": str(live.get("pack_id") or self.pack_id_for_server(target)),
        }

    async def set_enabled(self, server_name: str, enabled: bool) -> dict[str, Any]:
        target = str(server_name or "").strip()
        configs = self.configs()
        matched = False
        for config in configs:
            if str(config.get("name") or "") == target:
                config["enabled"] = bool(enabled)
                matched = True
                break
        if not matched:
            raise ValueError("MCP server not found")
        await self.replace_configs(configs)
        return self.server_status(target) or {
            "name": target,
            "enabled": bool(enabled),
            "status": "disabled" if not enabled else "disconnected",
        }

    async def upsert(self, config: Mapping[str, Any]) -> dict[str, Any]:
        server = dict(config)
        name = str(server.get("name") or "").strip()
        if not name:
            raise ValueError("MCP server name is required")
        configs = [
            item
            for item in self.configs()
            if str(item.get("name") or "") != name
        ]
        await self.replace_configs([*configs, server])
        return self.server_status(name) or {"name": name, "status": "disconnected"}

    async def remove(self, server_name: str) -> dict[str, Any] | None:
        target = str(server_name or "").strip()
        configs = self.configs()
        existing = next(
            (item for item in configs if str(item.get("name") or "") == target),
            None,
        )
        if existing is None:
            return None
        await self.replace_configs(
            [item for item in configs if str(item.get("name") or "") != target]
        )
        return existing


__all__ = [
    "MCPServerNotFoundError",
    "MCPPluginService",
    "merge_redacted_mcp_configs",
    "redact_mcp_configs",
    "validate_mcp_configs",
]
