"""Validation and accessors for Workbench-specific plugin contributions."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeAlias

from cyrene.core.plugin import ExtensionPoint, PluginPack, PluginScope

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_SURFACE_ACTIVITIES = frozenset({
    "read", "write", "scan", "execute", "plan", "goal", "build", "run", "test", "preview",
})
_RESOURCE_KINDS = frozenset({
    "file", "directory", "plan", "goal", "execution", "endpoint", "artifact",
})
_ACTION_KINDS = frozenset({"build", "run", "test", "preview"})
_ACTION_OUTPUTS = frozenset({"diagnostics", "artifact", "endpoint", "terminal"})
_PLUGIN_IFRAME_PERMISSIONS = frozenset({
    "autoplay", "camera", "display-capture", "microphone",
})
_PLUGIN_HOST_CAPABILITIES = frozenset({
    "clipboard_text",
    "theme_tokens",
    "ui_feedback",
    "notifications",
    "navigation",
    "context_read",
    "composer_draft",
    "events_subscribe",
    "audio",
})
_CLIENT_ACTION_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$")
_EXTENSION_DEPENDENCY = re.compile(
    r"^(?:toolchain|cli):[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"
)

WorkspaceProjectDetector: TypeAlias = Callable[
    [Path, str],
    Sequence[Mapping[str, Any]] | Awaitable[Sequence[Mapping[str, Any]]],
]


def _identifier(value: Any, label: str) -> str:
    normalized = str(value or "").strip()
    if not _IDENTIFIER.fullmatch(normalized):
        raise ValueError(f"invalid {label}: {normalized!r}")
    return normalized


def _i18n(value: Any, label: str) -> Mapping[str, Mapping[str, Any]]:
    if not isinstance(value, Mapping) or any(
        not isinstance(item, Mapping) for item in value.values()
    ):
        raise TypeError(f"{label} i18n must map locales to objects")
    return {
        str(locale): dict(fields)
        for locale, fields in value.items()
    }


def _enum_tuple(value: Any, allowed: frozenset[str], label: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise TypeError(f"{label} must be an array")
    normalized = tuple(dict.fromkeys(str(item or "").strip() for item in value))
    invalid = tuple(item for item in normalized if item not in allowed)
    if invalid:
        raise ValueError(f"{label} contains unsupported values: {', '.join(invalid)}")
    return normalized


def _extensions(value: Any, label: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise TypeError(f"{label} must be an array")
    normalized = tuple(
        dict.fromkeys(str(item or "").strip().lower() for item in value)
    )
    if any(
        not item.startswith(".")
        or len(item) > 32
        or not re.fullmatch(r"\.[a-z0-9][a-z0-9+_.-]*", item)
        for item in normalized
    ):
        raise ValueError(f"{label} must contain lowercase file extensions")
    return normalized


@dataclass(frozen=True, slots=True)
class WorkbenchSurfaceRenderer:
    kind: Literal["native", "plugin_view"]
    id: str

    def __post_init__(self) -> None:
        if self.kind not in {"native", "plugin_view"}:
            raise ValueError("Workbench surface renderer kind must be native or plugin_view")
        object.__setattr__(self, "id", _identifier(self.id, "Workbench surface renderer id"))


@dataclass(frozen=True, slots=True)
class WorkbenchSurfaceContribution:
    id: str
    renderer: WorkbenchSurfaceRenderer
    title: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    accepted_activities: tuple[str, ...] = ()
    resource_kinds: tuple[str, ...] = ()
    priority: Literal["background", "normal", "urgent"] = "normal"
    lifetime: Literal["while-active", "run", "sticky"] = "while-active"
    preferred_side: Literal["left", "right", "either"] = "either"

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _identifier(self.id, "Workbench surface id"))
        if not isinstance(self.renderer, WorkbenchSurfaceRenderer):
            raise TypeError("Workbench surface renderer must be WorkbenchSurfaceRenderer")
        object.__setattr__(self, "title", str(self.title or "").strip())
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workbench surface"))
        object.__setattr__(self, "accepted_activities", _enum_tuple(
            self.accepted_activities, _SURFACE_ACTIVITIES, "Workbench surface accepted_activities"
        ))
        object.__setattr__(self, "resource_kinds", _enum_tuple(
            self.resource_kinds, _RESOURCE_KINDS, "Workbench surface resource_kinds"
        ))
        if self.priority not in {"background", "normal", "urgent"}:
            raise ValueError("Workbench surface priority is invalid")
        if self.lifetime not in {"while-active", "run", "sticky"}:
            raise ValueError("Workbench surface lifetime is invalid")
        if self.preferred_side not in {"left", "right", "either"}:
            raise ValueError("Workbench surface preferred_side is invalid")


@dataclass(frozen=True, slots=True)
class WorkspaceFileTypeContribution:
    id: str
    extensions: tuple[str, ...]
    mime_types: tuple[str, ...] = ()
    language_id: str = ""
    editable: bool = False
    default_surface: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _identifier(self.id, "Workspace file type id"))
        object.__setattr__(self, "extensions", _extensions(
            self.extensions, "Workspace file type extensions"
        ))
        if not self.extensions:
            raise ValueError("Workspace file type must declare at least one extension")
        if not isinstance(self.mime_types, (list, tuple)):
            raise TypeError("Workspace file type mime_types must be an array")
        object.__setattr__(self, "mime_types", tuple(dict.fromkeys(
            str(item or "").strip().lower() for item in self.mime_types if str(item or "").strip()
        )))
        object.__setattr__(self, "language_id", str(self.language_id or "").strip())
        if not isinstance(self.editable, bool):
            raise TypeError("Workspace file type editable must be a boolean")
        object.__setattr__(self, "default_surface", str(self.default_surface or "").strip())


@dataclass(frozen=True, slots=True)
class WorkspaceActionContribution:
    id: str
    kind: Literal["build", "run", "test", "preview"]
    method: str
    title: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    file_type_ids: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()
    marker_files: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    default_surface: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _identifier(self.id, "Workspace action id"))
        if self.kind not in _ACTION_KINDS:
            raise ValueError("Workspace action kind must be build, run, test, or preview")
        object.__setattr__(self, "method", _identifier(self.method, "Workspace action method"))
        object.__setattr__(self, "title", str(self.title or "").strip())
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workspace action"))
        if not isinstance(self.file_type_ids, (list, tuple)):
            raise TypeError("Workspace action file_type_ids must be an array")
        object.__setattr__(self, "file_type_ids", tuple(
            dict.fromkeys(str(item or "").strip() for item in self.file_type_ids if str(item or "").strip())
        ))
        object.__setattr__(self, "extensions", _extensions(
            self.extensions, "Workspace action extensions"
        ))
        if not isinstance(self.marker_files, (list, tuple)):
            raise TypeError("Workspace action marker_files must be an array")
        markers = tuple(dict.fromkeys(str(item or "").strip() for item in self.marker_files))
        if any(
            not item
            or Path(item).is_absolute()
            or ".." in Path(item.replace("\\", "/")).parts
            for item in markers
        ):
            raise ValueError("Workspace action marker_files must stay inside the workspace")
        object.__setattr__(self, "marker_files", markers)
        object.__setattr__(self, "outputs", _enum_tuple(
            self.outputs, _ACTION_OUTPUTS, "Workspace action outputs"
        ))
        object.__setattr__(self, "default_surface", str(self.default_surface or "").strip())


@dataclass(frozen=True, slots=True)
class WorkspaceProjectTypeContribution:
    """Plugin-owned project detection and workspace-action contribution."""

    id: str
    title: str
    detect: WorkspaceProjectDetector
    marker_files: tuple[str, ...] = ()
    runtime_extensions: tuple[str, ...] = ()
    priority: int = 100

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _identifier(self.id, "Workspace project type id"))
        object.__setattr__(self, "title", str(self.title or self.id).strip())
        if not callable(self.detect):
            raise TypeError("Workspace project type detect must be callable")
        if not isinstance(self.marker_files, (list, tuple)):
            raise TypeError("Workspace project type marker_files must be an array")
        markers = tuple(dict.fromkeys(str(item or "").strip() for item in self.marker_files))
        if any(
            not item
            or Path(item).is_absolute()
            or ".." in Path(item.replace("\\", "/")).parts
            for item in markers
        ):
            raise ValueError("Workspace project type marker_files must stay inside the workspace")
        object.__setattr__(self, "marker_files", markers)
        if not isinstance(self.runtime_extensions, (list, tuple)):
            raise TypeError("Workspace project type runtime_extensions must be an array")
        dependencies = tuple(dict.fromkeys(
            str(item or "").strip().lower() for item in self.runtime_extensions
        ))
        if any(not _EXTENSION_DEPENDENCY.fullmatch(item) for item in dependencies):
            raise ValueError(
                "Workspace project type runtime_extensions must use kind:extension-id"
            )
        object.__setattr__(self, "runtime_extensions", dependencies)
        if isinstance(self.priority, bool) or not isinstance(self.priority, int):
            raise TypeError("Workspace project type priority must be an integer")
        if self.priority < 0 or self.priority > 1000:
            raise ValueError("Workspace project type priority must be between 0 and 1000")


@dataclass(frozen=True, slots=True)
class WorkbenchSlashCommandContribution:
    """One plugin-owned command shown directly in the conversation composer."""

    id: str
    title: str
    description: str = ""
    system_prompt: str = ""
    workflow_service: str = ""
    workflow_action: str = ""
    execution: Literal["turn", "client"] = "turn"
    client_action: str = ""
    i18n: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _identifier(self.id, "Workbench slash command id"))
        object.__setattr__(self, "title", str(self.title or self.id).strip())
        object.__setattr__(self, "description", str(self.description or "").strip())
        object.__setattr__(self, "system_prompt", str(self.system_prompt or "").strip())
        object.__setattr__(self, "workflow_service", str(self.workflow_service or "").strip())
        object.__setattr__(self, "workflow_action", str(self.workflow_action or "").strip())
        object.__setattr__(self, "client_action", str(self.client_action or "").strip())
        object.__setattr__(self, "i18n", _i18n(self.i18n, "Workbench slash command"))
        if self.execution not in {"turn", "client"}:
            raise ValueError("Workbench slash command execution must be turn or client")
        if bool(self.workflow_service) != bool(self.workflow_action):
            raise ValueError(
                "Workbench slash command workflow_service and workflow_action must be declared together"
            )
        if self.execution == "client":
            action = str(self.client_action or "").strip()
            if not _CLIENT_ACTION_IDENTIFIER.fullmatch(action):
                raise ValueError(f"invalid Workbench slash command client_action: {action!r}")
            object.__setattr__(self, "client_action", action)
            if self.workflow_service or self.workflow_action or self.system_prompt:
                raise ValueError(
                    "Client Workbench slash command cannot declare workflow_service, workflow_action, or system_prompt"
                )
        elif self.client_action:
            raise ValueError("Turn Workbench slash command cannot declare client_action")


WORKBENCH_SURFACE = ExtensionPoint[WorkbenchSurfaceContribution](
    "cyrene.workbench.surface",
    PluginScope.APPLICATION,
    lambda value: isinstance(value, WorkbenchSurfaceContribution),
)
WORKSPACE_FILE_TYPE = ExtensionPoint[WorkspaceFileTypeContribution](
    "cyrene.workspace.file_type",
    PluginScope.APPLICATION,
    lambda value: isinstance(value, WorkspaceFileTypeContribution),
)
WORKSPACE_ACTION = ExtensionPoint[WorkspaceActionContribution](
    "cyrene.workspace.action",
    PluginScope.APPLICATION,
    lambda value: isinstance(value, WorkspaceActionContribution),
)
WORKSPACE_PROJECT_TYPE = ExtensionPoint[WorkspaceProjectTypeContribution](
    "cyrene.workspace.project_type",
    PluginScope.APPLICATION,
    lambda value: isinstance(value, WorkspaceProjectTypeContribution),
)
WORKBENCH_SLASH_COMMAND = ExtensionPoint[WorkbenchSlashCommandContribution](
    "cyrene.workbench.slash_command",
    PluginScope.APPLICATION,
    lambda value: isinstance(value, WorkbenchSlashCommandContribution),
)


def frontend_views(pack: PluginPack) -> tuple[Mapping[str, Any], ...]:
    return tuple(pack.metadata.get("frontend_views", ()))


def project_tools(pack: PluginPack) -> tuple[Mapping[str, Any], ...]:
    return tuple(pack.metadata.get("project_tools", ()))


def topbar_islands(pack: PluginPack) -> tuple[Mapping[str, Any], ...]:
    return tuple(pack.metadata.get("topbar_islands", ()))


def workbench_surfaces(pack: PluginPack) -> tuple[WorkbenchSurfaceContribution, ...]:
    return pack.extensions.values(WORKBENCH_SURFACE)


def workspace_file_types(pack: PluginPack) -> tuple[WorkspaceFileTypeContribution, ...]:
    return pack.extensions.values(WORKSPACE_FILE_TYPE)


def workspace_actions(pack: PluginPack) -> tuple[WorkspaceActionContribution, ...]:
    return pack.extensions.values(WORKSPACE_ACTION)


def workspace_project_types(
    pack: PluginPack,
) -> tuple[WorkspaceProjectTypeContribution, ...]:
    return pack.extensions.values(WORKSPACE_PROJECT_TYPE)


def workbench_slash_commands(
    pack: PluginPack,
) -> tuple[WorkbenchSlashCommandContribution, ...]:
    return pack.extensions.values(WORKBENCH_SLASH_COMMAND)


def _canonical_id(pack: PluginPack, local_id: str) -> str:
    return f"{pack.id}/{local_id}"


def serialize_workbench_surface(
    pack: PluginPack,
    value: WorkbenchSurfaceContribution,
) -> dict[str, Any]:
    return {
        "id": _canonical_id(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "title": value.title,
        "i18n": dict(value.i18n),
        "renderer": {"kind": value.renderer.kind, "id": value.renderer.id},
        "accepted_activities": list(value.accepted_activities),
        "resource_kinds": list(value.resource_kinds),
        "priority": value.priority,
        "lifetime": value.lifetime,
        "preferred_side": value.preferred_side,
    }


def serialize_workspace_file_type(
    pack: PluginPack,
    value: WorkspaceFileTypeContribution,
) -> dict[str, Any]:
    return {
        "id": _canonical_id(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "extensions": list(value.extensions),
        "mime_types": list(value.mime_types),
        "language_id": value.language_id,
        "editable": value.editable,
        "default_surface": value.default_surface,
    }


def serialize_workspace_action(
    pack: PluginPack,
    value: WorkspaceActionContribution,
) -> dict[str, Any]:
    return {
        "id": _canonical_id(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "kind": value.kind,
        "method": value.method,
        "title": value.title,
        "i18n": dict(value.i18n),
        "applies_to": {
            "file_type_ids": list(value.file_type_ids),
            "extensions": list(value.extensions),
            "marker_files": list(value.marker_files),
        },
        "outputs": list(value.outputs),
        "default_surface": value.default_surface,
    }


def serialize_workspace_project_type(
    pack: PluginPack,
    value: WorkspaceProjectTypeContribution,
) -> dict[str, Any]:
    return {
        "id": _canonical_id(pack, value.id),
        "local_id": value.id,
        "pack_id": pack.id,
        "title": value.title,
        "marker_files": list(value.marker_files),
        "runtime_extensions": list(value.runtime_extensions),
        "priority": value.priority,
    }


def serialize_workbench_slash_command(
    pack: PluginPack,
    value: WorkbenchSlashCommandContribution,
) -> dict[str, Any]:
    if value.execution == "client":
        return {
            "id": value.id,
            "pack_id": pack.id,
            "label": value.title,
            "description": value.description,
            "group": "workflow",
            "source": "plugin_client",
            "execution": "client",
            "client_action": value.client_action,
            "system_prompt": "",
            "activation": None,
            "workflow": None,
            "i18n": dict(value.i18n),
        }
    return {
        "id": value.id,
        "pack_id": pack.id,
        "label": value.title,
        "description": value.description,
        "group": "workflow",
        "source": "plugin_workflow",
        "execution": "turn",
        "system_prompt": value.system_prompt,
        # A first-class workflow command owns the entry into its pack.  Activating
        # the pack here keeps the workflow state transition and its model-facing
        # tools in the same turn instead of exposing a second ``plugin:<pack>``
        # command that skips workflow initialization.
        "activation": {
            "kind": "pluginPacks",
            "id": pack.id,
        },
        "workflow": {
            "service": value.workflow_service,
            "action": value.workflow_action,
        } if value.workflow_service else None,
        "i18n": dict(value.i18n),
    }


def _validate_frontend_views(views: Any) -> set[str]:
    if not isinstance(views, (list, tuple)):
        raise TypeError("Plugin pack metadata.frontend_views must be an array")
    view_ids: set[str] = set()
    for raw in views:
        if not isinstance(raw, Mapping):
            raise TypeError("Plugin frontend view must be an object")
        view_id = str(raw.get("id") or "").strip()
        if not _IDENTIFIER.fullmatch(view_id):
            raise ValueError(f"invalid Plugin frontend view id: {view_id!r}")
        if view_id in view_ids:
            raise ValueError(f"duplicate Plugin frontend view id: {view_id}")
        view_ids.add(view_id)
        entry = str(raw.get("entry") or "").strip().replace("\\", "/")
        entry_path = Path(entry)
        if not entry or entry_path.is_absolute() or ".." in entry_path.parts:
            raise ValueError(
                f"Plugin frontend view entry must stay inside the pack: {entry!r}"
            )
        item_i18n = raw.get("i18n", {})
        if not isinstance(item_i18n, Mapping) or any(
            not isinstance(value, Mapping) for value in item_i18n.values()
        ):
            raise TypeError("Plugin frontend view i18n must map locales to objects")
        if "iframe_permissions" in raw:
            _enum_tuple(
                raw.get("iframe_permissions"),
                _PLUGIN_IFRAME_PERMISSIONS,
                "Plugin frontend view iframe_permissions",
            )
        if "host_capabilities" in raw:
            _enum_tuple(
                raw.get("host_capabilities"),
                _PLUGIN_HOST_CAPABILITIES,
                "Plugin frontend view host_capabilities",
            )
        if "network_origins" in raw:
            from .ui_contributions import validate_network_origin

            origins = raw.get("network_origins")
            if not isinstance(origins, (list, tuple)):
                raise TypeError("Plugin frontend view network_origins must be an array")
            for origin in origins:
                validate_network_origin(origin)
    return view_ids


def _validate_project_tools(tools: Any, view_ids: set[str]) -> None:
    if not isinstance(tools, (list, tuple)):
        raise TypeError("Plugin pack metadata.project_tools must be an array")
    tool_ids: set[str] = set()
    for raw in tools:
        if not isinstance(raw, Mapping):
            raise TypeError("Plugin project tool must be an object")
        tool_id = str(raw.get("id") or "").strip()
        if not _IDENTIFIER.fullmatch(tool_id):
            raise ValueError(f"invalid Plugin project tool id: {tool_id!r}")
        if tool_id in tool_ids:
            raise ValueError(f"duplicate Plugin project tool id: {tool_id}")
        tool_ids.add(tool_id)
        view_id = str(raw.get("view") or "").strip()
        if view_id not in view_ids:
            raise ValueError(
                f"Plugin project tool {tool_id} references missing view: {view_id}"
            )
        pane_owner_scope = str(raw.get("pane_owner_scope") or "chat").strip()
        if pane_owner_scope not in {"chat", "project"}:
            raise ValueError(
                "Plugin project tool pane_owner_scope must be chat or project"
            )
        _validate_icon_asset(raw.get("icon_asset"), f"Plugin project tool {tool_id}")
        item_i18n = raw.get("i18n", {})
        if not isinstance(item_i18n, Mapping) or any(
            not isinstance(value, Mapping) for value in item_i18n.values()
        ):
            raise TypeError("Plugin project tool i18n must map locales to objects")
        menu = raw.get("pane_menu", ())
        if not isinstance(menu, (list, tuple)):
            raise TypeError("Plugin project tool pane_menu must be an array")
        menu_ids: set[str] = set()
        for contribution in menu:
            if not isinstance(contribution, Mapping):
                raise TypeError("Plugin Pane menu contribution must be an object")
            contribution_id = str(contribution.get("id") or "").strip()
            if not _IDENTIFIER.fullmatch(contribution_id):
                raise ValueError(
                    f"invalid Plugin Pane menu contribution id: {contribution_id!r}"
                )
            if contribution_id in menu_ids:
                raise ValueError(
                    f"duplicate Plugin Pane menu contribution id: {contribution_id}"
                )
            menu_ids.add(contribution_id)
            method = str(contribution.get("method") or "").strip()
            frontend_action = str(contribution.get("frontend_action") or "").strip()
            kind = str(contribution.get("kind") or "").strip()
            if method and not _IDENTIFIER.fullmatch(method):
                raise ValueError(f"invalid Plugin Pane menu method: {method!r}")
            if frontend_action and not _IDENTIFIER.fullmatch(frontend_action):
                raise ValueError(
                    f"invalid Plugin Pane menu frontend action: {frontend_action!r}"
                )
            if not method and not frontend_action and kind != "information":
                raise ValueError(
                    "Plugin Pane menu contribution requires a method or frontend_action"
                )
            if not isinstance(contribution.get("requires_session", False), bool):
                raise TypeError(
                    "Plugin Pane menu requires_session must be a boolean"
                )
            context_arguments = contribution.get("context_arguments", {})
            if not isinstance(context_arguments, Mapping):
                raise TypeError(
                    "Plugin Pane menu context_arguments must be an object"
                )
            if any(
                not _IDENTIFIER.fullmatch(str(argument_key or "").strip())
                or not _IDENTIFIER.fullmatch(str(state_key or "").strip())
                for argument_key, state_key in context_arguments.items()
            ):
                raise ValueError(
                    "Plugin Pane menu context_arguments must map argument identifiers "
                    "to state identifiers"
                )


_ICON_ASSET_EXTENSIONS = frozenset({
    ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico",
})
_TOPBAR_ISLAND_WIDTHS = frozenset({"dot", "full"})
_TOPBAR_ISLAND_FALLBACKS = frozenset({"dot", "menu"})
_TOPBAR_ISLAND_MODES = frozenset({"ephemeral", "ambient", "transient", "persistent"})
_TOPBAR_ISLAND_ACCENTS = frozenset({"accent", "green", "amber", "blue", "red", "neutral"})
_TOPBAR_ISLAND_POPOVER_MODES = frozenset({"none", "native", "view"})


def _validate_icon_asset(value: Any, label: str) -> None:
    if value is None or value == "":
        return
    if not isinstance(value, str):
        raise TypeError(f"{label} icon_asset must be a string")
    normalized = value.strip().replace("\\", "/")
    if not normalized:
        return
    rel = Path(normalized)
    if rel.is_absolute() or ".." in rel.parts or any(part.startswith(".") for part in rel.parts):
        raise ValueError(f"{label} icon_asset must be a relative asset path inside the pack")
    if rel.suffix.lower() not in _ICON_ASSET_EXTENSIONS:
        raise ValueError(
            f"{label} icon_asset must be an image file ({', '.join(sorted(_ICON_ASSET_EXTENSIONS))})"
        )


def _validate_show_icon(value: Any, label: str) -> None:
    if value is None or isinstance(value, bool):
        return
    if not isinstance(value, Mapping):
        raise TypeError(f"{label} show_icon must be a boolean or an object with dot/full booleans")
    for key, flag in value.items():
        if str(key) not in _TOPBAR_ISLAND_WIDTHS:
            raise ValueError(f"{label} show_icon only supports 'dot' and 'full' keys")
        if not isinstance(flag, bool):
            raise TypeError(f"{label} show_icon.{key} must be a boolean")


def _validate_topbar_island_actions(actions: Any) -> None:
    if not isinstance(actions, (list, tuple)):
        raise TypeError("Plugin topbar island actions must be an array")
    seen: set[str] = set()
    for raw in actions:
        if not isinstance(raw, Mapping):
            raise TypeError("Plugin topbar island action must be an object")
        action_id = str(raw.get("id") or "").strip()
        if not _IDENTIFIER.fullmatch(action_id):
            raise ValueError(f"invalid Plugin topbar island action id: {action_id!r}")
        if action_id in seen:
            raise ValueError(f"duplicate Plugin topbar island action id: {action_id}")
        seen.add(action_id)
        method = str(raw.get("method") or "").strip()
        frontend_action = str(raw.get("frontend_action") or "").strip()
        if method and not _IDENTIFIER.fullmatch(method):
            raise ValueError(f"invalid Plugin topbar island action method: {method!r}")
        if frontend_action and not _IDENTIFIER.fullmatch(frontend_action):
            raise ValueError(f"invalid Plugin topbar island frontend_action: {frontend_action!r}")
        if not method and not frontend_action:
            raise ValueError(f"Plugin topbar island action {action_id} requires method or frontend_action")


def _validate_topbar_islands(islands: Any, view_ids: set[str]) -> None:
    if not isinstance(islands, (list, tuple)):
        raise TypeError("Plugin pack metadata.topbar_islands must be an array")
    seen: set[str] = set()
    for raw in islands:
        if not isinstance(raw, Mapping):
            raise TypeError("Plugin topbar island must be an object")
        island_id = str(raw.get("id") or "").strip()
        if not _IDENTIFIER.fullmatch(island_id):
            raise ValueError(f"invalid Plugin topbar island id: {island_id!r}")
        if island_id in seen:
            raise ValueError(f"duplicate Plugin topbar island id: {island_id}")
        seen.add(island_id)
        width = str(raw.get("width") or "dot").strip()
        if width not in _TOPBAR_ISLAND_WIDTHS:
            raise ValueError(f"Plugin topbar island {island_id} width must be dot or full")
        fallback = str(raw.get("compact_fallback") or "dot").strip()
        if fallback not in _TOPBAR_ISLAND_FALLBACKS:
            raise ValueError(f"Plugin topbar island {island_id} compact_fallback must be dot or menu")
        mode = str(raw.get("mode") or "ephemeral").strip()
        if mode not in _TOPBAR_ISLAND_MODES:
            raise ValueError(f"Plugin topbar island {island_id} mode must be ephemeral, ambient, transient, or persistent")
        accent = str(raw.get("accent") or "accent").strip()
        if accent not in _TOPBAR_ISLAND_ACCENTS:
            raise ValueError(f"Plugin topbar island {island_id} accent is invalid: {accent!r}")
        priority = raw.get("priority", 50)
        if isinstance(priority, bool) or not isinstance(priority, int) or not (0 <= priority <= 100):
            raise ValueError(f"Plugin topbar island {island_id} priority must be an integer 0..100")
        popover = raw.get("popover")
        if popover is not None:
            if not isinstance(popover, Mapping):
                raise TypeError(f"Plugin topbar island {island_id} popover must be an object")
            pop_mode = str(popover.get("mode") or "native").strip()
            if pop_mode not in _TOPBAR_ISLAND_POPOVER_MODES:
                raise ValueError(f"Plugin topbar island {island_id} popover.mode is invalid: {pop_mode!r}")
            pop_view = str(popover.get("view") or "").strip()
            if pop_mode == "view" and pop_view not in view_ids:
                raise ValueError(f"Plugin topbar island {island_id} references missing view: {pop_view}")
            if pop_view and pop_view not in view_ids:
                raise ValueError(f"Plugin topbar island {island_id} references missing view: {pop_view}")
        item_i18n = raw.get("i18n", {})
        if not isinstance(item_i18n, Mapping) or any(not isinstance(v, Mapping) for v in item_i18n.values()):
            raise TypeError("Plugin topbar island i18n must map locales to objects")
        if "actions" in raw:
            _validate_topbar_island_actions(raw.get("actions"))
        _validate_icon_asset(raw.get("icon_asset"), f"Plugin topbar island {island_id}")
        _validate_show_icon(raw.get("show_icon"), f"Plugin topbar island {island_id}")
        if raw.get("dot_label") is not None and not isinstance(raw.get("dot_label"), str):
            raise TypeError(f"Plugin topbar island {island_id} dot_label must be a string")


def _require_unique_ids(values: Any, *, kind: str, pack_id: str) -> None:
    ids = [item.id for item in values]
    if len(ids) != len(set(ids)):
        raise ValueError(f"Plugin pack contains duplicate {kind} ids: {pack_id}")


def validate_workbench_contributions(pack: PluginPack) -> None:
    """Validate metadata interpreted by the Workbench application adapter."""

    view_ids = _validate_frontend_views(pack.metadata.get("frontend_views", ()))
    _validate_project_tools(pack.metadata.get("project_tools", ()), view_ids)
    _validate_topbar_islands(pack.metadata.get("topbar_islands", ()), view_ids)
    surface_values = workbench_surfaces(pack)
    _require_unique_ids(surface_values, kind="Workbench surface", pack_id=pack.id)
    for surface in surface_values:
        if surface.renderer.kind == "plugin_view" and surface.renderer.id not in view_ids:
            raise ValueError(
                f"Workbench surface {surface.id} references missing view: {surface.renderer.id}"
            )
    _require_unique_ids(workspace_file_types(pack), kind="Workspace file type", pack_id=pack.id)
    _require_unique_ids(workspace_actions(pack), kind="Workspace action", pack_id=pack.id)
    _require_unique_ids(workspace_project_types(pack), kind="Workspace project type", pack_id=pack.id)
    _require_unique_ids(workbench_slash_commands(pack), kind="Workbench command", pack_id=pack.id)
    from .ui_contributions import validate_extended_ui_contributions

    validate_extended_ui_contributions(pack, view_ids)


__all__ = [
    "WORKBENCH_SURFACE",
    "WORKSPACE_ACTION",
    "WORKSPACE_FILE_TYPE",
    "WORKSPACE_PROJECT_TYPE",
    "WORKBENCH_SLASH_COMMAND",
    "WorkbenchSurfaceContribution",
    "WorkbenchSurfaceRenderer",
    "WorkspaceActionContribution",
    "WorkspaceFileTypeContribution",
    "WorkspaceProjectDetector",
    "WorkspaceProjectTypeContribution",
    "WorkbenchSlashCommandContribution",
    "frontend_views",
    "project_tools",
    "topbar_islands",
    "serialize_workbench_surface",
    "serialize_workbench_slash_command",
    "serialize_workspace_action",
    "serialize_workspace_file_type",
    "serialize_workspace_project_type",
    "validate_workbench_contributions",
    "workbench_surfaces",
    "workbench_slash_commands",
    "workspace_actions",
    "workspace_file_types",
    "workspace_project_types",
]
