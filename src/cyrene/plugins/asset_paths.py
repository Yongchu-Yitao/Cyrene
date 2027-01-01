"""Safe pack asset and ESM module path resolution for PluginApplicationHost."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from cyrene.core.plugin.registry import PluginRegistryError
from .contributions import (
    frontend_views,
    project_tools as plugin_project_tools,
    topbar_islands as plugin_topbar_islands,
)
from .trust import is_pack_capability_trusted
from .ui_contributions import (
    NOTIFICATION_CATEGORY,
    WORKBENCH_COMPOSER_ITEM,
    WORKBENCH_MENU_ITEM,
    WORKBENCH_PAGE,
    WORKBENCH_SEARCH_PRESENTER,
    WORKBENCH_SETTINGS_PAGE,
    WORKBENCH_THEME,
    WORKBENCH_UI_SLOT,
    serialize_workbench_ui_slot,
)

ICON_ASSET_EXTENSIONS = frozenset({
    ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico",
})
FONT_ASSET_EXTENSIONS = frozenset({
    ".woff2", ".woff", ".ttf", ".otf",
})
AUDIO_ASSET_EXTENSIONS = frozenset({
    ".mp3", ".wav", ".ogg", ".m4a", ".webm",
})
AUDIO_ASSET_ROOTS = frozenset({"assets", "sounds", "audio", "ui"})
MAX_AUDIO_ASSET_BYTES = 10 * 1024 * 1024
ESM_ASSET_EXTENSIONS = frozenset({".mjs", ".js"})


@lru_cache(maxsize=128)
def esm_revision(source: str) -> str:
    """Version the entire local module graph once per registry reload."""
    root = Path(source).resolve()
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in ESM_ASSET_EXTENSIONS or not path.is_file():
            continue
        try:
            if not path.resolve().is_relative_to(root):
                continue
            with path.open("rb") as stream:
                content = hashlib.file_digest(stream, "sha256").digest()
        except OSError:
            # A missing asset should produce a slot load error, not break the shell.
            continue
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(content)
    return digest.hexdigest()[:20]


def workbench_ui_slots(registry: Any, pack: Any) -> list[dict[str, Any]]:
    slots = pack.extensions.values(WORKBENCH_UI_SLOT)
    if not slots:
        return []
    version = esm_revision(registry.pack_source(pack.id))
    trusted = is_pack_capability_trusted(pack.id, "ui_slots")
    return [
        {**serialize_workbench_ui_slot(pack, slot, trusted=trusted), "revision": version}
        for slot in slots
    ]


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
    if rel_norm in declared_css and not is_pack_capability_trusted(pack_id, "theme_stylesheet"):
        return True
    return False


def _is_icon_asset_allowed(pack: Any, relative: Path, target: Path, rel_norm: str) -> bool:
    if target.suffix.lower() not in ICON_ASSET_EXTENSIONS or any(part.startswith(".") for part in relative.parts):
        return False
    if relative.parts and relative.parts[0] in {"assets", "icons", "ui"}:
        return True
    declared_icons = {
        str(item.get("icon_asset") or "").strip().replace("\\", "/")
        for item in (*plugin_topbar_islands(pack), *plugin_project_tools(pack))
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
    return rel_norm in declared_icons


def _is_audio_asset_allowed(relative: Path, target: Path) -> bool:
    if (
        any(part.startswith(".") for part in relative.parts)
        or not relative.parts
        or relative.parts[0] not in AUDIO_ASSET_ROOTS
        or not target.is_file()
    ):
        return False
    try:
        return target.stat().st_size <= MAX_AUDIO_ASSET_BYTES
    except OSError:
        return False


def _is_theme_asset_allowed(
    pack: Any, normalized_pack: str, relative: Path, target: Path, rel_norm: str
) -> bool:
    if any(part.startswith(".") for part in relative.parts):
        return False
    suffix = target.suffix.lower()
    if suffix in FONT_ASSET_EXTENSIONS:
        declared_fonts = {
            str(font.get("asset") or "").replace("\\", "/")
            for theme in pack.extensions.values(WORKBENCH_THEME)
            for font in theme.fonts
            if font.get("asset")
        }
        return rel_norm in declared_fonts
    if suffix == ".css" and is_pack_capability_trusted(normalized_pack, "theme_stylesheet"):
        declared_css = {
            str(theme.stylesheet).replace("\\", "/")
            for theme in pack.extensions.values(WORKBENCH_THEME)
            if theme.stylesheet
        }
        return rel_norm in declared_css
    return False


def _load_pack_and_source(host: Any, normalized_pack: str, kind_label: str) -> tuple[Any, Path]:
    pack = next(
        (item for item in host.registry.list_packs() if item.id == normalized_pack),
        None,
    )
    if pack is None:
        raise PluginRegistryError(f"Plugin pack is not registered: {normalized_pack}")
    source = Path(host.registry.pack_source(normalized_pack)).resolve()
    if not source.is_dir():
        raise PluginRegistryError(f"Plugin {kind_label} require a pack directory")
    return pack, source


def resolve_frontend_asset_path(host: Any, pack_id: str, asset_path: str) -> Path:
    """Resolve one enabled view/icon/audio/theme asset without exposing Python source."""

    normalized_pack = str(pack_id or "").strip()
    if not host.pack_operational(normalized_pack):
        raise PluginRegistryError(f"Plugin pack is unavailable: {normalized_pack}")
    pack, source = _load_pack_and_source(host, normalized_pack, "frontend views")
    relative = Path(str(asset_path or "").replace("\\", "/"))
    if relative.is_absolute() or ".." in relative.parts:
        raise PluginRegistryError("Plugin frontend asset path is invalid")
    target = (source / relative).resolve()
    if target != source and source not in target.parents:
        raise PluginRegistryError("Plugin frontend asset path is invalid")
    rel_norm = str(relative).replace("\\", "/")
    if _is_elevated_asset_blocked(pack, normalized_pack, rel_norm):
        raise PluginRegistryError("Plugin frontend asset was not found")
    # Audio has its own size and directory limits, even inside a view root.
    if target.suffix.lower() in AUDIO_ASSET_EXTENSIONS:
        if not _is_audio_asset_allowed(relative, target):
            raise PluginRegistryError("Plugin frontend asset was not found")
        return target
    in_view = any(
        target == (view_root := (source / Path(str(view.get("entry") or "")).parent).resolve())
        or view_root in target.parents
        for view in frontend_views(pack)
    )
    allowed = (
        in_view
        or _is_icon_asset_allowed(pack, relative, target, rel_norm)
        or _is_theme_asset_allowed(pack, normalized_pack, relative, target, rel_norm)
    )
    if not allowed or not target.is_file():
        raise PluginRegistryError("Plugin frontend asset was not found")
    return target


def resolve_frontend_esm_path(host: Any, pack_id: str, asset_path: str) -> Path:
    """Resolve one trusted ESM UI slot asset inside an operational pack."""

    normalized_pack = str(pack_id or "").strip()
    if not host.pack_operational(normalized_pack):
        raise PluginRegistryError(f"Plugin pack is unavailable: {normalized_pack}")
    if not is_pack_capability_trusted(normalized_pack, "ui_slots"):
        raise PermissionError(f"Plugin pack is not trusted for ui_slots: {normalized_pack}")
    pack, source = _load_pack_and_source(host, normalized_pack, "ESM slots")
    relative = Path(str(asset_path or "").replace("\\", "/"))
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or any(part.startswith(".") for part in relative.parts)
        or relative.suffix.lower() not in ESM_ASSET_EXTENSIONS
    ):
        raise PluginRegistryError("Plugin ESM asset path is invalid")
    target = (source / relative).resolve()
    if target != source and source not in target.parents:
        raise PluginRegistryError("Plugin ESM asset path is invalid")
    allowed = any(
        target == (slot_root := (source / Path(slot.entry).parent).resolve())
        or slot_root in target.parents
        for slot in pack.extensions.values(WORKBENCH_UI_SLOT)
    )
    if not allowed or not target.is_file():
        raise PluginRegistryError("Plugin ESM asset was not found")
    return target
