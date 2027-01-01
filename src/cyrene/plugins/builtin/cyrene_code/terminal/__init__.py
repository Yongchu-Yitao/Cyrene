"""Persistent interactive terminals shared by Workbench surfaces."""

from __future__ import annotations

from typing import Any

from .client import get_terminal_daemon_client


def __getattr__(name: str) -> Any:
    if name in ("TerminalManager", "get_terminal_manager"):
        from . import manager

        value = getattr(manager, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["TerminalManager", "get_terminal_daemon_client", "get_terminal_manager"]
