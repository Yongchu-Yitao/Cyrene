"""Permission-mode vocabulary owned by the Plugin Agent kernel."""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import Context, ContextVar


PERMISSION_MODES = frozenset(
    {"default", "auto", "plan", "full_access", "workspace_only"}
)


# A resumed tool and its PreToolUse worker share only this call's grants.
resumed_call_grants: ContextVar[tuple[object, set[str]] | None] = ContextVar(
    "resumed_call_grants", default=None,
)


def capture_permission_context() -> Context:
    context = Context()
    grants = resumed_call_grants.get()
    if grants is not None:
        context.run(resumed_call_grants.set, grants)
    return context


def normalize_permission_mode(value: object) -> str:
    mode = str(value or "default").strip().lower()
    if mode not in PERMISSION_MODES:
        return "default"
    return mode


def run_has_full_access(run_context: Mapping[str, object]) -> bool:
    return (
        normalize_permission_mode(run_context.get("permission_mode")) == "full_access"
        or run_context.get("temporary_full_access") is True
    )


def runtime_permission_mode(value: object) -> str:
    mode = normalize_permission_mode(value)
    return "default" if mode == "workspace_only" else mode


__all__ = [
    "PERMISSION_MODES",
    "normalize_permission_mode",
    "runtime_permission_mode",
    "run_has_full_access",
]
