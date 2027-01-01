"""SessionStart progressive disclosure hook for Cyrene Skills."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cyrene.core.hook import SESSION_START, HookEvent
from cyrene.core.plugin import PluginSetupContext
from cyrene.localization import app_language

from .skills import build_skill_prompt_block, skill_session_fingerprint


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _resolve_project_id(data: Mapping[str, Any], tree_id: str) -> str:
    direct = str(
        data.get("project_id")
        or _mapping(data.get("run_context")).get("project_id")
        or ""
    ).strip()
    if direct:
        return direct
    session_id = str(
        data.get("session_id")
        or _mapping(data.get("run_context")).get("session_id")
        or tree_id
        or ""
    ).strip()
    if not session_id:
        return ""
    try:
        from cyrene.workbench.sessions.context import (
            resolve_workbench_project_id_for_data_key,
            resolve_workbench_session_scope,
        )

        scope = resolve_workbench_session_scope(session_id)
        project_id = str(scope.get("project_id") or "").strip()
        if project_id:
            return project_id
        project_key = str(scope.get("project_key") or "").strip()
        if project_key:
            return str(resolve_workbench_project_id_for_data_key(project_key) or "").strip()
    except Exception:
        pass
    return ""


@dataclass(slots=True)
class SkillContextHooks:
    """Expose enabled Skills progressively at SessionStart with cache invalidation."""

    setup: PluginSetupContext

    @property
    def project_id(self) -> str:
        return _resolve_project_id(self.setup.data, str(self.setup.tree_id or ""))

    @property
    def language(self) -> str:
        raw = str(
            self.setup.data.get("language")
            or _mapping(self.setup.data.get("run_context")).get("language")
            or ""
        ).strip()
        return raw or app_language()

    async def on_session_start(self, _event: HookEvent) -> dict[str, str]:
        block = build_skill_prompt_block(
            project_id=self.project_id or None,
            language=self.language,
        )
        if not block:
            return {}
        return {
            "context": block,
            "context_kind": "learned_skills",
            "context_source": "cyrene_skills",
        }

    async def session_start_cache_fingerprint(
        self,
        _event: HookEvent,
    ) -> list[tuple[str, str, str, str]]:
        return skill_session_fingerprint(project_id=self.project_id or None)


def setup_skill_context(context: PluginSetupContext) -> None:
    """Attach progressive Skill disclosure to the main Agent's conversation tree."""
    if str(context.agent_id or "main") != "main":
        return
    if context.data.get("boost_group_id") or context.data.get("assistant_owner_session_id"):
        return
    hooks = SkillContextHooks(context)
    hook_id = "cyrene-skills-context-session-start"
    plugin_id = "cyrene_skills.context.session-start"
    existing = {hook.id for hook in context.hooks.list()}
    if hook_id in existing:
        context.hooks.bind_plugin(plugin_id, hooks.on_session_start, replace=True)
        return
    context.hooks.register(
        SESSION_START,
        hooks.on_session_start,
        plugin_id=plugin_id,
        hook_id=hook_id,
        root_only=True,
        failure_policy="open",
    )


__all__ = ["SkillContextHooks", "setup_skill_context"]
