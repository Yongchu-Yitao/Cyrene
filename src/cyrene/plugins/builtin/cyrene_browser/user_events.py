"""In-memory user browser interaction capture and inspection tool."""

from __future__ import annotations

import json
import threading
from collections import OrderedDict, deque
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from cyrene.core.plugin import PluginContext
from cyrene.plugins.native_runtime import plugin_localized, run_context_value

TOOL_NAME = "browser_user_events"
TOOL_METADATA = {"main_only": True}
TOOL_DEF = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": (
            "List recent user-driven operations in the embedded browser for "
            "the current chat session, including clicks, text input, scrolling, "
            "and navigation."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Maximum recent operations. Default 20, max 100.",
                },
                "round_id": {
                    "type": "string",
                    "description": "Optional round id; omit for the whole chat.",
                },
            },
        },
    },
}

SENSITIVE_BROWSER_TERMS = frozenset({
    "password", "passwd", "passcode", "pwd", "otp", "one-time",
    "verification code", "验证码", "密码", "token", "secret", "api_key",
    "apikey", "api key", "access_key", "cookie", "authorization",
    "credit card", "card number", "银行卡", "cvv", "cvc",
})

# Do not retain physical key codes, text, or modifiers. Even without
# KeyboardEvent.key, those fields can disclose individual characters.
_NAVIGATION_KEYS = frozenset({
    "Enter", "Tab", "Escape", "Backspace", "Delete", "ArrowLeft", "ArrowRight",
    "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown",
})

_MAX_SESSIONS = 64
_MAX_EVENTS_PER_SESSION = 200


def _truncate(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def browser_target_label(target: Mapping[str, Any]) -> str:
    if not isinstance(target, Mapping):
        return ""
    text = _truncate(target.get("text") or target.get("innerText"), 80)
    aria = _truncate(target.get("ariaLabel") or target.get("aria_label"), 80)
    name = _truncate(target.get("name"), 80)
    placeholder = _truncate(target.get("placeholder"), 80)
    element_id = _truncate(target.get("id"), 80)
    role = _truncate(target.get("role"), 40)
    tag = _truncate(target.get("tag") or target.get("tagName"), 40).lower()
    label = text or aria or placeholder or name or element_id
    prefix = role or tag
    return f"{prefix} {label!r}" if prefix and label else label or prefix


def sanitize_browser_capture(
    kind: str,
    payload: Mapping[str, Any] | None,
    target: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    event_kind = str(kind or "").strip().lower()
    clean_payload = json.loads(json.dumps(dict(payload or {}), ensure_ascii=False))
    clean_target = json.loads(json.dumps(dict(target or {}), ensure_ascii=False))
    haystack = " ".join(
        str(clean_target.get(key) or "")
        for key in (
            "type", "id", "name", "role", "text", "ariaLabel", "aria_label", "placeholder",
        )
    ).lower()
    sensitive_target = any(term in haystack for term in SENSITIVE_BROWSER_TERMS)
    sensitive_keys = {
        "password", "passwd", "passcode", "otp", "token", "secret", "cookie",
        "authorization", "card_number", "cardnumber", "cvv", "cvc",
    }
    for key in list(clean_payload):
        lowered = str(key).lower()
        if lowered in sensitive_keys or (sensitive_target and lowered in {"value", "text", "query"}):
            clean_payload[key] = "[redacted]"
    if (
        event_kind == "text"
        and not browser_target_label(clean_target)
        and clean_payload.get("text") not in (None, "")
    ):
        clean_payload["text"] = "[redacted-unattributed-text]"
    keyboard = event_kind in {"key", "keydown", "keyup", "keypress"}
    if sensitive_target or keyboard:
        for key in ("value", "text", "innerText", "textContent", "query"):
            if key in clean_target:
                clean_target[key] = "[redacted]"
    if keyboard:
        key = str(clean_payload.get("key") or "")
        phase = str(clean_payload.get("event") or "")
        clean_payload = {"key": key if key in _NAVIGATION_KEYS else "[text-key]"}
        if phase in {"keyDown", "keyUp", "rawKeyDown"}:
            clean_payload["event"] = phase
    return clean_payload, clean_target


def _browser_value_preview(
    kind: str,
    payload: Mapping[str, Any],
    target: Mapping[str, Any],
) -> str:
    target_type = str(target.get("type") or "").lower()
    target_name = str(target.get("name") or target.get("id") or "").lower()
    if "password" in target_type or "password" in target_name:
        return "[redacted]"
    for key in ("value", "text", "query", "url", "href"):
        if payload.get(key) not in (None, ""):
            value = str(payload.get(key) or "")
            return value[:117] + "..." if len(value) > 120 else value
    if kind in {"scroll", "wheel"}:
        return _truncate(
            f"x={payload.get('scrollX', payload.get('x', ''))}, "
            f"y={payload.get('scrollY', payload.get('y', ''))}",
            80,
        )
    return ""


def browser_event_learning_fields(
    kind: str,
    payload: Mapping[str, Any],
    target: Mapping[str, Any],
    url: str,
    title: str,
) -> dict[str, str]:
    event_kind = str(kind or "event").strip() or "event"
    target_label = browser_target_label(target)
    value_preview = _browser_value_preview(event_kind, payload, target)
    page = title or url
    if event_kind in {"input", "text"}:
        destination = target_label or "focused field"
        action = (
            f"entered {value_preview!r} into {destination}"
            if value_preview
            else f"entered text into {destination}"
        )
        purpose = f"provide browser input for {destination}"
    elif event_kind == "click":
        destination = target_label or "page element"
        action = f"clicked {destination}"
        purpose = f"activate {destination}"
    elif event_kind == "submit":
        destination = target_label or "browser form"
        action = f"submitted {destination}"
        purpose = f"submit {destination}"
    elif event_kind in {"navigate", "navigation"}:
        action = f"navigated to {value_preview or url or 'browser page'}"
        purpose = "open or change browser page"
    elif event_kind in {"scroll", "wheel"}:
        action = f"scrolled {page or 'browser page'}"
        purpose = "inspect more page content"
    elif event_kind in {"back", "forward", "reload", "select_tab", "close_tab"}:
        action = f"{event_kind.replace('_', ' ')} on {page or 'browser tab'}"
        purpose = "manage browser navigation state"
    else:
        destination = target_label or page or "browser page"
        action = f"performed browser user event {event_kind} on {destination}"
        purpose = "continue browser task"
    return {
        "purpose": _truncate(purpose, 240),
        "action_summary": _truncate(action, 300),
        "object_summary": _truncate(target_label or page or url, 240),
        "value_preview": _truncate(value_preview, 160),
    }


class BrowserUserEventBuffer:
    """Bounded in-memory ring buffer of sanitized user browser events per session."""

    def __init__(
        self,
        *,
        max_sessions: int = _MAX_SESSIONS,
        max_events_per_session: int = _MAX_EVENTS_PER_SESSION,
    ) -> None:
        self._max_sessions = max(1, int(max_sessions))
        self._max_events = max(1, int(max_events_per_session))
        self._lock = threading.Lock()
        self._sessions: OrderedDict[str, deque[dict[str, Any]]] = OrderedDict()

    def record(
        self,
        *,
        session_id: str = "",
        round_id: str = "",
        event_kind: str,
        payload: Mapping[str, Any] | None = None,
        browser_url: str = "",
        browser_title: str = "",
        target: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        sid = str(session_id or "").strip() or "browser_session_default"
        rid = str(round_id or "").strip()
        kind = str(event_kind or "event").strip() or "event"
        clean_payload, clean_target = sanitize_browser_capture(kind, payload, target)
        url = _truncate(browser_url, 500)
        title = _truncate(browser_title, 240)
        now = datetime.now(timezone.utc).isoformat()
        learning_fields = browser_event_learning_fields(
            kind, clean_payload, clean_target, url, title
        )
        with self._lock:
            bucket = self._sessions.get(sid)
            if bucket is None:
                bucket = deque(maxlen=self._max_events)
                self._sessions[sid] = bucket
            else:
                self._sessions.move_to_end(sid)
            while len(self._sessions) > self._max_sessions:
                self._sessions.popitem(last=False)
            next_index = (bucket[-1]["index"] + 1) if bucket else 0
            entry = {
                "id": f"browser_event_{uuid4().hex[:12]}",
                "session_id": sid,
                "round_id": rid,
                "created_at": now,
                "index": next_index,
                "kind": kind,
                "tool": f"browser.user.{kind}",
                "url": url,
                "title": title,
                "target": clean_target,
                "payload": clean_payload,
                **learning_fields,
            }
            bucket.append(entry)
            return dict(entry)

    def list_recent(
        self,
        *,
        session_id: str = "",
        round_id: str = "",
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        sid = str(session_id or "").strip()
        rid = str(round_id or "").strip()
        capped = max(1, min(int(limit or 30), 100))
        if not sid:
            return []
        with self._lock:
            bucket = self._sessions.get(sid)
            if not bucket:
                return []
            items = list(bucket)
        if rid:
            items = [item for item in items if item.get("round_id") == rid]
        return [dict(item) for item in items[-capped:]]

    def clear_session(self, session_id: str) -> None:
        sid = str(session_id or "").strip()
        if not sid:
            return
        with self._lock:
            self._sessions.pop(sid, None)

    def clear_all(self) -> None:
        with self._lock:
            self._sessions.clear()


def _event_label(event: dict[str, Any]) -> str:
    kind = str(event.get("kind") or "event")
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    target = event.get("target") if isinstance(event.get("target"), dict) else {}
    bits = [f"{event.get('created_at')}: browser.user.{kind}"]
    for label, value in (
        ("purpose", event.get("purpose")),
        ("action", event.get("action_summary")),
        ("object", event.get("object_summary")),
        ("title", event.get("title")),
        ("url", event.get("url")),
    ):
        if value:
            bits.append(f"{label}={value!r}")
    compact_target = {
        key: value for key, value in target.items() if value not in ("", None)
    }
    compact_payload = {
        key: value for key, value in payload.items() if value not in ("", None)
    }
    if compact_target:
        bits.append(f"target={compact_target}")
    if compact_payload:
        bits.append(f"payload={compact_payload}")
    return " | ".join(bits)


async def _tool_browser_user_events(
    args: dict[str, Any],
    context: PluginContext,
) -> str:
    browser_service = context.services.get("browser")
    if browser_service is None:
        raise RuntimeError("Browser Plugin application service is unavailable")
    try:
        limit = int(args.get("limit") or 20)
    except (TypeError, ValueError):
        limit = 20
    session_id = str(run_context_value(context, "session_id") or "").strip()
    round_id = str(args.get("round_id") or "").strip()
    if round_id == "current":
        round_id = str(run_context_value(context, "round_id") or "").strip()
    events = await browser_service.list_recent_browser_user_events(
        session_id=session_id,
        round_id=round_id,
        limit=limit,
    )
    if not events and round_id:
        events = await browser_service.list_recent_browser_user_events(
            session_id=session_id,
            round_id="",
            limit=limit,
        )
    if not events:
        return plugin_localized(
            context,
            "No recent user browser operations were recorded for the current chat session.",
            "当前对话会话中没有记录到最近的用户浏览器操作。",
        )
    return (
        plugin_localized(
            context,
            "Recent user browser operations:",
            "最近的用户浏览器操作：",
        )
        + "\n"
        + "\n".join(_event_label(event) for event in events)
    )


handler = _tool_browser_user_events

__all__ = [
    "BrowserUserEventBuffer",
    "SENSITIVE_BROWSER_TERMS",
    "TOOL_DEF",
    "TOOL_METADATA",
    "TOOL_NAME",
    "browser_event_learning_fields",
    "browser_target_label",
    "handler",
    "sanitize_browser_capture",
]
