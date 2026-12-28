"""Four-tier ACP permission policy evaluator.

Evaluates official ACP ``session/request_permission`` calls strictly against
the tool call's declared ``kind``, path locations, and ``worktree_path``
boundary:

* ``ask_user``: never auto-approves; every request goes to the user UI.
* ``auto_read_only``: auto-approves only explicit read-only tool kinds
  (``read``, ``search``, ``think``).
* ``auto_in_worktree``: auto-approves read-only tools plus ``edit``/``delete``/
  ``move`` tools whose target paths are verified to stay strictly within
  ``worktree_path``.  ``execute``, ``fetch``, unclassified tools, and any
  path escaping ``worktree_path`` escalate to the user.
* ``auto_all``: auto-approves all requests with ``allow_once`` (or ``allow_always``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from cyrene.agents.acp_transport import PermissionEvaluator

PermissionPolicyTier = Literal[
    "ask_user",
    "auto_read_only",
    "auto_in_worktree",
    "auto_all",
]

VALID_PERMISSION_POLICIES = frozenset({
    "ask_user",
    "auto_read_only",
    "auto_in_worktree",
    "auto_all",
})

_READ_ONLY_KINDS = frozenset({"read", "search", "think"})
_WRITE_IN_WORKTREE_KINDS = frozenset({"edit", "delete", "move"})
_PATH_INPUT_KEYS = (
    "path",
    "filePath",
    "file_path",
    "target",
    "targetPath",
    "target_path",
    "oldPath",
    "old_path",
    "newPath",
    "new_path",
    "destination",
    "source",
)


def normalize_permission_policy(
    raw: Any,
    *,
    default: PermissionPolicyTier = "auto_in_worktree",
) -> PermissionPolicyTier:
    value = str(raw or "").strip().lower()
    if value in VALID_PERMISSION_POLICIES:
        return value  # type: ignore[return-value]
    return default


def _select_allow_option_id(options: list[dict[str, Any]]) -> str | None:
    """Choose the narrowest official ACP allow option (preferring ``allow_once``)."""
    allow_always: str | None = None
    for opt in options:
        if not isinstance(opt, dict):
            continue
        option_id = str(opt.get("optionId") or opt.get("id") or "").strip()
        if not option_id:
            continue
        kind = str(opt.get("kind") or "").strip().lower()
        if kind == "allow_once":
            return option_id
        if kind == "allow_always" and allow_always is None:
            allow_always = option_id
    return allow_always


def _extract_candidate_paths(tool_call: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    locations = tool_call.get("locations")
    if isinstance(locations, list):
        for loc in locations:
            if isinstance(loc, dict):
                raw_path = str(loc.get("path") or "").strip()
                if raw_path:
                    paths.append(raw_path)
    raw_input = tool_call.get("rawInput")
    if isinstance(raw_input, dict):
        for key in _PATH_INPUT_KEYS:
            val = raw_input.get(key)
            if isinstance(val, str) and val.strip():
                paths.append(val.strip())
            elif isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and item.strip():
                        paths.append(item.strip())
    return paths


def _all_paths_within(paths: list[str], root_path: str) -> bool:
    if not paths or not root_path:
        return False
    root = Path(root_path).resolve()
    for raw in paths:
        candidate = Path(raw)
        resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            return False
    return True


def evaluate_permission_request(
    policy: str,
    tool_call: dict[str, Any],
    options: list[dict[str, Any]],
    *,
    worktree_path: str = "",
) -> str | None:
    """Return an official ACP ``optionId`` to auto-approve, or ``None`` to escalate."""
    tier = normalize_permission_policy(policy, default="ask_user")
    if tier == "ask_user":
        return None
    allow_id = _select_allow_option_id(options)
    if not allow_id:
        return None
    if tier == "auto_all":
        return allow_id

    kind = str((tool_call or {}).get("kind") or "").strip().lower()
    if not kind:
        # Unclassified or omitted toolCall.kind escalates conservatively.
        return None

    if kind in _READ_ONLY_KINDS:
        return allow_id

    if tier == "auto_in_worktree" and kind in _WRITE_IN_WORKTREE_KINDS:
        if not worktree_path:
            return None
        paths = _extract_candidate_paths(tool_call or {})
        if _all_paths_within(paths, worktree_path):
            return allow_id
        return None

    # execute, fetch, switch_mode, other -> always escalate unless auto_all.
    return None


def make_permission_evaluator(
    policy: str,
    *,
    worktree_path: str = "",
) -> PermissionEvaluator:
    """Create a bound evaluator callback for :class:`AcpStdioTransport`."""
    tier = normalize_permission_policy(policy, default="ask_user")
    wt = str(worktree_path or "").strip()

    def _evaluate(tool_call: dict[str, Any], options: list[dict[str, Any]]) -> str | None:
        return evaluate_permission_request(tier, tool_call, options, worktree_path=wt)

    return _evaluate


__all__ = [
    "PermissionPolicyTier",
    "VALID_PERMISSION_POLICIES",
    "evaluate_permission_request",
    "make_permission_evaluator",
    "normalize_permission_policy",
]
