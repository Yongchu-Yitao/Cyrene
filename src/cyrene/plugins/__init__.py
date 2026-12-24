"""Cyrene application Plugin hosts, SDK helpers, and built-in packages."""

from .application import (
    PluginApplicationHost,
    application_plugin_scope,
    application_plugin_service,
    resolve_plugin_registry,
    set_application_plugin_scope,
)
from .context import (
    PluginApplicationContext,
    PluginFrontendHandler,
    PluginLifecycleHandler,
    PluginSearchHandler,
)
from .contributions import (
    WORKBENCH_SLASH_COMMAND,
    WORKBENCH_SURFACE,
    WORKSPACE_ACTION,
    WORKSPACE_FILE_TYPE,
    WORKSPACE_PROJECT_TYPE,
    WorkbenchSurfaceContribution,
    WorkbenchSurfaceRenderer,
    WorkbenchSlashCommandContribution,
    WorkspaceActionContribution,
    WorkspaceFileTypeContribution,
    WorkspaceProjectDetector,
    WorkspaceProjectTypeContribution,
    frontend_views,
    project_tools,
    validate_workbench_contributions,
)
from .topbar_islands import (
    PluginTopbarIslandHandle,
    TopbarIslandRegistry,
    get_topbar_island_registry,
)
from .model_gateway import PluginModelGateway, ensure_model_router
from .model_router import MODEL_ROUTER_PLUGIN

__all__ = [
    "PluginApplicationHost",
    "PluginApplicationContext",
    "PluginFrontendHandler",
    "PluginLifecycleHandler",
    "PluginSearchHandler",
    "PluginModelGateway",
    "MODEL_ROUTER_PLUGIN",
    "WORKBENCH_SURFACE",
    "WORKSPACE_ACTION",
    "WORKSPACE_FILE_TYPE",
    "WORKSPACE_PROJECT_TYPE",
    "WorkbenchSurfaceContribution",
    "WorkbenchSurfaceRenderer",
    "WorkbenchSlashCommandContribution",
    "WORKBENCH_SLASH_COMMAND",
    "WorkspaceActionContribution",
    "WorkspaceFileTypeContribution",
    "WorkspaceProjectDetector",
    "WorkspaceProjectTypeContribution",
    "application_plugin_scope",
    "application_plugin_service",
    "resolve_plugin_registry",
    "set_application_plugin_scope",
    "ensure_model_router",
    "frontend_views",
    "project_tools",
    "PluginTopbarIslandHandle",
    "TopbarIslandRegistry",
    "get_topbar_island_registry",
    "validate_workbench_contributions",
]
