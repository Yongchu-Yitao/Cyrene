"""Elevated capability trust state for PluginPacks (M1–M3)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from cyrene.core.plugin import PluginPack

from .native_tools import is_bundled_plugin_entry
from .ui_contributions import (
    NOTIFICATION_INTERCEPTOR,
    WORKBENCH_THEME,
    WORKBENCH_UI_SLOT,
)

ELEVATED_CAPABILITIES = frozenset({
    "ui_slots",
    "theme_stylesheet",
    "notification_interceptor",
})
TRUST_SETTINGS_KEY = "trusted_plugin_capabilities"


def pack_declared_elevated_capabilities(pack: PluginPack) -> tuple[str, ...]:
    """Return sorted elevated capabilities declared by *pack*."""

    declared: set[str] = set()
    if pack.extensions.values(WORKBENCH_UI_SLOT):
        declared.add("ui_slots")
    if any(theme.stylesheet for theme in pack.extensions.values(WORKBENCH_THEME)):
        declared.add("theme_stylesheet")
    if pack.extensions.values(NOTIFICATION_INTERCEPTOR):
        declared.add("notification_interceptor")
    return tuple(sorted(declared))


def _read_trust_map() -> dict[str, list[str]]:
    try:
        from cyrene.platform import settings_store

        raw = settings_store.get(TRUST_SETTINGS_KEY, {}) or {}
    except Exception:
        return {}
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, list[str]] = {}
    for pack_id, caps in raw.items():
        pid = str(pack_id or "").strip()
        if not pid or not isinstance(caps, (list, tuple)):
            continue
        cleaned = sorted({
            str(cap or "").strip()
            for cap in caps
            if str(cap or "").strip() in ELEVATED_CAPABILITIES
        })
        if cleaned:
            result[pid] = cleaned
    return result


def pack_trusted_capabilities(pack_id: str) -> tuple[str, ...]:
    normalized = str(pack_id or "").strip()
    if not normalized:
        return ()
    if is_bundled_plugin_entry(normalized):
        return tuple(sorted(ELEVATED_CAPABILITIES))
    return tuple(_read_trust_map().get(normalized, ()))


def is_pack_capability_trusted(pack_id: str, capability: str) -> bool:
    cap = str(capability or "").strip()
    if cap not in ELEVATED_CAPABILITIES:
        return True
    return cap in pack_trusted_capabilities(pack_id)


def set_pack_trusted_capabilities(
    pack_id: str,
    capabilities: Iterable[str],
) -> tuple[str, ...]:
    normalized = str(pack_id or "").strip()
    if not normalized:
        raise ValueError("pack_id is required")
    cleaned = sorted({
        str(cap or "").strip()
        for cap in capabilities
        if str(cap or "").strip() in ELEVATED_CAPABILITIES
    })
    unknown = sorted({
        str(cap or "").strip()
        for cap in capabilities
        if str(cap or "").strip() and str(cap or "").strip() not in ELEVATED_CAPABILITIES
    })
    if unknown:
        raise ValueError("unsupported elevated capabilities: " + ", ".join(unknown))
    from cyrene.platform import settings_store

    current = _read_trust_map()
    if cleaned:
        current[normalized] = cleaned
    else:
        current.pop(normalized, None)
    settings_store.set_(TRUST_SETTINGS_KEY, current)
    return tuple(cleaned)


__all__ = [
    "ELEVATED_CAPABILITIES",
    "TRUST_SETTINGS_KEY",
    "is_pack_capability_trusted",
    "pack_declared_elevated_capabilities",
    "pack_trusted_capabilities",
    "set_pack_trusted_capabilities",
]
