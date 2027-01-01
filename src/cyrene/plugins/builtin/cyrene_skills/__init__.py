"""Editable Cyrene skills Plugin pack."""

from types import ModuleType
from typing import Any

from cyrene.core.plugin import Plugin, PluginPack
from cyrene.plugins.context import PluginApplicationContext

from . import (
    install_skill,
    list_skills,
    load_skill,
    read_skill_resource,
    save_skill,
    search_skills,
    uninstall_skill,
)
from .skill_context import setup_skill_context


def application_setup(context: PluginApplicationContext) -> None:
    from .application import setup_application

    setup_application(context)


def _plugin(module: ModuleType) -> Plugin:
    function = module.TOOL_DEF["function"]
    name = str(function["name"])
    metadata: dict[str, Any] = dict(getattr(module, "TOOL_METADATA", {}))
    if name in {"InstallSkill", "SaveSkill", "UninstallSkill"}:
        metadata["main_only"] = True
    return Plugin(
        name=name,
        description=str(function.get("description") or ""),
        input_schema=dict(
            function.get("parameters")
            or {"type": "object", "properties": {}}
        ),
        handler=module.handler,
        permission_boundary=getattr(module, "permission_boundary", None),
        allow_parallel=bool(
            metadata.get(
                "allow_parallel",
                not metadata.get("requires_order", True),
            )
        ),
        timeout_seconds=float(metadata.get("timeout_seconds", 180.0)),
        metadata=metadata,
    )


plugin_pack = PluginPack(
    id="cyrene_skills",
    description="Install, save, inspect, load, and distill Cyrene SKILL.md workflows.",
    plugins=tuple(
        _plugin(module)
        for module in (
            install_skill,
            save_skill,
            uninstall_skill,
            list_skills,
            search_skills,
            load_skill,
            read_skill_resource,
        )
    ),
    setup=setup_skill_context,
    application_setup=application_setup,
    metadata={
        "i18n": {
            "en": {
                "name": "Skills",
                "description": "Install, save, inspect, load, and distill Cyrene skills.",
            },
            "zh": {
                "name": "技能",
                "description": "安装、保存、检查、加载并提炼 Cyrene 技能。",
            },
        }
    },
)

__all__ = ["application_setup", "plugin_pack"]
