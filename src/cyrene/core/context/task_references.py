"""Task-context scoping for append-only reference snapshots (cards, time, work device).

Ordinary single-conversation sessions retain append-only reference snapshots
chronologically so status updates never rewrite an earlier cached prefix.
Long-lived multi-context assistants switch between TaskContexts on one tree:
without scoping, reference snapshots from inactive/archived contexts accumulate
indefinitely in every prompt and bust ~80% of the KV cache on each switch.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

from .projection import APPEND_ONLY_REFERENCE_KINDS

_SWITCH_TOOLS = frozenset({"switch_context", "load_context", "unload_context"})
_SESSION_BASELINE_KINDS = frozenset({"assistant_work_device", "current_time"})
_CARD_CONTEXT_ID_RE = re.compile(r'"context_id"\s*:\s*(?:"([^"]*)"|(null))')


def _card_belongs_to_active(content: str, active: str | None) -> bool:
    match = _CARD_CONTEXT_ID_RE.search(content)
    if match is None:
        return True
    recorded = "" if match.group(2) == "null" else (match.group(1) or "")
    if not active:
        return recorded == ""
    return recorded == active


def _post_switch_index(path: Sequence[Any], request_start: int) -> int:
    post_switch = request_start
    for idx in range(request_start, len(path)):
        val = path[idx].value
        if not isinstance(val, Mapping) or val.get("role") != "tool_results":
            continue
        for item in val.get("results") or ():
            if isinstance(item, Mapping) and item.get("success") and item.get("name") in _SWITCH_TOOLS:
                post_switch = idx + 1
    return post_switch


def _live_activation_runs(
    path: Sequence[Any],
    *,
    active: str | None,
    covered: set[str],
    archived: set[str],
    owners: Mapping[str, set[str]],
    request_start: int,
    post_switch_idx: int,
) -> tuple[set[str], int]:
    live_runs: set[str] = set()
    first_live = len(path)
    for idx, node in enumerate(path):
        val = node.value
        if not isinstance(val, Mapping):
            continue
        role = val.get("role")
        is_live = idx >= post_switch_idx
        if not is_live and active and idx < request_start and node.id not in covered:
            if role in {"assistant", "tool_results"} and val.get("task_context_id") == active and node.id not in archived:
                is_live = True
            elif role == "user" and not archived and active in owners.get(node.id, ()):
                is_live = True
        if is_live:
            if idx < first_live:
                first_live = idx
            rid = str(val.get("run_id") or "")
            if rid:
                live_runs.add(rid)
    return live_runs, first_live


def _collect_live_references(
    path: Sequence[Any],
    *,
    active: str | None,
    live_runs: set[str],
    request_start: int,
    post_switch_idx: int,
    first_live: int,
) -> tuple[set[str], int]:
    keep: set[str] = set()
    earliest = first_live
    for idx, node in enumerate(path):
        val = node.value
        if not isinstance(val, Mapping) or val.get("role") != "context":
            continue
        if val.get("context_lifecycle") != "reference":
            continue
        kind = str(val.get("context_kind") or "")
        if kind not in APPEND_ONLY_REFERENCE_KINDS:
            continue
        if request_start <= idx < post_switch_idx:
            continue
        rid = str(val.get("run_id") or "")
        if not (idx >= post_switch_idx or (rid and rid in live_runs)):
            continue
        if kind == "assistant_cards" and not _card_belongs_to_active(str(val.get("content") or ""), active):
            continue
        keep.add(node.id)
        if idx < earliest:
            earliest = idx
    return keep, earliest


def visible_task_reference_ids(
    path: Sequence[Any],
    *,
    active: str | None,
    doc: Mapping[str, Any],
    owners: Mapping[str, set[str]],
    archived: set[str],
    request_start: int,
) -> set[str]:
    """Select append-only reference snapshots belonging to the active task activation.

    Preserves 100% append-only prefix stability within an activation while dropping
    stale snapshots from inactive/archived/unloaded contexts on switch_context.
    """
    covered = set(doc.get("covered") or ())
    post_switch_idx = _post_switch_index(path, request_start)
    live_runs, first_live = _live_activation_runs(
        path,
        active=active,
        covered=covered,
        archived=archived,
        owners=owners,
        request_start=request_start,
        post_switch_idx=post_switch_idx,
    )
    keep, earliest = _collect_live_references(
        path,
        active=active,
        live_runs=live_runs,
        request_start=request_start,
        post_switch_idx=post_switch_idx,
        first_live=first_live,
    )
    # Keep at most ONE fixed baseline snapshot before the live activation for
    # session-wide references (work_device, current_time). For assistant_cards,
    # keep the single latest prior card ONLY if the most recent prior card on
    # the path already belongs to `active` (matching cyrene_cards dedupe).
    latest_before: dict[str, str] = {}
    latest_prior_card: tuple[str, bool] | None = None
    for idx in range(0, earliest):
        node = path[idx]
        val = node.value
        if not isinstance(val, Mapping) or val.get("role") != "context":
            continue
        if val.get("context_lifecycle") != "reference":
            continue
        kind = str(val.get("context_kind") or "")
        if kind in _SESSION_BASELINE_KINDS:
            latest_before[kind] = node.id
        elif kind == "assistant_cards" and active:
            latest_prior_card = (node.id, _card_belongs_to_active(str(val.get("content") or ""), active))
    if latest_prior_card is not None and latest_prior_card[1]:
        latest_before["assistant_cards"] = latest_prior_card[0]
    keep.update(latest_before.values())
    return keep


def capacity_context_matches(
    value: Mapping[str, Any],
    active: str | None,
    node_id: str = "",
    visible_refs: set[str] | None = None,
) -> bool:
    """Keep capacity notices and append-only reference snapshots scoped to their active task."""
    if value.get("role") != "context":
        return True
    if visible_refs is not None and not task_reference_matches(value, node_id, visible_refs):
        return False
    kind = str(value.get("context_kind", ""))
    if kind.startswith("task_capacity."):
        return kind == f"task_capacity.{active}"
    if kind.startswith("task_catalog_capacity."):
        return kind in {
            f"task_catalog_capacity.{active}.30",
            f"task_catalog_capacity.{active}.50",
            f"task_catalog_capacity.{active}.count",
        }
    return True


def task_reference_matches(
    value: Mapping[str, Any],
    node_id: str,
    visible_refs: set[str],
) -> bool:
    """Return True if a context node is visible under active task reference scoping."""
    if value.get("role") != "context" or value.get("context_lifecycle") != "reference":
        return True
    kind = str(value.get("context_kind") or "")
    if kind not in APPEND_ONLY_REFERENCE_KINDS:
        return True
    return node_id in visible_refs


__all__ = ["capacity_context_matches", "task_reference_matches", "visible_task_reference_ids"]
