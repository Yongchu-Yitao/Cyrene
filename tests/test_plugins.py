"""Tests for the Agent package, kept outside the shipped source tree."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

import httpx
import pytest

from cyrene.core.context import ContextStoreRouter
from cyrene.core.hook import POST_TOOL_USE
from cyrene.core.plugin import (
    Plugin,
    PluginBatchRunner,
    PluginCall,
    PluginContext,
    PluginPack,
    PluginRegistry,
    PluginRuntime,
    PluginCustomizationState,
    PluginRegistryError,
    PluginUnavailableError,
)
from cyrene.core.plugin.core_impl import PermissionRequirement, PermissionReviewPlugin
from cyrene.plugins import ensure_model_router


CANONICAL_PLUGIN_DIRECTORY = (
    Path(__file__).parents[1] / "src" / "cyrene" / "plugins" / "builtin"
)


def _model_plugin_pack() -> Path:
    return CANONICAL_PLUGIN_DIRECTORY / "cyrene_model"


def run(coroutine):
    return asyncio.run(coroutine)


def test_tool_customization_keeps_stable_identity_and_controls_discovery():
    async def scenario():
        registry = PluginRegistry(
            customizations=PluginCustomizationState(),
        )
        registry.register_pack(
            PluginPack(
                id="weather",
                description="Weather tools",
                plugins=(Plugin(
                    name="WeatherNow",
                    description="Read weather",
                    input_schema={"type": "object", "properties": {}},
                    handler=lambda _arguments, _context: "sunny",
                    metadata={
                        "i18n": {
                            "zh": {"name": "当前天气", "description": "读取天气"}
                        }
                    },
                ),),
                metadata={"i18n": {"zh": {"name": "天气", "description": "天气工具"}}},
            ),
            source="user-test",
        )
        runtime = PluginRuntime(registry)
        listing = await runtime.call("toolbox", {"operation": "list"})
        assert listing.value["packs"] == ["weather"]
        assert listing.value["pack_descriptions"] == [
            {
                "name": "weather",
                "description": "Weather tools",
            }
        ]

        updated = registry.customize_tool(
            "WeatherNow",
            {
                "name": "LocalWeather",
                "description": "Use the local station",
                "agent_exposure": "direct",
            },
        )
        assert updated is not None
        assert updated.plugin.canonical_name == "WeatherNow"
        assert updated.plugin.localized("zh") == ("当前天气", "Use the local station")
        assert {
            item["function"]["name"]
            for item in registry.direct_tool_definitions()
        } >= {"Bash", "Read", "Write", "toolbox", "LocalWeather"}
        listing = await runtime.call("toolbox", {"operation": "list"})
        assert "weather" not in listing.value["packs"]
        called = await runtime.call("LocalWeather", {})
        assert called.success is True and called.value == "sunny"
        canonical_called = await runtime.call_canonical("WeatherNow", {})
        assert canonical_called.success is True
        assert canonical_called.value == "sunny"

        registry.set_plugin_enabled("WeatherNow", False)
        assert registry.plugin_enabled("LocalWeather") is False
        registry.set_plugin_enabled("WeatherNow", True)
        assert registry.customize_tool("WeatherNow", {"deleted": True}) is None
        assert all(
            item.plugin.canonical_name != "WeatherNow"
            for item in registry.list_plugins()
        )

    run(scenario())


def test_plugin_activation_defaults_come_from_contribution_metadata():
    async def handler(_arguments, _context):
        return "ok"

    registry = PluginRegistry(include_core=False)
    registry.register_pack(
        PluginPack(
            id="default_off",
            description="default off",
            plugins=(Plugin(
                name="OptInTool",
                description="opt in",
                input_schema={"type": "object", "properties": {}},
                handler=handler,
                metadata={"default_enabled": False},
            ),),
        ),
        source="test",
    )

    assert registry.plugin_configured_enabled("OptInTool") is False
    assert registry.plugin_enabled("OptInTool") is False
    registry.configure_activation(plugins={"OptInTool": True}, packs={})
    assert registry.plugin_enabled("OptInTool") is True


def test_required_pack_plugin_is_locked_but_still_follows_the_pack_switch():
    async def handler(_arguments, _context):
        return "ok"

    registry = PluginRegistry(include_core=False)
    registry.register_pack(
        PluginPack(
            id="infrastructure",
            description="infrastructure",
            plugins=(Plugin(
                name="infrastructure.runtime",
                description="runtime",
                input_schema={"type": "object", "properties": {}},
                handler=handler,
                metadata={"model_visible": False, "required": True},
            ),),
        ),
        source="test",
    )

    assert registry.plugin_locked("infrastructure.runtime") is True
    assert registry.plugin_configured_enabled("infrastructure.runtime") is True
    assert registry.plugin_enabled("infrastructure.runtime") is True
    with pytest.raises(PluginRegistryError, match="activation is locked"):
        registry.set_plugin_enabled("infrastructure.runtime", False)

    registry.set_pack_enabled("infrastructure", False)
    assert registry.plugin_configured_enabled("infrastructure.runtime") is True
    assert registry.plugin_enabled("infrastructure.runtime") is False


def test_user_model_plugins_are_mutable_but_core_model_router_stays_locked():
    async def handler(_arguments, _context):
        return {}

    registry = PluginRegistry()
    ensure_model_router(registry)
    provider = Plugin(
        name="MutableProvider",
        description="provider",
        input_schema={"type": "object", "additionalProperties": True},
        handler=handler,
        kind="model",
        metadata={"provider": {"id": "mutable"}},
    )
    registry.register_pack(
        PluginPack(
            id="mutable_models",
            description="models",
            plugins=(provider,),
        ),
        source="test",
    )

    assert registry.plugin_locked("CyreneModelRouter") is True
    assert registry.plugin_locked("MutableProvider") is False
    assert registry.pack_locked("mutable_models") is False
    registry.set_plugin_enabled("MutableProvider", False)
    assert registry.plugin_enabled("MutableProvider") is False
    registry.set_plugin_enabled("MutableProvider", True)
    customized = registry.customize_tool(
        "MutableProvider",
        {"name": "CustomizedProvider", "description": "customized"},
    )
    assert customized is not None
    assert customized.plugin.name == "CustomizedProvider"
    assert registry.customize_tool(
        "MutableProvider",
        {"deleted": True},
    ) is None


def test_registry_includes_core_and_loads_user_tool_pack(tmp_path):
    root = tmp_path / "plugin_impl"
    package = root / "search"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        """
from cyrene.core.plugin import Plugin, PluginPack

def search(arguments, context):
    return {"query": arguments["query"], "tree_id": context.tree_id}

plugin_pack = PluginPack(
    id="search",
    description="Search tools",
    plugins=(Plugin(
        name="Search",
        description="Search for text",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=search,
    ),),
)
""",
        encoding="utf-8",
    )
    registry = PluginRegistry()

    assert registry.load_directory(root) == ()
    assert [pack.id for pack in registry.list_packs()] == ["core", "search"]
    assert registry.registered("Search").pack_id == "search"
    assert registry.registered("Search").source == str(package)
    assert {item.plugin.name for item in registry.list_plugins()} >= {
        "Bash",
        "Read",
        "Search",
        "Write",
    }

    result = run(
        PluginRuntime(registry).call(
            "Search",
            {"query": "Cyrene"},
            PluginContext(tree_id="tree"),
        )
    )
    assert result.success is True
    assert result.value == {"query": "Cyrene", "tree_id": "tree"}


def test_bad_user_pack_isolated_as_load_failure(tmp_path):
    package = tmp_path / "plugin_impl" / "broken"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("plugin_pack = None\n", encoding="utf-8")
    registry = PluginRegistry(include_core=False)

    failures = registry.load_directory(package.parent)

    assert len(failures) == 1
    assert failures[0].path == package
    assert "must export PluginPack" in failures[0].error
    assert registry.list_packs() == ()


def test_system_exit_during_plugin_import_isolated_as_load_failure(tmp_path):
    root = tmp_path / "plugin_impl"
    root.mkdir()
    (root / "a_exit.py").write_text(
        "raise SystemExit('import exited')\n",
        encoding="utf-8",
    )
    (root / "b_healthy.py").write_text(
        """\
from cyrene.core.plugin import Plugin
plugin = Plugin(
    name="HealthyAfterExit",
    description="healthy",
    input_schema={"type": "object", "properties": {}},
    handler=lambda _arguments, _context: "ok",
)
""",
        encoding="utf-8",
    )
    registry = PluginRegistry(include_core=False)

    failures = registry.load_directory(root)

    assert [(failure.path.name, failure.error) for failure in failures] == [
        ("a_exit.py", "import exited")
    ]
    assert registry.resolve("HealthyAfterExit").name == "HealthyAfterExit"


def test_system_exit_from_plugin_handler_returns_scoped_failure():
    registry = PluginRegistry(include_core=False)
    registry.register_plugin(
        Plugin(
            "ExitTool",
            "exit tool",
            {"type": "object", "properties": {}},
            lambda _arguments, _context: (_ for _ in ()).throw(
                SystemExit("handler exited")
            ),
        ),
        source="test",
    )

    result = run(PluginRuntime(registry).call("ExitTool", {}))

    assert result.success is False
    assert result.failure is not None
    assert result.failure.error_code == "plugin_execution_failed"


def test_reload_failure_quarantines_stale_session_registry_until_it_refreshes(
    tmp_path,
):
    root = tmp_path / "plugin_impl"
    root.mkdir()
    standalone = root / "shared.py"

    def write_plugin(value: str) -> None:
        standalone.write_text(
            f'''\
from cyrene.core.plugin import Plugin
plugin = Plugin(
    name="SharedTool",
    description="shared",
    input_schema={{"type": "object", "properties": {{}}}},
    handler=lambda _arguments, _context: "{value}",
)
''',
            encoding="utf-8",
        )

    write_plugin("old")
    application_registry = PluginRegistry(include_core=False)
    session_registry = PluginRegistry(include_core=False)
    assert application_registry.load_directory(root) == ()
    assert session_registry.load_directory(root) == ()

    standalone.write_text("plugin = None\n", encoding="utf-8")
    assert len(application_registry.refresh_directory(root)) == 1
    assert application_registry.list_plugins() == ()
    with pytest.raises(PluginUnavailableError, match="Plugin is disabled: SharedTool"):
        session_registry.resolve("SharedTool")

    write_plugin("new")
    assert application_registry.refresh_directory(root) == ()
    with pytest.raises(PluginUnavailableError, match="Plugin is disabled: SharedTool"):
        session_registry.resolve("SharedTool")
    assert session_registry.refresh_directory(root) == ()
    assert session_registry.resolve("SharedTool").handler({}, None) == "new"


def test_refresh_reuses_unchanged_modules_and_retains_changed_service_modules(
    tmp_path,
):
    root = tmp_path / "plugin_impl"
    package = root / "live_pack"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(
        '''\
from cyrene.core.plugin import Plugin, PluginPack
from .service import Service

service = Service()

def handle(_arguments, _context):
    return service.read()

plugin_pack = PluginPack(
    id="live_pack",
    description="live service",
    plugins=(Plugin(
        name="LiveService",
        description="live service",
        input_schema={"type": "object", "properties": {}},
        handler=handle,
    ),),
)
''',
        encoding="utf-8",
    )
    (package / "service.py").write_text(
        '''\
class Service:
    def read(self):
        from .value import VALUE
        return VALUE
''',
        encoding="utf-8",
    )
    value_file = package / "value.py"
    value_file.write_text('VALUE = "old"\n', encoding="utf-8")

    registry = PluginRegistry(include_core=False)
    assert registry.load_directory(root) == ()
    old_handler = registry.resolve("LiveService").handler
    old_service = old_handler.__globals__["service"]
    old_module_name = old_handler.__module__
    assert old_service.read() == "old"

    assert registry.refresh_directory(root) == ()
    assert registry.resolve("LiveService").handler.__module__ == old_module_name

    value_file.write_text('VALUE = "new value"\n', encoding="utf-8")
    assert registry.refresh_directory(root) == ()

    new_handler = registry.resolve("LiveService").handler
    assert new_handler.__module__ != old_module_name
    assert new_handler({}, None) == "new value"
    assert old_module_name in sys.modules
    assert old_service.read() == "old"


def test_registry_ignores_bytecode_only_retired_pack_directory(tmp_path):
    retired = tmp_path / "plugin_impl" / "retired_pack" / "__pycache__"
    retired.mkdir(parents=True)
    (retired / "__init__.cpython-312.pyc").write_bytes(b"stale bytecode")
    registry = PluginRegistry(include_core=False)

    assert registry.load_directory(retired.parents[1]) == ()
    assert registry.list_packs() == ()


def test_registry_registers_standalone_plugins_without_a_pack():
    registry = PluginRegistry(include_core=False)
    first = Plugin(
        "Standalone",
        "first",
        {"type": "object"},
        lambda _arguments, _context: "first",
    )
    second = Plugin(
        "Standalone",
        "second",
        {"type": "object"},
        lambda _arguments, _context: "second",
    )

    registry.register_plugin(first, source="standalone-test")
    registered = registry.registered("Standalone")
    assert registered.plugin.name == first.name
    assert registered.plugin.description == first.description
    assert registered.pack_id is None
    registry.register_plugin(second, source="standalone-test", replace=True)
    resolved = registry.resolve("Standalone")
    assert resolved.name == second.name
    assert resolved.description == second.description
    assert registry.unregister_plugin("Standalone") is True
    assert registry.unregister_plugin("Standalone") is False


def test_toolbox_lists_and_refreshes_standalone_plugin_files(tmp_path):
    async def scenario():
        root = tmp_path / "plugin_impl"
        root.mkdir()
        standalone = root / "solo.py"

        def write_plugin(version: int, name: str = "StandaloneTool") -> None:
            suffix_property = (
                ', "suffix": {"type": "string"}' if version >= 2 else ""
            )
            standalone.write_text(
                f'''\
from cyrene.core.plugin import Plugin

def handle(arguments, _context):
    return "standalone-{version}:" + arguments["value"] + arguments.get("suffix", "")

plugin = Plugin(
    name="{name}",
    description="Standalone tool version {version}",
    input_schema={{
        "type": "object",
        "properties": {{"value": {{"type": "string"}}{suffix_property}}},
        "required": ["value"],
        "additionalProperties": False,
    }},
    handler=handle,
)
''',
                encoding="utf-8",
            )

        registry = PluginRegistry()
        assert registry.load_directory(root) == ()
        registry.register_pack(
            PluginPack(
                "existing",
                "An existing tool pack",
                (
                    Plugin(
                        "PackedTool",
                        "A packed tool",
                        {"type": "object"},
                        lambda _arguments, _context: "packed",
                    ),
                ),
            ),
            source="test-pack",
        )
        runtime = PluginRuntime(registry)

        write_plugin(1)
        listing = await runtime.call("toolbox", {"operation": "list"})
        assert listing.success is True
        assert listing.value["packs"] == ["existing"]
        assert listing.value["standalone_tools"] == ["StandaloneTool"]
        registered = registry.registered("StandaloneTool")
        assert registered.pack_id is None
        assert registered.source == str(standalone)

        first = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "StandaloneTool",
                "arguments": {"value": "one"},
            },
        )
        assert first.success is True
        assert first.value["pack"] is None
        assert first.value["result"] == "standalone-1:one"

        write_plugin(2)
        description = await runtime.call(
            "toolbox",
            {"operation": "describe", "name": "StandaloneTool"},
        )
        assert description.success is True
        current = description.value["plugins"][0]
        assert current["pack"] is None
        assert current["description"] == "Standalone tool version 2"
        assert set(current["input_schema"]["properties"]) == {"value", "suffix"}

        second = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "StandaloneTool",
                "arguments": {"value": "two", "suffix": "!"},
            },
        )
        assert second.success is True
        assert second.value["result"] == "standalone-2:two!"

        write_plugin(3, "RenamedTool")
        renamed = await runtime.call("toolbox", {"operation": "list"})
        assert renamed.success is True
        assert renamed.value["standalone_tools"] == ["RenamedTool"]
        assert "StandaloneTool" not in {
            item.plugin.name for item in registry.list_plugins()
        }
        renamed_call = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "RenamedTool",
                "arguments": {"value": "three", "suffix": "!"},
            },
        )
        assert renamed_call.success is True
        assert renamed_call.value["result"] == "standalone-3:three!"

        standalone.write_text("plugin = None\n", encoding="utf-8")
        failed_update = await runtime.call("toolbox", {"operation": "list"})
        assert failed_update.success is True
        assert failed_update.value["standalone_tools"] == []
        assert failed_update.value["refresh_errors"][0]["path"] == str(standalone)

        unavailable_description = await runtime.call(
            "toolbox",
            {"operation": "describe", "name": "RenamedTool"},
        )
        assert unavailable_description.success is False
        assert unavailable_description.failure.error_code == "toolbox_invalid_target"
        assert unavailable_description.failure.circuit_scope == "none"
        assert "toolbox.list" in unavailable_description.error
        unavailable_call = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "RenamedTool",
                "arguments": {"value": "must-not-run"},
            },
        )
        assert unavailable_call.success is False
        assert unavailable_call.failure.error_code == "toolbox_invalid_target"
        assert unavailable_call.failure.circuit_scope == "none"
        assert "toolbox.list" in unavailable_call.error

        write_plugin(4, "RepairedTool")
        repaired = await runtime.call("toolbox", {"operation": "list"})
        assert repaired.success is True
        assert repaired.value["standalone_tools"] == ["RepairedTool"]

        standalone.unlink()
        removed = await runtime.call("toolbox", {"operation": "list"})
        assert removed.success is True
        assert removed.value["standalone_tools"] == []
        assert removed.value["packs"] == ["existing"]
        unavailable = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "RepairedTool",
                "arguments": {"value": "three"},
            },
        )
        assert unavailable.success is False
        assert unavailable.failure.error_code == "toolbox_invalid_target"
        assert unavailable.failure.circuit_scope == "none"
        assert "toolbox.list" in unavailable.error

        old_search = await runtime.call("toolbox", {"operation": "search"})
        assert old_search.success is False
        assert old_search.error.startswith("Invalid arguments")

    run(scenario())


def test_runtime_validates_the_resolved_plugins_current_schema():
    async def scenario():
        calls = []

        def first(arguments, _context):
            calls.append(("first", dict(arguments)))
            return arguments["value"]

        first_schema = {
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
            "additionalProperties": False,
        }
        registry = PluginRegistry(include_core=False)
        registry.register_pack(
            PluginPack(
                "live",
                "live",
                (Plugin("Live", "live", first_schema, first),),
            ),
            source="test",
        )
        runtime = PluginRuntime(registry)

        missing = await runtime.call("Live", {})
        wrong_type = await runtime.call("Live", {"value": 1})
        unknown = await runtime.call("Live", {"value": "ok", "extra": True})
        valid = await runtime.call("Live", {"value": "ok"})

        assert missing.success is False
        assert missing.error.startswith("Invalid arguments")
        assert wrong_type.success is False
        assert wrong_type.error.startswith("Invalid arguments")
        assert unknown.success is False
        assert unknown.error.startswith("Invalid arguments")
        assert valid.success is True
        assert valid.value == "ok"

        def second(arguments, _context):
            calls.append(("second", dict(arguments)))
            return arguments["value"] + arguments.get("suffix", "")

        current_schema = {
            "type": "object",
            "properties": {
                "value": {"type": "string"},
                "suffix": {"type": "string"},
            },
            "required": ["value"],
            "additionalProperties": False,
        }
        registry.register_pack(
            PluginPack(
                "live",
                "live replacement",
                (Plugin("Live", "live replacement", current_schema, second),),
            ),
            source="test",
            replace=True,
        )

        compatible = await runtime.call("Live", {"value": "new", "suffix": "!"})
        assert compatible.success is True
        assert compatible.value == "new!"
        assert calls == [
            ("first", {"value": "ok"}),
            ("second", {"value": "new", "suffix": "!"}),
        ]

    run(scenario())


def test_plugin_runtime_repairs_unambiguous_arguments_for_direct_and_toolbox_calls():
    async def scenario():
        reviewed = []

        class CapturingHooks:
            async def pre_tool_use_batch(self, calls, *, permissions=()):
                reviewed.extend((name, dict(arguments)) for name, arguments in calls)
                return tuple(dict(arguments) for _name, arguments in calls)

            async def post_tool_use(self, *_args, **_kwargs):
                return ()

        schema = {
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "tasks": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                        "required": ["title", "tasks"],
                        "additionalProperties": False,
                    },
                },
                "max_steps": {"type": "integer", "minimum": 1},
            },
            "required": ["steps", "max_steps"],
            "additionalProperties": False,
        }
        registry = PluginRegistry()
        registry.register_plugin(
            Plugin(
                "DeferredPlan",
                "plan",
                schema,
                lambda arguments, _context: arguments,
            ),
            source="test",
        )
        runtime = PluginRuntime(registry)
        context = PluginContext(hooks=CapturingHooks())
        malformed = {
            "steps": {
                "item": [
                    {
                        "title": "Inspect",
                        "tasks": {"item": ["Read", "Verify"]},
                    }
                ]
            },
            "Max-Steps": "2",
        }
        canonical = {
            "steps": [
                {"title": "Inspect", "tasks": ["Read", "Verify"]}
            ],
            "max_steps": 2,
        }

        direct = await runtime.call("DeferredPlan", malformed, context)
        deferred = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "DeferredPlan",
                "arguments": malformed,
            },
            context,
        )
        wrapped = await runtime.call(
            "DeferredPlan",
            {"arguments": canonical},
            context,
        )

        assert direct.success is True
        assert direct.value == canonical
        assert deferred.success is True
        assert deferred.value["result"] == canonical
        assert {item["kind"] for item in deferred.value["argument_repairs"]} == {
            "unwrap_item_array",
            "coerce_integer_string",
            "normalize_property_name",
        }
        assert wrapped.success is True
        assert wrapped.value == canonical
        assert reviewed == [
            ("DeferredPlan", canonical),
            ("DeferredPlan", canonical),
            ("DeferredPlan", canonical),
        ]

        ambiguous = await runtime.call(
            "DeferredPlan",
            {
                "steps": {"item": canonical["steps"], "extra": []},
                "max_steps": 2,
            },
        )
        assert ambiguous.success is False
        assert "arguments.steps" in ambiguous.error

        deferred_invalid = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "DeferredPlan",
                "arguments": {
                    "steps": {"item": canonical["steps"], "extra": []},
                    "max_steps": 2,
                },
            },
        )
        assert deferred_invalid.success is True
        assert deferred_invalid.value["error"]["code"] == "invalid_arguments"
        assert "arguments.steps" in deferred_invalid.value["error"]["message"]

    run(scenario())


def test_toolbox_repairs_plugin_name_supplied_as_operation():
    async def scenario():
        registry = PluginRegistry()
        registry.register_plugin(
            Plugin(
                "browser_snapshot",
                "Capture the browser accessibility tree",
                {
                    "type": "object",
                    "properties": {
                        "max_elements": {"type": "integer", "minimum": 1},
                    },
                    "additionalProperties": False,
                },
                lambda arguments, _context: arguments,
            ),
            source="test",
        )
        runtime = PluginRuntime(registry)

        exact_result = await runtime.call(
            "toolbox",
            {
                "operation": "browser_snapshot",
                "name": "cyrene_browser",
            },
        )
        result = await runtime.call(
            "toolbox",
            {
                "operation": "browser_snapshot",
                "name": "cyrene_browser",
                "max_elements": "50",
            },
        )

        assert exact_result.success is True
        assert exact_result.value["operation"] == "invoke"
        assert exact_result.value["name"] == "browser_snapshot"
        assert exact_result.value["result"] == {}
        assert result.success is True
        assert result.value["operation"] == "invoke"
        assert result.value["name"] == "browser_snapshot"
        assert result.value["result"] == {"max_elements": 50}
        assert result.value["argument_repairs"] == [
            {
                "path": "arguments",
                "kind": "promote_operation_to_invocation",
                "detail": (
                    "operation->browser_snapshot;"
                    "previous_name=cyrene_browser"
                ),
            },
            {
                "path": "arguments.max_elements",
                "kind": "coerce_integer_string",
            }
        ]

    run(scenario())


def test_toolbox_resolves_pack_name_by_unique_plugin_schema_before_review():
    async def scenario():
        reviewed = []

        class CapturingHooks:
            async def pre_tool_use_batch(self, calls, *, permissions=()):
                reviewed.extend(
                    (name, dict(arguments)) for name, arguments in calls
                )
                return tuple(dict(arguments) for _name, arguments in calls)

            async def post_tool_use(self, *_args, **_kwargs):
                return ()

        registry = PluginRegistry()
        registry.register_pack(
            PluginPack(
                "cyrene_content",
                "Content tools",
                (
                    Plugin(
                        "read_tool_result",
                        "Read a previous result",
                        {
                            "type": "object",
                            "properties": {"content_ref": {"type": "string"}},
                            "required": ["content_ref"],
                            "additionalProperties": False,
                        },
                        lambda arguments, _context: arguments,
                    ),
                    Plugin(
                        "AnalyzeAttachment",
                        "Analyze an attachment",
                        {
                            "type": "object",
                            "properties": {
                                "path": {"type": "string"},
                                "prompt": {"type": "string"},
                            },
                            "required": ["path"],
                            "additionalProperties": False,
                        },
                        lambda arguments, _context: arguments,
                    ),
                    Plugin(
                        "WebFetch",
                        "Fetch a URL",
                        {
                            "type": "object",
                            "properties": {"url": {"type": "string"}},
                            "required": ["url"],
                            "additionalProperties": False,
                        },
                        lambda arguments, _context: arguments,
                    ),
                ),
            ),
            source="test",
        )
        runtime = PluginRuntime(registry)
        result = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "cyrene_content",
                "arguments": {
                    "path": "/tmp/upload.docx",
                    "prompt": "Find Shao's assignments",
                },
            },
            PluginContext(hooks=CapturingHooks()),
        )

        assert result.success is True
        assert result.value["name"] == "AnalyzeAttachment"
        assert result.value["pack"] == "cyrene_content"
        assert result.value["result"] == {
            "path": "/tmp/upload.docx",
            "prompt": "Find Shao's assignments",
        }
        assert result.value["argument_repairs"] == [
            {
                "path": "arguments.name",
                "kind": "resolve_pack_by_unique_schema",
                "detail": "cyrene_content->AnalyzeAttachment",
            }
        ]
        assert reviewed == [
            (
                "AnalyzeAttachment",
                {
                    "path": "/tmp/upload.docx",
                    "prompt": "Find Shao's assignments",
                },
            )
        ]

    run(scenario())


def test_toolbox_rejects_ambiguous_pack_schema_without_invoking_a_plugin():
    async def scenario():
        calls = []
        shared_schema = {
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
            "additionalProperties": False,
        }

        def handler(arguments, _context):
            calls.append(dict(arguments))
            return arguments

        registry = PluginRegistry()
        registry.register_pack(
            PluginPack(
                "ambiguous",
                "Ambiguous tools",
                (
                    Plugin("FirstMatch", "first", shared_schema, handler),
                    Plugin("SecondMatch", "second", shared_schema, handler),
                ),
            ),
            source="test",
        )
        result = await PluginRuntime(registry).call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "ambiguous",
                "arguments": {"value": "same"},
            },
        )

        assert result.success is False
        assert result.failure is not None
        assert result.failure.error_code == "plugin_pack_target_ambiguous"
        assert result.failure.retry_scope == "different_arguments"
        assert result.failure.circuit_scope == "none"
        assert result.failure.details == {
            "pack": "ambiguous",
            "candidates": ["FirstMatch", "SecondMatch"],
            "matches": ["FirstMatch", "SecondMatch"],
        }
        assert calls == []

    run(scenario())


def test_plugin_runtime_exposes_opted_in_public_handler_errors():
    async def scenario():
        registry = PluginRegistry(include_core=False)

        def fail(_arguments, _context):
            raise RuntimeError("surface_timeout: renderer did not respond")

        registry.register_plugin(
            Plugin(
                "PublicFailure",
                "public failure",
                {"type": "object", "properties": {}},
                fail,
                metadata={"public_errors": True},
            ),
            source="test",
        )

        result = await PluginRuntime(registry).call("PublicFailure", {})

        assert result.success is False
        assert result.error == "surface_timeout: renderer did not respond"

    run(scenario())


def test_runtime_revalidates_arguments_modified_by_hooks():
    async def scenario():
        executed = False

        class InvalidatingHooks:
            async def pre_tool_use_batch(self, _calls, *, permissions=()):
                return ({"value": "ok", "unexpected": True},)

        def handler(_arguments, _context):
            nonlocal executed
            executed = True

        registry = PluginRegistry(include_core=False)
        registry.register_pack(
            PluginPack(
                "test",
                "test",
                (
                    Plugin(
                        "Strict",
                        "strict",
                        {
                            "type": "object",
                            "properties": {"value": {"type": "string"}},
                            "required": ["value"],
                            "additionalProperties": False,
                        },
                        handler,
                    ),
                ),
            ),
            source="test",
        )

        result = await PluginRuntime(registry).call(
            "Strict",
            {"value": "ok"},
            PluginContext(hooks=InvalidatingHooks()),
        )

        assert result.success is False
        assert result.error.startswith("Invalid arguments")
        assert executed is False

    run(scenario())


def test_toolbox_reads_live_registry_and_refreshes_added_changed_and_deleted_packs(
    tmp_path,
):
    async def scenario():
        root = tmp_path / "plugin_impl"
        package = root / "live"
        package.mkdir(parents=True)
        initializer = package / "__init__.py"

        def write_pack(version: int) -> None:
            suffix_property = (
                ', "suffix": {"type": "string"}' if version == 2 else ""
            )
            initializer.write_text(
                f'''\
from cyrene.core.plugin import Plugin, PluginPack

def live(arguments, _context):
    return "version-{version}:" + arguments["value"] + arguments.get("suffix", "")

plugin_pack = PluginPack(
    id="live",
    description="Live reloadable tools version {version}",
    plugins=(Plugin(
        name="LiveTool",
        description="Live tool version {version}",
        input_schema={{
            "type": "object",
            "properties": {{"value": {{"type": "string"}}{suffix_property}}},
            "required": ["value"],
            "additionalProperties": False,
        }},
        handler=live,
    ),),
)
''',
                encoding="utf-8",
            )

        write_pack(1)
        registry = PluginRegistry()
        assert registry.load_directory(root) == ()
        runtime = PluginRuntime(registry)

        direct_names = {
            definition["function"]["name"]
            for definition in registry.direct_tool_definitions()
        }
        assert direct_names == {"Bash", "Read", "Write", "toolbox", "load_context", "unload_context", "append_context", "replace_context", "switch_context", "edit_context_catalog", "search_context"}

        listing = await runtime.call("toolbox", {"operation": "list"})
        assert listing.success is True
        assert listing.value["standalone_tools"] == []
        assert listing.value["packs"] == ["live"]

        first = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "LiveTool",
                "arguments": {"value": "one"},
            },
        )
        assert first.success is True
        assert first.value["result"] == "version-1:one"

        write_pack(2)
        description = await runtime.call(
            "toolbox",
            {"operation": "describe", "name": "live"},
        )
        assert description.success is True
        current = description.value["plugins"][0]
        assert current["description"] == "Live tool version 2"
        assert set(current["input_schema"]["properties"]) == {"value", "suffix"}

        second = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "LiveTool",
                "arguments": {"value": "two", "suffix": "!"},
            },
        )
        assert second.success is True
        assert second.value["result"] == "version-2:two!"

        shutil.rmtree(package)
        removed = await runtime.call("toolbox", {"operation": "list"})
        assert removed.success is True
        assert removed.value["packs"] == []
        assert removed.value["standalone_tools"] == []
        unavailable = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "LiveTool",
                "arguments": {"value": "three"},
            },
        )
        assert unavailable.success is False
        assert unavailable.failure.error_code == "toolbox_invalid_target"
        assert unavailable.failure.circuit_scope == "none"
        assert "toolbox.list" in unavailable.error

    run(scenario())


def test_runtime_uses_tree_permission_and_post_tool_hooks(tmp_path):
    async def scenario():
        reviewed = []
        observed_reviews = []
        executed = []
        posted = []

        async def permission_model(_system, request):
            reviewed.append(request)
            allowed = request["tools"][0]["arguments"].get("value") != "blocked"
            return {"approve": allowed, "rationale": "allowed" if allowed else "denied"}

        async def observe_review(events, decisions):
            observed_reviews.append((events, decisions))

        reviewer = PermissionReviewPlugin(
            permission_model,
            user_request=lambda _event: "Run the echo tool",
            on_review=observe_review,
        )
        store = ContextStoreRouter(tmp_path / "context")
        tree = store.create_tree(
            tree_id="tree",
            root_id="root",
            initial_hooks=(reviewer.registration(),),
        )
        hooks = store.hooks_for(tree.id)
        hooks.register(POST_TOOL_USE, lambda event: posted.append(event.payload))

        async def echo(arguments, _context):
            executed.append(arguments["value"])
            return arguments["value"]

        registry = PluginRegistry(include_core=False)
        registry.register_pack(
            PluginPack(
                "test",
                "test pack",
                (
                    Plugin(
                        "Echo",
                        "Echo a value",
                        {"type": "object"},
                        echo,
                    ),
                ),
            ),
            source="test",
        )
        runtime = PluginRuntime(registry)
        context = PluginContext(
            tree=store,
            tree_id=tree.id,
            node_id=tree.root_id,
            hooks=hooks,
        )

        allowed = await runtime.call("Echo", {"value": "allowed"}, context)
        blocked = await runtime.call("Echo", {"value": "blocked"}, context)

        assert allowed.success is True
        assert allowed.value == "allowed"
        assert blocked.success is False
        assert blocked.error == "denied"
        assert executed == ["allowed"]
        assert [item["tools"][0]["arguments"]["value"] for item in reviewed] == [
            "allowed",
            "blocked",
        ]
        assert all(item["user_request"] == "Run the echo tool" for item in reviewed)
        assert [items[1][0].approve for items in observed_reviews] == [True, False]
        assert [items[1][0].rationale for items in observed_reviews] == [
            "allowed",
            "denied",
        ]
        assert len(posted) == 1
        assert posted[0]["result"]["value"] == "allowed"
        store.close()

    run(scenario())


def test_runtime_skips_permission_review_for_explicitly_exempt_tool(tmp_path):
    async def scenario():
        reviewed = []

        async def permission_model(_system, request):
            reviewed.append(request)
            return {"approve": True, "rationale": "allowed"}

        reviewer = PermissionReviewPlugin(permission_model)
        store = ContextStoreRouter(tmp_path / "context")
        tree = store.create_tree(
            tree_id="tree",
            root_id="root",
            initial_hooks=(reviewer.registration(),),
        )
        registry = PluginRegistry(include_core=False)
        registry.register_plugin(
            Plugin(
                "Progress",
                "Publish progress",
                {"type": "object"},
                lambda _arguments, _context: "sent",
                metadata={"permission_review": False},
            ),
            source="test",
        )

        result = await PluginRuntime(registry).call(
            "Progress",
            {},
            PluginContext(hooks=store.hooks_for(tree.id)),
        )

        assert result.success is True
        assert result.value == "sent"
        assert reviewed == []
        store.close()

    run(scenario())


def test_permission_plugin_reviews_only_declared_boundaries(tmp_path):
    async def scenario():
        reviewed = []

        async def permission_model(_system, request):
            reviewed.append(request)
            return {"approve": True, "rationale": "approved elevation"}

        def policy(event):
            payload = event.payload if isinstance(event.payload, dict) else {}
            if payload.get("permission") is None:
                return PermissionRequirement("allow", "inside workspace")
            return PermissionRequirement("review")

        reviewer = PermissionReviewPlugin(permission_model, policy=policy)
        store = ContextStoreRouter(tmp_path / "context")
        tree = store.create_tree(
            tree_id="tree",
            root_id="root",
            initial_hooks=(reviewer.registration(),),
        )
        registry = PluginRegistry(include_core=False)
        registry.register_plugin(
            Plugin(
                "ScopedWrite",
                "write",
                {"type": "object"},
                lambda arguments, _context: arguments["path"],
                permission_boundary=lambda arguments, _context: (
                    None
                    if arguments["path"] == "inside.txt"
                    else {
                        "kind": "write_permission_request",
                        "path_hint": arguments["path"],
                    }
                ),
            ),
            source="test",
        )
        context = PluginContext(hooks=store.hooks_for(tree.id))

        inside = await PluginRuntime(registry).call(
            "ScopedWrite", {"path": "inside.txt"}, context
        )
        outside = await PluginRuntime(registry).call(
            "ScopedWrite", {"path": "/outside.txt"}, context
        )

        assert inside.success is True
        assert outside.success is True
        assert [item["tools"][0]["arguments"]["path"] for item in reviewed] == [
            "/outside.txt"
        ]
        store.close()

    run(scenario())


def test_permission_confirmation_becomes_durable_pending_tool_result(tmp_path):
    async def scenario():
        async def permission_model(_system, _request):
            raise AssertionError("human-only boundary must not call the reviewer")

        question = {
            "status": "awaiting_user",
            "question_id": "permission_exact",
            "kind": "destructive_confirmation",
            "text": "Allow deletion?",
            "options": ["允许这次", "拒绝"],
            "allow_custom": False,
            "permission": {"fingerprint": "exact"},
        }
        reviewer = PermissionReviewPlugin(
            permission_model,
            policy=lambda _event: PermissionRequirement(
                "confirm", "human required", question
            ),
        )
        store = ContextStoreRouter(tmp_path / "context")
        tree = store.create_tree(
            tree_id="tree",
            root_id="root",
            initial_hooks=(reviewer.registration(),),
        )
        registry = PluginRegistry(include_core=False)
        registry.register_plugin(
            Plugin(
                "Delete",
                "delete",
                {"type": "object"},
                lambda _arguments, _context: "deleted",
                permission_boundary=lambda _arguments, _context: {
                    "kind": "destructive_confirmation"
                },
            ),
            source="test",
        )

        result = await PluginRuntime(registry).call(
            "Delete",
            {},
            PluginContext(hooks=store.hooks_for(tree.id)),
        )

        assert result.success is True
        assert result.value == question
        store.close()

    run(scenario())


def test_toolbox_dispatches_hooks_once_for_the_actual_target(tmp_path):
    async def scenario():
        reviewed = []
        posted = []

        async def permission_model(_system, request):
            reviewed.append(request)
            return {"approve": True, "rationale": "allowed"}

        reviewer = PermissionReviewPlugin(permission_model)
        store = ContextStoreRouter(tmp_path / "toolbox-context")
        tree = store.create_tree(
            tree_id="tree",
            root_id="root",
            initial_hooks=(reviewer.registration(),),
        )
        hooks = store.hooks_for(tree.id)
        hooks.register(POST_TOOL_USE, lambda event: posted.append(event.payload))
        registry = PluginRegistry()
        registry.register_plugin(
            Plugin(
                "DeferredEcho",
                "Echo a deferred value",
                {
                    "type": "object",
                    "properties": {"value": {"type": "string"}},
                    "required": ["value"],
                    "additionalProperties": False,
                },
                lambda arguments, _context: arguments["value"],
            ),
            source="test",
        )

        result = await PluginRuntime(registry).call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "DeferredEcho",
                "arguments": {"value": "hello"},
            },
            PluginContext(
                tree=store,
                tree_id=tree.id,
                node_id=tree.root_id,
                hooks=hooks,
            ),
        )

        assert result.success is True
        assert result.value["result"] == "hello"
        assert [item["tools"][0]["name"] for item in reviewed] == ["DeferredEcho"]
        assert [item["tool"]["name"] for item in posted] == ["DeferredEcho"]
        store.close()

    run(scenario())


def test_batch_runs_concurrently_but_returns_model_call_order():
    async def scenario():
        active = 0
        peak = 0

        async def delayed(arguments, _context):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(arguments["delay"])
                return arguments["value"]
            finally:
                active -= 1

        registry = PluginRegistry(include_core=False)
        registry.register_pack(
            PluginPack(
                "batch",
                "batch",
                (
                    Plugin(
                        "Delay",
                        "Delay",
                        {"type": "object"},
                        delayed,
                        allow_parallel=True,
                    ),
                ),
            ),
            source="test",
        )
        runner = PluginBatchRunner(PluginRuntime(registry))
        results = await runner.run(
            (
                PluginCall("Delay", {"delay": 0.03, "value": "first"}, id="first"),
                PluginCall("Delay", {"delay": 0.0, "value": "second"}, id="second"),
            )
        )

        assert peak == 2
        assert [result.call_id for result in results] == ["first", "second"]
        assert [result.value for result in results] == ["first", "second"]

    run(scenario())


def test_batch_reviews_all_tools_in_one_permission_model_call(tmp_path):
    async def scenario():
        review_finished = []
        executed = []
        model_calls = 0

        async def permission_model(_system, request):
            nonlocal model_calls
            model_calls += 1
            await asyncio.sleep(0.01)
            values = [tool["arguments"]["value"] for tool in request["tools"]]
            review_finished.extend(values)
            return {
                "decisions": [
                    {
                        "index": index,
                        "approve": value != "b",
                        "rationale": "reviewed",
                    }
                    for index, value in enumerate(values)
                ]
            }

        async def echo(arguments, _context):
            assert sorted(review_finished) == ["a", "b", "c"]
            executed.append(arguments["value"])
            return arguments["value"]

        store = ContextStoreRouter(tmp_path / "context")
        reviewer = PermissionReviewPlugin(permission_model)
        tree = store.create_tree(
            tree_id="tree",
            root_id="root",
            initial_hooks=(reviewer.registration(),),
        )
        registry = PluginRegistry(include_core=False)
        registry.register_pack(
            PluginPack(
                "test",
                "test",
                (
                    Plugin(
                        "Echo",
                        "Echo",
                        {"type": "object"},
                        echo,
                        allow_parallel=True,
                    ),
                ),
            ),
            source="test",
        )
        runner = PluginBatchRunner(PluginRuntime(registry))
        results = await runner.run(
            (
                PluginCall("Echo", {"value": "a"}, id="a"),
                PluginCall("Echo", {"value": "b"}, id="b"),
                PluginCall("Echo", {"value": "c"}, id="c"),
            ),
            PluginContext(hooks=store.hooks_for(tree.id)),
        )

        assert model_calls == 1
        assert review_finished == ["a", "b", "c"]
        assert sorted(executed) == ["a", "c"]
        assert [result.success for result in results] == [True, False, True]
        assert results[1].error == "reviewed"
        store.close()

    run(scenario())


def test_batch_permission_decisions_require_each_index_exactly_once():
    with pytest.raises(ValueError, match="invalid index"):
        PermissionReviewPlugin._parse_batch(
            {
                "decisions": [
                    {"index": 0, "approve": True, "rationale": "ok"},
                    {"index": 0, "approve": False, "rationale": "duplicate"},
                ]
            },
            expected=2,
        )


def test_batch_limits_parallel_tools_to_eight_and_serial_plugins_are_barriers():
    async def scenario():
        active = 0
        peak = 0
        order = []

        async def parallel(arguments, _context):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0.01)
                order.append(arguments["value"])
                return arguments["value"]
            finally:
                active -= 1

        async def serial(arguments, _context):
            assert active == 0
            order.append(arguments["value"])
            return arguments["value"]

        registry = PluginRegistry(include_core=False)
        registry.register_pack(
            PluginPack(
                "test",
                "test",
                (
                    Plugin(
                        "Parallel",
                        "Parallel",
                        {"type": "object"},
                        parallel,
                        allow_parallel=True,
                    ),
                    Plugin(
                        "Serial",
                        "Serial",
                        {"type": "object"},
                        serial,
                        allow_parallel=False,
                    ),
                ),
            ),
            source="test",
        )
        runner = PluginBatchRunner(PluginRuntime(registry))
        calls = [
            PluginCall("Parallel", {"value": f"p{index}"}, id=f"p{index}")
            for index in range(10)
        ]
        calls.append(PluginCall("Serial", {"value": "serial"}, id="serial"))
        calls.extend(
            PluginCall("Parallel", {"value": f"tail{index}"}, id=f"tail{index}")
            for index in range(2)
        )
        results = await runner.run(calls)

        assert peak == 8
        assert order.index("serial") == 10
        assert [result.call_id for result in results] == [call.id for call in calls]

    run(scenario())


def test_tool_plugin_defines_its_runtime_timeout():
    async def scenario():
        async def slow(_arguments, _context):
            await asyncio.sleep(0.05)
            return "late"

        registry = PluginRegistry(include_core=False)
        registry.register_pack(
            PluginPack(
                "test",
                "test",
                (
                    Plugin(
                        "Slow",
                        "Slow",
                        {"type": "object"},
                        slow,
                        timeout_seconds=0.01,
                    ),
                ),
            ),
            source="test",
        )
        result = (
            await PluginBatchRunner(PluginRuntime(registry)).run(
                (PluginCall("Slow", {}, id="slow"),)
            )
        )[0]

        assert result.success is False
        assert result.error == "Plugin timed out after 0.01 seconds."

    run(scenario())


def test_fixed_read_write_and_bash_plugins(tmp_path):
    async def scenario():
        runtime = PluginRuntime(PluginRegistry())
        context = PluginContext(workspace=tmp_path)

        written = await runtime.call(
            "Write",
            {"path": "nested/file.txt", "content": "hello"},
            context,
        )
        read = await runtime.call("Read", {"path": "nested/file.txt"}, context)
        command = f'"{sys.executable}" -c "print(123)"'
        shell = await runtime.call("Bash", {"command": command}, context)

        assert written.success is True
        assert read.value == "hello"
        assert shell.success is True
        assert shell.value["exit_code"] == 0
        assert shell.value["stdout"].strip() == "123"

    run(scenario())


def test_read_only_context_filters_and_enforces_tool_execution(tmp_path):
    async def scenario():
        registry = PluginRegistry()
        runtime = PluginRuntime(registry)
        context = PluginContext(
            workspace=tmp_path,
            data={"run_context": {"read_only": True}},
        )
        target = tmp_path / "existing.txt"
        target.write_text("safe to inspect", encoding="utf-8")

        assert {
            definition["function"]["name"]
            for definition in registry.direct_tool_definitions(read_only=True)
        } == {"Read", "toolbox", "load_context", "unload_context", "append_context", "replace_context", "switch_context", "edit_context_catalog", "search_context"}
        read = await runtime.call("Read", {"path": "existing.txt"}, context)
        write = await runtime.call(
            "Write",
            {"path": "blocked.txt", "content": "must not be written"},
            context,
        )

        assert read.success is True
        assert read.value == "safe to inspect"
        assert write.success is False
        assert not (tmp_path / "blocked.txt").exists()

    run(scenario())


def test_filesystem_plugins_follow_toolbox_list_describe_invoke_chain(tmp_path):
    async def scenario():
        workspace = tmp_path / "workspace"
        source = workspace / "src"
        source.mkdir(parents=True)
        target = source / "example.py"
        target.write_text(
            "def greeting():\n    return 'hello'\n",
            encoding="utf-8",
        )
        (source / "notes.txt").write_text("hello from notes\n", encoding="utf-8")

        registry = PluginRegistry()
        plugin_directory = tmp_path / "standalone_plugins"
        plugin_directory.mkdir()
        for name in ("edit.py", "glob.py", "grep.py"):
            shutil.copy2(CANONICAL_PLUGIN_DIRECTORY / name, plugin_directory / name)
        (plugin_directory / "sample_discoverable.py").write_text(
            "from cyrene.core.plugin import Plugin\n"
            "plugin = Plugin(\n"
            "    name='SampleDiscoverable',\n"
            "    description='Discoverable standalone tool.',\n"
            "    input_schema={'type': 'object', 'properties': {'label': {'type': 'string'}}, 'required': ['label']},\n"
            "    handler=lambda args, ctx: f\"seen:{args['label']}\",\n"
            ")\n",
            encoding="utf-8",
        )
        assert registry.load_directory(plugin_directory) == ()
        assert {
            definition["function"]["name"]
            for definition in registry.direct_tool_definitions()
        } == {
            "Bash", "Read", "Write", "Edit", "Glob", "Grep",
            "toolbox", "load_context", "unload_context", "append_context",
            "replace_context", "switch_context", "edit_context_catalog", "search_context",
        }
        read_only_direct = {
            definition["function"]["name"]
            for definition in registry.direct_tool_definitions(read_only=True)
        }
        assert {"Read", "Glob", "Grep"} <= read_only_direct
        assert "Edit" not in read_only_direct
        runtime = PluginRuntime(registry)
        context = PluginContext(workspace=workspace)

        listing = await runtime.call(
            "toolbox",
            {"operation": "list"},
            context,
        )
        assert listing.success is True
        assert listing.value["packs"] == []
        assert listing.value["standalone_tools"] == ["SampleDiscoverable"]

        described = await runtime.call(
            "toolbox",
            {"operation": "describe", "names": ["SampleDiscoverable"]},
            context,
        )
        assert described.success is True
        descriptions = {
            item["name"]: item for item in described.value["plugins"]
        }
        assert set(descriptions) == {"SampleDiscoverable"}
        assert descriptions["SampleDiscoverable"]["pack"] is None
        assert descriptions["SampleDiscoverable"]["input_schema"]["required"] == ["label"]

        invoked = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "SampleDiscoverable",
                "arguments": {"label": "ok"},
            },
            context,
        )
        assert invoked.success is True
        assert invoked.value["result"] == "seen:ok"

        globbed = await runtime.call(
            "Glob",
            {"pattern": "**/*.py"},
            context,
        )
        assert globbed.success is True
        assert globbed.value == "src/example.py"

        grepped = await runtime.call(
            "Grep",
            {
                "pattern": "return 'hello'",
                "path": "src",
                "glob": "*.py",
            },
            context,
        )
        assert grepped.success is True
        assert grepped.value == "src/example.py:2:    return 'hello'"

        edited = await runtime.call(
            "Edit",
            {
                "path": "src/example.py",
                "old_string": "return 'hello'",
                "new_string": "return 'hello plugin'",
            },
            context,
        )
        assert edited.success is True
        assert edited.value == f"Edited {target}. Replacements: 1"
        assert "return 'hello plugin'" in target.read_text(encoding="utf-8")

    run(scenario())


def test_minimax_model_pack_uses_openai_tool_call_shape(tmp_path, monkeypatch):
    async def scenario():
        requests = []

        async def respond(request: httpx.Request) -> httpx.Response:
            if request.method == "GET":
                requests.append({
                    "method": "GET",
                    "url": str(request.url),
                    "authorization": request.headers.get("Authorization", ""),
                })
                return httpx.Response(
                    200,
                    json={
                        "object": "list",
                        "data": [
                            {"id": "MiniMax-M2.7", "owned_by": "minimax"},
                            {"id": "MiniMax-M2.7-highspeed", "owned_by": "minimax"},
                        ],
                    },
                )
            requests.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "id": "response-1",
                    "model": "MiniMax-M2.7",
                    "usage": {
                        "prompt_tokens": 21,
                        "completion_tokens": 8,
                        "prompt_tokens_details": {"cached_tokens": 14},
                    },
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "reasoning_details": [
                                    {"type": "reasoning.text", "text": "Need a file."}
                                ],
                                "tool_calls": [
                                    {
                                        "id": "call-read",
                                        "type": "function",
                                        "function": {
                                            "name": "Read",
                                            "arguments": '{"path":"README.md"}',
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                },
            )

        registry = PluginRegistry(include_core=False)
        plugin_directory = tmp_path / "model_plugins"
        plugin_directory.mkdir()
        model_pack = _model_plugin_pack()
        shutil.copytree(model_pack, plugin_directory / model_pack.name)
        for name in ("edit.py", "glob.py", "grep.py"):
            shutil.copy2(CANONICAL_PLUGIN_DIRECTORY / name, plugin_directory / name)
        failures = registry.load_directory(plugin_directory)
        assert failures == ()
        assert registry.resolve("MiniMax").kind == "model"
        assert {
            item.plugin.name
            for item in registry.list_plugins()
            if item.plugin.kind == "model"
        } == {
            "AMDGPUCloud",
            "AliyunBailian",
            "Anthropic",
            "CodexOAuth",
            "DeepSeek",
            "GLM",
            "Gemini",
            "Kimi",
            "LocalONNX",
            "MiniMax",
            "Ollama",
            "OpenAI",
            "OpenAICompatible",
            "OpenCodeGo",
            "OpenRouter",
        }
        assert registry.resolve("MiniMax").metadata["provider"]["id"] == "minimax"
        assert {
            definition["function"]["name"]
            for definition in registry.tool_definitions()
        } == {"Edit", "Glob", "Grep"}

        store = ContextStoreRouter(tmp_path / "context")
        tree = store.create_tree({"role": "system"}, tree_id="tree", root_id="root")
        result = await PluginRuntime(registry).call(
            "MiniMax",
            {
                "messages": [{"role": "user", "content": "Read the file"}],
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "Read",
                            "description": "Read",
                            "parameters": {"type": "object"},
                        },
                    }
                ],
                "tool_choice": {
                    "type": "function",
                    "function": {"name": "Read"},
                },
            },
            PluginContext(
                tree=store,
                tree_id=tree.id,
                node_id=tree.root_id,
                data={
                    "http_transport": httpx.MockTransport(respond),
                    "model_call_kind": "agent",
                    "model_connection": {
                        "base_url": "https://minimax.test/v1",
                        "api_key": "test-key",
                    },
                },
            ),
        )

        assert result.success is True
        assert result.value["reasoning"] == "Need a file."
        assert result.value["tool_calls"] == [
            {
                "id": "call-read",
                "type": "function",
                "function": {
                    "name": "Read",
                    "arguments": '{"path":"README.md"}',
                },
            }
        ]
        assert requests[0]["model"] == "MiniMax-M2.7"
        assert requests[0]["tool_choice"] == {
            "type": "function",
            "function": {"name": "Read"},
        }
        assert requests[0]["reasoning_split"] is True
        assert result.value["usage_observation"]["cached_prompt_tokens"] == 14
        assert result.value["usage_observation"]["cache_hit_rate"] == 14 / 21
        observations = [
            node.value
            for node in store.get_subtree(tree.id, tree.root_id)
            if isinstance(node.value, dict)
            and node.value.get("role") == "model_observation"
        ]
        assert len(observations) == 1
        assert observations[0]["call_kind"] == "agent"
        assert observations[0]["usage"]["cached_prompt_tokens"] == 14

        discovered = await PluginRuntime(registry).call(
            "MiniMax",
            {"operation": "list_models"},
            PluginContext(data={
                "http_transport": httpx.MockTransport(respond),
                "model_connection": {
                    "base_url": "https://minimax.test/v1",
                    "api_key": "test-key",
                },
            }),
        )
        assert discovered.success is True
        assert [item["id"] for item in discovered.value["models"]] == [
            "MiniMax-M2.7",
            "MiniMax-M2.7-highspeed",
        ]
        assert requests[-1]["url"] == "https://minimax.test/v1/models"

        monkeypatch.setenv("OPENAI_API_KEY", "must-not-leak")
        generic_discovered = await PluginRuntime(registry).call(
            "OpenAICompatible",
            {"operation": "list_models"},
            PluginContext(data={
                "http_transport": httpx.MockTransport(respond),
                "model_connection": {
                    "adapter": "openai_compatible",
                    "base_url": "https://custom-provider.test/v1",
                    "api_key": "",
                },
            }),
        )
        assert generic_discovered.success is True
        assert requests[-1]["url"] == "https://custom-provider.test/v1/models"
        assert requests[-1]["authorization"] == ""
        store.close()

    run(scenario())


def test_aliyun_bailian_model_plugin_discovers_paginated_catalog():
    from cyrene.plugins.builtin.cyrene_model.aliyun_bailian import (
        ALIYUN_BAILIAN_PLUGIN,
    )

    async def scenario():
        requests = []

        async def respond(request: httpx.Request) -> httpx.Response:
            requests.append({
                "url": str(request.url),
                "authorization": request.headers.get("Authorization", ""),
            })
            page_no = int(request.url.params.get("page_no", "1"))
            model = "qwen-plus" if page_no == 1 else "qwen-vl-plus"
            modalities = ["Text"] if page_no == 1 else ["Text", "Image"]
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "output": {
                        "total": 2,
                        "page_no": page_no,
                        "page_size": 1,
                        "models": [{
                            "model": model,
                            "name": model,
                            "capabilities": ["TG" if page_no == 1 else "VU"],
                            "inference_metadata": {
                                "request_modality": modalities,
                                "response_modality": ["Text"],
                            },
                        }],
                    },
                },
            )

        registry = PluginRegistry(include_core=False)
        registry.register_plugin(ALIYUN_BAILIAN_PLUGIN, source="test")
        discovered = await PluginRuntime(registry).call(
            "AliyunBailian",
            {"operation": "list_models"},
            PluginContext(data={
                "http_transport": httpx.MockTransport(respond),
                "model_connection": {
                    "base_url": (
                        "https://workspace.cn-beijing.maas.aliyuncs.com"
                        "/compatible-mode/v1"
                    ),
                    "api_key": "bailian-key",
                },
            }),
        )

        assert discovered.success is True
        assert [item["id"] for item in discovered.value["models"]] == [
            "qwen-plus",
            "qwen-vl-plus",
        ]
        assert requests == [
            {
                "url": (
                    "https://workspace.cn-beijing.maas.aliyuncs.com/api/v1/models"
                    "?page_no=1&page_size=100"
                ),
                "authorization": "Bearer bailian-key",
            },
            {
                "url": (
                    "https://workspace.cn-beijing.maas.aliyuncs.com/api/v1/models"
                    "?page_no=2&page_size=1"
                ),
                "authorization": "Bearer bailian-key",
            },
        ]

    run(scenario())


def test_model_provider_retries_mixed_transport_failures_before_streaming(monkeypatch):
    monkeypatch.setattr("cyrene.plugins.builtin.cyrene_model._shared.MODEL_CONNECT_RETRY_DELAY_SECONDS", 0)
    async def scenario():
        from cyrene.plugins.builtin.cyrene_model._shared import (
            ModelProvider,
            complete_model,
        )

        attempts = 0

        async def respond(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise httpx.ConnectError("temporary disconnect", request=request)
            if attempts < 4:
                raise httpx.RemoteProtocolError(
                    "server disconnected before responding",
                    request=request,
                )
            return httpx.Response(
                200,
                json={
                    "id": "response-retried",
                    "model": "MiniMax-M3",
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1},
                    "choices": [{
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "ok"},
                    }],
                },
            )

        result = await complete_model(
            {
                "messages": [{"role": "user", "content": "hello"}],
                "model": "MiniMax-M3",
            },
            PluginContext(data={
                "http_transport": httpx.MockTransport(respond),
                "model_connection": {
                    "base_url": "https://minimax.test/v1",
                    "api_key": "test-key",
                },
            }),
            ModelProvider(
                id="minimax",
                name="MiniMax",
                plugin_name="MiniMax",
                adapter="openai",
                default_base_url="https://minimax.test/v1",
            ),
        )

        assert attempts == 4
        assert result["content"] == "ok"

    run(scenario())


@pytest.mark.parametrize('bad_request', [
    {'operation': 'describe', 'name': 'missing'},
    {'operation': 'describe'},
    {'operation': 'invoke', 'name': 'missing'},
    {'operation': 'invoke'},
    {'operation': 'describe', 'name': 'Read'},
])
def test_toolbox_recovers_from_invalid_target_in_same_run(bad_request):
    async def scenario():
        registry = PluginRegistry()
        registry.register_plugin(Plugin(
            name='AuditEcho', description='Echo', input_schema={'type': 'object'},
            handler=lambda args, ctx: {'echo': True},
        ), source='test')
        runtime = PluginRuntime(registry)
        context = PluginContext(data={'run_id': 'recover'})
        failed = await runtime.call('toolbox', bad_request, context)
        assert failed.failure.retry_scope == 'different_arguments'
        assert failed.failure.circuit_scope == 'none'
        listing = await runtime.call('toolbox', {'operation': 'list'}, context)
        assert listing.success
        described = await runtime.call('toolbox', {'operation': 'describe', 'name': 'AuditEcho'}, context)
        assert described.success
        invoked = await runtime.call('toolbox', {'operation': 'invoke', 'name': 'AuditEcho'}, context)
        assert invoked.value['result'] == {'echo': True}
    run(scenario())


def test_target_failure_does_not_close_toolbox_discovery():
    async def scenario():
        def fail(args, ctx):
            raise RuntimeError('target unavailable')
        registry = PluginRegistry()
        registry.register_plugin(Plugin(
            name='AuditFailure', description='Failure', input_schema={'type': 'object'}, handler=fail,
        ), source='test')
        runtime = PluginRuntime(registry)
        context = PluginContext(data={'run_id': 'target-failure'})
        invoked = await runtime.call('toolbox', {'operation': 'invoke', 'name': 'AuditFailure'}, context)
        assert invoked.value['error']['error_code'] == 'plugin_execution_failed'
        assert (await runtime.call('toolbox', {'operation': 'list'}, context)).success
        assert (await runtime.call('toolbox', {'operation': 'describe', 'name': 'AuditFailure'}, context)).success
    run(scenario())


def test_plugin_source_and_registry_skip_symlink_cycles(tmp_path):
    from cyrene.core.plugin.source import has_python_source, python_source_signature

    plugins_dir = tmp_path / "plugins"
    pack_dir = plugins_dir / "cyclic_pack"
    sub_dir = pack_dir / "sub"
    sub_dir.mkdir(parents=True)
    external_dir = tmp_path / "external_shared"
    external_dir.mkdir()
    (external_dir / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (pack_dir / "__init__.py").write_text(
        "from cyrene.core.plugin import PluginPack\n"
        "plugin_pack = PluginPack(\n"
        "    id='cyclic_pack',\n"
        "    description='Pack with symlink cycles',\n"
        "    plugins=(),\n"
        ")\n",
        encoding="utf-8",
    )
    (pack_dir / "self_loop").symlink_to(pack_dir)
    (sub_dir / "ancestor_loop").symlink_to(pack_dir)
    (sub_dir / "sub_loop").symlink_to(sub_dir)
    (sub_dir / "broken_link").symlink_to(pack_dir / "nonexistent_target")
    (sub_dir / "valid_link").symlink_to(external_dir)

    assert has_python_source(pack_dir) is True
    sig = python_source_signature(pack_dir)
    assert isinstance(sig, str) and len(sig) == 64

    empty_cyclic = tmp_path / "empty_cyclic"
    empty_cyclic.mkdir()
    (empty_cyclic / "loop").symlink_to(empty_cyclic)
    assert has_python_source(empty_cyclic) is False
    assert python_source_signature(empty_cyclic) is None

    registry = PluginRegistry()
    failures = registry.load_directory(plugins_dir)
    assert failures == ()
    assert any(pack.id == "cyclic_pack" for pack in registry.list_packs())
