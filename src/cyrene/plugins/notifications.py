"""Unified NotificationHub and pack-scoped PluginNotificationHandle."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
import inspect
import logging
import math
import re
import threading
import time
from typing import Any
from urllib.parse import urlparse

from cyrene.core.plugin_boundary import PLUGIN_BOUNDARY_ERRORS

from .trust import is_pack_capability_trusted
from .ui_contributions import (
    NOTIFICATION_CHANNEL,
    NOTIFICATION_INTERCEPTOR,
)

logger = logging.getLogger(__name__)

_SEVERITIES = frozenset({"info", "success", "warning", "error", "urgent"})
_ACTION_KINDS = frozenset({"rpc", "navigate", "dismiss"})
_ACTION_TONES = frozenset({"default", "primary", "danger"})
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$")
_MAX_ACTIONS = 3
_INTERCEPTOR_TIMEOUT_SECONDS = 0.5
_DEFAULT_RATE_LIMIT_PER_MIN = 60


def _clamp(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text[:limit] if len(text) > limit else text


def _sanitize_icon(raw: Any) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    if raw.get("name"):
        out["name"] = _clamp(raw.get("name"), 32)
    if raw.get("text"):
        out["text"] = _clamp(raw.get("text"), 4)
    asset = _clamp(str(raw.get("asset") or "").replace("\\", "/"), 200)
    if asset and not asset.startswith("/") and ".." not in asset.split("/"):
        out["asset"] = asset
    return out


def _sanitize_target(raw: Any, pack_id: str) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    kind = str(raw.get("type") or "").strip()
    if kind == "external_url":
        url = str(raw.get("url") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        return {"type": "external_url", "url": url[:2048]}
    if kind in {"plugin_view", "plugin_page", "plugin_settings"}:
        target: dict[str, Any] = {
            "type": kind,
            "packId": str(raw.get("packId") or raw.get("pack_id") or pack_id or "").strip(),
        }
        for key in ("viewId", "pageId", "tabId", "scrollTo", "mode", "projectId"):
            alt = re.sub(r"([A-Z])", lambda m: "_" + m.group(1).lower(), key)
            val = raw.get(key) if raw.get(key) is not None else raw.get(alt)
            if val is not None and str(val).strip():
                target[key] = _clamp(val, 160)
        if isinstance(raw.get("state"), Mapping):
            target["state"] = dict(raw["state"])
        return target if target["packId"] else None
    if kind in {"chat", "project", "knowledge", "memory", "schedule", "settings"}:
        cleaned = {str(k): v for k, v in raw.items() if isinstance(k, str)}
        return cleaned
    return None


def _sanitize_actions(raw: Any, pack_id: str) -> list[dict[str, Any]]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    actions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if len(actions) >= _MAX_ACTIONS or not isinstance(item, Mapping):
            continue
        action_id = _clamp(item.get("id"), 64)
        label = _clamp(item.get("label"), 48)
        kind = str(item.get("kind") or "rpc").strip().lower()
        if not action_id or action_id in seen or not label or kind not in _ACTION_KINDS:
            continue
        tone = str(item.get("tone") or "default").strip().lower()
        if tone not in _ACTION_TONES:
            tone = "default"
        entry: dict[str, Any] = {
            "id": action_id,
            "label": label,
            "kind": kind,
            "tone": tone,
            "dismissOnClick": item.get("dismiss_on_click", item.get("dismissOnClick", True)) is not False,
        }
        if isinstance(item.get("i18n"), Mapping):
            entry["i18n"] = {str(k): dict(v) for k, v in item["i18n"].items() if isinstance(v, Mapping)}
        if kind == "rpc":
            method = _clamp(item.get("method"), 128)
            if not method or not _IDENTIFIER.fullmatch(method):
                continue
            entry["method"] = method
            if isinstance(item.get("payload"), Mapping):
                entry["payload"] = dict(item["payload"])
        elif kind == "navigate":
            target = _sanitize_target(item.get("target"), pack_id)
            if target is None:
                continue
            entry["target"] = target
        seen.add(action_id)
        actions.append(entry)
    return actions


def _sanitize_delivery(raw: Any, *, severity: str) -> dict[str, Any]:
    body = raw if isinstance(raw, Mapping) else {}
    persist = body.get("persist", True) is not False
    toast_raw = body.get("toast", "auto")
    if isinstance(toast_raw, bool):
        toast = toast_raw
    else:
        toast = (not persist) or severity in {"warning", "error", "urgent"}
    desktop_raw = body.get("desktop", False)
    if isinstance(desktop_raw, bool):
        desktop: bool | str = desktop_raw
    elif str(desktop_raw).strip().lower() == "auto":
        desktop = severity in {"warning", "error", "urgent"}
    else:
        desktop = False
    channels_raw = body.get("channels")
    if isinstance(channels_raw, str):
        channels = [channels_raw.strip()] if channels_raw.strip() else []
    elif isinstance(channels_raw, Sequence):
        channels = [str(c).strip() for c in channels_raw if str(c or "").strip()]
    else:
        channels = []
    return {
        "persist": persist,
        "toast": bool(toast),
        "droplet_pulse": body.get("droplet_pulse", persist) is not False,
        "desktop": bool(desktop),
        "channels": channels,
        "sound": _clamp(body.get("sound"), 96) if body.get("sound") else "",
        "silent_update": bool(body.get("silent_update", False)),
    }


def _scope_dedupe_key(pack_id: str, dedupe_key: str) -> str:
    key = _clamp(dedupe_key, 128)
    if not key:
        return ""
    if pack_id and not key.startswith(f"{pack_id}:"):
        return f"{pack_id}:{key}"[:128]
    return key


def _apply_interceptor_patch(current: dict[str, Any], patch: Mapping[str, Any]) -> None:
    for key in ("title", "body", "severity", "category", "tab", "sound"):
        if key in patch and patch[key] is not None:
            current[key] = str(patch[key])
    if isinstance(patch.get("delivery"), Mapping):
        current["delivery"] = {**dict(current.get("delivery") or {}), **dict(patch["delivery"])}
    if "sound" in patch and patch["sound"] is not None:
        current["delivery"] = {**dict(current.get("delivery") or {}), "sound": _clamp(patch["sound"], 96)}
    if isinstance(patch.get("actions"), Sequence):
        current["actions"] = _sanitize_actions(patch["actions"], str(current.get("packId") or ""))
    if isinstance(patch.get("target"), Mapping):
        t = _sanitize_target(patch["target"], str(current.get("packId") or ""))
        if t is not None:
            current["target"] = t


def _merge_update_delivery(existing: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    merged = {
        **dict(existing.get("delivery") or {}),
        **(dict(patch["delivery"]) if isinstance(patch.get("delivery"), Mapping) else {}),
    }
    if "silent_update" in patch:
        merged["silent_update"] = bool(patch["silent_update"])
    if "sound" in patch:
        merged["sound"] = _clamp(patch["sound"], 96) if patch["sound"] else ""
    return merged


class NotificationHub:
    """Central notification coordinator unifying store, SSE toasts, desktop, channels & interceptors."""

    def __init__(self, *, rate_limit_per_minute: int = _DEFAULT_RATE_LIMIT_PER_MIN) -> None:
        self._lock = threading.Lock()
        self._rate_limit = max(1, int(rate_limit_per_minute))
        self._pack_timestamps: dict[str, deque[float]] = {}
        self._deferred: dict[asyncio.Task[None], Any] = {}

    def _check_rate_limit(self, pack_id: str) -> None:
        if not pack_id:
            return
        now = time.monotonic()
        with self._lock:
            bucket = self._pack_timestamps.setdefault(pack_id, deque())
            while bucket and now - bucket[0] > 60.0:
                bucket.popleft()
            if len(bucket) >= self._rate_limit:
                raise RuntimeError(f"Notification rate limit exceeded for plugin pack: {pack_id}")
            bucket.append(now)

    @staticmethod
    def _host():
        from cyrene.plugins.application import application_plugin_scope

        return application_plugin_scope()

    def _active_interceptors(self) -> list[tuple[str, Any]]:
        host = self._host()
        if host is None:
            return []
        entries = [
            (pack_id, contrib)
            for pack_id, contrib in host.application_extensions(NOTIFICATION_INTERCEPTOR)
            if is_pack_capability_trusted(pack_id, "notification_interceptor")
        ]
        entries.sort(key=lambda item: (int(item[1].priority), item[0], item[1].id))
        return entries

    def _active_channels(self) -> dict[str, tuple[str, Any]]:
        host = self._host()
        if host is None:
            return {}
        channels: dict[str, tuple[str, Any]] = {}
        for pack_id, contrib in host.application_extensions(NOTIFICATION_CHANNEL):
            canonical = f"{pack_id}/{contrib.id}"
            channels[canonical] = (pack_id, contrib)
            channels.setdefault(contrib.id, (pack_id, contrib))
        return channels

    def _defer(self, envelope: dict[str, Any], deliver_at: float, notification_id: str) -> None:
        host = self._host()
        expires = envelope.get("expiresAt")
        deadline = datetime.fromisoformat(expires).timestamp() if expires else None
        if deadline is not None and deadline <= deliver_at:
            return

        async def deliver_later() -> None:
            try:
                await asyncio.sleep(max(0, deliver_at - time.time()))
                if deadline is not None and time.time() >= deadline:
                    return
                if host and envelope["packId"] and not host.pack_operational(envelope["packId"]):
                    return
                await self._deliver(envelope, notification_id)
            except LookupError:
                # A pending update may have expired or been dismissed.
                logger.debug("Deferred notification no longer exists", exc_info=True)
            except Exception:
                logger.exception("Deferred notification delivery failed")

        def forget(task: asyncio.Task[None]) -> None:
            with self._lock:
                self._deferred.pop(task, None)

        task = asyncio.create_task(deliver_later())
        with self._lock:
            self._deferred[task] = host
        task.add_done_callback(forget)

    async def cancel_deferred(self, host: Any) -> None:
        loop = asyncio.get_running_loop()
        with self._lock:
            pending = [task for task, owner in self._deferred.items()
                       if owner is host and task.get_loop() is loop and task is not asyncio.current_task()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def _run_interceptors(self, envelope: dict[str, Any], notification_id: str = "") -> tuple[str, dict[str, Any]]:
        critical = bool(envelope.get("systemCritical"))
        current = dict(envelope)
        for pack_id, interceptor in self._active_interceptors():
            try:
                raw = interceptor.handler(dict(current), {"pack_id": pack_id, "interceptor_id": interceptor.id})
                if inspect.isawaitable(raw):
                    raw = await asyncio.wait_for(raw, timeout=_INTERCEPTOR_TIMEOUT_SECONDS)
            except (asyncio.TimeoutError, *PLUGIN_BOUNDARY_ERRORS):
                logger.warning("Notification interceptor %s/%s failed open", pack_id, interceptor.id, exc_info=True)
                continue
            if not isinstance(raw, Mapping):
                continue
            decision = str(raw.get("decision") or "pass").strip().lower()
            if decision == "suppress":
                if critical:
                    logger.info("Ignored suppress on system_critical notification by %s/%s", pack_id, interceptor.id)
                    continue
                return "suppress", current
            if decision == "defer":
                if critical:
                    continue
                deliver_at = raw.get("deliver_at")
                if type(deliver_at) not in (int, float) or not (0 < deliver_at < math.inf):
                    continue
                self._defer(current, deliver_at, notification_id)
                return "defer", current
            if decision == "modify" and isinstance(raw.get("patch"), Mapping):
                _apply_interceptor_patch(current, raw["patch"])
        return "pass", current

    @staticmethod
    def _publish_toast_event(item: Mapping[str, Any]) -> None:
        try:
            from cyrene.observability.debug import publish_event_sync

            delivery = item.get("delivery") if isinstance(item.get("delivery"), Mapping) else {}
            sound = str(item.get("sound") or delivery.get("sound") or "")
            publish_event_sync({
                "type": "notification_toast",
                "notification": dict(item),
                "title": str(item.get("title") or ""),
                "body": str(item.get("body") or ""),
                "severity": str(item.get("severity") or "info"),
                "pack_id": str(item.get("packId") or ""),
                "dedupe_key": str(item.get("dedupeKey") or ""),
                "sound": sound,
                "ts": datetime.now(timezone.utc).isoformat(),
            })
        except Exception:
            logger.debug("Could not publish notification_toast event", exc_info=True)

    async def _deliver_channels(self, envelope: Mapping[str, Any]) -> dict[str, Any]:
        delivery = envelope.get("delivery") if isinstance(envelope.get("delivery"), Mapping) else {}
        requested = list(delivery.get("channels") or [])
        results: dict[str, Any] = {}
        if delivery.get("desktop") and "desktop" not in requested:
            requested.insert(0, "desktop")
        if not requested:
            return results
        plugin_channels = self._active_channels()
        from cyrene.platform import notifications as platform_notifications

        title = str(envelope.get("title") or "Cyrene")
        body = str(envelope.get("body") or "")
        for name in requested:
            if name in {"in_app", "sse"}:
                results[name] = {"ok": True}
                continue
            if name in plugin_channels:
                pack_id, contrib = plugin_channels[name]
                if callable(contrib.is_configured):
                    try:
                        if not contrib.is_configured():
                            results[name] = {"ok": False, "error": "not_configured"}
                            continue
                    except Exception:
                        results[name] = {"ok": False, "error": "config_check_failed"}
                        continue
                try:
                    res = contrib.handler(dict(envelope))
                    if inspect.isawaitable(res):
                        res = await asyncio.wait_for(res, timeout=10.0)
                    results[name] = dict(res) if isinstance(res, Mapping) else {"ok": bool(res)}
                except (asyncio.TimeoutError, *PLUGIN_BOUNDARY_ERRORS) as exc:
                    logger.warning("Plugin notification channel %s/%s failed: %s", pack_id, contrib.id, exc)
                    results[name] = {"ok": False, "error": str(exc)}
                continue
            if name in {"desktop", "webhook", "telegram", "wechat", "auto", "broadcast"}:
                res = await platform_notifications.notify(title, body, channel=name)
                results[name] = res
                continue
            results[name] = {"ok": False, "error": f"Unknown notification channel: {name}"}
        return results

    async def send(
        self,
        *,
        title: str,
        body: str = "",
        pack_id: str = "",
        category: str = "",
        tab: str = "system",
        severity: str = "info",
        dedupe_key: str = "",
        group_key: str = "",
        icon: Mapping[str, Any] | None = None,
        progress: float | None = None,
        target: Mapping[str, Any] | None = None,
        actions: Sequence[Mapping[str, Any]] = (),
        delivery: Mapping[str, Any] | None = None,
        sound: str = "",
        ttl_seconds: int | None = None,
        project_ref: str | None = None,
        source: str = "",
        source_label: str = "",
        link_label: str = "",
        meta: Mapping[str, Any] | None = None,
        system_critical: bool = False,
        language: str | None = None,
        _existing: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        pid = _clamp(pack_id, 128)
        self._check_rate_limit(pid)
        clean_title = _clamp(title, 120)
        if not clean_title:
            raise ValueError("title is required")
        sev = str(severity or "info").strip().lower()
        if sev not in _SEVERITIES:
            sev = "info"
        norm_delivery = _sanitize_delivery(delivery, severity=sev)
        if sound and not norm_delivery.get("sound"):
            norm_delivery["sound"] = _clamp(sound, 96)
        scoped_dedupe = _scope_dedupe_key(pid, dedupe_key)
        clean_category = _clamp(category or tab or "system", 128)
        prog: float | None = None
        if isinstance(progress, (int, float)) and not isinstance(progress, bool):
            prog = max(0.0, min(1.0, float(progress)))
        expires_at = _existing.get("expiresAt") if _existing and ttl_seconds is None else None
        if isinstance(ttl_seconds, (int, float)) and not isinstance(ttl_seconds, bool) and ttl_seconds > 0:
            expires_at = (datetime.now(timezone.utc) + timedelta(seconds=min(float(ttl_seconds), 86400 * 30))).isoformat()

        envelope: dict[str, Any] = {
            "title": clean_title,
            "body": _clamp(body, 400),
            "tab": tab,
            "category": clean_category,
            "severity": sev,
            "packId": pid,
            "dedupeKey": scoped_dedupe,
            "groupKey": _clamp(group_key, 128),
            "icon": _sanitize_icon(icon),
            "progress": prog,
            "target": _sanitize_target(target, pid),
            "actions": _sanitize_actions(actions, pid),
            "delivery": norm_delivery,
            "expiresAt": expires_at,
            "projectRef": project_ref,
            "source": _clamp(source or (f"plugin:{pid}" if pid else ""), 80),
            "sourceLabel": _clamp(source_label, 80),
            "linkLabel": _clamp(link_label, 80),
            "meta": dict(meta) if isinstance(meta, Mapping) else {},
            "systemCritical": bool(system_critical and not pid),
            "language": language,
        }

        notification_id = str(_existing["id"]) if _existing else ""
        decision, envelope = await self._run_interceptors(envelope, notification_id)
        if decision != "pass":
            return {"ok": True, "decision": decision, "notification": None, "channels": {}}

        return await self._deliver(envelope, notification_id)

    async def _deliver(self, envelope: dict[str, Any], notification_id: str) -> dict[str, Any]:
        final_delivery = envelope["delivery"]
        persisted: dict[str, Any] | None = None
        if final_delivery.get("persist", True):
            from cyrene.workbench.application import notifications as wb_notifications

            try:
                persisted = await asyncio.to_thread(
                    wb_notifications.upsert_notification,
                    notification_id=notification_id,
                    title=envelope["title"],
                    body=envelope["body"],
                    tab=envelope["tab"],
                    category=envelope["category"],
                    severity=envelope["severity"],
                    pack_id=envelope["packId"],
                    dedupe_key=envelope["dedupeKey"],
                    group_key=envelope["groupKey"],
                    icon=envelope["icon"],
                    progress=envelope["progress"],
                    target=envelope["target"],
                    actions=envelope["actions"],
                    delivery=final_delivery,
                    expires_at=envelope["expiresAt"],
                    system_critical=envelope["systemCritical"],
                    project_ref=envelope["projectRef"],
                    source=envelope["source"],
                    source_label=envelope["sourceLabel"],
                    link_label=envelope["linkLabel"],
                    meta=envelope["meta"],
                    language=envelope["language"],
                    silent_update=bool(final_delivery.get("silent_update")),
                )
            except RuntimeError:
                # Workbench store may not be configured in standalone/CLI tests.
                persisted = None

        toast_item = persisted or {
            "id": f"ephemeral_{int(time.time() * 1000)}",
            **envelope,
            "createdAt": datetime.now(timezone.utc).isoformat(),
            "read": False,
        }
        if final_delivery.get("toast") and not final_delivery.get("silent_update"):
            self._publish_toast_event(toast_item)

        channels = await self._deliver_channels(toast_item)
        return {
            "ok": True,
            "decision": "pass",
            "notification": persisted or toast_item,
            "channels": channels,
        }

    async def update(
        self,
        identifier: str,
        *,
        pack_id: str = "",
        **patch: Any,
    ) -> dict[str, Any]:
        from cyrene.workbench.application import notifications as wb_notifications

        pid = _clamp(pack_id, 128)
        key = str(identifier or "").strip()
        if not key:
            raise ValueError("notification id or dedupe_key is required")
        scoped = _scope_dedupe_key(pid, key) if not key.startswith("notif_") else key
        existing = await asyncio.to_thread(wb_notifications.get_notification, scoped, pack_id=pid)
        if existing is None and scoped != key:
            existing = await asyncio.to_thread(wb_notifications.get_notification, key, pack_id=pid)
        if existing is None:
            raise LookupError(f"Notification not found: {key}")

        merged_delivery = _merge_update_delivery(existing, patch)

        return await self.send(
            title=str(patch.get("title") if patch.get("title") is not None else existing.get("title") or ""),
            body=str(patch.get("body") if patch.get("body") is not None else existing.get("body") or ""),
            pack_id=pid or str(existing.get("packId") or ""),
            category=str(patch.get("category") or existing.get("category") or existing.get("tab") or "system"),
            tab=str(patch.get("tab") or existing.get("tab") or "system"),
            severity=str(patch.get("severity") or existing.get("severity") or "info"),
            _existing=existing,
            dedupe_key=str(existing.get("dedupeKey") or ""),
            system_critical=bool(existing.get("systemCritical")),
            language=existing.get("language"),
            group_key=str(patch.get("group_key") if "group_key" in patch else existing.get("groupKey") or ""),
            icon=patch.get("icon") if "icon" in patch else existing.get("icon"),
            progress=patch["progress"] if "progress" in patch else existing.get("progress"),
            target=patch["target"] if "target" in patch else existing.get("target"),
            actions=patch["actions"] if "actions" in patch else existing.get("actions") or (),
            delivery=merged_delivery,
            ttl_seconds=patch.get("ttl_seconds"),
            project_ref=patch.get("project_ref") or existing.get("projectId") or None,
            source=str(patch.get("source") or existing.get("source") or ""),
            source_label=str(patch.get("source_label") or existing.get("sourceLabel") or ""),
            link_label=str(patch.get("link_label") or existing.get("linkLabel") or ""),
            meta=patch.get("meta") if "meta" in patch else existing.get("meta"),
        )

    async def dismiss(self, identifier: str, *, pack_id: str = "") -> dict[str, Any]:
        from cyrene.workbench.application import notifications as wb_notifications

        pid = _clamp(pack_id, 128)
        key = str(identifier or "").strip()
        scoped = _scope_dedupe_key(pid, key) if pid and not key.startswith("notif_") else key
        removed = await asyncio.to_thread(wb_notifications.dismiss_notification, scoped, pack_id=pid)
        if not removed and scoped != key:
            removed = await asyncio.to_thread(wb_notifications.dismiss_notification, key, pack_id=pid)
        return {"ok": True, "removed": bool(removed)}

    async def invoke_action(
        self,
        notification_id: str,
        action_id: str,
        *,
        project_id: str = "",
    ) -> dict[str, Any]:
        from cyrene.workbench.application import notifications as wb_notifications

        item = await asyncio.to_thread(wb_notifications.get_notification, notification_id)
        if item is None:
            raise LookupError("Notification not found")
        actions = item.get("actions") if isinstance(item.get("actions"), list) else []
        action = next((a for a in actions if isinstance(a, Mapping) and str(a.get("id")) == action_id), None)
        if action is None:
            raise LookupError("Notification action not found")
        kind = str(action.get("kind") or "")
        result: Any = None
        if kind == "rpc":
            pack_id = str(item.get("packId") or "").strip()
            method = str(action.get("method") or "").strip()
            host = self._host()
            if not pack_id or not method or host is None:
                raise RuntimeError("Plugin notification action host is unavailable")
            result = await host.call_frontend_method(
                pack_id,
                method,
                {
                    "notification_id": item["id"],
                    "action_id": action_id,
                    "dedupe_key": item.get("dedupeKey") or "",
                    "payload": dict(action.get("payload") or {}),
                },
                project_id=project_id or str(item.get("projectId") or ""),
            )
        if action.get("dismissOnClick", True):
            await asyncio.to_thread(wb_notifications.mark_notifications_read, [item["id"]])
        return {
            "ok": True,
            "kind": kind,
            "target": action.get("target"),
            "result": result,
        }


class PluginNotificationHandle:
    """Pack-scoped ergonomic facade exposed via PluginApplicationContext.notifications."""

    def __init__(self, pack_id: str, hub: NotificationHub | None = None) -> None:
        self._pack_id = str(pack_id or "").strip()
        self._hub = hub or get_notification_hub()

    async def send(self, title: str, body: str = "", **kwargs: Any) -> dict[str, Any]:
        kwargs.pop("pack_id", None)
        kwargs.pop("system_critical", None)
        kwargs.pop("_existing", None)
        return await self._hub.send(title=title, body=body, pack_id=self._pack_id, **kwargs)

    async def update(self, identifier: str, **patch: Any) -> dict[str, Any]:
        patch.pop("pack_id", None)
        return await self._hub.update(identifier, pack_id=self._pack_id, **patch)

    async def dismiss(self, identifier: str) -> dict[str, Any]:
        return await self._hub.dismiss(identifier, pack_id=self._pack_id)


_DEFAULT_HUB = NotificationHub()


def get_notification_hub() -> NotificationHub:
    return _DEFAULT_HUB


__all__ = [
    "NotificationHub",
    "PluginNotificationHandle",
    "get_notification_hub",
]
