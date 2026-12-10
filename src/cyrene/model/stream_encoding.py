"""Strict text decoding and content-free errors for provider streams."""

import codecs
import re
from typing import Any, AsyncIterator, Mapping

import httpx

from .stream_buffer import TextBuffer


_DEFAULT_LINE_ENDINGS = re.compile(r"\r\n|\r|\n")
_LINE_ENDINGS = _DEFAULT_LINE_ENDINGS


class ModelStreamError(RuntimeError):
    """A failed streaming response with content-free protocol diagnostics."""

    def __init__(
        self,
        kind: str,
        message: str,
        diagnostics: Mapping[str, Any],
    ) -> None:
        super().__init__(message)
        self.kind = str(kind)
        self.diagnostics = dict(diagnostics)


def _raise_invalid_stream_encoding(
    diagnostics: dict[str, Any] | None,
    exc: UnicodeDecodeError,
) -> None:
    if diagnostics is not None:
        diagnostics["termination_reason"] = "invalid_utf8_stream"
        diagnostics["stream_completed"] = False
        diagnostics["invalid_utf8_sequence_count"] = int(
            diagnostics.get("invalid_utf8_sequence_count") or 0
        ) + 1
    raise ModelStreamError(
        "protocol_invalid_utf8",
        "The model stream was not valid UTF-8.",
        diagnostics or {},
    ) from exc


async def strict_utf8_lines(
    response: httpx.Response,
    diagnostics: dict[str, Any] | None,
    byte_stream: AsyncIterator[bytes] | None = None,
) -> AsyncIterator[str]:
    """Decode the provider stream without allowing lossy text replacement.

    SSE is defined as UTF-8. HTTPX's public ``aiter_lines`` API deliberately
    decodes malformed byte sequences with ``errors='replace'``; by that point
    U+FFFD is indistinguishable from model output and would be persisted as if
    it were valid. Keep content-decoding in HTTPX, but own the text boundary so
    a damaged provider response cannot silently become conversation content.
    """

    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    pending: TextBuffer | None = None
    pending_cr = False

    try:
        async for chunk in byte_stream if byte_stream is not None else response.aiter_bytes():
            # Decode the entire transport chunk before exposing any of its
            # lines, preserving the strict decoder's failure boundary.
            text = decoder.decode(chunk, final=False)
            if not text:
                continue
            cursor = 0
            if pending_cr:
                yield str(pending) if pending is not None else ""
                pending = None
                pending_cr = False
                if text.startswith("\n"):
                    cursor = 1
                    if cursor == len(text):
                        continue
            # Fast path: LF-only chunks (99%+ of SSE) use C-level str.split
            # without regex or per-line TextBuffer allocations.
            if _LINE_ENDINGS is _DEFAULT_LINE_ENDINGS and "\r" not in text:
                rest = text if cursor == 0 else text[cursor:]
                if "\n" not in rest:
                    if pending is None:
                        pending = TextBuffer(rest)
                    else:
                        pending.append(rest)
                    continue
                lines = rest.split("\n")
                first = lines[0]
                if pending is None:
                    yield first
                else:
                    pending.append(first)
                    yield str(pending)
                    pending = None
                last_index = len(lines) - 1
                for i in range(1, last_index):
                    yield lines[i]
                tail = lines[last_index]
                if tail:
                    pending = TextBuffer(tail)
                continue
            for match in _LINE_ENDINGS.finditer(text, cursor):
                segment = text[cursor:match.start()]
                cursor = match.end()
                if match.group() == "\r" and cursor == len(text):
                    if pending is None:
                        if segment:
                            pending = TextBuffer(segment)
                    else:
                        pending.append(segment)
                    pending_cr = True
                    break
                if pending is None:
                    yield segment
                else:
                    pending.append(segment)
                    yield str(pending)
                    pending = None
            if cursor < len(text):
                tail = text[cursor:]
                if pending is None:
                    pending = TextBuffer(tail)
                else:
                    pending.append(tail)
        # UTF-8 produces no residual text on successful finalization. An
        # incomplete sequence must fail before a pending CR/last line is sent.
        decoder.decode(b"", final=True)
    except UnicodeDecodeError as exc:
        _raise_invalid_stream_encoding(diagnostics, exc)

    if pending_cr or (pending is not None and bool(pending)):
        yield str(pending) if pending is not None else ""
