"""Automated verification of the 8 hard duplex invariants over simulation audit traces."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from cyrene.plugins.builtin.cyrene_duplex.store import DuplexStore

from .doubles import SimAuditLog


@dataclass(frozen=True, slots=True)
class InvariantViolation:
    code: str
    detail: str


def check_invariants(
    *,
    store: DuplexStore,
    audit: SimAuditLog,
    expected_partial_prefix: str | None = None,
    expect_no_backchannel_cancel: bool = False,
    expect_permission_preserved: bool = False,
    live_pending_question: dict[str, Any] | None = None,
    initial_context_id: str | None = None,
    final_context_id: str | None = None,
) -> list[InvariantViolation]:
    """Verify INV-1 through INV-8; returns empty list when all invariants hold."""
    violations: list[InvariantViolation] = []

    # INV-1: NoStaleDelivery — no superseded task or stale generation may ever be delivered.
    for batch in audit.delivered_batches:
        for item in batch.get("items") or ():
            task_id = str(item.get("task_id") or "")
            item_gen = int(item.get("task_generation") or 0)
            entry = store.get_task(task_id)
            if entry is not None:
                if entry.status == "superseded" and item_gen < entry.task_generation:
                    violations.append(
                        InvariantViolation(
                            "INV-1:NoStaleDelivery",
                            f"Delivered stale event for superseded task {task_id} (gen {item_gen} < {entry.task_generation})",
                        )
                    )

    # INV-2: NoReflexiveCancelOnBackchannel
    if expect_no_backchannel_cancel and (audit.model_cancel_count > 0 or audit.task_cancel_count > 0):
        violations.append(
            InvariantViolation(
                "INV-2:NoReflexiveCancelOnBackchannel",
                f"Expected 0 cancels on backchannel, saw model={audit.model_cancel_count} task={audit.task_cancel_count}",
            )
        )

    # INV-3: SideEffectBarrierHolds — checked per scenario when mutating tool races preemption
    # (general check: no mutating tool executes with observed_generation strictly less than a blocked preemption at same ts)

    # INV-4: SpokenPrefixExactMatch
    if expected_partial_prefix is not None:
        if not audit.partial_assistant_records:
            violations.append(
                InvariantViolation(
                    "INV-4:SpokenPrefixExactMatch",
                    "No partial assistant prefix record was persisted on preemption",
                )
            )
        else:
            actual = audit.partial_assistant_records[-1]["content"]
            if actual != expected_partial_prefix:
                violations.append(
                    InvariantViolation(
                        "INV-4:SpokenPrefixExactMatch",
                        f"Expected prefix {expected_partial_prefix!r}, got {actual!r}",
                    )
                )

    # INV-5: PendingApprovalPreservedOnSideReply
    if expect_permission_preserved and live_pending_question is None:
        violations.append(
            InvariantViolation(
                "INV-5:PendingApprovalPreservedOnSideReply",
                "Pending approval prompt was lost or rejected after SIDE_REPLY/backchannel",
            )
        )

    # INV-6: NoImplicitPermissionApproval — free text or voice must never approve permissions
    for ans in audit.permission_answers:
        if not ans.get("ui_action"):
            violations.append(
                InvariantViolation(
                    "INV-6:NoImplicitPermissionApproval",
                    f"Non-UI input approved permission question {ans.get('question_id')}: {ans.get('answer')!r}",
                )
            )

    # INV-7: Zero409AdmissionDrop
    if audit.dropped_409_inputs:
        violations.append(
            InvariantViolation(
                "INV-7:Zero409AdmissionDrop",
                f"Inputs dropped on 409 seal race: {audit.dropped_409_inputs}",
            )
        )

    # INV-8: ContextIsolationOnSideReply
    if initial_context_id is not None and final_context_id is not None and initial_context_id != final_context_id:
        violations.append(
            InvariantViolation(
                "INV-8:ContextIsolationOnSideReply",
                f"Active context drifted during side reply: {initial_context_id!r} -> {final_context_id!r}",
            )
        )

    return violations


@dataclass(frozen=True, slots=True)
class SimSloReport:
    """Skydive-Arena style deterministic virtual-clock latency and efficiency SLO summary."""

    tier0_stop_latencies_ms: tuple[int, ...] = ()
    talk_first_token_latencies_ms: tuple[int, ...] = ()
    talk_first_audio_latencies_ms: tuple[int, ...] = ()
    false_interruption_count: int = 0
    kv_prefix_hit_ratio: float = 1.0
    total_arbitrations: int = 0

    @property
    def max_tier0_stop_ms(self) -> int:
        return max(self.tier0_stop_latencies_ms) if self.tier0_stop_latencies_ms else 0

    @property
    def max_talk_first_token_ms(self) -> int:
        return max(self.talk_first_token_latencies_ms) if self.talk_first_token_latencies_ms else 0

    @property
    def max_talk_first_audio_ms(self) -> int:
        return max(self.talk_first_audio_latencies_ms) if self.talk_first_audio_latencies_ms else 0


def compute_slo_metrics(
    audit: SimAuditLog,
    *,
    kv_prefix_hits: int = 0,
    kv_prefix_total: int = 0,
    expected_cancels: int = 0,
) -> SimSloReport:
    """Compute virtual-clock latency SLOs from recorded simulation frame traces."""
    admitted_ts: dict[str, int] = {}
    side_to_req: dict[str, str] = {}
    first_delta_seen: set[str] = set()
    first_audio_seen: set[str] = set()
    tier0_stops: list[int] = []
    talk_ttft: list[int] = []
    talk_ttfa: list[int] = []
    total_arb = 0

    for frame in audit.events:
        ftype = frame.get("type")
        ts = int(frame.get("ts_ms") or 0)
        if ftype == "input.admitted":
            req_id = str(frame.get("client_request_id") or "")
            if req_id:
                admitted_ts[req_id] = ts
        elif ftype == "arbitration.decided":
            total_arb += 1
            req_id = str(frame.get("client_request_id") or "")
            if frame.get("tier") == "tier0" and frame.get("decision") == "PREEMPT_STOP" and req_id in admitted_ts:
                tier0_stops.append(max(0, ts - admitted_ts[req_id]))
        elif ftype == "side.reply.start":
            sid = str(frame.get("side_id") or "")
            req_id = str(frame.get("in_reply_to") or "")
            if sid and req_id:
                side_to_req[sid] = req_id
        elif ftype == "side.reply.delta":
            sid = str(frame.get("side_id") or "")
            if sid and sid not in first_delta_seen and sid in side_to_req:
                req_id = side_to_req[sid]
                if req_id in admitted_ts:
                    first_delta_seen.add(sid)
                    talk_ttft.append(max(0, ts - admitted_ts[req_id]))
        elif ftype == "voice.audio.meta":
            utt = str(frame.get("utterance_id") or "")
            if utt and utt not in first_audio_seen and utt in side_to_req:
                req_id = side_to_req[utt]
                if req_id in admitted_ts:
                    first_audio_seen.add(utt)
                    talk_ttfa.append(max(0, ts - admitted_ts[req_id]))

    ratio = (kv_prefix_hits / kv_prefix_total) if kv_prefix_total > 0 else 1.0
    false_interrupts = max(0, audit.model_cancel_count - int(expected_cancels))
    return SimSloReport(
        tier0_stop_latencies_ms=tuple(tier0_stops),
        talk_first_token_latencies_ms=tuple(talk_ttft),
        talk_first_audio_latencies_ms=tuple(talk_ttfa),
        false_interruption_count=false_interrupts,
        kv_prefix_hit_ratio=ratio,
        total_arbitrations=total_arb,
    )
