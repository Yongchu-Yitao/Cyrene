"""Official ACP (Agent Client Protocol) v1 protocol surface for Cyrene.

Re-exports canonical protocol constants directly from the official
``agent-client-protocol`` Python SDK (``acp``) alongside minimal JSON-RPC 2.0
frame/error helpers used by transport validation and tests.

Non-standard legacy methods (``session/prompt_updated``, ``message/updated``,
``tool/updated``, ``run/*``, ``session/interrupt``, ``permissions/response``)
have been removed in favor of the official ACP v1 wire specification.
"""

from __future__ import annotations

import json
from typing import Any

from acp.meta import AGENT_METHODS, CLIENT_METHODS, PROTOCOL_VERSION

JSONRPC_VERSION = "2.0"

# Official ACP protocol version (integer, currently 1).
ACP_PROTOCOL_VERSION: int = int(PROTOCOL_VERSION)

# Official Client -> Agent methods (JSON-RPC requests / notifications).
ACP_METHOD_INITIALIZE: str = AGENT_METHODS["initialize"]
ACP_METHOD_AUTHENTICATE: str = AGENT_METHODS["authenticate"]
ACP_METHOD_LOGOUT: str = AGENT_METHODS["logout"]
ACP_METHOD_SESSION_NEW: str = AGENT_METHODS["session_new"]
ACP_METHOD_SESSION_LOAD: str = AGENT_METHODS["session_load"]
ACP_METHOD_SESSION_SET_MODE: str = AGENT_METHODS["session_set_mode"]
ACP_METHOD_SESSION_SET_CONFIG_OPTION: str = AGENT_METHODS["session_set_config_option"]
ACP_METHOD_SESSION_PROMPT: str = AGENT_METHODS["session_prompt"]
ACP_METHOD_SESSION_CANCEL: str = AGENT_METHODS["session_cancel"]

# Official Agent -> Client methods (JSON-RPC requests / notifications).
ACP_METHOD_SESSION_UPDATE: str = CLIENT_METHODS["session_update"]
ACP_METHOD_REQUEST_PERMISSION: str = CLIENT_METHODS["session_request_permission"]
ACP_METHOD_ELICITATION_CREATE: str = CLIENT_METHODS["elicitation_create"]
ACP_METHOD_ELICITATION_COMPLETE: str = CLIENT_METHODS["elicitation_complete"]
ACP_METHOD_FS_READ_TEXT_FILE: str = CLIENT_METHODS["fs_read_text_file"]
ACP_METHOD_FS_WRITE_TEXT_FILE: str = CLIENT_METHODS["fs_write_text_file"]
ACP_METHOD_AUTH_STATUS_UPDATE: str = CLIENT_METHODS["auth_status_update"]
ACP_METHOD_QUOTA_STATUS_UPDATE: str = CLIENT_METHODS["quota_status_update"]

# Canonical notification alias retained for explicitness.
ACP_NOTIFY_SESSION_UPDATE: str = ACP_METHOD_SESSION_UPDATE

ACP_SERVER_METHODS = frozenset({
    ACP_METHOD_INITIALIZE,
    ACP_METHOD_AUTHENTICATE,
    ACP_METHOD_LOGOUT,
    ACP_METHOD_SESSION_NEW,
    ACP_METHOD_SESSION_LOAD,
    ACP_METHOD_SESSION_SET_MODE,
    ACP_METHOD_SESSION_SET_CONFIG_OPTION,
    ACP_METHOD_SESSION_PROMPT,
    ACP_METHOD_SESSION_CANCEL,
})

ACP_CLIENT_METHODS = frozenset({
    ACP_METHOD_SESSION_UPDATE,
    ACP_METHOD_REQUEST_PERMISSION,
    ACP_METHOD_ELICITATION_CREATE,
    ACP_METHOD_ELICITATION_COMPLETE,
    ACP_METHOD_FS_READ_TEXT_FILE,
    ACP_METHOD_FS_WRITE_TEXT_FILE,
    ACP_METHOD_AUTH_STATUS_UPDATE,
    ACP_METHOD_QUOTA_STATUS_UPDATE,
})

ACP_NOTIFICATIONS = frozenset({
    ACP_METHOD_SESSION_UPDATE,
    ACP_METHOD_ELICITATION_COMPLETE,
    ACP_METHOD_AUTH_STATUS_UPDATE,
    ACP_METHOD_QUOTA_STATUS_UPDATE,
})

# Standard JSON-RPC 2.0 error codes.
ERROR_PARSE_ERROR = -32700
ERROR_INVALID_REQUEST = -32600
ERROR_METHOD_NOT_FOUND = -32601
ERROR_INVALID_PARAMS = -32602
ERROR_INTERNAL_ERROR = -32603


class JsonRpcError(Exception):
    """Structured JSON-RPC error surfaced by a remote agent or the transport."""

    def __init__(self, code: int, message: str = "", *, data: Any = None) -> None:
        super().__init__(message or f"jsonrpc error {code}")
        self.code = int(code)
        self.data = data

    @property
    def is_method_not_found(self) -> bool:
        return self.code == ERROR_METHOD_NOT_FOUND

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"code": self.code, "message": str(self)}
        if self.data is not None:
            result["data"] = self.data
        return result


def build_request(method: str, params: dict[str, Any] | None, request_id: int) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "jsonrpc": JSONRPC_VERSION,
        "id": request_id,
        "method": method,
    }
    if params is not None:
        frame["params"] = params
    return frame


def build_notification(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    frame: dict[str, Any] = {"jsonrpc": JSONRPC_VERSION, "method": method}
    if params is not None:
        frame["params"] = params
    return frame


def build_response(result: Any, request_id: int | str) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}


def build_error(
    code: int,
    message: str,
    request_id: int | str | None,
    *,
    data: Any = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": int(code), "message": message}
    if data is not None:
        error["data"] = data
    frame: dict[str, Any] = {"jsonrpc": JSONRPC_VERSION, "error": error}
    if request_id is not None:
        frame["id"] = request_id
    return frame


def parse_frame(line: str) -> Any:
    """Parse one newline-delimited JSON-RPC frame."""
    if not line or not line.strip():
        return None
    return json.loads(line)


def frame_kind(frame: Any) -> str:
    """Classify a parsed frame: ``request``, ``response``, ``error``, or ``notification``."""
    if not isinstance(frame, dict):
        return "invalid"
    if "id" in frame and "method" in frame:
        return "request"
    if "method" in frame:
        return "notification"
    if "error" in frame:
        return "error"
    if "result" in frame:
        return "response"
    return "invalid"


def frame_id(frame: dict[str, Any]) -> int | str | None:
    value = frame.get("id")
    return value if isinstance(value, (int, str)) and not isinstance(value, bool) else None


def error_from_frame(frame: dict[str, Any]) -> JsonRpcError:
    error = frame.get("error") if isinstance(frame.get("error"), dict) else {}
    return JsonRpcError(
        int(error.get("code", ERROR_INTERNAL_ERROR)),
        str(error.get("message") or "jsonrpc error"),
        data=error.get("data"),
    )
