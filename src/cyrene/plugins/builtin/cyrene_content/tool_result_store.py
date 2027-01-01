"""Session-scoped storage and bounded projection for large Plugin results."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from collections import OrderedDict
from dataclasses import dataclass
from threading import RLock
from pathlib import Path

from cyrene.platform.paths import TEMP_DIR

_RESULT_SCHEME = "tool-result://"
_RESULT_ROOT = TEMP_DIR / "tool-results"
_RESULT_TTL_SECONDS = 24 * 60 * 60
_UNKNOWN_CONTEXT_FALLBACK_TOKENS = 128_000
_MAX_READ_CHARS = 100_000
_MAX_BATCH_TOKENS = 20_000
_HIGH_ENTROPY_MIN_CHARS = 256
_HIGH_ENTROPY_MIN_UNIQUE = 20
_FOLD_BASE64_INLINE_MIN_CHARS = 4_096
_FOLD_BASE64_PREVIEW_MIN_CHARS = 1_024
_REF_RE = re.compile(r"^tool-result://([0-9a-f]{24})/([0-9a-f]{32})$")
_HIGH_ENTROPY_RUN_RE = re.compile(r"[A-Za-z0-9+/=_-]{256,}")
_BASE64_DATA_URI_RE = re.compile(
    r"(data:[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+(?:;[^;,\"'\s<>\\]{1,64})*;base64,)"
    r"([A-Za-z0-9+/=\r\n]{1024,})"
)


@dataclass(frozen=True, slots=True)
class ProjectedToolResult:
    content: str
    truncated: bool
    original_tokens: int
    original_bytes: int
    content_ref: str | None = None


# Cache digests/counts and bounded previews, never the complete result text.
_CACHE_LOCK = RLock()
_STORE_LOCK = RLock()
_METRICS_CACHE: OrderedDict[str, tuple[int, int]] = OrderedDict()
_PREVIEW_CACHE: OrderedDict[tuple, ProjectedToolResult] = OrderedDict()
_METRICS_CACHE_ENTRIES = 512
_PREVIEW_CACHE_ENTRIES = 128
_PREVIEW_CACHE_BYTES = 4 * 1024 * 1024
_preview_cache_bytes = 0


def _result_metrics(text: str) -> tuple[str, int, int]:
    encoded = text.encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    byte_count = len(encoded)
    with _CACHE_LOCK:
        cached = _METRICS_CACHE.get(digest)
        if cached is not None:
            _METRICS_CACHE.move_to_end(digest)
            return digest, *cached
    tokens = _token_count(text)
    with _CACHE_LOCK:
        _METRICS_CACHE[digest] = (tokens, byte_count)
        _METRICS_CACHE.move_to_end(digest)
        while len(_METRICS_CACHE) > _METRICS_CACHE_ENTRIES:
            _METRICS_CACHE.popitem(last=False)
    return digest, tokens, byte_count


def _cached_preview(key: tuple) -> ProjectedToolResult | None:
    with _CACHE_LOCK:
        cached = _PREVIEW_CACHE.get(key)
        if cached is not None:
            _PREVIEW_CACHE.move_to_end(key)
        return cached


def _cache_preview(key: tuple, value: ProjectedToolResult) -> None:
    global _preview_cache_bytes
    # Budget Unicode storage conservatively; include room for keys/metadata.
    size = len(value.content) * 4 + 1024
    if size > _PREVIEW_CACHE_BYTES:
        return
    with _CACHE_LOCK:
        previous = _PREVIEW_CACHE.pop(key, None)
        if previous is not None:
            _preview_cache_bytes -= len(previous.content) * 4 + 1024
        _PREVIEW_CACHE[key] = value
        _preview_cache_bytes += size
        while (len(_PREVIEW_CACHE) > _PREVIEW_CACHE_ENTRIES
               or _preview_cache_bytes > _PREVIEW_CACHE_BYTES):
            _, removed = _PREVIEW_CACHE.popitem(last=False)
            _preview_cache_bytes -= len(removed.content) * 4 + 1024


class ToolResultReferenceError(ValueError):
    """The requested result is invalid, expired, or owned by another session."""


def _is_high_entropy_sample(sample: str) -> bool:
    if len(set(sample)) < _HIGH_ENTROPY_MIN_UNIQUE:
        return False
    classes = (
        any("a" <= ch <= "z" for ch in sample)
        + any("A" <= ch <= "Z" for ch in sample)
        + any("0" <= ch <= "9" for ch in sample)
    )
    return classes >= 2


def _token_count(text: str) -> int:
    from cyrene.observability.context_trace import approx_token_count

    base = approx_token_count(text)
    if len(text) < _HIGH_ENTROPY_MIN_CHARS:
        return base
    extra = 0
    for match in _HIGH_ENTROPY_RUN_RE.finditer(text):
        run = match.group(0)
        if not _is_high_entropy_sample(run[:_HIGH_ENTROPY_MIN_CHARS]):
            continue
        # High-entropy blobs (base64, hex, minified payloads) tokenize at
        # roughly 1.5 chars/token rather than ~4 chars/token.
        dense_estimate = (len(run) * 2 + 2) // 3
        raw_estimate = approx_token_count(run)
        if dense_estimate > raw_estimate:
            extra += dense_estimate - raw_estimate
    return base + extra


def _has_large_base64(text: str, *, min_chars: int = _FOLD_BASE64_INLINE_MIN_CHARS) -> bool:
    if ";base64," not in text:
        return False
    return any(
        len(match.group(2)) >= min_chars
        for match in _BASE64_DATA_URI_RE.finditer(text)
    )


def _fold_base64_data_uris(
    text: str,
    *,
    min_chars: int,
    content_ref: str | None,
) -> tuple[str, bool]:
    if ";base64," not in text:
        return text, False
    changed = False

    def replace(match: re.Match[str]) -> str:
        nonlocal changed
        prefix, payload = match.group(1), match.group(2)
        if len(payload) < min_chars:
            return match.group(0)
        changed = True
        if content_ref:
            return (
                f"{prefix}[omitted {len(payload)} base64 chars; "
                f"read full content via {content_ref}]"
            )
        return f"{prefix}[omitted {len(payload)} base64 chars]"

    return _BASE64_DATA_URI_RE.sub(replace, text), changed


def _session_key(session_id: str) -> str:
    normalized = str(session_id or "").strip()
    if not normalized:
        raise ToolResultReferenceError("A session_id is required for tool results.")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


def _context_limit(context_limit_tokens: int | None) -> int:
    explicit = max(0, int(context_limit_tokens or 0))
    if explicit:
        return explicit
    try:
        from cyrene.plugins.model_catalog import configured_context_limit

        configured = max(0, int(configured_context_limit() or 0))
        if configured:
            return configured
    except Exception:
        pass
    return _UNKNOWN_CONTEXT_FALLBACK_TOKENS


def tool_result_token_limit(*, context_limit_tokens: int | None = None) -> int:
    """Reserve at most one fiftieth of the active context for one result."""

    return max(1, _context_limit(context_limit_tokens) // 50)


def _cleanup_expired(root: Path, *, now: float | None = None) -> None:
    cutoff = (time.time() if now is None else now) - _RESULT_TTL_SECONDS
    if not root.exists():
        return
    for path in root.rglob("*.txt"):
        try:
            if path.stat().st_mtime <= cutoff:
                path.unlink()
        except OSError:
            continue
    for directory in sorted(
        (path for path in root.rglob("*") if path.is_dir()),
        key=lambda path: len(path.parts),
        reverse=True,
    ):
        try:
            directory.rmdir()
        except OSError:
            pass


def store_tool_result(text: str, *, session_id: str) -> str:
    """Persist a complete result and return an opaque session-bound reference."""

    # Cleanup must not remove another writer's newly created empty directory
    # before that writer has created its temporary file.
    with _STORE_LOCK:
        return _store_tool_result(text, session_id=session_id)


def _store_tool_result(text: str, *, session_id: str) -> str:
    session_key = _session_key(session_id)
    # Model history is projected repeatedly and after session restoration.
    # Stable session-scoped references avoid duplicate files and cache churn.
    result_id = hashlib.sha256(str(text).encode("utf-8")).hexdigest()[:32]
    _RESULT_ROOT.mkdir(parents=True, exist_ok=True)
    _cleanup_expired(_RESULT_ROOT)
    session_directory = _RESULT_ROOT / session_key
    session_directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(session_directory, 0o700)
    except OSError:
        pass
    target = session_directory / f"{result_id}.txt"
    if target.is_file():
        os.utime(target, None)
        return f"{_RESULT_SCHEME}{session_key}/{result_id}"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".pending-",
        dir=session_directory,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            descriptor = -1
            stream.write(str(text))
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary_name, 0o600)
        os.replace(temporary_name, target)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
    return f"{_RESULT_SCHEME}{session_key}/{result_id}"


def _resolve_reference(content_ref: str, *, session_id: str) -> Path:
    match = _REF_RE.fullmatch(str(content_ref or "").strip())
    if match is None:
        raise ToolResultReferenceError("Invalid tool result reference.")
    expected_session_key = _session_key(session_id)
    session_key, result_id = match.groups()
    if session_key != expected_session_key:
        raise ToolResultReferenceError("Tool result reference belongs to another session.")
    path = _RESULT_ROOT / session_key / f"{result_id}.txt"
    try:
        stat = path.stat()
    except OSError as exc:
        raise ToolResultReferenceError(
            "Tool result reference was not found or has expired."
        ) from exc
    if stat.st_mtime <= time.time() - _RESULT_TTL_SECONDS:
        try:
            path.unlink()
        except OSError:
            pass
        raise ToolResultReferenceError("Tool result reference has expired.")
    try:
        os.utime(path, None)
    except OSError:
        pass
    return path


def _search_page(text: str, query: str, *, offset: int, limit: int) -> dict:
    folded = text.casefold()
    needle = query.casefold()
    cursor = max(0, min(offset, len(text)))
    snippets: list[str] = []
    used = 0
    next_offset = cursor
    while len(snippets) < 50:
        index = folded.find(needle, next_offset)
        if index < 0:
            break
        line_start = text.rfind("\n", 0, index) + 1
        line_end = text.find("\n", index)
        if line_end < 0:
            line_end = len(text)
        rendered = f"{line_start}:{text[line_start:line_end]}"
        if snippets and used + len(rendered) + 1 > limit:
            break
        chunk = rendered[: max(0, limit - used)]
        snippets.append(chunk)
        used += len(chunk) + 1
        next_offset = max(index + len(query), line_end + 1)
        if used >= limit:
            break
    return {
        "content": "\n".join(snippets),
        "offset": cursor,
        "next_offset": next_offset,
        "has_more": folded.find(needle, next_offset) >= 0,
        "matches": len(snippets),
    }


def read_tool_result(
    content_ref: str,
    *,
    session_id: str,
    offset: int = 0,
    limit: int = 4_000,
    query: str = "",
) -> str:
    """Read or search one bounded page of a stored result."""

    path = _resolve_reference(content_ref, session_id=session_id)
    text = path.read_text(encoding="utf-8")
    start = max(0, min(int(offset or 0), len(text)))
    requested = min(_MAX_READ_CHARS, max(1, int(limit or 4_000)))
    normalized_query = str(query or "")
    if normalized_query:
        page = _search_page(
            text,
            normalized_query,
            offset=start,
            limit=requested,
        )
    else:
        end = min(len(text), start + requested)
        page = {
            "content": text[start:end],
            "offset": start,
            "next_offset": end,
            "has_more": end < len(text),
        }
    return json.dumps(
        {
            "status": "success",
            "content_ref": content_ref,
            "total_chars": len(text),
            "query": normalized_query or None,
            **page,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _preview(
    text: str,
    *,
    content_ref: str | None,
    original_tokens: int,
    original_bytes: int,
    token_limit: int,
) -> str:
    def render(character_budget: int) -> str:
        head_size = (character_budget * 3) // 5
        tail_size = max(0, character_budget - head_size)
        return json.dumps(
            {
                "truncated": True,
                "original_tokens": original_tokens,
                "original_bytes": original_bytes,
                "preview_head": text[:head_size],
                "preview_tail": text[-tail_size:] if tail_size else "",
                "content_ref": content_ref,
                "next_action": (
                    "Call read_tool_result with content_ref and offset/limit or query."
                    if content_ref
                    else "Use a narrower tool query."
                ),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )

    low, high = 0, len(text)
    best = render(0)
    while low <= high:
        middle = (low + high) // 2
        candidate = render(middle)
        if _token_count(candidate) <= token_limit:
            best = candidate
            low = middle + 1
        else:
            high = middle - 1
    return best


def project_tool_result_for_model(
    result: object,
    *,
    tool_name: str,
    tool_call_id: str,
    session_id: str,
    context_limit_tokens: int | None = None,
    token_limit_tokens: int | None = None,
) -> ProjectedToolResult:
    """Keep small results intact and externalize large results generically."""

    del tool_name, tool_call_id
    text = str(result)
    metrics = _result_metrics(text)
    token_limit = (
        max(1, int(token_limit_tokens))
        if token_limit_tokens is not None
        else tool_result_token_limit(context_limit_tokens=context_limit_tokens)
    )
    return _project_result(text, metrics, session_id=session_id, token_limit=token_limit)


def _project_result(text, metrics, *, session_id, token_limit):
    digest, original_tokens, original_bytes = metrics
    exceeds_limit = original_tokens > token_limit
    fold_inline = _has_large_base64(text, min_chars=_FOLD_BASE64_INLINE_MIN_CHARS)
    if not exceeds_limit and not fold_inline:
        return ProjectedToolResult(text, False, original_tokens, original_bytes)
    key = (str(_RESULT_ROOT.resolve()), _session_key(session_id), digest, token_limit)
    cached = _cached_preview(key)
    if cached is not None:
        try:
            _resolve_reference(cached.content_ref, session_id=session_id)
            return cached
        except ToolResultReferenceError:
            pass
    try:
        content_ref = store_tool_result(text, session_id=session_id)
    except OSError:
        content_ref = None
    if cached is not None and content_ref == cached.content_ref:
        return cached
    min_fold_chars = (
        _FOLD_BASE64_PREVIEW_MIN_CHARS
        if exceeds_limit
        else _FOLD_BASE64_INLINE_MIN_CHARS
    )
    folded_text, folded = _fold_base64_data_uris(
        text,
        min_chars=min_fold_chars,
        content_ref=content_ref,
    )
    if folded and _token_count(folded_text) <= token_limit:
        projected = ProjectedToolResult(
            folded_text,
            True,
            original_tokens,
            original_bytes,
            content_ref,
        )
    else:
        preview_source = text
        if folded:
            # The JSON preview envelope already carries content_ref; use compact
            # placeholders so folded data URIs do not crowd preview_head/tail.
            preview_source, _ = _fold_base64_data_uris(
                text,
                min_chars=min_fold_chars,
                content_ref=None,
            )
        projected = ProjectedToolResult(
            _preview(
                preview_source,
                content_ref=content_ref,
                original_tokens=original_tokens,
                original_bytes=original_bytes,
                token_limit=token_limit,
            ),
            True,
            original_tokens,
            original_bytes,
            content_ref,
        )
    # Do not cache storage failures: a later projection must retry persistence.
    if content_ref is not None:
        _cache_preview(key, projected)
    return projected


def _shared_budgets(token_counts: list[int], total: int) -> list[int]:
    budgets = [0] * len(token_counts)
    remaining = max(0, int(total))
    active = set(range(len(token_counts)))
    while active and remaining:
        share = max(1, remaining // len(active))
        completed = {index for index in active if token_counts[index] <= share}
        if completed:
            for index in completed:
                budgets[index] = token_counts[index]
                remaining -= token_counts[index]
            active.difference_update(completed)
            continue
        ordered = sorted(active)
        base, extra = divmod(remaining, len(ordered))
        for position, index in enumerate(ordered):
            budgets[index] = base + (position < extra)
        break
    return budgets


def project_tool_result_batch_for_model(
    results: list[tuple[object, str, str]],
    *,
    session_id: str,
    context_limit_tokens: int | None = None,
) -> list[ProjectedToolResult]:
    """Share one bounded context budget fairly across a call batch."""

    if not results:
        return []
    total_limit = min(
        _MAX_BATCH_TOKENS,
        tool_result_token_limit(context_limit_tokens=context_limit_tokens),
    )
    texts = [str(result) for result, _name, _id in results]
    metrics = [_result_metrics(text) for text in texts]
    token_counts = [item[1] for item in metrics]
    budgets = (
        token_counts
        if sum(token_counts) <= total_limit
        else _shared_budgets(token_counts, total_limit)
    )
    return [
        _project_result(
            text, measured,
            session_id=session_id,
            token_limit=max(1, budget),
        )
        for text, measured, budget in zip(texts, metrics, budgets)
    ]


class ToolResultStore:
    """Service facade exposed by the content Plugin pack."""

    def store(self, text: str, *, session_id: str) -> str:
        return store_tool_result(text, session_id=session_id)

    def read(self, content_ref: str, *, session_id: str, **page: object) -> str:
        return read_tool_result(content_ref, session_id=session_id, **page)

    def project(self, result: object, **options: object) -> ProjectedToolResult:
        return project_tool_result_for_model(result, **options)

    def project_batch(
        self,
        results: list[tuple[object, str, str]],
        **options: object,
    ) -> list[ProjectedToolResult]:
        return project_tool_result_batch_for_model(results, **options)


_tool_result_store: ToolResultStore | None = None


def get_tool_result_store() -> ToolResultStore:
    global _tool_result_store
    if _tool_result_store is None:
        _tool_result_store = ToolResultStore()
    return _tool_result_store


__all__ = [
    "ProjectedToolResult",
    "ToolResultReferenceError",
    "ToolResultStore",
    "get_tool_result_store",
    "project_tool_result_batch_for_model",
    "project_tool_result_for_model",
    "read_tool_result",
    "store_tool_result",
    "tool_result_token_limit",
]
