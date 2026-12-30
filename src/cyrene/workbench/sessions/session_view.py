"""Pure normalization helpers for Workbench session presentation."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from cyrene.core.plugin.permission_grants import is_permission_question_kind


def build_pending_question(raw_pending: Any) -> dict[str, Any] | None:
    if not isinstance(raw_pending, dict):
        return None
    question_id = str(raw_pending.get("id", "")).strip()
    text = str(raw_pending.get("text", "")).strip()
    if not question_id or not text:
        return None
    options_out = []
    raw_options = raw_pending.get("options", [])
    if isinstance(raw_options, list):
        for item in raw_options:
            if isinstance(item, dict):
                option_id = str(item.get("id", "")).strip()
                label = str(item.get("label", "")).strip()
            else:
                option_id = ""
                label = str(item or "").strip()
            if not label:
                continue
            options_out.append(
                {
                    "id": option_id or f"option_{len(options_out) + 1}",
                    "label": label,
                    **({key: item[key] for key in ("decision", "scope") if key in item}
                       if isinstance(item, dict) else {}),
                }
            )
    meta = raw_pending.get("meta") if isinstance(raw_pending.get("meta"), dict) else {}
    result = {
        "id": question_id,
        "text": text,
        "askedAt": str(raw_pending.get("asked_at", "")).strip(),
        "roundId": str(raw_pending.get("round_id", "")).strip(),
        "roundTitle": str(raw_pending.get("round_title", "")).strip(),
        "clientRequestId": str(raw_pending.get("client_request_id", "")).strip(),
        "ownerLane": (
            str(raw_pending.get("owner_lane") or "decision").strip().lower()
            if str(raw_pending.get("owner_lane") or "decision").strip().lower()
            in {"decision", "execution"}
            else "decision"
        ),
        "allowCustom": bool(raw_pending.get("allow_custom", True)),
        "hideAnswerInChat": (
            bool(raw_pending.get("hide_answer_in_chat"))
            or is_permission_question_kind(str(meta.get("kind", "")).strip(), options_out)
        ),
        "kind": str(meta.get("kind", "")).strip(),
        "options": options_out,
    }
    if result["kind"] in {
        "scope_elevation",
        "write_permission_request",
        "read_elevation",
        "subshell_elevation",
        "external_delivery_request",
        "external_upload_confirmation",
        "delete_confirmation",
        "destructive_confirmation",
        "self_configuration_confirmation",
        "host_lifecycle_confirmation",
        "task_permission_request",
        "git_commit",
    }:
        result["meta"] = {
            key: str(meta.get(key) or "")
            for key in ("kind", "tool_name", "operation", "scope_hint", "path_hint", "reason")
            if key != "scope_hint" or str(meta.get(key) or "")
        }
    return result


def has_recent_main_agent_activity(
    recent: list[dict],
    now_ts: datetime,
) -> bool:
    """Return whether recent runtime events indicate an unfinished main-agent run."""
    cutoff_ts = now_ts - timedelta(seconds=30)
    lifecycle_active = False
    phase_active = False
    active_tools: set[str] = set()
    for event in recent:
        try:
            event_ts = datetime.fromisoformat(str(event.get("timestamp") or ""))
            if event_ts <= cutoff_ts:
                continue
        except (ValueError, TypeError):
            continue

        event_type = str(event.get("type") or "")
        if event_type == "session_update":
            status = str(event.get("status") or "").lower()
            if status:
                lifecycle_active = status in {"running", "planning", "finishing"}
                if not lifecycle_active:
                    phase_active = False
                    active_tools.clear()
            continue
        if event_type == "phase_transition":
            target = str(event.get("to") or "").lower()
            phase_active = not bool(
                re.search(r"done|complete|finish|idle|cancel|error|fail", target)
            )
            if not phase_active:
                lifecycle_active = False
                active_tools.clear()
            continue
        if str(event.get("caller") or "") != "main_agent":
            continue
        if event_type == "llm_call":
            # This is a completed accounting event. Reasoning-start/finish is
            # tracked by the attached run stream, so it must not resurrect a
            # session after a terminal transition.
            continue
        tool_id = str(
            event.get("tool_call_id")
            or event.get("toolCallId")
            or f"{event.get('caller', '')}:{event.get('tool', '')}"
        )
        if event_type in {"tool_call_started", "tool_call_progress"}:
            active_tools.add(tool_id)
        elif event_type in {"tool_call_finished", "tool_call"}:
            active_tools.discard(tool_id)
    return lifecycle_active or phase_active or bool(active_tools)
