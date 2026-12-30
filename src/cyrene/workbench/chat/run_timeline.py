"""The public transcript projection shared by live delivery and persistence.

Records are allocated at their source boundary, never by comparing their text.
An activity's membership closes at prose/guidance boundaries; its existing
children may still finish later without moving the activity.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from typing import Any

from cyrene.core.context.images import strip_tool_image_observation
from cyrene.workbench.core_adapter.tool_activity_projection import public_image_observation


class SerializedEventDict(dict):
    """Dict that caches its JSON wire encoding until mutated."""

    __slots__ = ("_raw_json",)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._raw_json: str | None = None

    def __setitem__(self, key: Any, value: Any) -> None:
        self._raw_json = None
        super().__setitem__(key, value)

    def __delitem__(self, key: Any) -> None:
        self._raw_json = None
        super().__delitem__(key)

    def update(self, *args: Any, **kwargs: Any) -> None:
        self._raw_json = None
        super().update(*args, **kwargs)

    def pop(self, *args: Any) -> Any:
        self._raw_json = None
        return super().pop(*args)

    def clear(self) -> None:
        self._raw_json = None
        super().clear()


def serialize_event_json(payload: dict[str, Any]) -> str:
    if isinstance(payload, SerializedEventDict):
        cached = payload._raw_json
        if cached is not None:
            return cached
        raw = json.dumps(payload, ensure_ascii=False, default=str)
        payload._raw_json = raw
        return raw
    return json.dumps(payload, ensure_ascii=False, default=str)


def event_byte_size(event: dict[str, Any], *, eager_serialize: bool = True) -> int:
    """Return exact wire bytes when streaming, or an O(1) conservative estimate otherwise."""
    if eager_serialize:
        raw = serialize_event_json(event)
        return (len(raw) + 1) if raw.isascii() else (len(raw.encode("utf-8")) + 1)
    size = 192
    for key in ("delta", "response", "text", "content", "message", "error"):
        val = event.get(key)
        if isinstance(val, str):
            size += len(val) * 2
    tl = event.get("timeline")
    if isinstance(tl, dict):
        for upd in tl.get("updates") or ():
            for val in (upd.get("append") or {}).values():
                if isinstance(val, str):
                    size += len(val) * 2
        msgs = tl.get("messages")
        if msgs:
            size += sum(len(str(m.get("content") or "")) + len(str(m.get("reasoning") or "")) + 256 for m in msgs)
    return size


def _clone_value(value: Any) -> Any:
    """Fast deep copy for JSON-shaped records with exact deepcopy fallback."""
    t = type(value)
    if t is str or t is int or t is float or t is bool or value is None:
        return value
    if t is dict:
        return {k: _clone_value(v) for k, v in value.items()}
    if t is list:
        return [_clone_value(v) for v in value]
    return copy.deepcopy(value)


def _snapshot_record(record: dict[str, Any]) -> dict[str, Any]:
    copied = dict(record)
    if "trace" in copied and isinstance(copied["trace"], list):
        copied["trace"] = list(copied["trace"])
    if "attachments" in copied and isinstance(copied["attachments"], list):
        copied["attachments"] = list(copied["attachments"])
    return copied


def _snapshot_records(records: dict[str, dict[str, Any]], local_ids: list[str] | None) -> dict[str, dict[str, Any]]:
    if local_ids is None:
        return {key: _snapshot_record(rec) for key, rec in records.items()}
    return {key: _snapshot_record(records[key]) for key in local_ids}


def _settle_running_trace(record: dict[str, Any], status: str, at: str) -> None:
    trace = record.get("trace")
    if not trace:
        return
    for i, entry in enumerate(trace):
        if entry.get("status") == "running":
            trace[i] = {**entry, "status": status, "endedAt": at}


_TRACE_PREVIEW_LIMIT = 800


def _bound_preview(value: Any, limit: int = _TRACE_PREVIEW_LIMIT) -> str:
    if value is None:
        return ""
    value = strip_tool_image_observation(value)
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, dict):
        for key in ("result", "message", "error", "output", "stderr", "stdout"):
            preferred = value.get(key)
            if isinstance(preferred, (str, int, float, bool)):
                text = str(preferred)
                if text:
                    return text[:limit]
        parts: list[str] = []
        total = 0
        for k, v in value.items():
            seg = f"{k}: {v[:limit] if isinstance(v, str) else str(v)[:limit]}"
            parts.append(seg)
            total += len(seg)
            if total >= limit:
                break
        return ", ".join(parts)[:limit]
    return str(value)[:limit]


def _apply_bash_tool_details(record, entry, kind, payload):
    if entry["text"] != "Bash":
        return
    if kind in {"tool.started", "tool.completed"} and (assistant_id := payload.get("assistantNodeId")):
        record.setdefault("sourceId", assistant_id)
    if type(exit_code := payload.get("exitCode")) is int:
        entry["exitCode"] = exit_code


class RunTimeline:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.turn_user_message_id = ""
        self.records: dict[str, dict[str, Any]] = {}
        self.sources: dict[str, str] = {}
        self.tools: dict[str, str] = {}
        self._tool_entries: dict[str, tuple[str, int]] = {}
        self.reasonings: dict[str, str] = {}
        self.reasoning_id = ""
        self.reply_id = ""
        self.activity_id = ""
        self.status = "running"
        self.seen: set[str] = set()
        self.counter = 0
        self.revision = 0
        self.pending_replacements: set[str] = set()
        self.removed_message_ids: set[str] = set()

    def bind_user_turn(self, ack: dict[str, Any]) -> None:
        user = ack.get("userMessage")
        anchor = (
            user.get("id")
            if isinstance(user, dict)
            else (ack.get("turnUserMessageId") or ack.get("truncateAfterMessageId"))
        )
        if anchor and not self.turn_user_message_id:
            self.turn_user_message_id = str(anchor)

    def _new(self, kind: str, at: str, source: str = "", *, record_id: str = "") -> dict[str, Any]:
        self.counter += 1
        if self.records:
            previous_at = next(reversed(self.records.values()))["createdAt"]
            if datetime.fromisoformat(at.replace("Z", "+00:00")) < datetime.fromisoformat(previous_at.replace("Z", "+00:00")):
                at = previous_at
        identity = record_id or f"{self.run_id}:{kind}:{self.counter}"
        record: dict[str, Any] = {
            "id": identity, "role": "assistant", "content": "",
            "runId": self.run_id, "roundId": self.run_id,
            "timelineOrder": self.counter, "timelineVersion": 1,
            "createdAt": at, "startedAt": at, "status": "running",
        }
        if self.turn_user_message_id:
            record["turnUserMessageId"] = self.turn_user_message_id
        if kind == "activity":
            record.update(activityCard=True, reasoning="", reasoningActive=False, trace=[], intermediate=True)
        self.records[identity] = record
        if source:
            self.sources[f"{kind}:{source}"] = identity
        return record

    def _activity(self, at: str, source: str) -> dict[str, Any]:
        identity = self.sources.get(f"activity:{source}") if source else self.activity_id
        if identity and identity in self.records and not self.records[identity].get("membershipClosed"):
            return self.records[identity]
        record = self._new("activity", at, source)
        self.activity_id = record["id"]
        return record

    def _reasoning(self, at: str, source: str, *, new: bool = False) -> dict[str, Any]:
        # Membership controls where NEW work belongs, not where an existing
        # stream delivers its remaining deltas/completion. A tool can open a
        # newer card for this source while the preceding reasoning still ends.
        identity = self.reasonings.get(source) if source else self.reasoning_id
        if not new and identity in self.records:
            return self.records[identity]
        if new and not source and self.records.get(self.activity_id, {}).get("trace"):
            self.activity_id = ""
        record = self._activity(at, source)
        if source:
            self.reasonings[source] = record["id"]
        self.reasoning_id = record["id"]
        return record

    def _reply(self, at: str, source: str, *, new: bool = False) -> dict[str, Any]:
        identity = self.sources.get(f"message:{source}") if source else ("" if new else self.reply_id)
        if identity and identity in self.records:
            return self.records[identity]
        for activity in self.records.values():
            if activity.get("activityCard"):
                activity["membershipClosed"] = True
        if self.reply_id and self.reply_id in self.records:
            previous = self.records[self.reply_id]
            previous["intermediate"] = True
            if previous["status"] == "running":
                previous.update(status="completed", endedAt=at)
        self.activity_id = ""
        record = self._new("message", at, source)
        self.reply_id = record["id"]
        return record

    @staticmethod
    def _settle_activity(record: dict[str, Any], at: str) -> None:
        active = record.get("reasoningActive") or any(t.get("status") == "running" for t in record["trace"])
        record["status"] = "running" if active else "completed"
        if active:
            record.pop("endedAt", None)
        else:
            record["endedAt"] = at

    def _apply_intermediate(self, payload: dict[str, Any], at: str) -> None:
        message = payload.get("message") or {}
        identity = str(message.get("id") or "")
        record = self.records.get(identity)
        if record is None:
            record = self._reply(at, identity, new=True)
            if identity:
                allocated = record["id"]
                del self.records[allocated]
                record["id"] = identity
                self.records[identity] = record
                self.sources[f"message:{identity}"] = identity
                self.reply_id = identity
        record.update({k: _clone_value(v) for k, v in message.items() if k not in {"id", "createdAt", "runId", "roundId"}})
        record.update(status="completed", endedAt=at, intermediate=True)
        self.activity_id = ""
        self.reply_id = ""

    def _lookup_tool_index(self, record: dict[str, Any], call: str) -> int:
        trace = record["trace"]
        pos = self._tool_entries.get(call)
        if pos is not None and pos[0] == record["id"] and pos[1] < len(trace) and trace[pos[1]].get("toolCallId") == call:
            return pos[1]
        for idx, item in enumerate(trace):
            if item["toolCallId"] == call:
                return idx
        return -1

    def _apply_tool(self, kind: str, payload: dict[str, Any], at: str, source: str, event_id: str) -> list[dict[str, Any]]:
        if kind == "permission.reviewed":
            preview_summary = payload.get("outputSummary")
            if not preview_summary:
                decisions = payload.get("decisions")
                preview_parts = []
                for decision in decisions if isinstance(decisions, list) else ():
                    if not isinstance(decision, dict):
                        continue
                    tool = str(decision.get("tool") or "").strip()
                    rationale = str(decision.get("rationale") or "").strip()
                    detail = " · ".join(part for part in (tool, rationale) if part)
                    if detail:
                        preview_parts.append(detail)
                preview_summary = "; ".join(preview_parts)[:240]
            payload = {
                **payload,
                "toolCallId": "permission:" + str(payload.get("id") or event_id),
                "name": "Permission review",
                "detailKey": "workbenchChat.permissionReview",
                "status": "completed" if payload.get("approved") else "failed",
                **({"outputSummary": preview_summary} if preview_summary else {}),
            }
        call = str(payload.get("toolCallId") or payload.get("tool_call_id") or payload.get("call_id") or "")
        if call:
            owner = self.tools.get(call)
            previous_counter = self.counter
            record = self.records[owner] if owner else self._activity(at, source)
            # Tool events replace only this entry (copy-on-write) and the
            # activity's status, keeping other trace entries immutable so
            # patches and change detection avoid deep-cloning the whole trace.
            before_record = {key: value for key, value in record.items() if key != "trace"}
            self.tools[call] = record["id"]
            idx = self._lookup_tool_index(record, call)
            before_entry = record["trace"][idx] if idx >= 0 else None
            if before_entry is None:
                entry = {"kind": "permission" if kind == "permission.reviewed" else "tool", "toolCallId": call, "startedAt": at}
                record["trace"].append(entry)
                idx = len(record["trace"]) - 1
            else:
                entry = dict(before_entry)
                record["trace"][idx] = entry
            self._tool_entries[call] = (record["id"], idx)
            status = str(payload.get("status") or ("completed" if kind in {"tool.completed", "tool_call_finished"} else "running"))
            if entry.get("status") != "running" and entry.get("endedAt") and status == "running":
                status = str(entry["status"])
            raw_preview = payload.get("outputSummary")
            if raw_preview is None or raw_preview == "":
                raw_preview = payload.get("inputSummary")
            preview_text = _bound_preview(raw_preview) if (raw_preview is not None and raw_preview != "") else _bound_preview(entry.get("preview"))
            entry.update(text=str(payload.get("name") or payload.get("tool") or entry.get("text") or "tool"), status=status,
                         failed=bool(payload.get("failed") or status in {"failed", "error"}),
                         preview=preview_text)
            if payload.get("detailKey"):
                entry["detailKey"] = str(payload["detailKey"])
            _apply_bash_tool_details(record, entry, kind, payload)
            for key, candidates in {"input": ("input", "args"), "output": ("output", "result"), "presentation": ("presentation",)}.items():
                for candidate in candidates:
                    if candidate in payload:
                        entry[key] = _clone_value(payload[candidate])
                        break
            image_obs = payload.get("imageObservation")
            if not isinstance(image_obs, dict):
                image_obs = (
                    public_image_observation(payload.get("outputSummary"))
                    or public_image_observation(payload.get("output"))
                    or public_image_observation(payload.get("result"))
                )
            if isinstance(image_obs, dict) and image_obs.get("url"):
                entry["imageObservation"] = _clone_value(image_obs)
            if status != "running":
                entry["endedAt"] = at
            self._settle_activity(record, at)
            after_record = {key: value for key, value in record.items() if key != "trace"}
            if self.counter != previous_counter or before_entry != entry or before_record != after_record:
                return [record]
        return []

    def _apply_artifact(self, payload: dict[str, Any], at: str, source: str) -> None:
        attachment = payload.get("attachment")
        if not isinstance(attachment, dict):
            attachment = {"id": payload.get("artifactId") or payload.get("id"),
                          "url": payload.get("uri") or payload.get("url"),
                          "name": payload.get("title") or payload.get("name"),
                          "content_type": payload.get("mimeType")}
        if attachment.get("url"):
            record = self._reply(at, source)
            files = record.setdefault("attachments", [])
            key = attachment.get("id") or attachment.get("url")
            files[:] = [file for file in files if (file.get("id") or file.get("url")) != key]
            files.append(_clone_value(attachment))
            record.update(status="completed", endedAt=at)

    def _apply_guidance(self, payload: dict[str, Any], at: str) -> None:
        user = payload.get("userMessage")
        if isinstance(user, dict) and user.get("id"):
            record = self._new("user", at)
            allocated = record["id"]
            record.update(_clone_value(user))
            record.update(status="completed", endedAt=at)
            del self.records[allocated]
            self.records[record["id"]] = record
        for record in self.records.values():
            if record.get("activityCard"):
                record["membershipClosed"] = True
        self.activity_id = ""
        # Keep reply/reasoning owners until their own completion. Guidance
        # closes membership only; it does not cancel or split in-flight output.

    def _apply_fast_path(self, kind: str, payload: dict[str, Any], at: str, source: str, event_id: str) -> dict[str, Any] | None:
        if kind in {"tool.started", "tool.updated", "tool.completed", "tool_call_started", "tool_call_progress", "tool_call_finished", "permission.reviewed"}:
            return self._changed_patch(self._apply_tool(kind, payload, at, source, event_id))
        if kind in {"notification.created", "notification"}:
            nid = str(payload.get("id") or event_id)
            rec = self._new("notification", at, nid, record_id=nid if payload.get("category") == "hook" else "")
            rec.update(notificationCard=True, notification=_clone_value(payload), status="completed", intermediate=True, endedAt=at)
            return self._changed_patch([rec])
        if kind in {"reasoning_start", "reasoning.started"}:
            rec = self._reasoning(at, source, new=True)
            rec["reasoningActive"] = True
            self._settle_activity(rec, at)
            return self._changed_patch([rec])
        return None

    def apply(self, event: dict[str, Any]) -> dict[str, Any]:
        event_id = str(event.get("eventId") or event.get("event_id") or "")
        if event_id and event_id in self.seen:
            return self.patch([])
        if event_id:
            self.seen.add(event_id)
        kind = str(event.get("type") or "")
        if kind == "ack":
            self.bind_user_turn(event)
        raw_payload = event.get("payload")
        payload = {**event, **raw_payload} if isinstance(raw_payload, dict) and raw_payload else event
        source = str(payload.get("messageId") or payload.get("sourceId") or "")
        reply_identity = self.sources.get(f"message:{source}") if source else self.reply_id
        if (kind in {"reply_start", "message.started", "reply_delta", "message.delta", "reply_done", "message.completed"}
            and reply_identity in self.removed_message_ids):
            return self.patch([])
        if kind in {"reply_start", "message.started"} and payload.get("reset") is True:
            at = str(event.get("timestamp") or event.get("createdAt") or datetime.now(timezone.utc).isoformat())
            if reply_identity in self.records:
                self.pending_replacements.add(reply_identity)
            # Only retract reasoning owned by the interrupted model call.
            activity = self.records.get(self.reasonings.get(source))
            if activity is not None and activity.get("reasoningActive"):
                if activity["trace"]:
                    activity.update(reasoning="", reasoningActive=False)
                    self._settle_activity(activity, at)
                    return self._changed_patch([activity])
                del self.records[activity["id"]]
                self.removed_message_ids.add(activity["id"])
            return self._changed_patch([])
        replacement = (
            bool(self.pending_replacements)
            and kind in {"reply_delta", "message.delta", "reply_done", "message.completed"}
            and bool(payload.get("delta") or payload.get("text") or payload.get("response") or payload.get("content"))
        )
        # An endpoint retry reuses its source ID and can finish with tools only.
        # Allocate a fresh reply even when the replacement has no prose.
        if replacement or (
            source and reply_identity in self.pending_replacements
            and kind in {"reply_start", "message.started", "reply_done", "message.completed"}
        ):
            for identity in self.pending_replacements:
                self.records.pop(identity, None)
                self.removed_message_ids.add(identity)
                if self.reply_id == identity:
                    self.reply_id = ""
            self.pending_replacements.clear()
        delta_kind = kind in {"reply_delta", "message.delta", "reasoning_delta", "reasoning.delta"}
        # Deltas touch one record; do not copy the accumulated conversation on every token.
        if kind in {"reply_delta", "message.delta"}:
            identity = self.sources.get(f"message:{source}") if source else self.reply_id
        elif delta_kind:
            identity = self.reasonings.get(source) if source else self.reasoning_id
        else:
            identity = None
        if delta_kind and identity in self.records:
            return self._append_text(identity, kind, payload)
        at = str(event.get("timestamp") or event.get("createdAt") or datetime.now(timezone.utc).isoformat())
        fast = self._apply_fast_path(kind, payload, at, source, event_id)
        if fast is not None:
            return fast
        # Known in-place transitions cannot create/close other memberships.
        # Keep the original full comparison for structural creation/replacement.
        local_ids = None
        if kind in {"reply_done", "message.completed", "artifact.created", "artifact.updated"}:
            target = self.sources.get(f"message:{source}") if source else self.reply_id
            if target in self.records:
                local_ids = [target]
        elif kind in {"reasoning_done", "reasoning.completed"}:
            target = self.reasonings.get(source) if source else self.reasoning_id
            if target in self.records:
                local_ids = [target]
        elif kind in {"permission.requested", "elicitation.requested", "awaiting_user",
                      "run.awaiting_input", "permission.resolved", "elicitation.resolved"}:
            local_ids = []
        elif kind == "message.cancelled" and source:
            targets = {self.reasonings.get(source), self.sources.get(f"message:{source}")}
            local_ids = [key for key in self.records if key in targets]
        before = _snapshot_records(self.records, local_ids)
        if kind in {"reply_start", "message.started"}:
            self._reply(at, source, new=True)
        elif kind in {"reply_delta", "message.delta", "reply_done", "message.completed"}:
            record = self._reply(at, source)
            if kind in {"reply_delta", "message.delta"}:
                record["content"] += str(payload.get("delta") or payload.get("text") or "")
            else:
                text = payload.get("response", payload.get("text", payload.get("content")))
                if text is not None:
                    record["content"] = str(text)
                if payload.get("intermediate") is True:
                    record["intermediate"] = True
                record.update(status="completed", endedAt=at)
        elif kind == "intermediate_message":
            self._apply_intermediate(payload, at)
        elif kind in {"reasoning_delta", "reasoning.delta", "reasoning_done", "reasoning.completed"}:
            record = self._reasoning(at, source, new=False)
            if kind in {"reasoning_delta", "reasoning.delta"}:
                record["reasoning"] += str(payload.get("delta") or payload.get("text") or "")
            else:
                record["reasoning"] = str(payload.get("response", payload.get("text", record["reasoning"])))
            record["reasoningActive"] = kind not in {"reasoning_done", "reasoning.completed"}
            self._settle_activity(record, at)
        elif kind in {"artifact.created", "artifact.updated"}:
            self._apply_artifact(payload, at, source)
        elif kind == "guidance_received":
            self._apply_guidance(payload, at)
        elif kind == "message.cancelled" and source:
            # A cancelled model attempt may own reasoning and prose in
            # separate records. Never cancel tools sharing its activity card.
            # Cancellation always names its model stream. Never infer an
            # owner from the latest message or change membership/order here.
            reasoning_id = self.reasonings.get(source)
            activity = self.records.get(reasoning_id)
            if activity is not None and activity.get("reasoningActive"):
                activity["reasoningActive"] = False
                self._settle_activity(activity, at)
                if activity["status"] == "completed":
                    activity["status"] = "cancelled"
            reply_id = self.sources.get(f"message:{source}")
            reply = self.records.get(reply_id)
            if reply is not None and reply["status"] == "running":
                reply.update(status="cancelled", endedAt=at)
        elif kind in {"permission.requested", "elicitation.requested", "awaiting_user", "run.awaiting_input"}:
            self.status = "waiting"
        elif kind in {"permission.resolved", "elicitation.resolved"}:
            self.status = "running"
        elif kind in {"run.completed", "run_finalizing", "saved", "run.failed", "error", "interrupted", "run.cancelled"}:
            self.status = "failed" if kind in {"error", "run.failed"} else "cancelled" if kind in {"interrupted", "run.cancelled"} else "completed"
            for record in self.records.values():
                if record["status"] == "running":
                    record.update(status=self.status, endedAt=at)
                    record["reasoningActive"] = False
                    _settle_running_trace(record, self.status, at)
        compared = self.records.items() if local_ids is None else (
            (key, self.records[key]) for key in local_ids
        )
        changed = [r for key, r in compared if before.get(key) != r]
        return self._changed_patch(changed)

    def _changed_patch(self, changed: list[dict[str, Any]]) -> dict[str, Any]:
        self.revision += 1
        for record in changed:
            record["timelineRevision"] = self.revision
        return self.patch(changed)

    def _append_text(self, identity: str, kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Publish only the appended text, never the accumulated stream/trace."""
        record = self.records[identity]
        field = "content" if kind in {"reply_delta", "message.delta"} else "reasoning"
        delta = str(payload.get("delta") or payload.get("text") or "")
        previous = record.get("timelineRevision", 0)
        record[field] += delta
        fields: dict[str, Any] = {}
        removed: list[str] = []
        if field == "reasoning":
            record["reasoningActive"] = True
            record["status"] = "running"
            record.pop("endedAt", None)
            fields.update(reasoningActive=True, status="running")
            removed.append("endedAt")
        self.revision += 1
        record["timelineRevision"] = self.revision
        fields["timelineRevision"] = self.revision
        patch = self.patch([])
        patch["updates"] = [{"id": identity, "baseRevision": previous,
                              "append": {field: delta}, "set": fields, "unset": removed}]
        return patch

    def ingest(self, patch: dict[str, Any]) -> None:
        """Replay wire records/operations, including legacy full-record patches."""
        if patch.get("snapshot"):
            self.records.clear()
            self._tool_entries.clear()
            self.counter = 0
        self.removed_message_ids.update(patch.get("removedMessageIds", []))
        for identity in self.removed_message_ids:
            self.records.pop(identity, None)
        for message in patch.get("messages", []):
            cloned = _clone_value(message)
            self.records[message["id"]] = cloned
            for idx, trace_entry in enumerate(cloned.get("trace") or ()):
                if isinstance(trace_entry, dict) and trace_entry.get("toolCallId"):
                    self._tool_entries[str(trace_entry["toolCallId"])] = (cloned["id"], idx)
            self.counter = max(self.counter, int(message.get("timelineOrder") or 0))
        for update in patch.get("updates", []):
            record = self.records.get(update["id"])
            if record is None or record.get("timelineRevision", 0) != update["baseRevision"]:
                raise ValueError("Timeline text update is missing its base revision")
            for field, text in update.get("append", {}).items():
                record[field] = str(record.get(field) or "") + text
            record.update(_clone_value(update.get("set", {})))
            for field in update.get("unset", []):
                record.pop(field, None)
        self.revision = int(patch.get("revision") or 0)
        self.status = str(patch.get("status") or self.status)

    def patch(self, records: list[dict[str, Any]]) -> dict[str, Any]:
        return {"version": 2, "runId": self.run_id, "revision": self.revision,
                "status": self.status, "messages": [_snapshot_record(r) for r in records],
                "removedMessageIds": sorted(self.removed_message_ids)}

    def snapshot(self) -> dict[str, Any]:
        return {
            "version": 2,
            "runId": self.run_id,
            "revision": self.revision,
            "status": self.status,
            "messages": _clone_value(list(self.records.values())),
            "removedMessageIds": sorted(self.removed_message_ids),
            "snapshot": True,
        }

    def messages(self) -> list[dict[str, Any]]:
        return _clone_value(list(self.records.values()))
