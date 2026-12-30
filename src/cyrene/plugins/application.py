"""Application host for process-level contributions from loaded Plugin packs."""

from __future__ import annotations

from contextlib import ExitStack

from cyrene.core.plugin.plugin import PluginPack
from cyrene.core.plugin.source import python_source_signature
import asyncio
import inspect
import logging
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, WebSocketException
from fastapi.datastructures import DefaultPlaceholder
from fastapi.routing import APIRoute
from starlette.requests import HTTPConnection

from cyrene.core.plugin.activation import (
    PluginActivationState,
    set_active_plugin_activation_state,
)
from cyrene.core.plugin_boundary import PLUGIN_BOUNDARY_ERRORS
from cyrene.core.plugin.extensions import ExtensionPoint, PluginScope, invoke_setup
from cyrene.core.plugin.customization import (
    PluginCustomizationState,
    set_active_plugin_customization_state,
)
from cyrene.plugins.model_gateway import PluginModelGateway, ensure_model_router
from cyrene.plugins.model_catalog import configured_context_limit
from .native_tools import (
    BuiltinPluginSeedResult,
    is_bundled_plugin_entry,
    seed_builtin_plugin_directory,
)
from .contributions import (
    frontend_views,
    project_tools as _plugin_project_tools,
    topbar_islands as _plugin_topbar_islands,
    serialize_workbench_surface,
    serialize_workbench_slash_command,
    serialize_workspace_action,
    serialize_workspace_file_type,
    serialize_workspace_project_type,
    validate_workbench_contributions,
    workbench_surfaces,
    workbench_slash_commands,
    workspace_actions,
    workspace_file_types,
    workspace_project_types,
)
from .ui_contributions import (
    MARKDOWN_RENDERER,
    MESSAGE_DECORATOR,
    NOTIFICATION_CATEGORY,
    NOTIFICATION_CHANNEL,
    TOOL_RESULT_RENDERER,
    WORKBENCH_COMPOSER_ITEM,
    WORKBENCH_MENU_ITEM,
    WORKBENCH_PAGE,
    WORKBENCH_SEARCH_PRESENTER,
    WORKBENCH_SETTINGS_PAGE,
    WORKBENCH_SHORTCUT,
    WORKBENCH_THEME,
    WORKBENCH_UI_SLOT,
    serialize_markdown_renderer,
    serialize_message_decorator,
    serialize_notification_category,
    serialize_notification_channel,
    serialize_tool_result_renderer,
    serialize_workbench_composer_item,
    serialize_workbench_menu_item,
    serialize_workbench_page,
    serialize_workbench_search_presenter,
    serialize_workbench_settings_page,
    serialize_workbench_shortcut,
    serialize_workbench_theme,
    serialize_workbench_ui_slot,
)
from .notifications import PluginNotificationHandle, get_notification_hub
from .trust import is_pack_capability_trusted
from .update import prepare_plugin_updates, verify_restarted_updates
from .context import (
    PluginApplicationContext,
    PluginFrontendHandler,
    PluginLifecycleHandler,
    PluginSearchHandler,
)
from .topbar_islands import (
    PluginTopbarIslandHandle,
    get_topbar_island_registry,
)
from cyrene.core.plugin.registry import (
    PluginLoadFailure,
    PluginRegistry,
    PluginRegistryError,
    default_plugin_impl_directory,
)
from cyrene.core.plugin.runtime import PluginRuntime
from cyrene.core.plugin.scopes import (
    application_plugin_scope as _core_application_plugin_scope,
    application_plugin_service as _core_application_plugin_service,
    set_application_plugin_scope as _set_core_application_plugin_scope,
)

logger = logging.getLogger(__name__)
_ROUTER_SUPPORTS_STRICT_CONTENT_TYPE = (
    "strict_content_type" in inspect.signature(APIRouter.__init__).parameters
)
_DEFAULT_ROUTER_LIFESPAN_TYPE = type(APIRouter().lifespan_context)


_ICON_ASSET_EXTENSIONS = frozenset({
    ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico",
})
_FONT_ASSET_EXTENSIONS = frozenset({
    ".woff2", ".woff", ".ttf", ".otf",
})
_ESM_ASSET_EXTENSIONS = frozenset({".mjs", ".js"})


def _publish_plugin_registry_changed(revision: int) -> None:
    try:
        from cyrene.observability.debug import publish_event_sync

        publish_event_sync({
            "type": "plugin_registry_changed",
            "revision": revision,
        })
    except Exception:
        pass


def _route_belongs_to_pack(route: Any, pack_id: str) -> bool:
    if getattr(route, "_cyrene_pack_id", None) == pack_id:
        return True
    if getattr(getattr(route, "app", None), "_cyrene_pack_id", None) == pack_id:
        return True
    for dep in getattr(route, "dependencies", ()) or ():
        if getattr(getattr(dep, "dependency", None), "_cyrene_pack_id", None) == pack_id:
            return True
    return False


def _wrap_guarded_asgi(
    app: Any,
    check_scope: Callable[[dict[str, Any]], None],
    *,
    pack_id: str = "",
) -> Any:
    async def guarded_asgi(scope: dict[str, Any], receive: Any, send: Any) -> None:
        check_scope(scope)
        await app(scope, receive, send)

    if pack_id:
        guarded_asgi._cyrene_pack_id = pack_id
    return guarded_asgi


def _make_pack_router_class(
    pack_id: str,
    check_http: Callable[[], None],
    ws_guard: Callable[..., Any],
) -> tuple[type[APIRouter], type[APIRoute]]:
    ws_guard._cyrene_pack_id = pack_id

    class _PackGuardedRoute(APIRoute):
        _cyrene_pack_id = pack_id
        _cyrene_pack_guard = staticmethod(check_http)

        def get_route_handler(self):
            original = super().get_route_handler()

            async def guarded(request: Request):
                check_http()
                return await original(request)

            return guarded

    class _PackGuardedRouter(APIRouter):
        def add_api_websocket_route(
            self,
            path: str,
            endpoint: Callable[..., Any],
            name: str | None = None,
            *,
            dependencies: Any = None,
        ) -> None:
            deps = [Depends(ws_guard), *(dependencies or ())]
            super().add_api_websocket_route(
                path,
                endpoint,
                name=name,
                dependencies=deps,
            )

    return _PackGuardedRouter, _PackGuardedRoute


def _merge_child_router(parent_router: APIRouter, child_router: APIRouter) -> None:
    if (
        not parent_router.prefix
        and not parent_router.tags
        and not parent_router.dependencies
        and not parent_router.responses
        and not parent_router.callbacks
        and parent_router.deprecated is None
        and parent_router.include_in_schema
        and isinstance(parent_router.default_response_class, DefaultPlaceholder)
        and isinstance(parent_router.generate_unique_id_function, DefaultPlaceholder)
        and not child_router.on_startup
        and not child_router.on_shutdown
        and isinstance(child_router.lifespan_context, _DEFAULT_ROUTER_LIFESPAN_TYPE)
    ):
        parent_router.routes.extend(child_router.routes)
    else:
        parent_router.include_router(child_router)


def _lifecycle_handler_name(handler: PluginLifecycleHandler) -> str:
    """Return a stable, log-friendly identity for a lifecycle contribution."""

    module = str(getattr(handler, "__module__", "") or "").strip()
    name = str(
        getattr(handler, "__qualname__", "")
        or getattr(handler, "__name__", "")
        or type(handler).__qualname__
    ).strip()
    return f"{module}.{name}" if module else name


class _TrackedServicesDict(dict[str, Any]):
    """Services mapping that advances the host's state revision on mutation."""

    def __init__(self, on_change: Callable[[], None], *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._on_change = on_change

    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, value)
        self._on_change()

    def __delitem__(self, key: str) -> None:
        super().__delitem__(key)
        self._on_change()

    def pop(self, *args: Any) -> Any:
        result = super().pop(*args)
        self._on_change()
        return result

    def popitem(self) -> tuple[str, Any]:
        result = super().popitem()
        self._on_change()
        return result

    def clear(self) -> None:
        if self:
            super().clear()
            self._on_change()

    def update(self, *args: Any, **kwargs: Any) -> None:
        super().update(*args, **kwargs)
        self._on_change()

    def setdefault(self, key: str, default: Any = None) -> Any:
        missing = key not in self
        result = super().setdefault(key, default)
        if missing:
            self._on_change()
        return result


class PluginApplicationHost:
    """Attach application contributions from the same registry used by Agents."""

    def __init__(
        self,
        *,
        app: FastAPI,
        registry: PluginRegistry,
        bot: Any,
        db_path: str,
        data_directory: str | Path,
        plugin_directory: str | Path,
        load_failures: tuple[PluginLoadFailure, ...] = (),
        _router_ensured: bool = False,
    ) -> None:
        self.app = app
        self.registry = registry
        self.bot = bot
        self.db_path = str(db_path or "")
        self.data_directory = Path(data_directory).expanduser().resolve()
        self.plugin_directory = Path(plugin_directory).expanduser().resolve()
        self.load_failures = tuple(load_failures)
        self._state_revision: int = 0
        if not _router_ensured:
            ensure_model_router(self.registry)
        self.runtime = PluginRuntime(self.registry)
        self.model_gateway = PluginModelGateway(self.registry, self.runtime)
        self.services: dict[str, Any] = _TrackedServicesDict(
            self._bump_state_revision,
            {
                "model": self.model_gateway,
                "model_context_limit": configured_context_limit,
                "plugin_seed": seed_builtin_plugin_directory,
                "plugin_application_extensions": self.application_extensions,
                "notifications": get_notification_hub(),
            },
        )
        self._service_owners: dict[str, str] = {}
        self._search_providers: dict[str, PluginSearchHandler] = {}
        self._search_provider_owners: dict[str, str] = {}
        self._frontend_modules: list[str] = []
        self._frontend_module_owners: dict[str, str] = {}
        self._frontend_methods: dict[str, dict[str, PluginFrontendHandler]] = {}
        self._startup_handlers: dict[str, list[PluginLifecycleHandler]] = {}
        self._shutdown_handlers: dict[str, list[PluginLifecycleHandler]] = {}
        self._running_packs: set[str] = set()
        self._attached_packs: dict[str, tuple[PluginPack, str, tuple[Any, ...]]] = {}
        self._restart_required_packs: set[str] = set()
        self._pack_app_mutations: set[str] = set()
        self._pack_dirty_shutdown: set[str] = set()
        self._parent_router: APIRouter | None = None
        self._setup_failures: dict[str, str] = {}
        self._startup_failures: dict[str, str] = {}
        self._update_boot = ExitStack()
        self._updates_to_verify: tuple[str, ...] = ()
        self._attached = False
        self._started = False
        self._bump_state_revision()

    @classmethod
    def load_user_plugins(
        cls,
        *,
        app: FastAPI,
        bot: Any,
        db_path: str,
        data_directory: str | Path,
        plugin_directory: str | Path | None = None,
    ) -> "PluginApplicationHost":
        started = time.perf_counter()
        root = Path(plugin_directory or default_plugin_impl_directory()).expanduser().resolve()
        update_boot = ExitStack()
        updates_to_verify = prepare_plugin_updates(root, update_boot)
        seed_builtin_plugin_directory(root)
        seeded = time.perf_counter()
        logger.info("Plugin initialization stage=seed elapsed_ms=%.1f", (seeded - started) * 1000)
        from cyrene.platform import settings_store

        customization_state = PluginCustomizationState(
            settings_store.get("plugin_tool_customizations", {}) or {}
        )
        set_active_plugin_customization_state(customization_state)
        registry = PluginRegistry(
            activation=PluginActivationState(),
            customizations=customization_state,
        )
        ensure_model_router(registry)
        configured = time.perf_counter()
        logger.info("Plugin initialization stage=configuration elapsed_ms=%.1f", (configured - seeded) * 1000)
        failures = registry.load_directory(root)
        from cyrene.plugins.native_tools import sync_seed_stat_cache

        sync_seed_stat_cache(root)
        loaded = time.perf_counter()
        logger.info("Plugin initialization stage=load elapsed_ms=%.1f", (loaded - configured) * 1000)
        registry.configure_activation(
            plugins=settings_store.get_enabled_plugins(),
            packs=settings_store.get_enabled_plugin_packs(),
        )
        if failures:
            logger.warning(
                "Some Plugin application contributions failed to load: %s",
                "; ".join(f"{item.path}: {item.error}" for item in failures),
            )
        host = cls(
            app=app,
            registry=registry,
            bot=bot,
            db_path=db_path,
            data_directory=data_directory,
            plugin_directory=root,
            load_failures=failures,
            _router_ensured=True,
        )
        host._update_boot = update_boot
        host._updates_to_verify = updates_to_verify
        logger.info("Plugin initialization stage=attach elapsed_ms=%.1f", (time.perf_counter() - loaded) * 1000)
        return host

    async def reload_user_plugins(
        self,
        *,
        seed: bool = True,
    ) -> tuple[BuiltinPluginSeedResult, tuple[PluginLoadFailure, ...]]:
        """Refresh contributions and immediately reconcile process lifecycle."""

        seed_error: Exception | None = None
        seeded: BuiltinPluginSeedResult | None = None
        try:
            seeded = seed_builtin_plugin_directory(self.plugin_directory) if seed else BuiltinPluginSeedResult(
                directory=self.plugin_directory, created=(), updated=(), existing=(),
                manifest=self.plugin_directory / ".upstream-hashes.json",
            )
        except Exception as exc:
            seed_error = exc
        try:
            failures = self.registry.refresh_directory(self.plugin_directory)
            self.load_failures = tuple(failures)
            await self._reconcile_hot_reloads()
            bump = getattr(self, "_bump_state_revision", None)
            if callable(bump):
                bump()
        finally:
            await self.reconcile_activation()
            if self._started:
                _publish_plugin_registry_changed(self._state_revision)
        if seed_error is not None:
            raise seed_error
        assert seeded is not None
        return seeded, self.load_failures

    @property
    def attached_packs(self) -> tuple[str, ...]:
        return tuple(self._attached_packs)

    def running_pack_snapshot(self, pack_id: str) -> tuple[PluginPack, str, tuple[Any, ...]] | None:
        """Return the definition that owns the currently running application services."""
        if pack_id in self._running_packs:
            return self._attached_packs.get(pack_id)
        return None

    @property
    def setup_failures(self) -> dict[str, str]:
        return dict(self._setup_failures)

    @property
    def startup_failures(self) -> dict[str, str]:
        return dict(self._startup_failures)

    @property
    def restart_required_packs(self) -> tuple[str, ...]:
        return tuple(sorted(self._restart_required_packs))

    @property
    def state_revision(self) -> int:
        return self._state_revision

    def _bump_state_revision(self) -> None:
        self._state_revision += 1

    def bump_state_revision(self) -> int:
        self._bump_state_revision()
        return self._state_revision

    @property
    def started(self) -> bool:
        return self._started

    @staticmethod
    def _source_generation(source: str) -> tuple[Any, ...]:
        """Return a stable content generation for one application source."""

        if source == "core" or source.startswith("mcp:"):
            return ("logical", source)
        path = Path(source)
        try:
            return ("files", python_source_signature(path))
        except OSError as exc:
            return ("unreadable", source, type(exc).__name__)

    def _can_hot_reload_pack(self, pack_id: str, pack: PluginPack | None) -> bool:
        """Return whether a pack can safely detach/re-attach without a full restart."""

        if not self._attached:
            return False
        if is_bundled_plugin_entry(pack_id):
            return False
        if pack_id in self._pack_app_mutations or pack_id in self._pack_dirty_shutdown:
            return False
        if pack is not None:
            if bool(pack.metadata.get("required")):
                return False
            if pack.metadata.get("hot_reload") is False:
                return False
        attached = self._attached_packs.get(pack_id)
        if attached is not None:
            old_pack = attached[0]
            if bool(old_pack.metadata.get("required")) or old_pack.metadata.get("hot_reload") is False:
                return False
        return True

    def _detach_pack(self, pack_id: str) -> None:
        """Remove all host-tracked routes, services, handlers, and state for one pack."""

        if self._parent_router is not None:
            self._parent_router.routes[:] = [
                route for route in self._parent_router.routes
                if not _route_belongs_to_pack(route, pack_id)
            ]
        app_router = getattr(self.app, "router", None)
        if app_router is not None and hasattr(app_router, "routes"):
            app_router.routes[:] = [
                route for route in app_router.routes
                if not _route_belongs_to_pack(route, pack_id)
            ]
            if hasattr(self.app, "openapi_schema"):
                self.app.openapi_schema = None
        for name in [k for k, owner in self._service_owners.items() if owner == pack_id]:
            self.services.pop(name, None)
            self._service_owners.pop(name, None)
        for name in [k for k, owner in self._search_provider_owners.items() if owner == pack_id]:
            self._search_providers.pop(name, None)
            self._search_provider_owners.pop(name, None)
        owned_modules = {m for m, owner in self._frontend_module_owners.items() if owner == pack_id}
        if owned_modules:
            self._frontend_modules[:] = [m for m in self._frontend_modules if m not in owned_modules]
            for mod in owned_modules:
                self._frontend_module_owners.pop(mod, None)
        self._frontend_methods.pop(pack_id, None)
        self._startup_handlers.pop(pack_id, None)
        self._shutdown_handlers.pop(pack_id, None)
        self._attached_packs.pop(pack_id, None)
        self._setup_failures.pop(pack_id, None)
        self._startup_failures.pop(pack_id, None)
        self._restart_required_packs.discard(pack_id)
        get_topbar_island_registry().clear_pack(pack_id)

    async def _reconcile_hot_reloads(self) -> None:
        """Hot-detach changed/removed reloadable packs; quarantine non-reloadable ones."""

        packs = {pack.id: pack for pack in self.registry.list_packs()}
        for pack_id, (_, attached_source, generation) in list(self._attached_packs.items()):
            pack = packs.get(pack_id)
            changed = pack is None
            if not changed:
                try:
                    source = self.registry.pack_source(pack_id)
                except PluginRegistryError:
                    changed = True
                else:
                    changed = (
                        source != attached_source
                        or self._source_generation(source) != generation
                        or not pack.has_application_contributions
                    )
            if not changed:
                continue
            if not self._can_hot_reload_pack(pack_id, pack):
                self._restart_required_packs.add(pack_id)
                continue
            await self._stop_pack(pack_id)
            if pack_id in self._pack_dirty_shutdown:
                self._restart_required_packs.add(pack_id)
                continue
            self._detach_pack(pack_id)
        for pack in packs.values():
            if (
                pack.has_application_contributions
                and pack.id not in self._attached_packs
                and self._pack_enabled(pack.id)
                and not self._can_hot_reload_pack(pack.id, pack)
            ):
                self._restart_required_packs.add(pack.id)

    def _reconcile_attachment_generations(self) -> None:
        """Quarantine non-reloadable application closures that no longer match registry code."""

        packs = {pack.id: pack for pack in self.registry.list_packs()}
        for pack_id, (_, attached_source, generation) in self._attached_packs.items():
            pack = packs.get(pack_id)
            if pack is None:
                self._restart_required_packs.add(pack_id)
                continue
            try:
                source = self.registry.pack_source(pack_id)
            except PluginRegistryError:
                self._restart_required_packs.add(pack_id)
                continue
            if source != attached_source or self._source_generation(source) != generation:
                self._restart_required_packs.add(pack_id)
        for pack in packs.values():
            if (
                pack.has_application_contributions
                and pack.id not in self._attached_packs
                and self._pack_enabled(pack.id)
            ):
                self._restart_required_packs.add(pack.id)

    def _pack_enabled(self, pack_id: str) -> bool:
        """Treat removed or failed-to-reload packs as unavailable."""

        try:
            return self.registry.pack_enabled(pack_id)
        except (KeyError, PluginRegistryError):
            return False

    def _pack_available(self, pack_id: str) -> bool:
        if not self._pack_enabled(pack_id):
            return False
        return not self._started or pack_id in self._running_packs

    def pack_running(self, pack_id: str) -> bool:
        return str(pack_id) in self._running_packs

    def pack_restart_required(self, pack_id: str) -> bool:
        return str(pack_id) in self._restart_required_packs

    def pack_operational(self, pack_id: str) -> bool:
        """Return whether a pack may currently serve process/background work."""

        normalized = str(pack_id)
        if not self._pack_enabled(normalized):
            return False
        if not self._started:
            return False
        if normalized in self._attached_packs:
            return normalized in self._running_packs
        pack = self.registry.get_pack(normalized)
        return pack is not None and not pack.has_application_contributions

    def application_extensions(
        self,
        point: ExtensionPoint[Any],
    ) -> tuple[tuple[str, Any], ...]:
        """Return live application contributions with their owning pack ids."""

        if point.scope is not PluginScope.APPLICATION:
            raise ValueError(
                f"Application host cannot provide {point.scope.value} extension point {point.id}"
            )
        return tuple(
            (pack.id, value)
            for pack in self.registry.list_packs()
            if self.pack_operational(pack.id)
            for value in pack.extensions.values(point)
        )

    @property
    def frontend_modules(self) -> list[str]:
        """Return only Workbench surfaces whose owning pack is enabled."""

        return [
            module
            for module in self._frontend_modules
            if self._pack_available(self._frontend_module_owners[module])
        ]

    def workbench_contributions(self) -> dict[str, list[dict[str, Any]]]:
        """Return capabilities owned by currently operational Plugin packs."""

        views: list[dict[str, Any]] = []
        project_tools: list[dict[str, Any]] = []
        topbar_islands: list[dict[str, Any]] = []
        surfaces: list[dict[str, Any]] = []
        file_types: list[dict[str, Any]] = []
        actions: list[dict[str, Any]] = []
        project_types: list[dict[str, Any]] = []
        commands: list[dict[str, Any]] = []
        notification_categories: list[dict[str, Any]] = []
        notification_channels: list[dict[str, Any]] = []
        themes: list[dict[str, Any]] = []
        settings_pages: list[dict[str, Any]] = []
        pages: list[dict[str, Any]] = []
        menu_items: list[dict[str, Any]] = []
        composer_items: list[dict[str, Any]] = []
        shortcuts: list[dict[str, Any]] = []
        search_presenters: list[dict[str, Any]] = []
        markdown_renderers: list[dict[str, Any]] = []
        tool_result_renderers: list[dict[str, Any]] = []
        message_decorators: list[dict[str, Any]] = []
        ui_slots: list[dict[str, Any]] = []
        for pack in self.registry.list_packs():
            if not self.pack_operational(pack.id):
                continue
            pack_views = frontend_views(pack)
            view_ids = {str(item.get("id") or "") for item in pack_views}
            for raw in pack_views:
                item = dict(raw)
                item["pack_id"] = pack.id
                views.append(item)
            for raw in _plugin_project_tools(pack):
                item = dict(raw)
                if str(item.get("view") or "") not in view_ids:
                    continue
                item["pack_id"] = pack.id
                project_tools.append(item)
            for raw in _plugin_topbar_islands(pack):
                item = dict(raw)
                popover = item.get("popover")
                if isinstance(popover, Mapping):
                    pop_view = str(popover.get("view") or "")
                    if pop_view and pop_view not in view_ids:
                        continue
                item["pack_id"] = pack.id
                item["key"] = f"{pack.id}/{item.get('id', '')}"
                topbar_islands.append(item)
            surfaces.extend(
                serialize_workbench_surface(pack, value)
                for value in workbench_surfaces(pack)
            )
            file_types.extend(
                serialize_workspace_file_type(pack, value)
                for value in workspace_file_types(pack)
            )
            actions.extend(
                serialize_workspace_action(pack, value)
                for value in workspace_actions(pack)
            )
            project_types.extend(
                serialize_workspace_project_type(pack, value)
                for value in workspace_project_types(pack)
            )
            commands.extend(
                serialize_workbench_slash_command(pack, value)
                for value in workbench_slash_commands(pack)
            )
            notification_categories.extend(
                serialize_notification_category(pack, value)
                for value in pack.extensions.values(NOTIFICATION_CATEGORY)
            )
            notification_channels.extend(
                serialize_notification_channel(pack, value)
                for value in pack.extensions.values(NOTIFICATION_CHANNEL)
            )
            stylesheet_trusted = is_pack_capability_trusted(pack.id, "theme_stylesheet")
            themes.extend(
                serialize_workbench_theme(pack, value, stylesheet_trusted=stylesheet_trusted)
                for value in pack.extensions.values(WORKBENCH_THEME)
            )
            settings_pages.extend(
                serialize_workbench_settings_page(pack, value)
                for value in pack.extensions.values(WORKBENCH_SETTINGS_PAGE)
            )
            pages.extend(
                serialize_workbench_page(pack, value)
                for value in pack.extensions.values(WORKBENCH_PAGE)
            )
            menu_items.extend(
                serialize_workbench_menu_item(pack, value)
                for value in pack.extensions.values(WORKBENCH_MENU_ITEM)
            )
            composer_items.extend(
                serialize_workbench_composer_item(pack, value)
                for value in pack.extensions.values(WORKBENCH_COMPOSER_ITEM)
            )
            shortcuts.extend(
                serialize_workbench_shortcut(pack, value)
                for value in pack.extensions.values(WORKBENCH_SHORTCUT)
            )
            search_presenters.extend(
                serialize_workbench_search_presenter(pack, value)
                for value in pack.extensions.values(WORKBENCH_SEARCH_PRESENTER)
            )
            markdown_renderers.extend(
                serialize_markdown_renderer(pack, value)
                for value in pack.extensions.values(MARKDOWN_RENDERER)
            )
            tool_result_renderers.extend(
                serialize_tool_result_renderer(pack, value)
                for value in pack.extensions.values(TOOL_RESULT_RENDERER)
            )
            message_decorators.extend(
                serialize_message_decorator(pack, value)
                for value in pack.extensions.values(MESSAGE_DECORATOR)
            )
            slots_trusted = is_pack_capability_trusted(pack.id, "ui_slots")
            ui_slots.extend(
                serialize_workbench_ui_slot(pack, value, trusted=slots_trusted)
                for value in pack.extensions.values(WORKBENCH_UI_SLOT)
            )
        return {
            "views": views,
            "project_tools": project_tools,
            "topbar_islands": topbar_islands,
            "surfaces": surfaces,
            "file_types": file_types,
            "actions": actions,
            "project_types": project_types,
            "commands": commands,
            "notification_categories": notification_categories,
            "notification_channels": notification_channels,
            "themes": themes,
            "settings_pages": settings_pages,
            "pages": pages,
            "menu_items": menu_items,
            "composer_items": composer_items,
            "shortcuts": shortcuts,
            "search_presenters": search_presenters,
            "markdown_renderers": markdown_renderers,
            "tool_result_renderers": tool_result_renderers,
            "message_decorators": message_decorators,
            "ui_slots": ui_slots,
        }

    def frontend_contributions(self) -> dict[str, list[dict[str, Any]]]:
        """Compatibility alias for callers using the original UI-only name."""

        return self.workbench_contributions()

    @staticmethod
    def _is_elevated_asset_blocked(pack: Any, pack_id: str, rel_norm: str) -> bool:
        declared_slots = {
            str(slot.entry).replace("\\", "/")
            for slot in pack.extensions.values(WORKBENCH_UI_SLOT)
            if slot.entry
        }
        if rel_norm in declared_slots:
            return True
        declared_css = {
            str(theme.stylesheet).replace("\\", "/")
            for theme in pack.extensions.values(WORKBENCH_THEME)
            if theme.stylesheet
        }
        if rel_norm in declared_css and not is_pack_capability_trusted(
            pack_id, "theme_stylesheet"
        ):
            return True
        return False

    def frontend_asset_path(self, pack_id: str, asset_path: str) -> Path:
        """Resolve one enabled view asset without exposing the pack's Python source."""

        normalized_pack = str(pack_id or "").strip()
        if not self.pack_operational(normalized_pack):
            raise PluginRegistryError(
                f"Plugin pack is unavailable: {normalized_pack}"
            )
        pack = next(
            (item for item in self.registry.list_packs() if item.id == normalized_pack),
            None,
        )
        if pack is None:
            raise PluginRegistryError(f"Plugin pack is not registered: {normalized_pack}")
        source = Path(self.registry.pack_source(normalized_pack)).resolve()
        if not source.is_dir():
            raise PluginRegistryError("Plugin frontend views require a pack directory")
        relative = Path(str(asset_path or "").replace("\\", "/"))
        if relative.is_absolute() or ".." in relative.parts:
            raise PluginRegistryError("Plugin frontend asset path is invalid")
        target = (source / relative).resolve()
        if target != source and source not in target.parents:
            raise PluginRegistryError("Plugin frontend asset path is invalid")
        rel_norm = str(relative).replace("\\", "/")
        if self._is_elevated_asset_blocked(pack, normalized_pack, rel_norm):
            raise PluginRegistryError("Plugin frontend asset was not found")
        allowed = False
        for view in frontend_views(pack):
            view_root = (source / Path(str(view.get("entry") or "")).parent).resolve()
            if target == view_root or view_root in target.parents:
                allowed = True
                break
        if not allowed and target.suffix.lower() in _ICON_ASSET_EXTENSIONS and not any(
            part.startswith(".") for part in relative.parts
        ):
            declared_icons = {
                str(item.get("icon_asset") or "").strip().replace("\\", "/")
                for item in (*_plugin_topbar_islands(pack), *_plugin_project_tools(pack))
                if item.get("icon_asset")
            }
            for point in (
                NOTIFICATION_CATEGORY,
                WORKBENCH_SETTINGS_PAGE,
                WORKBENCH_PAGE,
                WORKBENCH_MENU_ITEM,
                WORKBENCH_COMPOSER_ITEM,
                WORKBENCH_SEARCH_PRESENTER,
            ):
                for contrib in pack.extensions.values(point):
                    if getattr(contrib, "icon_asset", ""):
                        declared_icons.add(str(contrib.icon_asset).replace("\\", "/"))
            for theme in pack.extensions.values(WORKBENCH_THEME):
                for mode_cfg in theme.background.values():
                    if isinstance(mode_cfg, Mapping) and mode_cfg.get("asset"):
                        declared_icons.add(str(mode_cfg["asset"]).replace("\\", "/"))
            if rel_norm in declared_icons:
                allowed = True
            elif relative.parts and relative.parts[0] in {"assets", "icons", "ui"}:
                allowed = True
        if not allowed and target.suffix.lower() in _FONT_ASSET_EXTENSIONS and not any(
            part.startswith(".") for part in relative.parts
        ):
            declared_fonts = {
                str(font.get("asset") or "").replace("\\", "/")
                for theme in pack.extensions.values(WORKBENCH_THEME)
                for font in theme.fonts
                if font.get("asset")
            }
            if rel_norm in declared_fonts:
                allowed = True
        if not allowed and target.suffix.lower() == ".css" and not any(
            part.startswith(".") for part in relative.parts
        ):
            if is_pack_capability_trusted(normalized_pack, "theme_stylesheet"):
                declared_css = {
                    str(theme.stylesheet).replace("\\", "/")
                    for theme in pack.extensions.values(WORKBENCH_THEME)
                    if theme.stylesheet
                }
                if rel_norm in declared_css:
                    allowed = True
        if not allowed or not target.is_file():
            raise PluginRegistryError("Plugin frontend asset was not found")
        return target

    def frontend_esm_path(self, pack_id: str, asset_path: str) -> Path:
        """Resolve one trusted ESM UI slot asset inside an operational pack."""

        normalized_pack = str(pack_id or "").strip()
        if not self.pack_operational(normalized_pack):
            raise PluginRegistryError(f"Plugin pack is unavailable: {normalized_pack}")
        if not is_pack_capability_trusted(normalized_pack, "ui_slots"):
            raise PermissionError(f"Plugin pack is not trusted for ui_slots: {normalized_pack}")
        pack = next(
            (item for item in self.registry.list_packs() if item.id == normalized_pack),
            None,
        )
        if pack is None:
            raise PluginRegistryError(f"Plugin pack is not registered: {normalized_pack}")
        source = Path(self.registry.pack_source(normalized_pack)).resolve()
        if not source.is_dir():
            raise PluginRegistryError("Plugin ESM slots require a pack directory")
        relative = Path(str(asset_path or "").replace("\\", "/"))
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or any(part.startswith(".") for part in relative.parts)
            or relative.suffix.lower() not in _ESM_ASSET_EXTENSIONS
        ):
            raise PluginRegistryError("Plugin ESM asset path is invalid")
        target = (source / relative).resolve()
        if target != source and source not in target.parents:
            raise PluginRegistryError("Plugin ESM asset path is invalid")
        allowed = False
        for slot in pack.extensions.values(WORKBENCH_UI_SLOT):
            slot_root = (source / Path(slot.entry).parent).resolve()
            if target == slot_root or slot_root in target.parents:
                allowed = True
                break
        if not allowed or not target.is_file():
            raise PluginRegistryError("Plugin ESM asset was not found")
        return target

    def frontend_view_network_origins(self, pack_id: str) -> tuple[str, ...]:
        """Return deduplicated validated network origins declared on a pack's frontend views."""

        normalized_pack = str(pack_id or "").strip()
        if not self.pack_operational(normalized_pack):
            return ()
        pack = next(
            (item for item in self.registry.list_packs() if item.id == normalized_pack),
            None,
        )
        if pack is None:
            return ()
        origins: list[str] = []
        seen: set[str] = set()
        for view in frontend_views(pack):
            for origin in view.get("network_origins") or ():
                text = str(origin or "").strip()
                if text and text not in seen:
                    seen.add(text)
                    origins.append(text)
        return tuple(origins)

    def pack_has_host_capability(self, pack_id: str, capability: str) -> bool:
        """Return whether an operational pack declares *capability* for UI host calls."""

        normalized_pack = str(pack_id or "").strip()
        cap = str(capability or "").strip()
        if not cap or not self.pack_operational(normalized_pack):
            return False
        pack = next(
            (item for item in self.registry.list_packs() if item.id == normalized_pack),
            None,
        )
        if pack is None:
            return False
        for view in frontend_views(pack):
            if cap in (view.get("host_capabilities") or ()):
                return True
        if cap == "notifications" and pack.extensions.values(WORKBENCH_UI_SLOT):
            return is_pack_capability_trusted(normalized_pack, "ui_slots")
        return False

    async def call_frontend_method(
        self,
        pack_id: str,
        method: str,
        arguments: Any,
        *,
        project_id: str = "",
    ) -> Any:
        """Invoke a JSON RPC method registered by one operational Plugin pack."""

        normalized_pack = str(pack_id or "").strip()
        normalized_method = str(method or "").strip()
        if not self.pack_operational(normalized_pack):
            raise PluginRegistryError(
                f"Plugin pack is unavailable: {normalized_pack}"
            )
        handler = self._frontend_methods.get(normalized_pack, {}).get(normalized_method)
        if handler is None:
            raise PluginRegistryError(
                f"Plugin frontend method is not registered: {normalized_method}"
            )
        try:
            result = handler(
                arguments,
                {"pack_id": normalized_pack, "project_id": str(project_id or "")},
            )
            return await result if inspect.isawaitable(result) else result
        except PLUGIN_BOUNDARY_ERRORS as exc:
            raise PluginRegistryError(
                f"Plugin frontend method failed: {normalized_pack}.{normalized_method}"
            ) from exc

    @property
    def search_providers(self) -> dict[str, PluginSearchHandler]:
        """Return only search providers whose owning pack is enabled."""

        return {
            name: provider
            for name, provider in self._search_providers.items()
            if self._pack_available(self._search_provider_owners[name])
        }

    @property
    def active_services(self) -> dict[str, Any]:
        """Return core services plus services whose owning pack is enabled."""

        return {
            name: service
            for name, service in self.services.items()
            if (
                (owner := self._service_owners.get(name)) is None
                or self._pack_available(owner)
            )
        }

    def _pack_http_check(self, pack_id: str) -> Callable[[], None]:
        def check_http() -> None:
            if not self._pack_enabled(pack_id):
                raise HTTPException(
                    status_code=404,
                    detail=f"Plugin pack is unavailable: {pack_id}",
                )
            if self._started and pack_id not in self._running_packs:
                raise HTTPException(
                    status_code=503,
                    detail=(
                        self._startup_failures.get(pack_id)
                        or f"Plugin pack did not start: {pack_id}"
                    ),
                )

        return check_http

    def _pack_scope_check(self, pack_id: str) -> Callable[[dict[str, Any]], None]:
        def check_scope(scope: dict[str, Any]) -> None:
            if not self._pack_enabled(pack_id):
                detail = f"Plugin pack is unavailable: {pack_id}"
                if scope.get("type") == "websocket":
                    raise WebSocketException(code=4404, reason=detail)
                raise HTTPException(status_code=404, detail=detail)
            if self._started and pack_id not in self._running_packs:
                detail = (
                    self._startup_failures.get(pack_id)
                    or f"Plugin pack did not start: {pack_id}"
                )
                if scope.get("type") == "websocket":
                    raise WebSocketException(code=4404, reason=detail)
                raise HTTPException(status_code=503, detail=detail)

        return check_scope

    def _pack_guard(self, pack_id: str):
        async def unavailable(connection: HTTPConnection, status_code: int, detail: str) -> None:
            if connection.scope.get("type") == "websocket":
                raise WebSocketException(code=4404, reason=detail)
            raise HTTPException(status_code=status_code, detail=detail)

        async def require_enabled(connection: HTTPConnection) -> None:
            if not self._pack_enabled(pack_id):
                await unavailable(
                    connection,
                    404,
                    f"Plugin pack is unavailable: {pack_id}",
                )
            if self._started and pack_id not in self._running_packs:
                await unavailable(
                    connection,
                    503,
                    (
                        self._startup_failures.get(pack_id)
                        or f"Plugin pack did not start: {pack_id}"
                    ),
                )

        return require_enabled

    def _app_mutation_snapshot(self) -> tuple[int, int, int]:
        return (
            len(getattr(self.app, "user_middleware", ())),
            len(getattr(self.app, "routes", ())),
            len(getattr(self.app, "exception_handlers", {})),
        )

    def _mount_pack_routes(self, child_router: APIRouter, *, live: bool) -> None:
        if self._parent_router is not None:
            _merge_child_router(self._parent_router, child_router)
        if not live:
            return
        app_router = getattr(self.app, "router", None)
        if app_router is None or not hasattr(app_router, "routes"):
            return
        parent_prefix = str(getattr(self._parent_router, "prefix", "") or "")
        if parent_prefix:
            self.app.include_router(child_router, prefix=parent_prefix)
        else:
            existing = set(id(r) for r in app_router.routes)
            for route in child_router.routes:
                if id(route) not in existing:
                    app_router.routes.append(route)
        if hasattr(self.app, "openapi_schema"):
            self.app.openapi_schema = None

    def _attach_single_pack(self, pack: PluginPack, *, live: bool = False) -> bool:
        try:
            validate_workbench_contributions(pack)
            if not pack.has_application_contributions:
                return False
            if not self._pack_enabled(pack.id):
                return False
            check_http = self._pack_http_check(pack.id)
            ws_guard = self._pack_guard(pack.id)
            router_cls, route_cls = _make_pack_router_class(pack.id, check_http, ws_guard)
            child_router_kwargs: dict[str, Any] = {"route_class": route_cls}
            if (
                _ROUTER_SUPPORTS_STRICT_CONTENT_TYPE
                and self._parent_router is not None
                and hasattr(self._parent_router, "strict_content_type")
            ):
                child_router_kwargs["strict_content_type"] = self._parent_router.strict_content_type
            child_router = router_cls(**child_router_kwargs)
            inherited_services = dict(self.services)
            services: dict[str, Any] = dict(inherited_services)
            frontend_modules: list[str] = []
            search_providers: dict[str, PluginSearchHandler] = {}
            startup_handlers: list[PluginLifecycleHandler] = []
            shutdown_handlers: list[PluginLifecycleHandler] = []
            frontend_methods: dict[str, PluginFrontendHandler] = {}
            context = PluginApplicationContext(
                app=self.app,
                router=child_router,
                bot=self.bot,
                db_path=self.db_path,
                data_directory=self.data_directory,
                plugin_directory=self.plugin_directory,
                services=services,
                frontend_modules=frontend_modules,
                search_providers=search_providers,
                startup_handlers=startup_handlers,
                shutdown_handlers=shutdown_handlers,
                frontend_methods=frontend_methods,
                registry=self.registry,
                topbar_island=PluginTopbarIslandHandle(pack.id),
                notifications=PluginNotificationHandle(pack.id),
            )
            app_before = self._app_mutation_snapshot()
            for setup in pack.application_setups:
                invoke_setup(setup, context)
            if self._app_mutation_snapshot() != app_before:
                self._pack_app_mutations.add(pack.id)
            service_collisions = {
                name for name, value in services.items()
                if name in inherited_services and value is not inherited_services[name]
            }
            search_collisions = set(search_providers) & set(self._search_providers)
            if service_collisions:
                raise ValueError("application service collision: " + ", ".join(sorted(service_collisions)))
            if search_collisions:
                raise ValueError("search provider collision: " + ", ".join(sorted(search_collisions)))
        except PLUGIN_BOUNDARY_ERRORS as exc:
            self._setup_failures[pack.id] = str(exc)
            logger.exception("Failed to attach Plugin application pack %s", pack.id)
            if not live and bool(pack.metadata.get("required")):
                raise RuntimeError(
                    f"Required Plugin application pack failed to attach: {pack.id}"
                ) from exc
            return False
        scope_check = self._pack_scope_check(pack.id)
        for route in child_router.routes:
            if getattr(route, "_cyrene_pack_guard", None) is check_http:
                continue
            if any(
                getattr(dep, "dependency", None) is ws_guard
                for dep in getattr(route, "dependencies", ())
            ):
                continue
            route_app = getattr(route, "app", None)
            if route_app is not None:
                route.app = _wrap_guarded_asgi(route_app, scope_check, pack_id=pack.id)
        self._mount_pack_routes(child_router, live=live)
        provided_services = {
            name: value for name, value in services.items() if name not in inherited_services
        }
        self.services.update(provided_services)
        self._service_owners.update({name: pack.id for name in provided_services})
        self._search_providers.update(search_providers)
        self._search_provider_owners.update({name: pack.id for name in search_providers})
        for module in frontend_modules:
            if module not in self._frontend_modules:
                self._frontend_modules.append(module)
                self._frontend_module_owners[module] = pack.id
        self._startup_handlers[pack.id] = list(startup_handlers)
        self._shutdown_handlers[pack.id] = list(shutdown_handlers)
        self._frontend_methods[pack.id] = dict(frontend_methods)
        self._setup_failures.pop(pack.id, None)
        self._restart_required_packs.discard(pack.id)
        source = self.registry.pack_source(pack.id)
        self._attached_packs[pack.id] = (pack, source, self._source_generation(source))
        return True

    def attach(self, parent_router: APIRouter) -> None:
        """Run each pack setup against an isolated router and commit atomically."""

        if self._attached:
            raise RuntimeError("Plugin application host is already attached")
        self._attached = True
        self._parent_router = parent_router
        for pack in self.registry.list_packs():
            self._attach_single_pack(pack, live=False)
        self._bump_state_revision()

    @staticmethod
    async def _call_lifecycle(handler: PluginLifecycleHandler) -> None:
        result = handler()
        if inspect.isawaitable(result):
            await result

    async def _start_pack(self, pack_id: str) -> None:
        if pack_id in self._running_packs:
            return
        self._startup_failures.pop(pack_id, None)
        handlers = tuple(self._startup_handlers.get(pack_id, ()))
        pack_started = time.perf_counter()
        current_stage = "prepare"
        stage_started = pack_started
        logger.info(
            "Plugin startup pack begin pack=%s handlers=%d",
            pack_id,
            len(handlers),
        )
        try:
            for index, handler in enumerate(handlers, start=1):
                handler_name = _lifecycle_handler_name(handler)
                current_stage = f"handler[{index}/{len(handlers)}] {handler_name}"
                stage_started = time.perf_counter()
                logger.info(
                    "Plugin startup handler begin pack=%s handler=%s index=%d/%d",
                    pack_id,
                    handler_name,
                    index,
                    len(handlers),
                )
                await self._call_lifecycle(handler)
                logger.info(
                    "Plugin startup handler complete pack=%s handler=%s "
                    "index=%d/%d elapsed_ms=%.1f",
                    pack_id,
                    handler_name,
                    index,
                    len(handlers),
                    (time.perf_counter() - stage_started) * 1000,
                )
        except PLUGIN_BOUNDARY_ERRORS as exc:
            self._startup_failures[pack_id] = str(exc)
            self._bump_state_revision()
            logger.exception(
                "Plugin startup pack failed pack=%s stage=%s "
                "stage_elapsed_ms=%.1f total_elapsed_ms=%.1f",
                pack_id,
                current_stage,
                (time.perf_counter() - stage_started) * 1000,
                (time.perf_counter() - pack_started) * 1000,
            )
            for handler in reversed(self._shutdown_handlers.get(pack_id, ())):
                try:
                    await self._call_lifecycle(handler)
                except PLUGIN_BOUNDARY_ERRORS:
                    logger.exception(
                        "Plugin application rollback failed for pack %s",
                        pack_id,
                    )
            return
        self._running_packs.add(pack_id)
        self._bump_state_revision()
        logger.info(
            "Plugin startup pack complete pack=%s handlers=%d elapsed_ms=%.1f",
            pack_id,
            len(handlers),
            (time.perf_counter() - pack_started) * 1000,
        )

    _SHUTDOWN_HANDLER_TIMEOUT_SECONDS = 10.0

    async def _stop_pack(self, pack_id: str, *, timeout_seconds: float | None = None) -> None:
        if pack_id not in self._running_packs:
            return
        # Make the pack non-operational before touching its services so clocks
        # cannot start or continue work while shutdown handlers are running.
        self._running_packs.discard(pack_id)
        get_topbar_island_registry().clear_pack(pack_id)
        self._bump_state_revision()
        from cyrene.plugins.background import reconcile_background_plugin_hosts

        await reconcile_background_plugin_hosts(self)
        get_topbar_island_registry().prune_unavailable(
            pack.id
            for pack in self.registry.list_packs()
            if self.pack_operational(pack.id)
        )
        handler_timeout = (
            self._SHUTDOWN_HANDLER_TIMEOUT_SECONDS
            if timeout_seconds is None
            else float(timeout_seconds)
        )
        try:
            for handler in reversed(self._shutdown_handlers.get(pack_id, ())):
                try:
                    if handler_timeout > 0:
                        async with asyncio.timeout(handler_timeout):
                            await self._call_lifecycle(handler)
                    else:
                        await self._call_lifecycle(handler)
                except TimeoutError:
                    self._pack_dirty_shutdown.add(pack_id)
                    logger.error(
                        "Plugin application shutdown timed out for pack %s after %.1fs; continuing",
                        pack_id,
                        handler_timeout,
                    )
                except PLUGIN_BOUNDARY_ERRORS:
                    self._pack_dirty_shutdown.add(pack_id)
                    logger.exception(
                        "Plugin application shutdown failed for pack %s",
                        pack_id,
                    )
        finally:
            self._running_packs.discard(pack_id)

    async def reconcile_activation(self) -> None:
        """Apply pack switches to process lifecycle contributions immediately."""

        before_revision = self._state_revision
        before_restart = len(self._restart_required_packs)
        hot_attached = False
        for pack in self.registry.list_packs():
            if (
                pack.has_application_contributions
                and pack.id not in self._attached_packs
                and self._pack_enabled(pack.id)
            ):
                if self._can_hot_reload_pack(pack.id, pack):
                    if self._attach_single_pack(pack, live=True):
                        hot_attached = True
                else:
                    self._restart_required_packs.add(pack.id)
        if hot_attached or len(self._restart_required_packs) != before_restart:
            self._bump_state_revision()

        if self._started:
            for pack_id in list(reversed(self._attached_packs)):
                if not self._pack_enabled(pack_id):
                    await self._stop_pack(pack_id)
            to_start = [
                pack_id
                for pack_id in self._attached_packs
                if (
                    self._pack_enabled(pack_id)
                    and pack_id not in self._running_packs
                    and not self.pack_restart_required(pack_id)
                )
            ]
            if len(to_start) == 1:
                await self._start_pack(to_start[0])
            elif to_start:
                await asyncio.gather(*(self._start_pack(pack_id) for pack_id in to_start))
        from cyrene.plugins.background import reconcile_background_plugin_hosts

        await reconcile_background_plugin_hosts(self)
        get_topbar_island_registry().prune_unavailable(
            pack.id
            for pack in self.registry.list_packs()
            if self.pack_operational(pack.id)
        )
        if self._started and self._state_revision != before_revision:
            _publish_plugin_registry_changed(self._state_revision)

    async def startup(self) -> None:
        if self._started:
            return
        started = time.perf_counter()
        logger.info(
            "Plugin startup host begin attached_packs=%d enabled_packs=%d",
            len(self._attached_packs),
            sum(1 for pack_id in self._attached_packs if self._pack_enabled(pack_id)),
        )
        self._started = True
        self._bump_state_revision()
        try:
            await self.reconcile_activation()
            await verify_restarted_updates(self, self._updates_to_verify)
            self._updates_to_verify = ()
        except BaseException:
            logger.exception(
                "Plugin startup host failed running_packs=%d "
                "startup_failures=%d elapsed_ms=%.1f",
                len(self._running_packs),
                len(self._startup_failures),
                (time.perf_counter() - started) * 1000,
            )
            raise
        finally:
            self._update_boot.close()
        logger.info(
            "Plugin startup host complete running_packs=%d "
            "startup_failures=%d elapsed_ms=%.1f",
            len(self._running_packs),
            len(self._startup_failures),
            (time.perf_counter() - started) * 1000,
        )

    async def shutdown(self, *, timeout_seconds: float | None = None) -> None:
        if not self._started:
            return
        for pack_id in reversed(self._attached_packs):
            await self._stop_pack(pack_id, timeout_seconds=timeout_seconds)
        await get_notification_hub().cancel_deferred(self)
        self._started = False
        self._bump_state_revision()
        from cyrene.plugins.background import reconcile_background_plugin_hosts

        await reconcile_background_plugin_hosts(self)
        get_topbar_island_registry().prune_unavailable(
            pack.id
            for pack in self.registry.list_packs()
            if self.pack_operational(pack.id)
        )

    def service(self, name: str) -> Any | None:
        normalized = str(name or "").strip()
        owner = self._service_owners.get(normalized)
        if owner is not None and not self._pack_available(owner):
            return None
        return self.services.get(normalized)


_ACTIVE_LOCK = threading.RLock()


def set_application_plugin_scope(
    host: PluginApplicationHost | None,
) -> None:
    with _ACTIVE_LOCK:
        _set_core_application_plugin_scope(host)
        set_active_plugin_activation_state(host.registry.activation if host is not None else None)
        set_active_plugin_customization_state(
            host.registry.customizations if host is not None else None
        )


def application_plugin_scope() -> PluginApplicationHost | None:
    scope = _core_application_plugin_scope()
    return scope if isinstance(scope, PluginApplicationHost) else None


def application_plugin_service(name: str) -> Any | None:
    return _core_application_plugin_service(name)


def resolve_plugin_registry(
    plugin_directory: str | Path,
) -> tuple[PluginRegistry, bool]:
    """Return the authoritative Registry and whether a session must load it.

    The application host owns the editable Plugin directory for the lifetime
    of the process. Agent sessions using that same directory share its loaded
    contribution definitions and keep only their Hooks/services session-local.
    Standalone embedders and alternate directories retain the isolated loader.
    """

    root = Path(plugin_directory).expanduser().resolve()
    host = application_plugin_scope()
    if host is not None and host.plugin_directory == root:
        return host.registry, False
    seed_builtin_plugin_directory(root)
    registry = PluginRegistry()
    ensure_model_router(registry)
    return registry, True


__all__ = [
    "PluginApplicationHost",
    "application_plugin_scope",
    "application_plugin_service",
    "resolve_plugin_registry",
    "set_application_plugin_scope",
]
