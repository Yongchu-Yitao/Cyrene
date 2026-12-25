"""Live runtime state registry for Plugin Topbar Islands."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable, Mapping
from typing import Any

_ALLOWED_TONES = frozenset({"accent", "green", "amber", "blue", "red", "neutral"})
_ALLOWED_INDICATORS = frozenset({"none", "dot", "pulse", "spinner", "progress", "equalizer"})
_ALLOWED_WIDTHS = frozenset({"dot", "full"})
_ALLOWED_ICON_ASSET_EXTS = frozenset({".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico"})
_MAX_LABEL_LEN = 48
_MAX_DOT_LABEL_LEN = 24
_MAX_BADGE_LEN = 20
_MAX_BROADCAST_LEN = 80
_MAX_SUBTITLE_LEN = 120
_MAX_METRICS = 6
_MAX_ITEMS = 12
_MIN_TTL_MS = 1000
_MAX_TTL_MS = 24 * 60 * 60 * 1000


def _sanitize_icon_asset(value: Any) -> str:
    text = str(value or "").strip().replace("\\", "/")
    if not text or text.startswith("/") or ".." in text.split("/"):
        return ""
    if any(part.startswith(".") for part in text.split("/") if part):
        return ""
    dot = text.rfind(".")
    if dot < 0 or text[dot:].lower() not in _ALLOWED_ICON_ASSET_EXTS:
        return ""
    return text[:200]


def _clamp_str(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text[:limit] if len(text) > limit else text


def _sanitize_popover_data(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    if raw.get("subtitle") is not None:
        out["subtitle"] = _clamp_str(raw.get("subtitle"), _MAX_SUBTITLE_LEN)
    metrics = raw.get("metrics")
    if isinstance(metrics, (list, tuple)):
        out["metrics"] = [
            {
                "label": _clamp_str(item.get("label"), 32),
                "value": _clamp_str(item.get("value"), 40),
            }
            for item in metrics[:_MAX_METRICS]
            if isinstance(item, Mapping)
        ]
    items = raw.get("items")
    if isinstance(items, (list, tuple)):
        out["items"] = [
            {
                "id": _clamp_str(item.get("id"), 64),
                "title": _clamp_str(item.get("title"), 64),
                "subtitle": _clamp_str(item.get("subtitle"), 96),
                "badge": _clamp_str(item.get("badge"), 24),
                "active": bool(item.get("active", False)),
            }
            for item in items[:_MAX_ITEMS]
            if isinstance(item, Mapping)
        ]
    return out


def _sanitize_island_state(
    pack_id: str,
    island_id: str,
    raw: Mapping[str, Any],
    now_ms: int,
) -> dict[str, Any]:
    tone = str(raw.get("tone") or "").strip().lower()
    indicator = str(raw.get("indicator") or "none").strip().lower()
    width = str(raw.get("width") or "").strip().lower()
    progress_raw = raw.get("progress")
    progress: float | None = None
    if isinstance(progress_raw, (int, float)) and not isinstance(progress_raw, bool):
        progress = max(0.0, min(1.0, float(progress_raw)))
    ttl_raw = raw.get("ttl_ms")
    ttl_ms: int | None = None
    if isinstance(ttl_raw, (int, float)) and not isinstance(ttl_raw, bool) and ttl_raw > 0:
        ttl_ms = max(_MIN_TTL_MS, min(_MAX_TTL_MS, int(ttl_raw)))
    broadcast_ms_raw = raw.get("broadcast_ms", 2800)
    broadcast_ms = 2800
    if isinstance(broadcast_ms_raw, (int, float)) and not isinstance(broadcast_ms_raw, bool):
        broadcast_ms = max(800, min(10000, int(broadcast_ms_raw)))
    state_payload = raw.get("state")
    show_icon_raw = raw.get("show_icon")
    show_icon: bool | None = show_icon_raw if isinstance(show_icon_raw, bool) else None
    return {
        "key": f"{pack_id}/{island_id}",
        "pack_id": pack_id,
        "island_id": island_id,
        "active": bool(raw.get("active", True)),
        "project_id": _clamp_str(raw.get("project_id"), 128),
        "label": _clamp_str(raw.get("label"), _MAX_LABEL_LEN),
        "dot_label": _clamp_str(raw.get("dot_label"), _MAX_DOT_LABEL_LEN),
        "badge": _clamp_str(raw.get("badge"), _MAX_BADGE_LEN),
        "tone": tone if tone in _ALLOWED_TONES else "",
        "indicator": indicator if indicator in _ALLOWED_INDICATORS else "none",
        "width": width if width in _ALLOWED_WIDTHS else "",
        "show_icon": show_icon,
        "icon_name": _clamp_str(raw.get("icon_name"), 32),
        "icon_text": _clamp_str(raw.get("icon_text"), 4),
        "icon_asset": _sanitize_icon_asset(raw.get("icon_asset")),
        "progress": progress,
        "broadcast": _clamp_str(raw.get("broadcast"), _MAX_BROADCAST_LEN),
        "broadcast_ms": broadcast_ms,
        "ttl_ms": ttl_ms,
        "expires_at": (now_ms + ttl_ms) if ttl_ms else None,
        "updated_at": now_ms,
        "popover_data": _sanitize_popover_data(raw.get("popover_data")),
        "state": dict(state_payload) if isinstance(state_payload, Mapping) else None,
    }


def _publish_island_event(pack_id: str, island_id: str, state: dict[str, Any] | None) -> None:
    try:
        from cyrene.observability.debug import publish_event_sync

        publish_event_sync({
            "type": "plugin_topbar_island_update",
            "pack_id": pack_id,
            "island_id": island_id,
            "key": f"{pack_id}/{island_id}",
            "active": bool(state and state.get("active")),
            "state": state,
        })
    except Exception:
        pass


class TopbarIslandRegistry:
    """In-memory live state registry for plugin-owned topbar islands."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._states: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _now_ms() -> int:
        return int(time.time() * 1000)

    def _prune_expired_locked(self, now_ms: int) -> list[tuple[str, str]]:
        expired: list[tuple[str, str]] = []
        for key, item in list(self._states.items()):
            expires_at = item.get("expires_at")
            if isinstance(expires_at, int) and expires_at <= now_ms:
                self._states.pop(key, None)
                expired.append((str(item.get("pack_id") or ""), str(item.get("island_id") or "")))
        return expired

    def update(self, pack_id: str, island_id: str, state: Mapping[str, Any]) -> dict[str, Any] | None:
        pack = str(pack_id or "").strip()
        island = str(island_id or "").strip()
        if not pack or not island:
            raise ValueError("pack_id and island_id are required")
        if state.get("active") is False:
            self.dismiss(pack, island)
            return None
        now_ms = self._now_ms()
        sanitized = _sanitize_island_state(pack, island, state, now_ms)
        with self._lock:
            self._prune_expired_locked(now_ms)
            self._states[sanitized["key"]] = sanitized
        _publish_island_event(pack, island, sanitized)
        return dict(sanitized)

    def dismiss(self, pack_id: str, island_id: str) -> bool:
        pack = str(pack_id or "").strip()
        island = str(island_id or "").strip()
        key = f"{pack}/{island}"
        with self._lock:
            removed = self._states.pop(key, None)
        if removed is not None:
            _publish_island_event(pack, island, None)
            return True
        return False

    def clear_pack(self, pack_id: str) -> int:
        pack = str(pack_id or "").strip()
        removed_items: list[tuple[str, str]] = []
        with self._lock:
            for key, item in list(self._states.items()):
                if str(item.get("pack_id") or "") == pack:
                    self._states.pop(key, None)
                    removed_items.append((pack, str(item.get("island_id") or "")))
        for p_id, i_id in removed_items:
            _publish_island_event(p_id, i_id, None)
        return len(removed_items)

    def prune_unavailable(self, operational_pack_ids: Iterable[str]) -> int:
        allowed = {str(item) for item in operational_pack_ids}
        removed_items: list[tuple[str, str]] = []
        with self._lock:
            for key, item in list(self._states.items()):
                pack = str(item.get("pack_id") or "")
                if pack not in allowed:
                    self._states.pop(key, None)
                    removed_items.append((pack, str(item.get("island_id") or "")))
        for p_id, i_id in removed_items:
            _publish_island_event(p_id, i_id, None)
        return len(removed_items)

    def snapshot(self, operational_pack_ids: Iterable[str] | None = None) -> dict[str, dict[str, Any]]:
        now_ms = self._now_ms()
        allowed = None if operational_pack_ids is None else {str(item) for item in operational_pack_ids}
        with self._lock:
            self._prune_expired_locked(now_ms)
            return {
                key: dict(item)
                for key, item in self._states.items()
                if allowed is None or str(item.get("pack_id") or "") in allowed
            }

    def clear(self) -> None:
        with self._lock:
            self._states.clear()


class PluginTopbarIslandHandle:
    """Pack-scoped ergonomic facade exposed via PluginApplicationContext."""

    def __init__(self, pack_id: str, registry: TopbarIslandRegistry | None = None) -> None:
        self._pack_id = str(pack_id or "").strip()
        self._registry = registry or get_topbar_island_registry()

    def update(self, island_id: str, **fields: Any) -> dict[str, Any] | None:
        return self._registry.update(self._pack_id, island_id, fields)

    def dismiss(self, island_id: str) -> bool:
        return self._registry.dismiss(self._pack_id, island_id)


_DEFAULT_REGISTRY = TopbarIslandRegistry()


def get_topbar_island_registry() -> TopbarIslandRegistry:
    return _DEFAULT_REGISTRY


__all__ = [
    "PluginTopbarIslandHandle",
    "TopbarIslandRegistry",
    "get_topbar_island_registry",
]
