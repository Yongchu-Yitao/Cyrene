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
