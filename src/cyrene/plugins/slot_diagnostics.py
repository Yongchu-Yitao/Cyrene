"""Lightweight runtime diagnostics for frontend <PluginSlot> contributions.

Combines passive load/render error reports posted by the frontend with
on-demand live inspection over ``ui_surface`` so ``PluginManager(action="inspect")``
reports exact load failures, CSP/render exceptions, and mounted DOM geometry
without spawning headless browsers.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from typing import Any

_MAX_DIAGNOSTIC_ENTRIES = 128
_MAX_TEXT_LEN = 400
_MAX_STACK_LEN = 1200

_lock = threading.RLock()
_diagnostics: dict[tuple[str, str, str], dict[str, Any]] = {}


def _clean_text(value: Any, limit: int = _MAX_TEXT_LEN) -> str:
    text = str(value or "").strip()
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _normalize_error(raw: Any) -> dict[str, str] | None:
    if raw is None:
        return None
    if isinstance(raw, Mapping):
        name = _clean_text(raw.get("name"), 120)
        message = _clean_text(raw.get("message"), _MAX_TEXT_LEN)
        stack = _clean_text(raw.get("stack"), _MAX_STACK_LEN)
        phase = _clean_text(raw.get("phase"), 64)
        if not (name or message or stack):
            return None
        out: dict[str, str] = {}
        if phase:
            out["phase"] = phase
        if name:
            out["name"] = name
        if message:
            out["message"] = message
        if stack:
            out["stack"] = stack
        return out
    message = _clean_text(raw, _MAX_TEXT_LEN)
    return {"message": message} if message else None


def record_slot_diagnostic(pack_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Record or clear one frontend slot diagnostic entry."""
    pid = _clean_text(pack_id, 128)
    entry = _clean_text(payload.get("entry"), 240)
    slot = _clean_text(payload.get("slot"), 128)
    status = _clean_text(payload.get("status"), 64) or "unknown"
    error = _normalize_error(payload.get("error"))
    key = (pid, entry, slot)

    with _lock:
        if status == "ready" and error is None:
            # Clear stale load/render errors for this entry (and specific slot if given).
            if slot:
                _diagnostics.pop(key, None)
            else:
                for existing_key in list(_diagnostics):
                    if existing_key[0] == pid and existing_key[1] == entry:
                        _diagnostics.pop(existing_key, None)
            return {"ok": True, "cleared": True, "pack_id": pid, "entry": entry, "slot": slot}

        exported_raw = payload.get("exported_slots")
        exported_slots = (
            [_clean_text(item, 128) for item in exported_raw[:32] if _clean_text(item, 128)]
            if isinstance(exported_raw, (list, tuple))
            else []
        )
        record: dict[str, Any] = {
            "pack_id": pid,
            "entry": entry,
            "slot": slot,
            "status": status,
            "revision": _clean_text(payload.get("revision"), 64),
            "url": _clean_text(payload.get("url"), 300),
            "exported_slots": exported_slots,
            "safe_mode": bool(payload.get("safe_mode", False)),
            "error": error,
            "reported_at_ms": int(time.time() * 1000),
        }
        if key not in _diagnostics and len(_diagnostics) >= _MAX_DIAGNOSTIC_ENTRIES:
            oldest_key = min(
                _diagnostics,
                key=lambda k: int(_diagnostics[k].get("reported_at_ms") or 0),
            )
            _diagnostics.pop(oldest_key, None)
        _diagnostics[key] = record
        return dict(record)


def clear_pack_slot_diagnostics(pack_id: str) -> None:
    """Remove all stored slot diagnostics for one pack."""
    pid = _clean_text(pack_id, 128)
    with _lock:
        for key in list(_diagnostics):
            if key[0] == pid:
                _diagnostics.pop(key, None)


def clear_all_slot_diagnostics() -> None:
    """Clear every stored slot diagnostic (used on full reload or in tests)."""
    with _lock:
        _diagnostics.clear()


def get_pack_slot_diagnostics(pack_id: str, revision: str = "") -> list[dict[str, Any]]:
    """Return passively reported slot diagnostics for one pack, newest first."""
    pid = _clean_text(pack_id, 128)
    with _lock:
        items = [
            dict(rec) for key, rec in _diagnostics.items()
            if key[0] == pid and (not revision or rec["revision"] in ("", revision))
        ]
    items.sort(key=lambda item: int(item.get("reported_at_ms") or 0), reverse=True)
    return items


def _matches_revision(slots: Any, revision: str) -> bool:
    return (isinstance(slots, list) and bool(slots)
            and all(isinstance(slot, dict) and slot.get("revision") == revision for slot in slots))


def _surface_candidates(preferred: str, active: list[str]) -> list[str]:
    return list(dict.fromkeys(item for item in [preferred.strip(), *active] if item))[:3]


def _inspect_args(pid: str, expected: list[dict[str, Any]] | None) -> dict[str, Any]:
    args: dict[str, Any] = {"packId": pid}
    if expected:
        args["expected"] = [
            {key: item.get(key) for key in ("id", "entry", "revision", "trusted", "slots")}
            for item in expected
        ]
    return args


async def inspect_live_plugin_slots(
    pack_id: str,
    *,
    ui_instance_id: str = "",
    expected: list[dict[str, Any]] | None = None,
    timeout: float = 1.5,
) -> dict[str, Any]:
    """Query the live UI surface for mounted slot state and merge passive error reports."""
    from cyrene.workbench.ui import ui_surface

    pid = _clean_text(pack_id, 128)
    revision = expected[0].get("revision", "") if expected else ""
    args = _inspect_args(pid, expected)
    candidates = _surface_candidates(ui_instance_id, ui_surface.list_active_instance_ids())
    live_payload: dict[str, Any] | None = None
    last_error = ""
    for candidate_id in candidates:
        try:
            response = await ui_surface.request(
                candidate_id,
                "plugin.slots.inspect",
                args,
                timeout=timeout,
            )
        except Exception as exc:
            last_error = str(exc)
            continue
        if isinstance(response, dict) and response.get("ok") is True:
            if revision and not _matches_revision(response.get("slots"), revision):
                last_error = "slot_revision_mismatch"
                continue
            live_payload = response
            break
        if isinstance(response, dict):
            last_error = str(response.get("error") or "")

    reported = get_pack_slot_diagnostics(pid, revision)
    if live_payload is not None:
        return {
            "live_available": True,
            "source": "live_surface",
            "safe_mode": bool(live_payload.get("safe_mode", False)),
            "slots": list(live_payload.get("slots") or []),
            "reported_errors": reported,
        }

    return {
        "live_available": False,
        "source": "reported_only" if reported else "unavailable",
        "safe_mode": any(bool(item.get("safe_mode")) for item in reported),
        "slots": [],
        "reported_errors": reported,
        **({"surface_error": last_error} if last_error else {}),
    }


__all__ = [
    "clear_all_slot_diagnostics",
    "clear_pack_slot_diagnostics",
    "get_pack_slot_diagnostics",
    "inspect_live_plugin_slots",
    "record_slot_diagnostic",
]
