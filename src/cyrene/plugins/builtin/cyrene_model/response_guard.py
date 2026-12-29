"""Provider-plugin boundary for textual tool protocol leaking into answers.

Text is never promoted to executable calls here. Reject malformed responses via
the session's bounded model-response retry path; only structured calls execute.
"""

from cyrene.model.error_details import ModelCallError, classify_model_error


_PREFIXES = ("<||DSML", "</||DSML")
_MAX_PREFIX_LEN = max(len(prefix) for prefix in _PREFIXES)


def _canonical(text):
    return "".join(text.replace("｜", "|").split()).upper()


def _canonical_prefix(text: str, start: int) -> str:
    """Collect up to _MAX_PREFIX_LEN canonical non-whitespace chars from text[start:]."""
    p0, p1 = _PREFIXES
    len0, len1 = len(p0), len(p1)
    match0 = True
    match1 = True
    length = len(text)
    collected: list[str] = []
    pos = start
    while pos < length:
        ch = text[pos]
        pos += 1
        if ch.isspace():
            continue
        ch = "|" if ch == "｜" else ch.upper()
        idx = len(collected)
        if match0 and (idx >= len0 or p0[idx] != ch):
            match0 = False
        if match1 and (idx >= len1 or p1[idx] != ch):
            match1 = False
        if not match0 and not match1:
            return ""
        collected.append(ch)
        count = idx + 1
        if (match0 and count == len0) or (match1 and count == len1):
            return "".join(collected)
    return "".join(collected)


def _invalid():
    return ModelCallError(
        classify_model_error(ValueError("Invalid response: textual tool protocol")),
        diagnostics={"termination_reason": "textual_tool_protocol"},
    )


class _TextGuard:
    def __init__(self):
        self.pending = ""

    def feed(self, text):
        if self.pending:
            text = self.pending + text
            self.pending = ""
        # Hold only a possible marker suffix so arbitrary SSE chunk boundaries
        # cannot expose even the start of an opening or orphan closing marker.
        start = 0
        while (index := text.find("<", start)) >= 0:
            tail = _canonical_prefix(text, index)
            if tail:
                if tail in _PREFIXES:
                    raise _invalid()
                # _canonical_prefix returns non-empty only when all collected
                # chars matched a prefix up to end-of-string (partial match).
                self.pending = text[index:]
                return text[:index]
            start = index + 1
        return text

    def finish(self):
        tail, self.pending = self.pending, ""
        if tail and "|" in _canonical(tail):
            raise _invalid()
        return tail


def validate_response_text(text):
    if isinstance(text, str) and "<" in text:
        guard = _TextGuard()
        guard.feed(text)
        guard.finish()


class ResponseStreamGuard:
    def __init__(self, callback):
        self.callback = callback
        self.text = _TextGuard()
        self.validated_text: str | None = None
        self._streamed_chunks: list[str] = []
        self._saw_deltas = False

    def _reset_state(self) -> None:
        self.text = _TextGuard()
        self.validated_text = None
        self._streamed_chunks.clear()
        self._saw_deltas = False

    async def __call__(self, event):
        kind = event.get("type")
        try:
            if kind in {"reply_start", "stream_cancelled"}:
                self._reset_state()
            elif kind == "reply_delta":
                raw_delta = str(event.get("delta") or "")
                delta = self.text.feed(raw_delta)
                self._saw_deltas = True
                if not delta:
                    return
                self._streamed_chunks.append(delta)
                if delta != raw_delta:
                    event = {**event, "delta": delta}
            elif kind == "reply_done":
                response = event.get("response")
                tail = self.text.finish()
                if tail:
                    self._streamed_chunks.append(tail)
                already_validated = (
                    self._saw_deltas
                    and isinstance(response, str)
                    and "".join(self._streamed_chunks) == response
                )
                if not already_validated:
                    validate_response_text(response)
                if isinstance(response, str):
                    self.validated_text = response
                if tail:
                    await self.callback({"type": "reply_delta", "delta": tail})
        except ModelCallError:
            self._reset_state()
            # Retract already streamed prose/history; this attempt is not an
            # answer and must not leave an apparently successful partial reply.
            await self.callback({"type": "stream_cancelled"})
            raise
        await self.callback(event)
