"""Optional, atomic startup telemetry shared by core startup components."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

_PROGRESS_WRITE_INTERVAL_SECONDS = 0.25
_last_write_state: tuple[str, str, int, float] | None = None


def report_startup_progress(stage: str, completed: int = 0, total: int = 0) -> None:
    global _last_write_state
    destination = os.environ.get("CYRENE_STARTUP_PROGRESS_PATH", "")
    if not destination:
        return
    now = time.monotonic()
    is_boundary = total <= 0 or completed <= 0 or completed >= total
    if not is_boundary and _last_write_state is not None:
        prev_dest, prev_stage, prev_total, prev_at = _last_write_state
        if (
            prev_dest == destination
            and prev_stage == stage
            and prev_total == total
            and (now - prev_at) < _PROGRESS_WRITE_INTERVAL_SECONDS
        ):
            return
    path = Path(destination)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(json.dumps({
            "stage": stage, "completed": completed, "total": total,
        }), encoding="utf-8")
        temporary.replace(path)
        _last_write_state = (destination, stage, total, now)
    except OSError:
        # Progress must never prevent startup (e.g. read-only/full filesystem).
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
