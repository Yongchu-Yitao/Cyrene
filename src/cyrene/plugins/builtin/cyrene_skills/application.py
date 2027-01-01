"""Application lifecycle, routes, and managed storage for Cyrene Skills."""

from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cyrene.localization import app_language, localized
from cyrene.plugins.builtin.cyrene_extensions.extension_plugin_center import (
    register_plugin_center_routes,
)
from cyrene.plugins.builtin.cyrene_extensions.extension_service import (
    application_extension_service,
)
from cyrene.plugins.context import PluginApplicationContext

_MIGRATION_MARKER = ".legacy-skills-migrated-v1"


def _move_missing(source: Path, target: Path) -> None:
    if not source.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        try:
            source.replace(target)
        except OSError:
            shutil.move(str(source), str(target))
        return
    if not source.is_dir() or not target.is_dir():
        return
    for child in tuple(source.iterdir()):
        _move_missing(child, target / child.name)
    try:
        source.rmdir()
    except OSError:
        pass


def migrate_legacy_skills_storage(legacy_root: Path, plugin_root: Path) -> None:
    """Move pre-Plugin installed_skills directory once and rewrite stored paths."""

    plugin_root.mkdir(parents=True, exist_ok=True)
    marker = plugin_root / _MIGRATION_MARKER
    if marker.exists():
        return
    _move_missing(legacy_root / "installed_skills", plugin_root / "installed_skills")
    _rewrite_installed_skill_paths(legacy_root, plugin_root)
    marker.write_text("migrated\n", encoding="utf-8")


def _rewrite_installed_skill_paths(
    legacy_root: Path,
    plugin_root: Path,
) -> None:
    from .skills import (
        save_skill_settings_records,
        skill_settings_records,
    )

    legacy_skills = (legacy_root / "installed_skills").expanduser().resolve()
    plugin_skills = (plugin_root / "installed_skills").expanduser().resolve()
    records = skill_settings_records()
    changed = False
    for record in records:
        raw_path = str(record.get("stored_path") or "").strip()
        if not raw_path:
            continue
        path = Path(raw_path).expanduser()
        try:
            relative = path.resolve(strict=False).relative_to(legacy_skills)
        except (OSError, ValueError):
            continue
        record["stored_path"] = str(plugin_skills / relative)
        changed = True
    if changed:
        save_skill_settings_records(records)


@dataclass(slots=True)
class SkillsApplication:
    data_directory: Path
    legacy_data_directory: Path
    workspace: Path
    bot: Any
    db_path: str

    async def startup(self) -> None:
        from . import skills

        if not (self.data_directory / _MIGRATION_MARKER).exists():
            await asyncio.to_thread(
                migrate_legacy_skills_storage,
                self.legacy_data_directory,
                self.data_directory,
            )
        skills.configure_skills_storage(self.data_directory / "installed_skills")

    async def shutdown(self) -> None:
        from . import skills

        skills.configure_skills_storage(None)

    async def reset_data(self) -> None:
        """Recreate empty Plugin storage after an application data reset."""

        await self.shutdown()
        if self.data_directory.exists():
            shutil.rmtree(self.data_directory)
        await self.startup()

    def catalog(self, project_id: str | None = None) -> list[dict[str, Any]]:
        from .skills import build_skills

        return build_skills(project_id=project_id)

    def load_skill(
        self,
        skill_id: str,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any] | None:
        from .skills import load_skill

        return load_skill(skill_id, project_id=project_id)

    def read_skill_resource(
        self,
        skill_id: str,
        resource_path: str,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        from .skills import read_skill_resource

        return read_skill_resource(
            skill_id,
            resource_path,
            project_id=project_id,
            language=app_language(),
        )

    def install_skill(
        self,
        source_path: str | Path,
        *,
        source_metadata: dict[str, Any] | None = None,
        replace_id: str = "",
        scope: str = "global",
        project_id: str = "",
    ) -> dict[str, Any]:
        from .skills import install_skill_from_path

        return install_skill_from_path(
            Path(source_path).expanduser(),
            source_metadata=source_metadata,
            replace_id=replace_id,
            scope=scope,
            project_id=project_id,
            language=app_language(),
        )

    def uninstall_skill(self, skill_id: str) -> bool:
        from .skills import uninstall_skill

        return uninstall_skill(skill_id)

    def set_skill_enabled(self, skill_id: str, enabled: bool) -> bool:
        from .skills import set_skill_enabled

        return set_skill_enabled(skill_id, enabled)

    def inspect_skill_directory(self, directory: str | Path) -> dict[str, Any]:
        from .skills import (
            extract_skill_summary,
            validate_skill_directory,
        )

        root = Path(directory).expanduser()
        error = validate_skill_directory(root, language=app_language())
        if error:
            return {
                "ok": False,
                "code": "invalid_skill_source",
                "error": error,
            }
        entrypoint = root / "SKILL.md"
        if not entrypoint.is_file():
            matches = sorted(root.rglob("SKILL.md"))
            if not matches:
                return {
                    "ok": False,
                    "code": "skill_entrypoint_missing",
                    "error": localized(
                        "The skill directory must contain SKILL.md.",
                        "技能目录必须包含 SKILL.md。",
                    ),
                }
            entrypoint = matches[0]
        name, description, text = extract_skill_summary(entrypoint)
        return {
            "ok": True,
            "name": name,
            "description": description,
            "text": text,
            "entrypoint": str(entrypoint),
        }

    def storage_paths(self) -> dict[str, tuple[Path, ...]]:
        return {
            "skills": (self.data_directory / "installed_skills",),
        }

    def backup_sources(self) -> dict[str, tuple[tuple[Path, str], ...]]:
        archive_root = "data/plugin_data/cyrene_skills"
        return {
            "files": (),
            "directories": (
                (
                    self.data_directory / "installed_skills",
                    f"{archive_root}/installed_skills",
                ),
            ),
        }


def setup_plugin_center(context: PluginApplicationContext) -> None:
    service = application_extension_service(context)
    if service is None:
        return
    register_plugin_center_routes(
        context.router,
        kind="skill",
        owner_pack="cyrene_skills",
        service=service,
    )


def setup_application(context: PluginApplicationContext) -> None:
    from cyrene.config import WORKSPACE_DIR
    from cyrene.platform.settings_service import (
        PluginSettingsContribution,
        SettingControlSpec,
    )
    from cyrene.workbench.sessions.context import resolve_workbench_project_id

    from .distiller import SkillDistiller, TrajectoryReader
    from .routes import ProjectScopeResolver, register_skill_learning_routes

    data_root = (
        context.data_directory / "plugin_data" / "cyrene_skills"
    ).expanduser().resolve()
    workspace_root = Path(WORKSPACE_DIR).expanduser().resolve()
    service = SkillsApplication(
        data_directory=data_root,
        legacy_data_directory=context.data_directory.expanduser().resolve(),
        workspace=workspace_root,
        bot=context.bot,
        db_path=context.db_path,
    )
    trajectory_reader = TrajectoryReader(context.db_path)
    distiller = SkillDistiller(trajectory_reader)
    register_skill_learning_routes(
        context.router,
        projects=ProjectScopeResolver(resolve_workbench_project_id),
        trajectory_reader=trajectory_reader,
        distiller=distiller,
    )
    setup_plugin_center(context)
    context.provide("skills", service)
    context.expose_frontend("skills")
    context.provide(
        "skills_settings",
        PluginSettingsContribution(
            specs=(),
            controls=(
                SettingControlSpec("skills.installed", "agents", "existing_capability", "cyrene_skills", "R2"),
                SettingControlSpec("skills.install_picker", "agents", "user_ceremony", "cyrene.file_picker", "R2"),
            ),
        ),
    )
    context.on_startup(service.startup)
    context.on_shutdown(service.shutdown)


__all__ = [
    "SkillsApplication",
    "migrate_legacy_skills_storage",
    "setup_application",
    "setup_plugin_center",
]
