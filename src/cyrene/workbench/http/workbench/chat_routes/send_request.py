"""Parsed request metadata, separate from mutable turn/rollback state."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class SendOrigin:
    client_request_id: str
    client_send_epoch_ms: float
    ui_instance_id: str
    conversation_source: str
    agent_originated: bool
    origin_session_id: str
    agent_message_kind: str = ""

    @classmethod
    def parse(cls, body: dict[str, Any]) -> SendOrigin:
        client_request_id = str(body.get("clientRequestId") or "").strip()
        try:
            client_send_epoch_ms = float(body.get("clientSendEpochMs") or 0.0)
        except (TypeError, ValueError, OverflowError):
            client_send_epoch_ms = 0.0
        return cls(
            client_request_id=client_request_id,
            client_send_epoch_ms=client_send_epoch_ms,
            ui_instance_id=str(body.get("uiInstanceId") or "").strip(),
            conversation_source=str(body.get("conversationSource") or "").strip(),
            agent_originated=body.get("agentOriginated") is True,
            origin_session_id=str(body.get("sourceSessionId") or "").strip(),
            agent_message_kind=(str(body.get("agentMessageKind")) if body.get("agentOriginated") is True
                                and body.get("agentMessageKind") in {"task_notification", "welcome_refresh", "assistant_wakeup", "duplex_voice_wakeup", "boost_group_event", "boost_worker_message"} else ""),
        )


@dataclass(frozen=True, slots=True)
class SendOptions:
    requested_context_activations: Any
    wants_stream: bool
    retry: bool
    fork_replay: bool
    requested_mode: str
    requested_model: str
    requested_effort: str
    lang: str
    voice_command: bool
    boost: bool = False
    boost_explicit: bool = False
    boost_allow_external_agents: bool = False
    boost_allow_external_explicit: bool = False

    @classmethod
    def parse(cls, body: dict[str, Any]) -> SendOptions:
        boost_explicit = "boost" in body and body.get("boost") is not None
        allow_ext_explicit = "boostAllowExternalAgents" in body and body.get("boostAllowExternalAgents") is not None
        return cls(
            requested_context_activations=body.get("contextActivations") if "contextActivations" in body else None,
            wants_stream=bool(body.get("stream")),
            retry=bool(body.get("retry")),
            fork_replay=bool(body.get("forkReplay")),
            requested_mode=str(body.get("mode") or "").strip().lower(),
            requested_model=str(body.get("model") or "").strip(),
            requested_effort=str(body.get("reasoningEffort") or "").strip().lower(),
            lang=str(body.get("lang") or "").strip().lower(),
            voice_command=body.get("voiceCommand") is True,
            boost=body.get("boost") is True,
            boost_explicit=boost_explicit,
            boost_allow_external_agents=body.get("boostAllowExternalAgents") is True,
            boost_allow_external_explicit=allow_ext_explicit,
        )


@dataclass(frozen=True, slots=True)
class SelectedSendModel:
    candidate: dict[str, Any] | None
    agent_managed: bool


@dataclass(frozen=True, slots=True)
class PreparedSendEnvironment:
    """Complete environment after project/context/model validation succeeds.

    Nested records retain their existing identity; this is not a deep snapshot.
    """
    workspace_dir: str
    context_activations: dict[str, Any]
    resolved_context_activations: dict[str, Any]
    model: SelectedSendModel
