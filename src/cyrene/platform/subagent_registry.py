"""Process-wide registry for active SubagentManager instances.

Built-in plugins are loaded via ``importlib.util.spec_from_file_location`` under
dynamic module names, so module-level globals inside ``cyrene_subagent/manager.py``
are not shared with static imports from core/workbench modules. Keeping the live
manager registry in ``cyrene.platform`` guarantees a single canonical table.
"""

from __future__ import annotations

import threading
import weakref
from typing import Any

_LOCK = threading.RLock()
_ACTIVE_MANAGERS: weakref.WeakValueDictionary[str, Any] = weakref.WeakValueDictionary()


def register_subagent_manager(session_id: str, manager: Any) -> None:
    key = str(session_id or "").strip()
    if not key or manager is None:
        return
    with _LOCK:
        _ACTIVE_MANAGERS[key] = manager


def unregister_subagent_manager(session_id: str, manager: Any | None = None) -> None:
    key = str(session_id or "").strip()
    if not key:
        return
    with _LOCK:
        if manager is None or _ACTIVE_MANAGERS.get(key) is manager:
            _ACTIVE_MANAGERS.pop(key, None)


def active_subagent_manager(session_id: str) -> Any | None:
    key = str(session_id or "").strip()
    if not key:
        return None
    with _LOCK:
        return _ACTIVE_MANAGERS.get(key)


__all__ = [
    "active_subagent_manager",
    "register_subagent_manager",
    "unregister_subagent_manager",
]
