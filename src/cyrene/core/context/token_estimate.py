"""Shared CJK-aware approximate token counting."""
from functools import lru_cache
import re
from typing import Any

# Group printable ASCII (including JSON/code punctuation) into 4-char token
# runs so structured output is not billed 1 token per punctuation mark, while
# keeping non-ASCII non-whitespace characters (CJK, emoji, etc.) at 1 token.
_TOKEN_RUNS = re.compile(r"([\x21-\x7e]+)|([^\s\x21-\x7e]+)")


def approx_token_count(text: Any) -> int:
    """Small CJK-aware token estimate used for debugging summaries."""
    if not text:
        return 0
    source = text if type(text) is str else str(text)
    if not source:
        return 0
    # Bound entry count and retained payload size while covering long sessions.
    if len(source) <= 16384:
        return _cached_token_count(source)
    return _count_token_runs(source)


def _count_token_runs(source: str) -> int:
    # The old CJK alternative was a subset of non-whitespace. Every non-ASCII
    # non-whitespace character still contributes exactly one token.
    if len(source) > 16384:
        total = 0
        for match in _TOKEN_RUNS.finditer(source):
            start, end = match.span()
            span_len = end - start
            total += (span_len + 3) // 4 if match.lastindex == 1 else span_len
        return total
    return sum(
        (len(ascii_run) + 3) // 4 if ascii_run else len(other_run)
        for ascii_run, other_run in _TOKEN_RUNS.findall(source)
    )


@lru_cache(maxsize=2048)
def _cached_token_count(source: str) -> int:
    return _count_token_runs(source)


