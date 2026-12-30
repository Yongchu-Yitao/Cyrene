"""Cross-platform application path resolution and temporary cleanup."""

from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from cyrene.path_policy import (
    APP_NAME as APP_NAME,
    bundle_contents_dir,
    is_bundled,
    user_cache_dir,
    user_data_dir,
)

TEMP_ARTIFACT_TTL_SECONDS = 24 * 60 * 60
TRASH_ARTIFACT_TTL_SECONDS = 7 * 24 * 60 * 60
CYRENE_DIR_NAME = ".cyrene"


@dataclass(frozen=True)
class AppPaths:
    install_resources: Path
    user_data: Path
    runtime_base: Path
    workspace: Path
    store: Path
    data: Path
    cache: Path
    temp: Path


def _strip_path_value(value: object) -> str:
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1].strip()
    return text


def _env_path(env: Mapping[str, str], key: str) -> Path | None:
    raw = _strip_path_value(env.get(key))
    return Path(raw).expanduser() if raw else None


def source_root() -> Path:
    """Return the checkout root regardless of this module's package depth."""
    module_path = Path(__file__).resolve()
    for parent in module_path.parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    # Packaged layouts may not ship pyproject.toml. Keep a deterministic
    # source-layout fallback for ``src/cyrene/platform/paths.py``.
    return module_path.parents[3]


def install_resources_dir(
    *,
    env: Mapping[str, str] | None = None,
    executable: str | Path | None = None,
    bundled: bool | None = None,
) -> Path:
    env = os.environ if env is None else env
    override = _env_path(env, "CYRENE_INSTALL_RESOURCES_DIR")
    if override is not None:
        return override
    if (is_bundled(executable) if bundled is None else bundled) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    contents = bundle_contents_dir(executable)
    if contents is not None:
        for candidate in (contents / "Resources", contents / "Frameworks"):
            if (candidate / "pyproject.toml").exists() or (candidate / "agent" / "plugin" / "plugin_impl").is_dir():
                return candidate
    return source_root()


def app_temp_dir(
    *,
    platform: str | None = None,
    home: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    bundled: bool | None = None,
) -> Path:
    env = os.environ if env is None else env
    override = _env_path(env, "CYRENE_TEMP_DIR")
    if override is not None:
        return override
    return user_cache_dir(
        platform=platform,
        home=home,
        env=env,
        bundled=bundled,
    ) / "tmp"


def resolve_app_paths(
    *,
    platform: str | None = None,
    home: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    bundled: bool | None = None,
    install_resources: str | Path | None = None,
) -> AppPaths:
    env = os.environ if env is None else env
    bundled_value = is_bundled() if bundled is None else bundled
    resources = Path(install_resources) if install_resources is not None else install_resources_dir(env=env, bundled=bundled_value)
    data_root = user_data_dir(
        platform=platform,
        home=home,
        env=env,
        bundled=bundled_value,
    )
    cache_root = user_cache_dir(
        platform=platform,
        home=home,
        env=env,
        bundled=bundled_value,
    )
    temp_root = app_temp_dir(
        platform=platform,
        home=home,
        env=env,
        bundled=bundled_value,
    )
    runtime_base = _env_path(env, "CYRENE_BASE_DIR") or data_root
    return AppPaths(
        install_resources=resources,
        user_data=data_root,
        runtime_base=runtime_base,
        workspace=runtime_base / "workspace",
        store=runtime_base / "store",
        data=runtime_base / "data",
        cache=cache_root,
        temp=temp_root,
    )


def cyrene_dir(workspace_root: str | Path) -> Path:
    """Return the hidden Cyrene-managed directory inside a workspace root.

    All Cyrene-owned subdirectories (conversations, plan, patterns, projects,
    scratch, SOUL.md) live under this folder so user files stay visible at the
    workspace root. Applies uniformly to the global workspace and every
    Workbench project workspace.
    """
    return Path(workspace_root) / CYRENE_DIR_NAME


def ensure_runtime_dirs(paths: AppPaths | None = None) -> None:
    paths = paths or PATHS
    for directory in (paths.workspace, paths.store, paths.data, paths.cache, paths.temp):
        directory.mkdir(parents=True, exist_ok=True)


def cleanup_temporary_artifacts(
    temp_dir: str | Path | None = None,
    *,
    ttl_seconds: int = TEMP_ARTIFACT_TTL_SECONDS,
    now: float | None = None,
) -> list[Path]:
    """Remove immediate children of the app temp directory older than ``ttl``."""
    root = Path(temp_dir) if temp_dir is not None else TEMP_DIR
    root.mkdir(parents=True, exist_ok=True)
    cutoff = (time.time() if now is None else now) - max(0, int(ttl_seconds))
    removed: list[Path] = []
    for child in root.iterdir():
        try:
            if child.stat().st_mtime > cutoff:
                continue
            if child.is_symlink() or child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
            else:
                continue
            removed.append(child)
        except OSError:
            continue
    return removed


def _latest_mtime(path: Path) -> float:
    """Return the newest mtime for a file or non-symlink directory subtree."""
    latest = path.lstat().st_mtime
    if path.is_symlink() or not path.is_dir():
        return latest
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        root = Path(dirpath)
        for name in (*dirnames, *filenames):
            try:
                latest = max(latest, (root / name).lstat().st_mtime)
            except OSError:
                continue
    return latest


def _cleanup_scratch_dir(scratch_dir: Path, cutoff: float) -> list[Path]:
    if not scratch_dir.exists() or scratch_dir.is_symlink() or not scratch_dir.is_dir():
        return []
    removed: list[Path] = []
    for child in scratch_dir.iterdir():
        try:
            if _latest_mtime(child) > cutoff:
                continue
            if child.is_symlink() or child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
            else:
                continue
            removed.append(child)
        except OSError:
            continue
    return removed


def _resolve_git_worktree_dir(workspace_root: Path, dot_git: Path) -> Path | None:
    try:
        first_line = dot_git.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
    except (OSError, IndexError):
        return None
    if not first_line.lower().startswith("gitdir:"):
        return None
    raw = first_line.split(":", 1)[1].strip()
    if not raw:
        return None
    candidate = Path(raw)
    git_dir = (candidate if candidate.is_absolute() else workspace_root / candidate).resolve()
    if not git_dir.is_dir():
        return None
    commondir_file = git_dir / "commondir"
    if not (commondir_file.is_file() and not commondir_file.is_symlink()):
        return git_dir
    try:
        common_raw = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return git_dir
    if not common_raw:
        return git_dir
    common_path = Path(common_raw)
    return (common_path if common_path.is_absolute() else git_dir / common_path).resolve()


def _resolve_git_info_exclude_path(workspace_root: Path) -> Path | None:
    """Return ``<git-common-dir>/info/exclude`` if *workspace_root* is a Git checkout."""
    dot_git = workspace_root / ".git"
    if not dot_git.exists() or dot_git.is_symlink():
        return None
    if dot_git.is_dir():
        return dot_git / "info" / "exclude"
    if dot_git.is_file():
        git_dir = _resolve_git_worktree_dir(workspace_root, dot_git)
        return (git_dir / "info" / "exclude") if git_dir is not None else None
    return None


def ensure_git_excludes_cyrene(workspace_root: str | Path) -> bool:
    """Add ``.cyrene/`` to local ``.git/info/exclude`` without touching tracked ``.gitignore``.

    Returns True when ``.cyrene/`` is present in ``info/exclude`` after the call.
    """
    root = Path(workspace_root)
    if not root.exists() or root.is_symlink() or not root.is_dir():
        return False
    exclude_path = _resolve_git_info_exclude_path(root)
    if exclude_path is None or exclude_path.is_symlink():
        return False
    try:
        exclude_path.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude_path.read_text(encoding="utf-8", errors="replace") if exclude_path.exists() else ""
        lines = [line.strip() for line in existing.splitlines()]
        if any(line in {".cyrene", ".cyrene/", "/.cyrene", "/.cyrene/"} for line in lines):
            return True
        prefix = "" if (not existing or existing.endswith("\n")) else "\n"
        addition = f"{prefix}# Cyrene managed scratch/trash/plan state\n.cyrene/\n"
        exclude_path.write_text(existing + addition, encoding="utf-8")
        return True
    except OSError:
        return False


def cleanup_workspace_ephemeral(
    workspace_root: str | Path,
    *,
    scratch_ttl_seconds: int = TEMP_ARTIFACT_TTL_SECONDS,
    trash_ttl_seconds: int = TRASH_ARTIFACT_TTL_SECONDS,
    now: float | None = None,
) -> list[Path]:
    """Remove expired entries under ``.cyrene/scratch`` and ``.cyrene/trash``."""
    root = Path(workspace_root)
    if not root.exists() or root.is_symlink() or not root.is_dir():
        return []
    now_ts = time.time() if now is None else now
    scratch_cutoff = now_ts - max(0, int(scratch_ttl_seconds))
    trash_cutoff = now_ts - max(0, int(trash_ttl_seconds))
    removed: list[Path] = []
    cyrene_dirs: list[Path] = []
    top_cyrene = root / CYRENE_DIR_NAME
    if top_cyrene.is_dir() and not top_cyrene.is_symlink():
        cyrene_dirs.append(top_cyrene)
    try:
        children = list(root.iterdir())
    except OSError:
        children = []
    for child in children:
        if child.name == CYRENE_DIR_NAME or child.is_symlink() or not child.is_dir():
            continue
        nested_cyrene = child / CYRENE_DIR_NAME
        if nested_cyrene.is_dir() and not nested_cyrene.is_symlink():
            cyrene_dirs.append(nested_cyrene)
    for cdir in cyrene_dirs:
        removed.extend(_cleanup_scratch_dir(cdir / "scratch", scratch_cutoff))
        removed.extend(_cleanup_scratch_dir(cdir / "trash", trash_cutoff))
    return removed


def cleanup_workspace_scratch(
    workspace_root: str | Path,
    *,
    ttl_seconds: int = TEMP_ARTIFACT_TTL_SECONDS,
    now: float | None = None,
) -> list[Path]:
    """Remove expired entries under ``.cyrene/scratch`` in *workspace_root* and immediate child projects."""
    root = Path(workspace_root)
    if not root.exists() or root.is_symlink() or not root.is_dir():
        return []
    cutoff = (time.time() if now is None else now) - max(0, int(ttl_seconds))
    removed: list[Path] = []
    top_cyrene = root / CYRENE_DIR_NAME
    if top_cyrene.is_dir() and not top_cyrene.is_symlink():
        removed.extend(_cleanup_scratch_dir(top_cyrene / "scratch", cutoff))
    try:
        children = list(root.iterdir())
    except OSError:
        return removed
    for child in children:
        if child.name == CYRENE_DIR_NAME or child.is_symlink() or not child.is_dir():
            continue
        nested_cyrene = child / CYRENE_DIR_NAME
        if nested_cyrene.is_dir() and not nested_cyrene.is_symlink():
            removed.extend(_cleanup_scratch_dir(nested_cyrene / "scratch", cutoff))
    return removed


PATHS = resolve_app_paths()
INSTALL_RESOURCES_DIR = PATHS.install_resources
USER_DATA_DIR = PATHS.user_data
BASE_DIR = PATHS.runtime_base
WORKSPACE_DIR = PATHS.workspace
STORE_DIR = PATHS.store
DATA_DIR = PATHS.data
CACHE_DIR = PATHS.cache
TEMP_DIR = PATHS.temp
