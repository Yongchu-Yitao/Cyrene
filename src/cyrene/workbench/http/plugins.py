"""Management HTTP surface for the active editable Plugin registry."""

from __future__ import annotations

from cyrene.plugins.management import pack_status, plugin_status, delete_source

import asyncio
import json
import logging
import mimetypes
import os
import re
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from cyrene.core.hook import configure_hook_action_provider, configure_hook_override_provider
from cyrene.core.plugin import (
    PluginPack,
    PluginRegistryError,
    RegisteredPlugin,
)
from cyrene.plugins import PluginApplicationHost
from cyrene.plugins.notifications import PluginNotificationHandle
from cyrene.plugins.topbar_islands import get_topbar_island_registry
from cyrene.plugins.trust import (
    pack_declared_elevated_capabilities,
    pack_trusted_capabilities,
    set_pack_trusted_capabilities,
)
from cyrene.core.plugin.registry import PluginNotFoundError
from cyrene.workbench.core_adapter.hook_listing import (
    runtime_hook_listing_state,
    runtime_hook_action,
    runtime_hook_override,
    update_runtime_hook,
)
from cyrene.localization import localized
from cyrene.workbench.http.errors import localized_error_response

logger = logging.getLogger(__name__)

_PUBLIC_PLUGIN_ERROR_CODE = re.compile(r"^[a-z][a-z0-9_]{0,95}$")


def _frontend_call_error(exc: PluginRegistryError) -> tuple[str, str, int, str]:
    cause = exc.__cause__
    code = str(getattr(cause, "code", "") or "")
    try:
        status = int(getattr(cause, "status_code", 0) or 0)
    except (TypeError, ValueError):
        status = 0
    if not _PUBLIC_PLUGIN_ERROR_CODE.fullmatch(code) or not 400 <= status <= 599:
        return (
            "The Plugin view request failed.",
            "插件视图请求失败。",
            400,
            "plugin_view_call_failed",
        )
    if code == "remote_peer_identity_mismatch":
        return (
            "The paired remote device identity changed. Pair the device again.",
            "配对的远端设备身份已变更，请重新配对。",
            409,
            code,
        )
    if code in {"remote_device_unreachable", "remote_transport_unavailable"}:
        return (
            "The remote device is unavailable.",
            "远端设备当前不可用。",
            503,
            code,
        )
    return (
        "The Plugin view request failed.",
        "插件视图请求失败。",
        status,
        code,
    )


def _source_values(
    source: str,
    seeded: frozenset[str] = frozenset(),
) -> tuple[str, str | None]:
    if source == "core":
        return "core", None
    if source.startswith("mcp:"):
        return "mcp", source.removeprefix("mcp:")
    if source and Path(source).name in seeded:
        return "builtin", source
    return "user", source


def _seeded_contribution_names(directory: Path) -> frozenset[str]:
    """Return top-level sources owned by Cyrene's editable seed manifest."""

    manifest = directory / ".upstream-hashes.json"
    try:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return frozenset()
    files = payload.get("files") if isinstance(payload, dict) else None
    if (
        not isinstance(payload, dict)
        or payload.get("version") != 1
        or not isinstance(files, dict)
    ):
        return frozenset()
    return frozenset(
        parts[0]
        for relative in files
        if isinstance(relative, str)
        and (parts := Path(relative).parts)
        and parts[0] not in {".", ".."}
    )


def _user_created_source(source: str, seeded: frozenset[str]) -> bool:
    kind, source_path = _source_values(source, seeded)
    return bool(
        kind == "user"
        and source_path
        and Path(source_path).name not in seeded
    )


def _plugin_value(
    host: PluginApplicationHost,
    registered: RegisteredPlugin,
    seeded: frozenset[str],
    *,
    pack_statuses: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    registry = host.registry
    plugin = registered.plugin
    source, source_path = _source_values(registered.source, seeded)
    customization = registry.customizations.get(plugin.canonical_name)
    pack_id = registered.pack_id
    return {
        "id": plugin.canonical_name,
        "name": plugin.name,
        "canonical_name": plugin.canonical_name,
        "description": plugin.description,
        "kind": plugin.kind,
        "pack_id": pack_id,
        "standalone": pack_id is None,
        **plugin_status(registry, registered, host, pack_statuses=pack_statuses),
        "locked": registry.plugin_locked(plugin.name),
        "model_visible": plugin.metadata.get("model_visible", True),
        "agent_exposure": (
            "direct" if source == "core" and plugin.kind == "tool"
            else plugin.agent_exposure
        ),
        "customized": bool(customization),
        "customized_name": "name" in customization,
        "customized_description": "description" in customization,
        "i18n": dict(plugin.metadata.get("i18n", {})),
        "main_only": plugin.main_only,
        "source": source,
        "source_path": source_path,
        "user_created": _user_created_source(registered.source, seeded),
    }


def _pack_value(
    host: PluginApplicationHost,
    pack: PluginPack,
    plugin_values_by_name: dict[str, dict[str, Any]],
    seeded: frozenset[str],
    entry_visibility: dict[str, bool],
    *,
    pack_statuses: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    registry = host.registry
    source_value = registry.pack_source(pack.id)
    source, source_path = _source_values(source_value, seeded)
    plugins = [
        plugin_values_by_name[plugin.name]
        for plugin in pack.plugins
    ]
    status_dict = (
        pack_statuses[pack.id]
        if pack_statuses is not None and pack.id in pack_statuses
        else pack_status(registry, pack, host)
    )
    return {
        "id": pack.id,
        "name": pack.id,
        "description": pack.description,
        "i18n": dict(pack.metadata.get("i18n", {})),
        **status_dict,
        "locked": registry.pack_locked(pack.id),
        "plugin_count": len(plugins),
        "tool_count": sum(plugin["kind"] == "tool" for plugin in plugins),
        "model_count": sum(plugin["kind"] == "model" for plugin in plugins),
        "plugins": plugins,
        "workbench_entries": _workbench_entry_values(pack, entry_visibility),
        "elevated_capabilities": list(pack_declared_elevated_capabilities(pack)),
        "trusted_capabilities": list(pack_trusted_capabilities(pack.id)),
        "source": source,
        "source_path": source_path,
        "user_created": _user_created_source(source_value, seeded),
    }


def _declared_workbench_entries(pack: PluginPack) -> list[dict[str, Any]]:
    """Return rail entries owned by a pack, including its project tools."""

    metadata = pack.metadata if isinstance(pack.metadata, Mapping) else {}
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    declarations = metadata.get("workbench_entries", ())
    project_tools = metadata.get("project_tools", ())
    if not isinstance(declarations, Sequence) or isinstance(declarations, (str, bytes)):
        declarations = ()
    if not isinstance(project_tools, Sequence) or isinstance(project_tools, (str, bytes)):
        project_tools = ()
    for raw, kind in (
        *((item, "native") for item in declarations if isinstance(item, Mapping)),
        *((item, "project_tool") for item in project_tools if isinstance(item, Mapping)),
    ):
        entry_id = str(raw.get("id") or raw.get("view") or "").strip()
        if not entry_id or entry_id in seen:
            continue
        seen.add(entry_id)
        result.append({
            "id": entry_id,
            "key": f"{pack.id}/{entry_id}",
            "pack_id": pack.id,
            "kind": kind,
            "title": str(raw.get("title") or entry_id),
            "description": str(
                raw.get("description") or raw.get("subtitle") or ""
            ),
            "i18n": dict(raw.get("i18n", {}))
            if isinstance(raw.get("i18n"), Mapping) else {},
        })
    return result


def _workbench_entry_values(
    pack: PluginPack,
    visibility: dict[str, bool],
) -> list[dict[str, Any]]:
    return [
        {
            **entry,
            "configured_visible": visibility.get(entry["key"], True) is not False,
        }
        for entry in _declared_workbench_entries(pack)
    ]


def _failure_values(host: PluginApplicationHost) -> list[dict[str, str]]:
    def pack_source(pack_id: str) -> str:
        try:
            return _source_values(host.registry.pack_source(pack_id))[0]
        except PluginRegistryError:
            return "user"

    failures = [
        {
            "stage": "load",
            "path": str(failure.path),
            "pack_id": "",
            "source": "user",
            "error": failure.error,
        }
        for failure in host.load_failures
    ]
    failures.extend(
        {
            "stage": "application_setup",
            "path": "",
            "pack_id": pack_id,
            "source": pack_source(pack_id),
            "error": error,
        }
        for pack_id, error in sorted(host.setup_failures.items())
    )
    failures.extend(
        {
            "stage": "application_startup",
            "path": "",
            "pack_id": pack_id,
            "source": pack_source(pack_id),
            "error": error,
        }
        for pack_id, error in sorted(host.startup_failures.items())
    )
    mcp_service = host.service("mcp")
    status = getattr(mcp_service, "status", None)
    if callable(status):
        failures.extend(
            {
                "stage": "mcp_connection",
                "path": str(item.get("name") or ""),
                "pack_id": str(item.get("pack_id") or ""),
                "source": "mcp",
                "error": str(item.get("error") or "MCP server is unavailable"),
            }
            for item in status()
            if str(item.get("status") or "") == "error"
            or str(item.get("error") or "")
        )
    return failures


def _directory_status(host: PluginApplicationHost) -> dict[str, Any]:
    root = host.plugin_directory
    exists = root.exists()
    is_directory = root.is_dir()
    entries: list[Path] = []
    error = ""
    if is_directory:
        try:
            entries = sorted(root.iterdir(), key=lambda item: item.name)
        except OSError:
            logger.warning("Could not read Plugin directory %s", root, exc_info=True)
            error = localized(
                "The Plugin directory could not be read.",
                "无法读取插件目录。",
            )
    packs = [
        entry.name
        for entry in entries
        if not entry.name.startswith((".", "_"))
        and entry.is_dir()
        and (entry / "__init__.py").is_file()
    ]
    standalone = [
        entry.name
        for entry in entries
        if not entry.name.startswith((".", "_"))
        and entry.is_file()
        and entry.suffix == ".py"
    ]
    writable_target = root if exists else root.parent
    return {
        "path": str(root),
        "exists": exists,
        "is_directory": is_directory,
        "readable": bool(is_directory and os.access(root, os.R_OK)),
        "writable": bool(writable_target.exists() and os.access(writable_target, os.W_OK)),
        "status": "error" if error else "ready" if is_directory else "missing",
        "error": error,
        "auto_seed": True,
        "seed_manifest": str(root / ".upstream-hashes.json"),
        "seeded": (root / ".upstream-hashes.json").is_file(),
        "pack_directories": packs,
        "standalone_files": standalone,
    }


_PLUGIN_STATUS_CACHE_LOCK = threading.Lock()
_PLUGIN_STATUS_CACHE: dict[tuple[Any, ...], dict[str, Any]] = {}


def _directory_cache_token(root: Path) -> tuple[int, int] | None:
    try:
        dir_mtime = root.stat().st_mtime_ns
    except OSError:
        return None
    manifest = root / ".upstream-hashes.json"
    try:
        manifest_mtime = manifest.stat().st_mtime_ns
    except OSError:
        manifest_mtime = -1
    return (dir_mtime, manifest_mtime)


def _mcp_status_token(host: PluginApplicationHost) -> tuple[tuple[str, str, str], ...]:
    mcp_service = host.service("mcp")
    status = getattr(mcp_service, "status", None)
    if not callable(status):
        return ()
    return tuple(
        (
            str(item.get("name") or ""),
            str(item.get("status") or ""),
            str(item.get("error") or ""),
        )
        for item in status()
    )


def _operational_pack_ids(host: PluginApplicationHost) -> list[str]:
    return [
        pack.id
        for pack in host.registry.list_packs()
        if host.pack_operational(pack.id)
    ]


def _with_live_topbar_island_states(
    host: PluginApplicationHost,
    payload: dict[str, Any],
) -> dict[str, Any]:
    states = get_topbar_island_registry().snapshot(_operational_pack_ids(host))
    return {
        **payload,
        "topbar_island_states": states,
    }


def plugin_registry_status(
    host: PluginApplicationHost,
    *,
    view: str = "full",
) -> dict[str, Any]:
    from cyrene.localization import app_language
    from cyrene.platform import config_store, settings_store

    normalized_view = "shell" if str(view or "").strip().lower() == "shell" else "full"
    registry = host.registry
    raw_visibility = settings_store.get("workbench_entry_visibility", {}) or {}
    entry_visibility = {
        str(key): value
        for key, value in raw_visibility.items()
        if isinstance(key, str) and isinstance(value, bool)
    } if isinstance(raw_visibility, dict) else {}
    cache_key = (
        id(host),
        normalized_view,
        int(getattr(host, "state_revision", 0)),
        registry.sync_token,
        config_store.get_settings_revision(),
        tuple(sorted(entry_visibility.items())),
        _mcp_status_token(host),
        app_language(),
        _directory_cache_token(host.plugin_directory) if normalized_view == "full" else None,
    )
    with _PLUGIN_STATUS_CACHE_LOCK:
        cached = _PLUGIN_STATUS_CACHE.get(cache_key)
        if cached is not None:
            return _with_live_topbar_island_states(host, cached)

    all_packs = registry.list_packs()
    workbench_entries = [
        entry
        for pack in all_packs
        for entry in _workbench_entry_values(pack, entry_visibility)
    ]
    failures = _failure_values(host)
    frontend = host.workbench_contributions()
    if normalized_view == "shell":
        payload = {
            "ok": not failures,
            "view": "shell",
            "directory": {},
            "packs": [],
            "plugins": [],
            "standalone_plugins": [],
            "failures": failures,
            "attached_application_packs": list(host.attached_packs),
            "restart_required_packs": list(host.restart_required_packs),
            "application_restart_required": bool(host.restart_required_packs),
            "frontend_views": frontend["views"],
            "project_tools": frontend["project_tools"],
            "topbar_islands": frontend["topbar_islands"],
            "workbench_surfaces": frontend["surfaces"],
            "workspace_file_types": frontend["file_types"],
            "workspace_actions": frontend["actions"],
            "workspace_project_types": frontend["project_types"],
            "workbench_slash_commands": frontend["commands"],
            "notification_categories": frontend["notification_categories"],
            "notification_channels": frontend["notification_channels"],
            "workbench_themes": frontend["themes"],
            "workbench_settings_pages": frontend["settings_pages"],
            "workbench_pages": frontend["pages"],
            "workbench_menu_items": frontend["menu_items"],
            "workbench_composer_items": frontend["composer_items"],
            "workbench_shortcuts": frontend["shortcuts"],
            "workbench_search_presenters": frontend["search_presenters"],
            "markdown_renderers": frontend["markdown_renderers"],
            "tool_result_renderers": frontend["tool_result_renderers"],
            "message_decorators": frontend["message_decorators"],
            "workbench_ui_slots": frontend["ui_slots"],
            "workbench_entries": workbench_entries,
        }
    else:
        seeded = _seeded_contribution_names(host.plugin_directory)
        registered = registry.list_plugins()
        pack_statuses = {
            pack.id: pack_status(registry, pack, host)
            for pack in all_packs
        }
        plugin_values_by_name = {
            item.plugin.name: _plugin_value(
                host,
                item,
                seeded,
                pack_statuses=pack_statuses,
            )
            for item in registered
        }
        plugins = [plugin_values_by_name[item.plugin.name] for item in registered]
        packs = [
            _pack_value(
                host,
                pack,
                plugin_values_by_name,
                seeded,
                entry_visibility,
                pack_statuses=pack_statuses,
            )
            for pack in all_packs
        ]
        payload = {
            "ok": not failures,
            "view": "full",
            "directory": _directory_status(host),
            "packs": packs,
            "plugins": plugins,
            "standalone_plugins": [
                plugin for plugin in plugins if plugin["standalone"]
            ],
            "failures": failures,
            "attached_application_packs": list(host.attached_packs),
            "restart_required_packs": list(host.restart_required_packs),
            "application_restart_required": bool(host.restart_required_packs),
            "frontend_views": frontend["views"],
            "project_tools": frontend["project_tools"],
            "topbar_islands": frontend["topbar_islands"],
            "workbench_surfaces": frontend["surfaces"],
            "workspace_file_types": frontend["file_types"],
            "workspace_actions": frontend["actions"],
            "workspace_project_types": frontend["project_types"],
            "workbench_slash_commands": frontend["commands"],
            "notification_categories": frontend["notification_categories"],
            "notification_channels": frontend["notification_channels"],
            "workbench_themes": frontend["themes"],
            "workbench_settings_pages": frontend["settings_pages"],
            "workbench_pages": frontend["pages"],
            "workbench_menu_items": frontend["menu_items"],
            "workbench_composer_items": frontend["composer_items"],
            "workbench_shortcuts": frontend["shortcuts"],
            "workbench_search_presenters": frontend["search_presenters"],
            "markdown_renderers": frontend["markdown_renderers"],
            "tool_result_renderers": frontend["tool_result_renderers"],
            "message_decorators": frontend["message_decorators"],
            "workbench_ui_slots": frontend["ui_slots"],
            "workbench_entries": workbench_entries,
        }
    with _PLUGIN_STATUS_CACHE_LOCK:
        if len(_PLUGIN_STATUS_CACHE) >= 32:
            _PLUGIN_STATUS_CACHE.clear()
        _PLUGIN_STATUS_CACHE[cache_key] = payload
    return _with_live_topbar_island_states(host, payload)


def _hook_tool_options(host: PluginApplicationHost) -> list[dict[str, Any]]:
    """Return runtime tool identities suitable for exact Hook matching."""

    options = []
    for registered in host.registry.list_plugins():
        plugin = registered.plugin
        if plugin.kind != "tool" or plugin.name == "toolbox":
            continue
        options.append({
            "id": plugin.canonical_name,
            "name": plugin.name,
            "description": plugin.description,
            "enabled": host.registry.plugin_enabled(plugin.name),
            "i18n": dict(plugin.metadata.get("i18n", {})),
        })
    return sorted(options, key=lambda item: (item["name"].casefold(), item["id"]))


def _seed_value(seed: Any) -> dict[str, Any]:
    return {
        "directory": str(seed.directory),
        "created": [str(path) for path in seed.created],
        "updated": [str(path) for path in seed.updated],
        "existing": [str(path) for path in seed.existing],
        "removed": [str(path) for path in seed.removed],
        "diagnostics": list(seed.diagnostics),
        "manifest": str(seed.manifest),
    }


def _register_workbench_entry_routes(
    router: APIRouter,
    host: PluginApplicationHost,
) -> None:
    @router.get("/api/plugins")
    async def api_list_plugins(view: str = "full"):
        return await asyncio.to_thread(plugin_registry_status, host, view=view)

    @router.get("/api/plugins/topbar-islands")
    async def api_list_plugin_topbar_islands():
        return {
            "ok": True,
            "states": get_topbar_island_registry().snapshot(_operational_pack_ids(host)),
        }

    @router.get("/api/plugins/failures")
    async def api_plugin_failures():
        return {"failures": _failure_values(host)}

    @router.get("/api/plugins/directory")
    async def api_plugin_directory():
        return _directory_status(host)

    @router.put("/api/plugins/workbench-entries/{pack_id}/{entry_id}")
    async def api_update_workbench_entry_visibility(
        pack_id: str,
        entry_id: str,
        request: Request,
    ):
        try:
            body = await request.json()
            visible = body.get("visible") if isinstance(body, dict) else None
            if not isinstance(visible, bool):
                raise ValueError("visible must be a boolean")
            pack = next(
                (item for item in host.registry.list_packs() if item.id == pack_id),
                None,
            )
            if pack is None or not any(
                item["id"] == entry_id
                for item in _declared_workbench_entries(pack)
            ):
                raise LookupError("workbench entry not found")
            from cyrene.platform import settings_store

            current = settings_store.get("workbench_entry_visibility", {}) or {}
            visibility = dict(current) if isinstance(current, dict) else {}
            visibility[f"{pack_id}/{entry_id}"] = visible
            settings_store.set_("workbench_entry_visibility", visibility)
            with _PLUGIN_STATUS_CACHE_LOCK:
                _PLUGIN_STATUS_CACHE.clear()
        except LookupError:
            return localized_error_response(
                "Workbench entry not found.",
                "未找到工作台入口。",
                404,
                "workbench_entry_not_found",
            )
        except (TypeError, ValueError):
            return localized_error_response(
                "The Workbench entry visibility could not be updated.",
                "无法更新工作台入口可见性。",
                400,
                "workbench_entry_visibility_invalid",
            )
        return plugin_registry_status(host)


def register_plugin_routes(
    router: APIRouter,
    host: PluginApplicationHost,
) -> None:
    configure_hook_override_provider(runtime_hook_override)
    configure_hook_action_provider(runtime_hook_action)
    _register_workbench_entry_routes(router, host)

    @router.get("/api/hooks")
    async def api_list_hooks():
        cli_service = host.service("cli")
        custom_listing = getattr(cli_service, "hook_listing", None)
        if callable(custom_listing):
            payload = custom_listing()
        else:
            from cyrene.plugins.builtin.cyrene_cli.hooks import (
                CliHookService,
                public_hook,
                public_proposal,
            )

            stored_hooks = CliHookService()
            payload = {
                "hooks": [public_hook(item) for item in stored_hooks.list()],
                "proposals": [
                    public_proposal(item) for item in stored_hooks.proposals()
                ],
                "configuration_results": stored_hooks.configuration_results(),
            }
        return {
            **payload,
            **runtime_hook_listing_state(host.db_path),
            "tools": _hook_tool_options(host),
            "custom_available": callable(custom_listing),
        }

    @router.put("/api/hooks/system/{hook_id}")
    async def api_update_system_hook(hook_id: str, request: Request):
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError("request body must be an object")
            return update_runtime_hook(host.db_path, hook_id, payload)
        except LookupError:
            return JSONResponse(
                {
                    "ok": False,
                    "code": "system_hook_not_found",
                    "error": localized(
                        "The system automatic trigger was not found.",
                        "未找到该系统自动触发。",
                    ),
                },
                status_code=404,
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            logger.warning("Invalid system Hook update: %s", exc)
            return JSONResponse(
                {
                    "ok": False,
                    "code": "system_hook_update_invalid",
                    "error": localized(
                        "The system automatic trigger configuration is invalid.",
                        "系统自动触发配置无效。",
                    ),
                },
                status_code=400,
            )

    @router.get("/api/plugins/packs/{pack_id}/assets/{asset_path:path}")
    async def api_plugin_frontend_asset(pack_id: str, asset_path: str):
        try:
            target = host.frontend_asset_path(pack_id, asset_path)
        except (OSError, PluginRegistryError, ValueError):
            return localized_error_response(
                "Plugin view asset not found.",
                "未找到插件视图资源。",
                404,
                "plugin_view_asset_not_found",
            )
        media_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        network_origins = host.frontend_view_network_origins(pack_id)
        connect_src = " ".join(network_origins) if network_origins else "'none'"
        return FileResponse(
            target,
            media_type=media_type,
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": (
                    "default-src 'self' data: blob:; "
                    "script-src 'self' 'unsafe-inline'; "
                    "style-src 'self' 'unsafe-inline'; "
                    "font-src 'self' data: blob:; "
                    "img-src 'self' data: blob: https:; "
                    "media-src 'self' data: blob: https:; "
                    f"connect-src {connect_src}"
                ),
            },
        )

    @router.get("/api/plugins/packs/{pack_id}/esm/{asset_path:path}")
    async def api_plugin_esm_asset(pack_id: str, asset_path: str):
        try:
            target = host.frontend_esm_path(pack_id, asset_path)
        except PermissionError:
            return localized_error_response(
                "This plugin pack is not trusted to run elevated UI slot modules.",
                "该插件包未获授权运行高级 UI 插槽模块。",
                403,
                "plugin_ui_slot_untrusted",
            )
        except (OSError, PluginRegistryError, ValueError):
            return localized_error_response(
                "Plugin ESM module not found.",
                "未找到插件 ESM 模块。",
                404,
                "plugin_esm_asset_not_found",
            )
        return FileResponse(
            target,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @router.put("/api/plugins/packs/{pack_id}/trust")
    async def api_update_plugin_pack_trust(pack_id: str, request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict) or not isinstance(body.get("capabilities"), list):
                raise ValueError("capabilities must be a list of strings")
            pack = next(
                (item for item in host.registry.list_packs() if item.id == pack_id),
                None,
            )
            if pack is None:
                raise LookupError("plugin pack not found")
            set_pack_trusted_capabilities(pack_id, body["capabilities"])
            with _PLUGIN_STATUS_CACHE_LOCK:
                _PLUGIN_STATUS_CACHE.clear()
            rev = host.bump_state_revision()
            try:
                from cyrene.observability.debug import publish_event_sync

                publish_event_sync({"type": "plugin_registry_changed", "revision": rev})
            except Exception:
                pass
        except LookupError:
            return localized_error_response(
                "Plugin pack not found.",
                "未找到插件包。",
                404,
                "plugin_pack_not_found",
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            return localized_error_response(
                "Invalid plugin capability trust settings.",
                "插件高级能力授权配置无效。",
                400,
                "plugin_trust_invalid",
            )
        return plugin_registry_status(host)

    @router.post("/api/plugins/packs/{pack_id}/notify")
    async def api_plugin_pack_notify(pack_id: str, request: Request):
        if not host.pack_operational(pack_id):
            return localized_error_response(
                "Plugin pack is unavailable.",
                "插件包当前不可用。",
                404,
                "plugin_pack_unavailable",
            )
        if not host.pack_has_host_capability(pack_id, "notifications"):
            return localized_error_response(
                "This plugin pack has not declared the notifications capability.",
                "该插件包未声明通知发送能力。",
                403,
                "plugin_notifications_forbidden",
            )
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("body must be an object")
            action = str(body.get("action") or "send").strip().lower()
            handle = PluginNotificationHandle(pack_id)
            if action == "dismiss":
                identifier = str(body.get("id") or body.get("dedupe_key") or "").strip()
                if not identifier:
                    raise ValueError("id or dedupe_key is required")
                return await handle.dismiss(identifier)
            if action == "update":
                identifier = str(body.get("id") or body.get("dedupe_key") or "").strip()
                if not identifier:
                    raise ValueError("id or dedupe_key is required")
                patch_fields = {
                    k: body[k]
                    for k in (
                        "title", "body", "category", "tab", "severity",
                        "group_key", "icon", "progress", "target", "actions",
                        "delivery", "sound", "ttl_seconds", "project_ref", "source_label",
                        "link_label", "meta", "silent_update",
                    )
                    if k in body
                }
                return await handle.update(identifier, **patch_fields)
            if action == "send":
                send_fields = {
                    k: body[k]
                    for k in (
                        "category", "tab", "severity", "dedupe_key", "group_key",
                        "icon", "progress", "target", "actions", "delivery", "sound",
                        "ttl_seconds", "project_ref", "source_label",
                        "link_label", "meta",
                    )
                    if k in body
                }
                return await handle.send(
                    title=str(body.get("title") or ""),
                    body=str(body.get("body") or ""),
                    **send_fields,
                )
            raise ValueError(f"unsupported notify action: {action}")
        except LookupError:
            return localized_error_response(
                "Notification not found.",
                "未找到该通知。",
                404,
                "notification_not_found",
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            return localized_error_response(
                "Invalid plugin notification payload.",
                "插件通知参数无效。",
                400,
                "plugin_notification_invalid",
            )
        except RuntimeError as exc:
            return localized_error_response(
                str(exc),
                str(exc),
                429 if "rate limit" in str(exc).lower() else 400,
                "plugin_notification_failed",
            )

    @router.post("/api/plugins/packs/{pack_id}/call")
    async def api_call_plugin_frontend(pack_id: str, request: Request):
        try:
            body = await request.json()
            method = str(body.get("method") or "").strip()
            if not method:
                raise ValueError("method is required")
            result = await host.call_frontend_method(
                pack_id,
                method,
                body.get("args"),
                project_id=str(body.get("project_id") or ""),
            )
        except PluginRegistryError as exc:
            en, zh, status, code = _frontend_call_error(exc)
            if code in {"remote_device_unreachable", "remote_transport_unavailable", "remote_peer_identity_mismatch"}:
                logger.info("Plugin frontend call unavailable: %s (%s)", pack_id, code)
            else:
                logger.warning("Plugin frontend call failed: %s", pack_id, exc_info=True)
            return localized_error_response(en, zh, status, code)
        except (OSError, TypeError, ValueError):
            logger.warning("Plugin frontend call failed: %s", pack_id, exc_info=True)
            return localized_error_response(
                "The Plugin view request failed.",
                "插件视图请求失败。",
                400,
                "plugin_view_call_failed",
            )
        return {"ok": True, "result": result}

    @router.post("/api/plugins/install-file")
    async def api_install_plugin_file(request: Request):
        from cyrene.workbench.http.plugin_file_install import install_plugin_file
        import zipfile

        try:
            body = await request.json()
            if not isinstance(body, dict) or not isinstance(body.get("path"), str):
                raise ValueError("A local Plugin path is required.")
            result = await install_plugin_file(body["path"], host=host)
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        if not result.get("ok"):
            return JSONResponse({
                **result,
                "error": result.get("error") or "; ".join(result.get("errors") or []) or str(result.get("failures") or "Plugin installation failed"),
            }, status_code=400)
        return result

    @router.post("/api/plugins/reload")
    async def api_reload_plugins():
        try:
            seed, _failures = await host.reload_user_plugins()
        except (OSError, RuntimeError, TypeError, ValueError):
            logger.exception("Plugin reload failed")
            return localized_error_response(
                "Plugins could not be reloaded.",
                "无法重新加载插件。",
                500,
                "plugin_reload_failed",
            )
        return {
            **plugin_registry_status(host),
            "reload": _seed_value(seed),
            # Routes and process services are attached once at startup. Tool and
            # model definitions are live immediately; application contribution
            # changes take effect after the process restarts.
            "application_restart_required": bool(host.restart_required_packs),
        }

    @router.delete("/api/plugins/packs/{pack_id}")
    async def api_delete_plugin_pack(pack_id: str):
        """Delete one user pack and persist a canonical seed tombstone first."""

        try:
            source = host.registry.pack_source(pack_id)
            if source == "core":
                raise PluginRegistryError("Core packs cannot be deleted")
            seed, _failures = await delete_source(host, Path(source))
        except PluginNotFoundError:
            return localized_error_response(
                "Plugin pack not found.",
                "未找到插件包。",
                404,
                "plugin_pack_not_found",
            )
        except (OSError, PluginRegistryError, RuntimeError, TypeError, ValueError):
            logger.warning("Plugin pack deletion failed: %s", pack_id, exc_info=True)
            return localized_error_response(
                "The Plugin pack could not be removed.",
                "无法移除该插件包。",
                400,
                "plugin_pack_remove_failed",
            )
        return {
            **plugin_registry_status(host),
            "reload": _seed_value(seed),
            "application_restart_required": bool(host.restart_required_packs),
        }

    @router.delete("/api/plugins/standalone/{canonical_name}")
    async def api_delete_standalone_plugin(canonical_name: str):
        """Remove the managed file that defines a user-created standalone plugin."""
        plugins = host.registry.list_plugins()
        item = next((entry for entry in plugins if entry.plugin.canonical_name == canonical_name), None)
        if item is None:
            return localized_error_response("Plugin not found.", "未找到插件。", 404, "plugin_not_found")
        if (
            item.pack_id is not None
            or host.registry.plugin_locked(item.plugin.name)
            or not _user_created_source(item.source, _seeded_contribution_names(host.plugin_directory))
            or any(entry is not item and entry.source == item.source for entry in plugins)
        ):
            return localized_error_response(
                "This source cannot be removed as a standalone user plugin.",
                "此来源不能作为独立的用户插件删除。",
                400,
                "standalone_plugin_not_removable",
            )
        try:
            seed, _failures = await delete_source(host, Path(item.source))
        except (OSError, RuntimeError, ValueError):
            logger.warning("Standalone plugin deletion failed: %s", canonical_name, exc_info=True)
            return localized_error_response(
                "The plugin could not be removed.", "无法移除插件。", 400, "standalone_plugin_remove_failed",
            )
        return {
            **plugin_registry_status(host),
            "reload": _seed_value(seed),
            "application_restart_required": bool(host.restart_required_packs),
        }

    @router.patch("/api/plugins/tools/{canonical_name}")
    async def api_update_plugin_tool(
        canonical_name: str,
        body: dict[str, Any],
    ):
        allowed = {"name", "description", "agent_exposure"}
        unknown = sorted(set(body) - allowed)
        if unknown:
            return localized_error_response(
                "Unknown tool setting: {settings}.",
                "未知的工具设置：{settings}。",
                400,
                "unknown_tool_setting",
                settings=", ".join(unknown),
            )
        try:
            registered = host.registry.customize_tool(canonical_name, body)
            if registered is None:
                raise RuntimeError("Tool was unexpectedly deleted")
            from cyrene.platform import settings_store

            settings_store.set_(
                "plugin_tool_customizations",
                host.registry.customizations.snapshot(),
            )
        except PluginNotFoundError:
            return localized_error_response(
                "Tool Plugin not found.",
                "未找到工具插件。",
                404,
                "tool_plugin_not_found",
            )
        except (PluginRegistryError, TypeError, ValueError, RuntimeError):
            logger.warning("Plugin tool update failed: %s", canonical_name, exc_info=True)
            return localized_error_response(
                "The tool Plugin could not be updated.",
                "无法更新该工具插件。",
                400,
                "tool_plugin_update_failed",
            )
        return plugin_registry_status(host)

    @router.delete("/api/plugins/tools/{canonical_name}")
    async def api_delete_plugin_tool(canonical_name: str):
        try:
            host.registry.customize_tool(canonical_name, {"deleted": True})
            from cyrene.platform import settings_store

            settings_store.set_(
                "plugin_tool_customizations",
                host.registry.customizations.snapshot(),
            )
        except PluginNotFoundError:
            return localized_error_response(
                "Tool Plugin not found.",
                "未找到工具插件。",
                404,
                "tool_plugin_not_found",
            )
        except (PluginRegistryError, TypeError, ValueError):
            logger.warning("Plugin tool deletion failed: %s", canonical_name, exc_info=True)
            return localized_error_response(
                "The tool Plugin could not be removed.",
                "无法移除该工具插件。",
                400,
                "tool_plugin_remove_failed",
            )
        return plugin_registry_status(host)


__all__ = ["plugin_registry_status", "register_plugin_routes"]
