"""Terminal-history text and OSC 133 command parsing helpers."""

from __future__ import annotations

from bisect import bisect_right
import codecs
import re
from collections.abc import Callable
from typing import Any

from .shell_integration import OscMetadataParser


_OSC_RE = re.compile(rb"\x1b\].*?(?:\x07|\x1b\\)", re.DOTALL)
_CSI_RE = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
_ESC_RE = re.compile(rb"\x1b[ -/]*[@-~]")
_PLAIN_ASCII_RUN = re.compile(rb"[ -~]+\r?\n|[ -~]{16,}")
_UTF8_BYTES = tuple(bytes((value,)) for value in range(256))


class IncrementalPlainTextParser:
    """Normalize searchable terminal text across arbitrary PTY boundaries."""

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        saved = state or {}
        self._mode = str(saved.get("mode") or "normal")
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        utf8_buffer = bytes.fromhex(str(saved.get("utf8Buffer") or ""))
        self._decoder.setstate((utf8_buffer, int(saved.get("utf8Flag") or 0)))
        self._pending_cr = bool(saved.get("pendingCr"))
        self._pending_cr_end_seq = int(saved.get("pendingCrEndSeq") or 0)
        self._line = list(str(saved.get("line") or ""))
        self._line_number = max(1, int(saved.get("lineNumber") or 1))
        self._line_start_seq = max(0, int(saved.get("lineStartSeq") or 0))
        next_seq = saved.get("nextSeq")
        self._next_seq = None if next_seq is None else max(0, int(next_seq))

    def state(self) -> dict[str, Any]:
        utf8_buffer, utf8_flag = self._decoder.getstate()
        return {
            "mode": self._mode,
            "utf8Buffer": bytes(utf8_buffer).hex(),
            "utf8Flag": int(utf8_flag),
            "pendingCr": self._pending_cr,
            "pendingCrEndSeq": self._pending_cr_end_seq,
            "line": "".join(self._line),
            "lineNumber": self._line_number,
            "lineStartSeq": self._line_start_seq,
            "nextSeq": self._next_seq,
        }

    def feed(self, data: bytes, *, start_seq: int) -> list[dict[str, Any]]:
        payload = bytes(data or b"")
        absolute_start = max(0, int(start_seq))
        if self._next_seq is None:
            self._next_seq = absolute_start
            self._line_start_seq = absolute_start
        elif self._next_seq != absolute_start:
            raise ValueError("non-contiguous incremental terminal text")
        lines: list[dict[str, Any]] = []
        offset = 0
        # Find substantial printable runs in C. Short/control/non-ASCII spans
        # keep the original byte loop without per-byte fast-path probes.
        for plain in _PLAIN_ASCII_RUN.finditer(payload):
            begin, end = plain.span()
            if begin > offset:
                self._feed_bytes(payload[offset:begin], absolute_start + offset, lines)
            chunk = plain[0]
            if (self._mode == "normal" and not self._pending_cr
                    and not self._decoder.getstate()[0]):
                if chunk[-1] == 0x0A:
                    body = chunk[:-2] if len(chunk) >= 2 and chunk[-2] == 0x0D else chunk[:-1]
                    text = body.decode("ascii")
                    if self._line:
                        text = "".join(self._line) + text
                        self._line.clear()
                    end_seq = absolute_start + end
                    lines.append({
                        "line": self._line_number,
                        "startSeq": self._line_start_seq,
                        "endSeq": end_seq,
                        "text": text,
                        "complete": True,
                    })
                    self._line_number += 1
                    self._line_start_seq = end_seq
                else:
                    self._line.extend(chunk.decode("ascii"))
            else:
                self._feed_bytes(chunk, absolute_start + begin, lines)
            offset = end
        if offset < len(payload):
            self._feed_bytes(payload[offset:], absolute_start + offset, lines)
        self._next_seq = absolute_start + len(payload)
        return lines

    def _feed_bytes(self, payload: bytes, absolute_start: int, lines: list[dict[str, Any]]) -> None:
        for offset, value in enumerate(payload):
            end_seq = absolute_start + offset + 1
            if self._consume_control_byte(value):
                continue
            decoded = self._decoder.decode(_UTF8_BYTES[value], final=False)
            for character in decoded:
                self._consume_character(character, end_seq, lines)

    def current_line(self) -> dict[str, Any]:
        return {
            "line": self._line_number,
            "startSeq": self._line_start_seq,
            "endSeq": int(self._next_seq or self._line_start_seq),
            "text": "".join(self._line),
            "complete": False,
        }

    def _consume_control_byte(self, value: int) -> bool:
        if self._mode == "normal":
            if value == 0x1B:
                self._mode = "escape"
                return True
            return False
        if self._mode == "escape":
            if value == ord("]"):
                self._mode = "osc"
            elif value == ord("["):
                self._mode = "csi"
            elif 0x20 <= value <= 0x2F:
                self._mode = "escape_intermediate"
            elif 0x30 <= value <= 0x7E:
                self._mode = "normal"
            else:
                self._mode = "normal"
                return False
            return True
        if self._mode == "csi":
            if 0x40 <= value <= 0x7E:
                self._mode = "normal"
            return True
        if self._mode == "escape_intermediate":
            if 0x30 <= value <= 0x7E:
                self._mode = "normal"
            return True
        if self._mode == "osc_escape":
            if value == ord("\\"):
                self._mode = "normal"
            elif value != 0x1B:
                self._mode = "osc"
            return True
        if value == 0x07:
            self._mode = "normal"
        elif value == 0x1B:
            self._mode = "osc_escape"
        return True

    def _consume_character(
        self, character: str, end_seq: int, lines: list[dict[str, Any]],
    ) -> None:
        if self._pending_cr:
            pending_end = self._pending_cr_end_seq
            self._pending_cr = False
            if character == "\n":
                self._finish_line(end_seq, lines)
                return
            self._finish_line(pending_end, lines)
        if character == "\r":
            self._pending_cr = True
            self._pending_cr_end_seq = end_seq
        elif character == "\n":
            self._finish_line(end_seq, lines)
        elif character == "\b":
            if self._line:
                self._line.pop()
        elif character == "\t" or ord(character) >= 32:
            self._line.append(character)

    def _finish_line(self, end_seq: int, lines: list[dict[str, Any]]) -> None:
        lines.append({
            "line": self._line_number,
            "startSeq": self._line_start_seq,
            "endSeq": end_seq,
            "text": "".join(self._line),
            "complete": True,
        })
        self._line.clear()
        self._line_number += 1
        self._line_start_seq = end_seq


def plain_terminal_text(data: bytes) -> str:
    """Return searchable text while preserving terminal line boundaries."""
    value = _OSC_RE.sub(b"", bytes(data or b""))
    value = _CSI_RE.sub(b"", value)
    value = _ESC_RE.sub(b"", value)
    text = value.decode("utf-8", errors="replace").replace("\r\n", "\n")
    text = text.replace("\r", "\n")
    characters: list[str] = []
    for character in text:
        if character == "\b":
            if characters and characters[-1] != "\n":
                characters.pop()
            continue
        if character in {"\n", "\t"} or ord(character) >= 32:
            characters.append(character)
    return "".join(characters)


def osc133_commands(
    data: bytes,
    *,
    base_seq: int = 0,
    timestamp_at: Callable[[int], str] | None = None,
) -> list[dict[str, Any]]:
    """Extract command text, output bounds, exit status, and timestamps."""
    payload = bytes(data or b"")
    commands: list[dict[str, Any]] = []
    command_start: int | None = None
    output_start: int | None = None
    command_text = ""

    for event in OscMetadataParser().feed(payload, start_seq=base_seq):
        kind = event["kind"]
        if kind == "command":
            command_start = int(event["endSeq"])
            output_start = None
            command_text = ""
            continue
        if kind == "output" and command_start is not None:
            command_text = plain_terminal_text(
                payload[
                    command_start - base_seq:int(event["startSeq"]) - base_seq
                ]
            ).strip()
            output_start = int(event["endSeq"])
            continue
        if kind != "finished" or output_start is None:
            continue
        absolute_start = output_start
        absolute_end = int(event["startSeq"])
        commands.append({
            "id": f"cmd_{absolute_start}",
            "command": command_text,
            "outputStartSeq": absolute_start,
            "outputEndSeq": absolute_end,
            "exitCode": event.get("exitCode"),
            "startedAt": timestamp_at(absolute_start) if timestamp_at else "",
            "finishedAt": timestamp_at(absolute_end) if timestamp_at else "",
            "running": False,
        })
        command_start = None
        output_start = None
        command_text = ""

    if output_start is not None:
        absolute_start = output_start
        absolute_end = base_seq + len(payload)
        commands.append({
            "id": f"cmd_{absolute_start}",
            "command": command_text,
            "outputStartSeq": absolute_start,
            "outputEndSeq": absolute_end,
            "exitCode": None,
            "startedAt": timestamp_at(absolute_start) if timestamp_at else "",
            "finishedAt": "",
            "running": True,
        })
    return commands


def build_search_chunk_rows(
    terminal_id: str,
    lines: list[dict[str, Any]],
    event_seqs: list[int],
    event_times: list[str],
    *,
    created_at: str,
    segment_size: int,
) -> list[tuple[Any, ...]]:
    """Pack consecutive complete lines within one segment/timestamp into chunk rows."""
    starts = [max(0, int(line["startSeq"])) for line in lines]
    seg_size = max(1, int(segment_size))
    params: list[tuple[Any, ...]] = []
    idx = 0
    total = len(lines)
    while idx < total:
        line = lines[idx]
        line_start = starts[idx]
        pos = bisect_right(event_seqs, line_start) - 1 if event_seqs else -1
        timestamp = event_times[pos] if pos >= 0 else created_at
        complete = bool(line["complete"])
        if not complete or idx == 0:
            text = str(line["text"])
            params.append((
                terminal_id, int(line["line"]), line_start,
                int(line["endSeq"]), text, text.casefold(),
                int(complete), timestamp,
            ))
            idx += 1
            continue
        first_num = int(line["line"])
        bucket = line_start // seg_size
        end_seq = int(line["endSeq"])
        texts = [str(line["text"])]
        idx += 1
        while idx < total and len(texts) < 64:
            nxt = lines[idx]
            if not nxt["complete"] or int(nxt["line"]) != first_num + len(texts):
                break
            nxt_start = starts[idx]
            if nxt_start // seg_size != bucket:
                break
            nxt_pos = bisect_right(event_seqs, nxt_start) - 1 if event_seqs else -1
            if (event_times[nxt_pos] if nxt_pos >= 0 else created_at) != timestamp:
                break
            texts.append(str(nxt["text"]))
            end_seq = int(nxt["endSeq"])
            idx += 1
        joined = "\n".join(texts)
        params.append((
            terminal_id, first_num, line_start, end_seq,
            joined, joined.casefold(), 1, timestamp,
        ))
    return params


__all__ = [
    "IncrementalPlainTextParser", "build_search_chunk_rows",
    "osc133_commands", "plain_terminal_text",
]
