"""Official ACP v1 session/update & client request -> unified AgentEvent mapper.

Maps official ACP v1 ``session/update`` variants, ``session/request_permission``
requests, and ``elicitation/create`` requests into Cyrene's unified
``AgentEvent`` envelope.  Every payload is recursively scrubbed for secret
fields/values before leaving this module, and ``actorId`` / ``parentRunId`` are
preserved for multi-agent / Swarm orchestration.
"""

from __future__ import annotations

import re
from typing import Any

from cyrene.agents.acp_protocol import (
    ACP_METHOD_AUTH_STATUS_UPDATE,
    ACP_METHOD_ELICITATION_CREATE,
    ACP_METHOD_QUOTA_STATUS_UPDATE,
    ACP_METHOD_REQUEST_PERMISSION,
    ACP_METHOD_SESSION_UPDATE,
)
from cyrene.agents.events import event_envelope

_SECRET_KEY_PATTERNS = (
    "token",
    "api_key",
    "api-key",
    "apikey",
    "authorization",
    "secret",
    "password",
    "credential",
    "cookie",
    "oauth",
    "private_key",
    "privatekey",
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_NORMALIZED_SECRET_KEY_PATTERNS = tuple(
    dict.fromkeys(_NON_ALNUM_RE.sub("", marker) for marker in _SECRET_KEY_PATTERNS)
)
_VALUE_SECRET_PATTERN = re.compile(
    r"(?i)(bearer\s+|authorization\s*[:=]\s*|api[_-]?key\s*[:=]\s*|"
    r"secret\s*[:=]\s*|token\s*[:=]\s*|password\s*[:=]\s*)\S+"
)
_REDACTED_VALUE = "[redacted]"

_TERMINAL_RUN_EVENTS = frozenset({"run.completed", "run.failed", "run.cancelled"})
_ACTIVE_TOOL_STATUSES = frozenset({"running", "in_progress", "pending"})
_TOOL_TERMINAL_STATUSES = frozenset({"completed", "failed", "error", "expired", "cancelled"})


def redact_secrets(value: Any) -> Any:
    """Recursively drop credential-like keys and redact credential-like values."""
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and key.isascii() and key.isalnum():
                normalized = key.lower()
            else:
                normalized = _NON_ALNUM_RE.sub("", str(key).casefold())
            if (
                not normalized.endswith("tokens")
                and any(marker in normalized for marker in _NORMALIZED_SECRET_KEY_PATTERNS)
            ):
                continue
            result[str(key)] = redact_secrets(item)
        return result
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item) for item in value]
    if isinstance(value, str):
        if _VALUE_SECRET_PATTERN.search(value):
            return _REDACTED_VALUE
        return value
    return value


def _params(frame: dict[str, Any]) -> dict[str, Any]:
    params = frame.get("params")
    return params if isinstance(params, dict) else {}


def _pick(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None


def _as_str(value: Any) -> str:
    return str(value or "").strip()


def _without_inline_media(value: Any) -> Any:
    """Strip inline binary payloads before storing tool outputs in run history."""
    if isinstance(value, list):
        return [_without_inline_media(item) for item in value]
    if not isinstance(value, dict):
        return value
    kind = _as_str(value.get("type")).lower()
    mime_type = _as_str(
        _pick(value.get("mimeType"), value.get("mime"), value.get("content_type"))
    ).lower()
    cleaned: dict[str, Any] = {}
    for key, item in value.items():
        if key in {"data", "blob"} and (
            bool(mime_type)
            or kind in {"image", "file", "resource", "blob", "audio", "artifact"}
        ):
            continue
        if key in {"url", "uri"} and isinstance(item, str) and item.lower().startswith("data:"):
            continue
        cleaned[str(key)] = _without_inline_media(item)
    return cleaned


def _coerce_options(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    options: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        option_id = _as_str(_pick(item.get("optionId"), item.get("option_id"), item.get("id")))
        if not option_id:
            continue
        option: dict[str, Any] = {
            "id": option_id,
            "label": _as_str(item.get("name") or item.get("label") or item.get("title") or option_id),
        }
        description = _as_str(item.get("description"))
        if description:
            option["description"] = description
        kind = _as_str(item.get("kind"))
        if kind:
            option["kind"] = kind
        options.append(option)
    return options


class AcpEventMapper:
    """Stateful official ACP v1 -> unified AgentEvent mapper for one run."""

    def __init__(self) -> None:
        self._seen_tools: set[str] = set()
        self._completed_tools: set[str] = set()
        self._run_terminal = False

    def reset_turn(self) -> None:
        """Reset per-turn tracking when running a follow-up prompt on a warm session."""
        self._seen_tools.clear()
        self._completed_tools.clear()
        self._run_terminal = False

    def normalize(
        self,
        frame: dict[str, Any],
        *,
        agent_id: str = "",
        installation_id: str = "",
        chat_id: str = "",
        run_id: str = "",
        session_id: str = "",
        actor_id: str = "primary",
        parent_run_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Normalize one official ACP frame into zero or more AgentEvent envelopes."""
        if not isinstance(frame, dict):
            return []
        method = _as_str(frame.get("method"))
        params = _params(frame)
        context = {
            "agent_id": agent_id,
            "installation_id": installation_id,
            "chat_id": chat_id,
            "run_id": run_id,
            "session_id": _as_str(params.get("sessionId") or session_id),
            "actor_id": actor_id or "primary",
            "parent_run_id": parent_run_id,
        }
        if method == ACP_METHOD_SESSION_UPDATE:
            return self._session_update(params, **context)
        if method == ACP_METHOD_REQUEST_PERMISSION:
            return self.permission_request(frame, **context)
        if method == ACP_METHOD_ELICITATION_CREATE:
            return self.elicitation_request(frame, **context)
        if method == ACP_METHOD_AUTH_STATUS_UPDATE:
            return [
                self._envelope(
                    "session.updated",
                    {"updateKind": "auth_status_update", "authStatus": params},
                    **context,
                )
            ]
        if method == ACP_METHOD_QUOTA_STATUS_UPDATE:
            return [
                self._envelope(
                    "session.updated",
                    {"updateKind": "quota_status_update", "quota": params},
                    **context,
                )
            ]
        return []

    def _session_update(self, params: dict[str, Any], **ctx: Any) -> list[dict[str, Any]]:
        """Map the official ACP v1 ``session/update`` discriminated union."""
        update = params.get("update") if isinstance(params.get("update"), dict) else {}
        kind = _as_str(update.get("sessionUpdate"))
        if kind == "agent_message_chunk":
            item = update.get("content")
            text = (
                item["text"]
                if isinstance(item, dict)
                and item.get("type") == "text"
                and isinstance(item.get("text"), str)
                else ""
            )
            return [self._envelope("message.delta", {"delta": text}, **ctx)] if text else []
        if kind == "agent_thought_chunk":
            item = update.get("content")
            text = (
                item["text"]
                if isinstance(item, dict)
                and item.get("type") == "text"
                and isinstance(item.get("text"), str)
                else ""
            )
            return [self._envelope("reasoning.delta", {"delta": text}, **ctx)] if text else []
        if kind in {"tool_call", "tool_call_update"}:
            return self._tool_update(update, **ctx)
        if kind in {"usage_update", "token_usage"}:
            return self._usage_update(update, **ctx)
        if kind == "notice":
            message = _as_str(update.get("message") or update.get("text"))
            if not message:
                return []
            return [
                self._envelope(
                    "notification.created",
                    {
                        "severity": _as_str(update.get("severity")) or "info",
                        "category": "agent_notice",
                        "message": message,
                        "source": "agent_acp",
                        "terminal": False,
                    },
                    **ctx,
                )
            ]
        if kind in {
            "session_info_update",
            "available_commands_update",
            "current_mode_update",
            "config_option_update",
            "plan",
        }:
            payload: dict[str, Any] = {"updateKind": kind, "update": update}
            if kind == "available_commands_update":
                commands = _pick(update.get("availableCommands"), update.get("commands"))
                payload["commands"] = commands if isinstance(commands, list) else []
            elif kind == "current_mode_update":
                payload["mode"] = _pick(update.get("currentModeId"), update.get("mode"))
            elif kind == "config_option_update":
                options = update.get("configOptions")
                if isinstance(options, list):
                    payload["configOptions"] = [item for item in options if isinstance(item, dict)]
            elif kind == "plan":
                plan = dict(update)
                plan.setdefault("status", "active")
                payload["plan"] = plan
            else:
                payload["sessionInfo"] = update
                session_id = _as_str(_pick(update.get("sessionId"), params.get("sessionId")))
                if session_id:
                    payload["sessionId"] = session_id
            return [self._envelope("session.updated", payload, **ctx)]
        return []

    def permission_request(self, frame: dict[str, Any], **ctx: Any) -> list[dict[str, Any]]:
        """Map official Agent -> Client ``session/request_permission``."""
        params = _params(frame)
        tool = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
        request_id = frame.get("id")
        if request_id is None:
            request_id = params.get("requestId")
        payload: dict[str, Any] = {
            "requestId": str(request_id if request_id is not None else ""),
            "title": _as_str(tool.get("title") or tool.get("name")),
            "description": _as_str(tool.get("title") or tool.get("name")),
            "toolCallId": _as_str(tool.get("toolCallId")),
            "toolKind": _as_str(tool.get("kind")),
            "options": _coerce_options(params.get("options")),
        }
        if isinstance(tool.get("locations"), list):
            payload["locations"] = tool.get("locations")
        if tool.get("rawInput") is not None:
            payload["rawInput"] = _without_inline_media(tool.get("rawInput"))
        return [self._envelope("permission.requested", payload, **ctx)]

    def elicitation_request(self, frame: dict[str, Any], **ctx: Any) -> list[dict[str, Any]]:
        """Map official Agent -> Client ``elicitation/create``."""
        params = _params(frame)
        request_id = frame.get("id")
        if request_id is None:
            request_id = params.get("requestId")
        payload: dict[str, Any] = {
            "requestId": str(request_id if request_id is not None else ""),
            "title": _as_str(params.get("message")),
            "description": _as_str(params.get("message")),
        }
        schema = params.get("requestedSchema")
        if isinstance(schema, dict):
            payload["schema"] = schema
        url = _as_str(params.get("url"))
        if url:
            payload["url"] = url
        mode = _as_str(params.get("mode"))
        if mode:
            payload["mode"] = mode
        return [self._envelope("elicitation.requested", payload, **ctx)]

    def _tool_update(self, raw: dict[str, Any], **ctx: Any) -> list[dict[str, Any]]:
        tool_id = _as_str(raw.get("toolCallId"))
        status = _as_str(raw.get("status")).lower()
        name = _as_str(_pick(raw.get("name"), raw.get("title"), raw.get("kind")))
        events: list[dict[str, Any]] = []
        if tool_id and tool_id not in self._seen_tools:
            self._seen_tools.add(tool_id)
            start_payload: dict[str, Any] = {
                "toolCallId": tool_id,
                "name": name,
                "status": "running",
            }
            if _as_str(raw.get("kind")):
                start_payload["kind"] = _as_str(raw.get("kind"))
            events.append(self._envelope("tool.started", start_payload, **ctx))
        payload: dict[str, Any] = {
            "toolCallId": tool_id,
            "name": name,
            "title": _as_str(raw.get("title")),
        }
        presentation: dict[str, Any] = {}
        if _as_str(raw.get("kind")):
            presentation["kind"] = _as_str(raw.get("kind"))
        if isinstance(raw.get("locations"), list):
            presentation["locations"] = raw.get("locations")
        if presentation:
            payload["presentation"] = presentation
        raw_input = raw.get("rawInput")
        if raw_input is not None:
            payload["inputSummary"] = _without_inline_media(raw_input)
        output = _pick(raw.get("rawOutput"), raw.get("content"))
        terminal = status in _TOOL_TERMINAL_STATUSES
        if terminal:
            if tool_id and tool_id in self._completed_tools:
                return events
            if tool_id:
                self._completed_tools.add(tool_id)
            payload["status"] = "completed" if status == "completed" else "failed"
            payload["failed"] = status != "completed"
            if output is not None:
                payload["outputSummary"] = _without_inline_media(output)
            events.append(self._envelope("tool.completed", payload, **ctx))
        else:
            payload["status"] = "running" if not status or status in _ACTIVE_TOOL_STATUSES else status
            if output is not None:
                payload["outputSummary"] = _without_inline_media(output)
            events.append(self._envelope("tool.updated", payload, **ctx))
        return events

    def _usage_update(self, usage: dict[str, Any], **ctx: Any) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {}
        cumulative = usage.get("cumulativeUsage") if isinstance(usage.get("cumulativeUsage"), dict) else {}
        merged = {**cumulative, **usage}
        for key in (
            "inputTokens",
            "outputTokens",
            "totalTokens",
            "inputCacheCreationTokens",
            "inputCacheReadTokens",
            "cachedReadTokens",
            "cachedWriteTokens",
            "thoughtTokens",
            "used",
            "size",
            "cost",
            "segments",
            "context",
            "contextWindow",
            "contextComposition",
        ):
            if key in merged and merged[key] is not None:
                payload[key] = merged[key]
        if not payload:
            return []
        return [self._envelope("usage.updated", payload, **ctx)]

    def _envelope(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        agent_id: str,
        installation_id: str,
        chat_id: str,
        run_id: str,
        session_id: str,
        actor_id: str = "primary",
        parent_run_id: str | None = None,
    ) -> dict[str, Any]:
        clean_payload = {
            key: value
            for key, value in redact_secrets(payload).items()
            if value is not None and value != ""
        }
        return event_envelope(
            type=event_type,
            payload=clean_payload,
            agent_id=agent_id,
            installation_id=installation_id,
            chat_id=chat_id,
            run_id=run_id,
            session_id=session_id,
            actor_id=actor_id or "primary",
            parent_run_id=parent_run_id,
            extensions={"acp": {}},
            already_sanitized=True,
        )

    @property
    def run_terminal(self) -> bool:
        return self._run_terminal


def is_terminal_run_event(event_type: str) -> bool:
    return event_type in _TERMINAL_RUN_EVENTS
