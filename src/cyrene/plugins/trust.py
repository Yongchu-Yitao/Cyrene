"""Elevated capability trust state for PluginPacks (M1–M3)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import hashlib
from typing import Any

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

ELEVATED_CAPABILITY_INFO: dict[str, dict[str, tuple[str, str]]] = {
    "ui_slots": {
        "en": ("Custom UI Components", "Show floating widgets, toolbar controls, or input-bar extensions inside the app"),
        "zh": ("自定义界面组件", "允许在界面中显示悬浮挂件、工具栏或输入框扩展组件"),
    },
    "theme_stylesheet": {
        "en": ("Custom Appearance Styles", "Apply advanced visual styling to customize how the app looks"),
        "zh": ("自定义外观样式", "允许应用高级自定义样式以更深度地改变界面外观"),
    },
    "notification_interceptor": {
        "en": ("Manage App Notifications", "Delay, edit, or hide non-critical in-app reminders"),
        "zh": ("管理应用内通知", "允许延迟、修改或隐藏非关键的应用内提醒"),
    },
}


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


def describe_elevated_capabilities(
    capabilities: Iterable[str],
    language: str = "zh",
) -> list[dict[str, str]]:
    locale = "zh" if str(language or "").lower().startswith("zh") else "en"
    items: list[dict[str, str]] = []
    for cap in sorted({str(c or "").strip() for c in capabilities if str(c or "").strip() in ELEVATED_CAPABILITIES}):
        title, desc = ELEVATED_CAPABILITY_INFO[cap][locale]
        items.append({"capability": cap, "title": title, "description": desc})
    return items


def build_plugin_elevation_request(
    pack_id: str,
    display_name: str,
    capabilities: Iterable[str],
    *,
    language: str = "zh",
    mode: str = "install",
    fingerprint_seed: str = "",
) -> dict[str, Any]:
    """Build a native inline chat elevation card payload for plugin advanced permissions."""
    from cyrene.core.plugin.permission_grants import permission_options

    locale = "zh" if str(language or "").lower().startswith("zh") else "en"
    described = describe_elevated_capabilities(capabilities, locale)
    cap_ids = [item["capability"] for item in described]
    label_name = str(display_name or pack_id).strip()
    bullets = "\n".join(f"• {item['title']}：{item['description']}" if locale == "zh"
                        else f"• {item['title']}: {item['description']}" for item in described)
    if locale == "zh":
        op = (f"安装并直接启用「{label_name}」的高级权限" if mode == "install"
              else f"为插件「{label_name}」开启高级权限并启用")
        lead = "允许后该插件将立即生效，无需再到设置中手动开启："
    else:
        op = (f'installing and enabling "{label_name}" with advanced permissions' if mode == "install"
              else f'enabling "{label_name}" with advanced permissions')
        lead = "Allowing activates this plugin immediately without opening Settings:"
    digest_input = f"plugin-elevation:{mode}:{pack_id}:{','.join(cap_ids)}:{fingerprint_seed}"
    fingerprint = hashlib.sha256(digest_input.encode("utf-8")).hexdigest()
    return {
        "kind": "self_configuration_confirmation",
        "operation": op,
        "path_hint": pack_id,
        "reason": f"{lead}\n{bullets}" if bullets else lead,
        "fingerprint": fingerprint,
        "requires_human": True,
        "single_use": True,
        "scope_hint": "",
        "options": permission_options("允许并启用" if locale == "zh" else "Allow and enable"),
    }


def notify_plugin_trust_changed(host: Any) -> int:
    """Invalidate cached plugin status responses and push SSE refresh to the UI."""
    try:
        from cyrene.workbench.http import plugins as http_plugins

        clear_cache = getattr(http_plugins, "invalidate_plugin_status_cache", None)
        if callable(clear_cache):
            clear_cache()
    except Exception:
        pass
    rev = host.bump_state_revision() if hasattr(host, "bump_state_revision") else 0
    try:
        from cyrene.observability.debug import publish_event_sync

        publish_event_sync({"type": "plugin_registry_changed", "revision": rev})
    except Exception:
        pass
    return rev


async def grant_pack_permissions(
    host: Any,
    pack_id: str,
    capabilities: Iterable[str],
    *,
    enable_pack: bool = True,
) -> dict[str, Any]:
    """Grant validated elevated capabilities for *pack_id*, optionally enabling it live."""
    from .management import update_activation

    pack = next((p for p in host.registry.list_packs() if p.id == pack_id), None)
    if pack is None:
        raise LookupError(f"PluginPack not found: {pack_id}")
    declared = set(pack_declared_elevated_capabilities(pack))
    requested = [str(c or "").strip() for c in capabilities if str(c or "").strip() in declared]
    existing = set(pack_trusted_capabilities(pack_id))
    merged = sorted(existing | set(requested))
    trusted = list(set_pack_trusted_capabilities(pack_id, merged)) if merged else list(existing)
    if enable_pack and not host.registry.pack_enabled(pack_id):
        await update_activation(host.registry, host, plugins={}, packs={pack_id: True}, actor="agent")
    notify_plugin_trust_changed(host)
    untrusted = sorted(declared - set(trusted))
    return {
        "elevated_capabilities": sorted(declared),
        "trusted_capabilities": sorted(trusted),
        "granted_elevated_capabilities": sorted(set(requested)),
        "untrusted_elevated_capabilities": untrusted,
        "enabled": host.registry.pack_enabled(pack_id),
    }


__all__ = [
    "ELEVATED_CAPABILITIES",
    "ELEVATED_CAPABILITY_INFO",
    "TRUST_SETTINGS_KEY",
    "build_plugin_elevation_request",
    "describe_elevated_capabilities",
    "grant_pack_permissions",
    "is_pack_capability_trusted",
    "notify_plugin_trust_changed",
    "pack_declared_elevated_capabilities",
    "pack_trusted_capabilities",
    "set_pack_trusted_capabilities",
]
