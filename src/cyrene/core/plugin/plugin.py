"""Small, runtime-independent Plugin value objects."""

from __future__ import annotations

import re
from collections.abc import (
    Awaitable,
    Callable,
    Mapping,
    MutableMapping,
)
from ..context.serialization import clone_json_value
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, TypeAlias
from uuid import uuid4

from .validation import check_input_schema
from .resource_effects import (
    PluginResourceEffect,
    normalize_resource_effects,
    resource_effect_input_schema,
)
from .extensions import (
    APPLICATION_SETUP,
    SESSION_SETUP,
    ExtensionContribution,
    ExtensionRegistry,
)

_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def _localized_i18n_fields(
    translations: Any,
    locale: str,
) -> Mapping[str, Any]:
    """Resolve a locale tag while preserving an exact authored override."""

    if not isinstance(translations, Mapping):
        return {}
    requested = str(locale or "").strip()
    normalized = requested.replace("_", "-").lower()
    language = normalized.split("-", 1)[0]
    candidates = tuple(
        dict.fromkeys(
            candidate
            for candidate in (requested, normalized, language)
            if candidate
        )
    )
    for candidate in candidates:
        value = translations.get(candidate)
        if isinstance(value, Mapping):
            return value
    for authored_locale, value in translations.items():
        authored = str(authored_locale or "").replace("_", "-").lower()
        if authored in {normalized, language} and isinstance(value, Mapping):
            return value
    return {}


@dataclass(frozen=True, slots=True)
class PluginContext:
    """Handles a Plugin may use while deciding how to apply its result.

    The Plugin system does not interpret or mutate these values. In particular,
    mounting a result into ``tree`` remains the Plugin's responsibility.
    """

    workspace: Path | None = None
    tree: Any = None
    tree_id: str | None = None
    node_id: str | None = None
    hooks: Any = None
    data: Mapping[str, Any] = field(default_factory=dict)
    services: Mapping[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class PluginSetupContext:
    """Session-local resources exposed while a PluginPack is being attached.

    Setup callbacks run synchronously when an :class:`AgentSession` opens. They
    may publish services for the pack's executable Plugins and bind tree-local
    Hooks. Expensive or asynchronous work belongs in those Hooks, not setup.
    """

    data_directory: Path
    plugin_directory: Path
    workspace: Path
    tree: Any
    tree_id: str
    root_id: str
    hooks: Any
    data: Mapping[str, Any]
    services: MutableMapping[str, Any]
    agent_id: str = "main"
    parent_agent_id: str = ""

    def provide(self, name: str, service: Any, *, replace: bool = False) -> None:
        """Publish one named service to every Plugin call in this session."""

        normalized = str(name or "").strip()
        if not normalized:
            raise ValueError("Plugin service name cannot be empty")
        if normalized in self.services and not replace:
            raise ValueError(f"Plugin service already exists: {normalized}")
        self.services[normalized] = service


PluginHandler: TypeAlias = Callable[
    [dict[str, Any], PluginContext],
    Any | Awaitable[Any],
]
PermissionBoundaryProvider: TypeAlias = Callable[
    [dict[str, Any], PluginContext],
    Mapping[str, Any] | None | Awaitable[Mapping[str, Any] | None],
]
PluginSetupHandler: TypeAlias = Callable[[PluginSetupContext], None]
PluginApplicationSetupHandler: TypeAlias = Callable[[Any], None]


@dataclass(frozen=True, slots=True)
class Plugin:
    """One executable component that returns an opaque result."""

    name: str
    description: str
    input_schema: Mapping[str, Any]
    handler: PluginHandler = field(repr=False, compare=False)
    kind: Literal["tool", "model"] = "tool"
    allow_parallel: bool = False
    timeout_seconds: float | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    permission_boundary: PermissionBoundaryProvider | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    _resource_effects: tuple[PluginResourceEffect, ...] = field(
        init=False,
        repr=False,
        compare=False,
    )
    _argument_aliases: dict[str, str] = field(
        init=False,
        repr=False,
        compare=False,
    )
    _reveal_input_schema: Mapping[str, Any] = field(
        init=False,
        repr=False,
        compare=False,
    )
    _validator_cache: list[Any] = field(
        init=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        name = str(self.name).strip()
        if not _IDENTIFIER.fullmatch(name):
            raise ValueError(f"invalid Plugin name: {self.name!r}")
        if not callable(self.handler):
            raise TypeError("Plugin handler must be callable")
        if self.kind not in {"tool", "model"}:
            raise ValueError("Plugin kind must be 'tool' or 'model'")
        if not isinstance(self.allow_parallel, bool):
            raise TypeError("Plugin allow_parallel must be a boolean")
        if self.timeout_seconds is not None:
            if isinstance(self.timeout_seconds, bool) or not isinstance(
                self.timeout_seconds, (int, float)
            ):
                raise TypeError("Plugin timeout_seconds must be a number or None")
            if float(self.timeout_seconds) <= 0:
                raise ValueError("Plugin timeout_seconds must be greater than zero")
        if self.permission_boundary is not None and not callable(self.permission_boundary):
            raise TypeError("Plugin permission_boundary must be callable or None")
        schema = clone_json_value(dict(self.input_schema))
        if not isinstance(self.metadata, Mapping):
            raise TypeError("Plugin metadata must be a mapping")
        metadata = clone_json_value(dict(self.metadata))
        model_visible = metadata.get("model_visible", True)
        if not isinstance(model_visible, bool) and model_visible != "assistant":
            raise TypeError("Plugin metadata.model_visible must be a boolean or assistant")
        public_errors = metadata.get("public_errors", False)
        if not isinstance(public_errors, bool):
            raise TypeError("Plugin metadata.public_errors must be a boolean")
        main_only = metadata.get("main_only", False)
        if not isinstance(main_only, bool):
            raise TypeError("Plugin metadata.main_only must be a boolean")
        subagent_only = metadata.get("subagent_only", False)
        if not isinstance(subagent_only, bool):
            raise TypeError("Plugin metadata.subagent_only must be a boolean")
        if main_only and subagent_only:
            raise ValueError(
                "Plugin metadata cannot be both main_only and subagent_only"
            )
        required = metadata.get("required", False)
        if not isinstance(required, bool):
            raise TypeError("Plugin metadata.required must be a boolean")
        exposure = metadata.get("agent_exposure")
        if exposure is not None and exposure not in {
            "direct",
            "discoverable",
            "hidden",
        }:
            raise ValueError(
                "Plugin metadata.agent_exposure must be direct, discoverable, or hidden"
            )
        argument_aliases = metadata.get("argument_aliases", {})
        if not isinstance(argument_aliases, Mapping) or any(
            not isinstance(alias, str)
            or not alias.strip()
            or not isinstance(target, str)
            or not target.strip()
            for alias, target in argument_aliases.items()
        ):
            raise TypeError(
                "Plugin metadata.argument_aliases must map non-empty strings "
                "to non-empty strings"
            )
        properties = schema.get("properties")
        schema_properties = properties if isinstance(properties, Mapping) else {}
        unknown_alias_targets = {
            str(target).strip()
            for target in argument_aliases.values()
            if str(target).strip() not in schema_properties
        }
        if unknown_alias_targets:
            raise ValueError(
                "Plugin metadata.argument_aliases targets unknown input fields: "
                + ", ".join(sorted(unknown_alias_targets))
            )
        normalized_aliases: dict[str, str] = {}
        if argument_aliases:
            normalized_aliases = {
                str(alias).strip(): str(target).strip()
                for alias, target in argument_aliases.items()
            }
            metadata["argument_aliases"] = normalized_aliases
        translations = metadata.get("i18n", {})
        if not isinstance(translations, Mapping) or any(
            not isinstance(value, Mapping) for value in translations.values()
        ):
            raise TypeError("Plugin metadata.i18n must map locales to objects")
        resource_effects = normalize_resource_effects(
            metadata.get("resource_effects", ())
        )
        if resource_effects or "resource_effects" in metadata:
            metadata["resource_effects"] = tuple(
                effect.as_metadata() for effect in resource_effects
            )
        if schema.get("type", "object") != "object":
            raise ValueError("Plugin input_schema must describe an object")
        reveal_schema = resource_effect_input_schema(
            schema,
            effects=resource_effects,
            allow_reveal=True,
        )
        check_input_schema(schema)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "description", str(self.description).strip())
        object.__setattr__(self, "input_schema", schema)
        object.__setattr__(self, "metadata", metadata)
        object.__setattr__(self, "_resource_effects", resource_effects)
        object.__setattr__(self, "_argument_aliases", normalized_aliases)
        object.__setattr__(
            self,
            "_reveal_input_schema",
            reveal_schema if resource_effects else schema,
        )
        object.__setattr__(self, "_validator_cache", [None])
        if self.timeout_seconds is not None:
            object.__setattr__(self, "timeout_seconds", float(self.timeout_seconds))

    def _with_registry_updates(
        self,
        *,
        name: str | None = None,
        description: str | None = None,
        metadata: dict[str, Any],
    ) -> Plugin:
        """Fast copy for registry localization/customization without revalidating schema."""

        new_name = self.name if name is None else str(name).strip()
        if new_name != self.name and not _IDENTIFIER.fullmatch(new_name):
            raise ValueError(f"invalid Plugin name: {name!r}")
        new_description = (
            self.description if description is None else str(description).strip()
        )
        model_visible = metadata.get("model_visible", True)
        if not isinstance(model_visible, bool) and model_visible != "assistant":
            raise TypeError(
                "Plugin metadata.model_visible must be a boolean or assistant"
            )
        exposure = metadata.get("agent_exposure")
        if exposure is not None and exposure not in {
            "direct",
            "discoverable",
            "hidden",
        }:
            raise ValueError(
                "Plugin metadata.agent_exposure must be direct, discoverable, or hidden"
            )
        instance = object.__new__(Plugin)
        object.__setattr__(instance, "name", new_name)
        object.__setattr__(instance, "description", new_description)
        object.__setattr__(instance, "input_schema", self.input_schema)
        object.__setattr__(instance, "handler", self.handler)
        object.__setattr__(instance, "kind", self.kind)
        object.__setattr__(instance, "allow_parallel", self.allow_parallel)
        object.__setattr__(instance, "timeout_seconds", self.timeout_seconds)
        object.__setattr__(instance, "metadata", metadata)
        object.__setattr__(instance, "permission_boundary", self.permission_boundary)
        object.__setattr__(instance, "_resource_effects", self._resource_effects)
        object.__setattr__(instance, "_argument_aliases", self._argument_aliases)
        object.__setattr__(instance, "_reveal_input_schema", self._reveal_input_schema)
        object.__setattr__(instance, "_validator_cache", self._validator_cache)
        return instance

    @property
    def model_visible(self) -> bool:
        """Whether unscoped model discovery may expose it; assistant views resolve audience metadata."""

        return self.metadata.get("model_visible", True) is True

    @property
    def main_only(self) -> bool:
        """Whether only the main Agent may discover or execute this Plugin."""

        return bool(self.metadata.get("main_only", False))

    @property
    def subagent_only(self) -> bool:
        """Whether only non-main Agents may discover or execute this Plugin."""

        return bool(self.metadata.get("subagent_only", False))

    @property
    def required(self) -> bool:
        """Whether the Plugin is a fixed capability while its pack is enabled."""

        return bool(self.metadata.get("required", False))

    @property
    def canonical_name(self) -> str:
        """Stable identity retained when the user edits the model-facing name."""

        return str(self.metadata.get("canonical_name") or self.name)

    @property
    def agent_exposure(self) -> str:
        """How the Agent receives this tool: direct, discoverable, or hidden."""

        if not self.model_visible:
            return "hidden"
        return str(self.metadata.get("agent_exposure") or "discoverable")

    @property
    def argument_aliases(self) -> dict[str, str]:
        """Declared top-level input aliases normalized before validation."""

        return dict(self._argument_aliases)

    @property
    def resource_effects(self) -> tuple[PluginResourceEffect, ...]:
        """Return validated, host-neutral resource presentation hints."""

        return self._resource_effects

    def permits_read_only(self, arguments: Mapping[str, Any] | None = None) -> bool:
        """Return whether this invocation is safe in a read-only Agent context."""

        if self.metadata.get("read_only") is True:
            return True
        if self.metadata.get("read_only_gateway") is True:
            return True
        operations = {
            str(item or "").strip()
            for item in self.metadata.get("read_only_operations", ())
            if str(item or "").strip()
        }
        if operations and arguments is not None:
            operation = str(arguments.get("operation") or "").strip()
            if operation in operations:
                return True
        return False

    def localized(self, locale: str) -> tuple[str, str]:
        """Return localized authored metadata with source text as fallback."""

        translations = self.metadata.get("i18n", {})
        value = _localized_i18n_fields(translations, locale)
        return (
            str(value.get("name") or self.name),
            str(
                self.description
                if self.metadata.get("customized_description") is True
                else value.get("description") or self.description
            ),
        )

    def model_input_schema(self, *, allow_resource_reveal: bool = False) -> dict[str, Any]:
        """Return a model schema, optionally decorated with host presentation hints."""

        source = (
            self._reveal_input_schema
            if allow_resource_reveal and self._resource_effects
            else self.input_schema
        )
        return clone_json_value(dict(source))

    def tool_definition(self, *, allow_resource_reveal: bool = False) -> dict[str, Any]:
        """Return a fresh function definition suitable for a model call."""

        if self.kind != "tool":
            raise ValueError(f"model Plugin has no tool definition: {self.name}")

        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.model_input_schema(
                    allow_resource_reveal=allow_resource_reveal
                ),
            },
        }


@dataclass(frozen=True, slots=True)
class PluginPack:
    """A user-visible directory grouping related Plugins."""

    id: str
    description: str
    plugins: tuple[Plugin, ...]
    setup: PluginSetupHandler | None = field(default=None, repr=False, compare=False)
    application_setup: PluginApplicationSetupHandler | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    contributions: tuple[ExtensionContribution[Any], ...] = field(default_factory=tuple)
    metadata: Mapping[str, Any] = field(default_factory=dict)
    _extensions: ExtensionRegistry = field(init=False, repr=False, compare=False)
    _session_setups: tuple[PluginSetupHandler, ...] = field(
        init=False, repr=False, compare=False
    )
    _application_setups: tuple[PluginApplicationSetupHandler, ...] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        pack_id = str(self.id).strip()
        if not _IDENTIFIER.fullmatch(pack_id):
            raise ValueError(f"invalid Plugin pack id: {self.id!r}")
        plugins = tuple(self.plugins)
        names = [plugin.name for plugin in plugins]
        if len(names) != len(set(names)):
            raise ValueError(f"Plugin pack contains duplicate names: {pack_id}")
        contributions = tuple(self.contributions)
        all_contributions = list(contributions)
        if self.setup is not None:
            all_contributions.append(ExtensionContribution(SESSION_SETUP, self.setup))
        if self.application_setup is not None:
            all_contributions.append(
                ExtensionContribution(APPLICATION_SETUP, self.application_setup)
            )
        extensions = ExtensionRegistry(all_contributions)
        session_setups = extensions.values(SESSION_SETUP)
        application_setups = extensions.values(APPLICATION_SETUP)
        if not isinstance(self.metadata, Mapping):
            raise TypeError("Plugin pack metadata must be a mapping")
        translations = self.metadata.get("i18n", {})
        if not isinstance(translations, Mapping) or any(
            not isinstance(value, Mapping) for value in translations.values()
        ):
            raise TypeError("Plugin pack metadata.i18n must map locales to objects")
        metadata = clone_json_value(dict(self.metadata))
        object.__setattr__(self, "id", pack_id)
        object.__setattr__(self, "description", str(self.description).strip())
        object.__setattr__(self, "plugins", plugins)
        object.__setattr__(self, "contributions", contributions)
        object.__setattr__(self, "metadata", metadata)
        object.__setattr__(self, "_extensions", extensions)
        object.__setattr__(self, "_session_setups", session_setups)
        object.__setattr__(self, "_application_setups", application_setups)

    def _with_registry_updates(
        self,
        *,
        plugins: tuple[Plugin, ...],
        metadata: dict[str, Any] | None = None,
    ) -> PluginPack:
        """Fast copy for registry localization/customization preserving extensions."""

        if len(plugins) > 1:
            seen: set[str] = set()
            for plugin in plugins:
                if plugin.name in seen:
                    raise ValueError(f"Plugin pack contains duplicate names: {self.id}")
                seen.add(plugin.name)
        instance = object.__new__(PluginPack)
        object.__setattr__(instance, "id", self.id)
        object.__setattr__(instance, "description", self.description)
        object.__setattr__(instance, "plugins", plugins)
        object.__setattr__(instance, "setup", self.setup)
        object.__setattr__(instance, "application_setup", self.application_setup)
        object.__setattr__(instance, "contributions", self.contributions)
        object.__setattr__(
            instance,
            "metadata",
            self.metadata if metadata is None else metadata,
        )
        object.__setattr__(instance, "_extensions", self._extensions)
        object.__setattr__(instance, "_session_setups", self._session_setups)
        object.__setattr__(instance, "_application_setups", self._application_setups)
        return instance

    def localized(self, locale: str) -> tuple[str, str]:
        translations = self.metadata.get("i18n", {})
        value = _localized_i18n_fields(translations, locale)
        return (
            str(value.get("name") or self.id),
            str(value.get("description") or self.description),
        )

    @property
    def extensions(self) -> ExtensionRegistry:
        """Return every package contribution indexed by typed extension point.

        ``setup`` and ``application_setup`` are constructor conveniences.  They
        are normalized here, so every host consumes one extension mechanism.
        """

        return self._extensions

    @property
    def session_setups(self) -> tuple[PluginSetupHandler, ...]:
        return self._session_setups

    @property
    def application_setups(self) -> tuple[PluginApplicationSetupHandler, ...]:
        return self._application_setups

    @property
    def has_session_contributions(self) -> bool:
        return bool(self._session_setups)

    @property
    def has_application_contributions(self) -> bool:
        return bool(self._application_setups)


def merge_plugin_pack_metadata(
    pack: PluginPack,
    metadata_by_plugin: Mapping[str, Mapping[str, Any]],
) -> PluginPack:
    """Return a pack whose selected Plugins carry additional protocol metadata."""

    if not isinstance(metadata_by_plugin, Mapping):
        raise TypeError("Plugin metadata overrides must be a mapping")
    overrides = {
        str(name): dict(metadata)
        for name, metadata in metadata_by_plugin.items()
    }
    known_names = {plugin.name for plugin in pack.plugins}
    unknown_names = sorted(set(overrides) - known_names)
    if unknown_names:
        raise ValueError(
            "Plugin metadata override names are not in pack "
            f"{pack.id}: {', '.join(unknown_names)}"
        )
    return replace(
        pack,
        plugins=tuple(
            replace(
                plugin,
                metadata={**dict(plugin.metadata), **overrides[plugin.name]},
            )
            if plugin.name in overrides
            else plugin
            for plugin in pack.plugins
        ),
    )


@dataclass(frozen=True, slots=True)
class PluginCall:
    """One Plugin invocation requested by a model component."""

    name: str
    arguments: Mapping[str, Any]
    id: str = field(default_factory=lambda: f"call_{uuid4().hex}")
    arguments_normalized: bool = False
    nested_arguments_normalized: bool = False
    argument_repairs: tuple[Mapping[str, str], ...] = ()

    def __post_init__(self) -> None:
        name = str(self.name).strip()
        if not name:
            raise ValueError("PluginCall name cannot be empty")
        call_id = str(self.id).strip()
        if not call_id:
            raise ValueError("PluginCall id cannot be empty")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "id", call_id)
        object.__setattr__(self, "arguments", clone_json_value(dict(self.arguments)))
        object.__setattr__(self, "arguments_normalized", bool(self.arguments_normalized))
        object.__setattr__(
            self,
            "nested_arguments_normalized",
            bool(self.nested_arguments_normalized),
        )
        object.__setattr__(
            self,
            "argument_repairs",
            tuple(
                clone_json_value(dict(repair))
                for repair in self.argument_repairs
                if isinstance(repair, Mapping)
            ),
        )

    @classmethod
    def _from_owned(
        cls,
        *,
        name: str,
        arguments: dict[str, Any],
        id: str,
        arguments_normalized: bool,
        nested_arguments_normalized: bool,
        argument_repairs: tuple[dict[str, str], ...],
    ) -> PluginCall:
        """Internal constructor for already-isolated arguments/repairs."""

        instance = object.__new__(cls)
        object.__setattr__(instance, "name", name)
        object.__setattr__(instance, "arguments", arguments)
        object.__setattr__(instance, "id", id)
        object.__setattr__(instance, "arguments_normalized", arguments_normalized)
        object.__setattr__(
            instance, "nested_arguments_normalized", nested_arguments_normalized
        )
        object.__setattr__(instance, "argument_repairs", argument_repairs)
        return instance


PluginRetryScope: TypeAlias = Literal[
    "never",
    "different_arguments",
    "after_delay",
    "after_config_change",
    "new_run",
]
PluginCircuitScope: TypeAlias = Literal["none", "run_plugin"]


@dataclass(frozen=True, slots=True)
class PluginFailure:
    """Safe, structured failure information carried across Plugin boundaries."""

    error_code: str
    message: str
    retryable: bool = False
    retry_scope: PluginRetryScope = "never"
    retry_after_ms: int | None = None
    circuit_scope: PluginCircuitScope = "none"
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        error_code = str(self.error_code or "").strip()
        if not _IDENTIFIER.fullmatch(error_code):
            raise ValueError(f"invalid Plugin failure error_code: {self.error_code!r}")
        if self.retry_scope not in {
            "never",
            "different_arguments",
            "after_delay",
            "after_config_change",
            "new_run",
        }:
            raise ValueError(f"invalid Plugin retry_scope: {self.retry_scope!r}")
        if self.circuit_scope not in {"none", "run_plugin"}:
            raise ValueError(f"invalid Plugin circuit_scope: {self.circuit_scope!r}")
        retry_after_ms = self.retry_after_ms
        if retry_after_ms is not None:
            if isinstance(retry_after_ms, bool) or not isinstance(retry_after_ms, int):
                raise TypeError("Plugin failure retry_after_ms must be an integer or None")
            if retry_after_ms < 0:
                raise ValueError("Plugin failure retry_after_ms cannot be negative")
        if not isinstance(self.details, Mapping):
            raise TypeError("Plugin failure details must be a mapping")
        object.__setattr__(self, "error_code", error_code)
        object.__setattr__(self, "message", str(self.message or ""))
        object.__setattr__(self, "retryable", bool(self.retryable))
        object.__setattr__(self, "details", clone_json_value(dict(self.details)))

    def as_dict(self) -> dict[str, Any]:
        return {
            "error_code": self.error_code,
            "message": self.message,
            "retryable": self.retryable,
            "retry_scope": self.retry_scope,
            "retry_after_ms": self.retry_after_ms,
            "circuit_scope": self.circuit_scope,
            "details": clone_json_value(dict(self.details)),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> PluginFailure:
        retry_after = value.get("retry_after_ms")
        return cls(
            error_code=str(value.get("error_code") or "plugin_execution_failed"),
            message=str(value.get("message") or ""),
            retryable=value.get("retryable") is True,
            retry_scope=str(value.get("retry_scope") or "never"),  # type: ignore[arg-type]
            retry_after_ms=(
                int(retry_after)
                if isinstance(retry_after, int) and not isinstance(retry_after, bool)
                else None
            ),
            circuit_scope=str(value.get("circuit_scope") or "none"),  # type: ignore[arg-type]
            details=(
                value.get("details")
                if isinstance(value.get("details"), Mapping)
                else {}
            ),
        )


class PluginExecutionError(RuntimeError):
    """A Plugin-declared failure safe to expose to routing and model layers."""

    def __init__(self, failure: PluginFailure) -> None:
        if not isinstance(failure, PluginFailure):
            raise TypeError("failure must be a PluginFailure")
        self.failure = failure
        super().__init__(failure.message or failure.error_code)


@dataclass(frozen=True, slots=True)
class PluginCallResult:
    """Runtime envelope around the opaque value returned by a Plugin."""

    call_id: str
    name: str
    success: bool
    value: Any
    error: str
    time: datetime
    failure: PluginFailure | None = None
    error_details: Mapping[str, Any] = field(default_factory=dict)
    pack_id: str | None = None


__all__ = [
    "Plugin",
    "PluginApplicationSetupHandler",
    "PluginCall",
    "PluginCallResult",
    "PluginCircuitScope",
    "PluginContext",
    "PluginExecutionError",
    "PluginFailure",
    "PluginHandler",
    "PluginPack",
    "PermissionBoundaryProvider",
    "PluginRetryScope",
    "PluginSetupContext",
    "PluginSetupHandler",
    "merge_plugin_pack_metadata",
]
