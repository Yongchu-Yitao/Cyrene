"""Outcome-only stream diagnostics; observational failures never mask errors."""
from collections.abc import Mapping
from contextlib import contextmanager
from typing import Any

import httpx

from .stream_encoding import ModelStreamError


def is_transient_stream_error(
    exc: Exception,
    diagnostics: Mapping[str, Any],
) -> bool:
    """Return True when a stream failure warrants same-endpoint retry."""

    if isinstance(exc, (httpx.TransportError, TimeoutError, OSError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {500, 502, 503, 504}
    if not isinstance(exc, ModelStreamError):
        return False
    return exc.kind == "transport_interrupted" or (
        exc.kind == "upstream_incomplete"
        and diagnostics.get("termination_reason") == "eof_without_terminal_event"
    )


def new_stream_diagnostics(adapter: str) -> dict:
    return {
        "adapter": adapter,
        "line_count": 0,
        "data_chunk_count": 0,
        "event_count": 0,
        "invalid_json_line_count": 0,
        "saw_done_marker": False,
        "http_status": 0,
        "terminal_event_seen": False,
        "stream_completed": False,
        "termination_reason": "",
        "tool_calls": [],
    }


@contextmanager
def enrich_stream_errors(tool_calls, snapshot):
    try:
        yield
    except ModelStreamError as exc:
        # Transport/encoding errors copied diagnostics before reaching this
        # boundary; decoder failures may already contain a complete snapshot.
        if tool_calls and not exc.diagnostics.get("tool_calls"):
            try:
                exc.diagnostics["tool_calls"] = snapshot(tool_calls)
            except Exception:
                pass
        raise
