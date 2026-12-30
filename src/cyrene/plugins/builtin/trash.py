"""Standalone Trash Plugin: safe, reversible deletion scoped strictly to the workspace."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import os
import shutil
from pathlib import Path
from typing import Any
from uuid import uuid4

from cyrene.core.plugin import Plugin, PluginContext, PluginInputValidationError
from cyrene.core.plugin.context import plugin_localized
from cyrene.platform.paths import CYRENE_DIR_NAME, ensure_git_excludes_cyrene


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _collect_raw_paths(arguments: dict[str, Any]) -> list[str]:
    raw_list = arguments.get("paths")
    raw_single = arguments.get("path")
    collected: list[str] = []
    if raw_list is not None:
        if not isinstance(raw_list, list) or not raw_list:
            raise PluginInputValidationError(
                "'paths' must be a non-empty array of workspace paths.",
                path="arguments.paths",
                reason="paths 必须是非空路径数组",
            )
        collected.extend(str(item or "").strip() for item in raw_list)
    if raw_single is not None and str(raw_single).strip():
        collected.append(str(raw_single).strip())
    if not collected:
        raise PluginInputValidationError(
            "Provide at least one path via 'paths' or 'path'.",
            path="arguments.paths",
            reason="必须通过 paths 或 path 提供至少一个工作区内路径",
        )
    if len(collected) > 50:
        raise PluginInputValidationError(
            "Trash accepts at most 50 paths per call.",
            path="arguments.paths",
            reason="单次最多移入回收站 50 个路径",
        )
    if any(not item or "\0" in item for item in collected):
        raise PluginInputValidationError(
            "Trash paths must be non-empty and contain no NUL characters.",
            path="arguments.paths",
            reason="路径不能为空或包含空字符",
        )
    return collected


def _is_scratch_path(rel_parts: tuple[str, ...]) -> bool:
    for idx in range(len(rel_parts) - 1):
        if rel_parts[idx] == CYRENE_DIR_NAME and rel_parts[idx + 1] == "scratch":
            return True
    return False


def _is_protected_path(rel_parts: tuple[str, ...]) -> bool:
    if not rel_parts or ".git" in rel_parts:
        return True
    if rel_parts[0] == CYRENE_DIR_NAME and not (len(rel_parts) >= 2 and rel_parts[1] == "scratch"):
        return True
    return False


def _validate_target(raw_path: str, workspace: Path) -> tuple[Path, Path, bool]:
    """Validate *raw_path* stays strictly inside *workspace* and is not protected.

    Returns ``(entry_path, relative_path, is_scratch)``.
    """
    candidate = Path(raw_path).expanduser()
    lexical = Path(os.path.abspath(candidate if candidate.is_absolute() else workspace / candidate))
    if not _within(lexical, workspace) or lexical == workspace:
        raise PluginInputValidationError(
            f"Trash only operates inside the workspace: {raw_path}",
            path="arguments.paths",
            reason=f"Trash 仅允许删除当前工作区内的路径：{raw_path}",
        )
    resolved_parent = lexical.parent.resolve()
    if not _within(resolved_parent, workspace):
        raise PluginInputValidationError(
            f"Path escapes the workspace via symlink: {raw_path}",
            path="arguments.paths",
            reason=f"路径通过符号链接逃逸出工作区：{raw_path}",
        )
    entry_path = resolved_parent / lexical.name
    rel = entry_path.relative_to(workspace)
    if _is_protected_path(rel.parts):
        raise PluginInputValidationError(
            f"Refusing to remove protected path: {rel.as_posix()}",
            path="arguments.paths",
            reason=f"受保护目录不可删除：{rel.as_posix()}",
        )
    return entry_path, rel, _is_scratch_path(rel.parts)


def _trash_sync(
    workspace: Path,
    validated: list[tuple[Path, Path, bool]],
    *,
    ignore_missing: bool,
) -> dict[str, Any]:
    removed_scratch: list[str] = []
    trashed: list[dict[str, str]] = []
    missing: list[str] = []
    batch_dir: Path | None = None
    now = datetime.now(timezone.utc)

    # Validate missing paths before moving anything. A selected directory
    # already contains its descendants, regardless of the order of arguments.
    targets: dict[Path, tuple[Path, bool]] = {}
    for entry_path, rel, is_scratch in validated:
        if not entry_path.exists() and not entry_path.is_symlink():
            if not ignore_missing:
                raise PluginInputValidationError(
                    f"Path not found: {rel.as_posix()}",
                    path="arguments.paths",
                    reason=f"未找到目标路径：{rel.as_posix()}",
                )
            missing.append(rel.as_posix())
            continue
        targets[rel] = (entry_path, is_scratch)

    for rel, (entry_path, is_scratch) in targets.items():
        if any(parent in targets for parent in rel.parents):
            continue
        if is_scratch:
            if entry_path.is_symlink() or entry_path.is_file():
                entry_path.unlink()
            else:
                shutil.rmtree(entry_path)
            removed_scratch.append(rel.as_posix())
            continue
        if batch_dir is None:
            ensure_git_excludes_cyrene(workspace)
            stamp = now.strftime("%Y%m%d-%H%M%S")
            root = workspace / CYRENE_DIR_NAME / "trash"
            if root.parent.is_symlink() or root.is_symlink():
                raise PluginInputValidationError(
                    "Workspace trash must not be a symlink.",
                    path="arguments.paths",
                    reason="工作区回收站不能是符号链接",
                )
            batch_dir = root / f"{stamp}_{uuid4().hex[:8]}"
            batch_dir.mkdir(parents=True)
        # Keep the manifest out of the namespace of user files.
        dest = batch_dir / "files" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(entry_path), str(dest))
        trashed.append({
            "original": rel.as_posix(),
            "trashed": dest.relative_to(workspace).as_posix(),
        })

    if batch_dir is not None and trashed:
        meta = {
            "trashed_at": now.isoformat(),
            "items": trashed,
        }
        (batch_dir / ".meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return {
        "removed_scratch": removed_scratch,
        "trashed": trashed,
        "missing": missing,
    }


async def trash_handler(arguments: dict[str, Any], context: PluginContext) -> str:
    if context.workspace is None:
        raise PluginInputValidationError(
            "Trash requires an active workspace.",
            path="arguments.paths",
            reason="需要有效的工作区才能使用 Trash 工具",
        )
    workspace = Path(context.workspace).expanduser().resolve()
    raw_paths = _collect_raw_paths(arguments)
    ignore_missing = bool(arguments.get("ignore_missing", True))
    validated = [_validate_target(raw, workspace) for raw in raw_paths]
    result = await asyncio.to_thread(
        _trash_sync,
        workspace,
        validated,
        ignore_missing=ignore_missing,
    )
    parts: list[str] = []
    if result["removed_scratch"]:
        parts.append(plugin_localized(
            context,
            "Removed scratch: {items}",
            "已清理临时产物：{items}",
            items=", ".join(result["removed_scratch"]),
        ))
    if result["trashed"]:
        moved_summary = ", ".join(
            f"{item['original']} -> {item['trashed']}" for item in result["trashed"]
        )
        parts.append(plugin_localized(
            context,
            "Moved to workspace trash (recoverable for 7 days): {items}",
            "已移入工作区回收站（7 天内可恢复）：{items}",
            items=moved_summary,
        ))
    if result["missing"]:
        parts.append(plugin_localized(
            context,
            "Already absent: {items}",
            "路径已不存在：{items}",
            items=", ".join(result["missing"]),
        ))
    return "\n".join(parts) or plugin_localized(context, "Nothing to remove.", "没有需要清理的路径。")


plugin = Plugin(
    name="Trash",
    description=(
        "Safely remove files or directories strictly inside the workspace without Bash rm. "
        "Items under .cyrene/scratch/ are removed directly; ordinary workspace files and "
        "directories are moved reversibly to .cyrene/trash/ (recoverable for 7 days). "
        "Refuses paths outside the workspace, .git, and protected .cyrene metadata."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "paths": {
                "type": "array",
                "minItems": 1,
                "maxItems": 50,
                "items": {"type": "string", "minLength": 1},
                "description": "Workspace-relative or workspace-scoped paths to remove or trash.",
            },
            "path": {
                "type": "string",
                "minLength": 1,
                "description": "Single workspace path convenience alias for paths.",
            },
            "ignore_missing": {
                "type": "boolean",
                "default": True,
                "description": "Skip paths that do not exist instead of failing.",
            },
        },
        "additionalProperties": False,
    },
    handler=trash_handler,
    metadata={
        "agent_exposure": "direct",
        "resource_effects": ({
            "argument_path": ("path",),
            "kind": "file",
            "access": "write",
            "phase": "both",
        },),
    },
    allow_parallel=False,
    timeout_seconds=30.0,
)


__all__ = ["plugin"]
