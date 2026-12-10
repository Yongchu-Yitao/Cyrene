"""Worker-owned terminal parser and thread-safe screen snapshots."""
import codecs
import re
from typing import Any
import pyte
from pyte import charsets as pyte_charsets, modes as pyte_modes
from pyte.screens import Margins
from .shell_integration import OscMetadataParser

_DEFAULT_CHARSET = pyte_charsets.LAT1_MAP
_PLAIN_LINES_RE = re.compile(r"[ -~\r\n]+")
_ORIGINAL_STREAM_FEED = pyte.Stream.feed


def _advance_plain_segment(segment: str, x: int, cols: int) -> tuple[int, int]:
    """Return ``(new_x, wraps)`` for printable ASCII + CR under DECAWM."""
    wraps = 0
    if "\r" in segment:
        parts = segment.split("\r")
        first_len = len(parts[0])
        if first_len:
            if x + first_len <= cols:
                x += first_len
            else:
                rem = first_len - (cols - x)
                wraps += 1 + (rem - 1) // cols
                x = ((rem - 1) % cols) + 1
        for part in parts[1:]:
            part_len = len(part)
            if not part_len:
                x = 0
            elif part_len <= cols:
                x = part_len
            else:
                rem = part_len - cols
                wraps += 1 + (rem - 1) // cols
                x = ((rem - 1) % cols) + 1
        return x, wraps
    length = len(segment)
    if not length:
        return x, 0
    if x + length <= cols:
        return x + length, 0
    rem = length - (cols - x)
    return ((rem - 1) % cols) + 1, 1 + (rem - 1) // cols


class _FastTerminalScreen(pyte.Screen):
    """Exact pyte.Screen subclass that avoids per-char NamedTuple/wcwidth churn."""

    def __init__(self, columns: int, lines: int) -> None:
        self._has_non_ascii = False
        self._ascii_tables: dict[Any, tuple[Any, ...]] = {}
        super().__init__(columns, lines)

    def reset(self) -> None:
        self._has_non_ascii = False
        super().reset()

    @property
    def display(self) -> list[str]:
        if self._has_non_ascii:
            return super().display
        cols = self.columns
        buf = self.buffer
        blank = " " * cols
        result: list[str] = []
        for y in range(self.lines):
            line = buf.get(y)
            if not line:
                result.append(blank)
            else:
                result.append("".join(line[x].data for x in range(cols)))
        return result

    def _ascii_table(self, attrs: Any) -> tuple[Any, ...]:
        table = self._ascii_tables.get(attrs)
        if table is None:
            if len(self._ascii_tables) >= 64:
                self._ascii_tables.clear()
            table = tuple(attrs._replace(data=chr(code)) for code in range(128))
            self._ascii_tables[attrs] = table
        return table

    def _draw_ascii_run(self, data: str) -> None:
        table = self._ascii_table(self.cursor.attrs)
        cols = self.columns
        wrap_enabled = pyte_modes.DECAWM in self.mode
        raw = data.encode("ascii")
        pos = 0
        total = len(raw)
        buf = self.buffer
        cursor = self.cursor
        while pos < total:
            if cursor.x == cols:
                if wrap_enabled:
                    self.dirty.add(cursor.y)
                    self.carriage_return()
                    self.linefeed()
                else:
                    cursor.x = cols - 1
            space = cols - cursor.x
            take = total - pos
            if take > space:
                take = space
            line = buf[cursor.y]
            start_x = cursor.x
            if take == 1:
                line[start_x] = table[raw[pos]]
            else:
                line.update(
                    zip(
                        range(start_x, start_x + take),
                        map(table.__getitem__, raw[pos:pos + take]),
                    )
                )
            cursor.x = start_x + take
            pos += take
        self.dirty.add(cursor.y)

    def draw(self, data: str) -> None:
        if (
            data
            and data.isascii()
            and pyte_modes.IRM not in self.mode
            and (self.g1_charset if self.charset else self.g0_charset) is _DEFAULT_CHARSET
            and "\x7f" not in data
            and min(data) >= " "
        ):
            self._draw_ascii_run(data)
            return
        self._has_non_ascii = True
        super().draw(data)


class _FastTerminalStream(pyte.Stream):
    """Exact pyte.Stream subclass with bulk plain-ASCII line fast path."""

    def _can_fast_plain(self, screen: _FastTerminalScreen) -> bool:
        return (
            not screen.charset
            and screen.g0_charset is _DEFAULT_CHARSET
            and pyte_modes.IRM not in screen.mode
            and pyte_modes.DECAWM in screen.mode
            and (
                screen.margins is None
                or screen.margins == Margins(0, screen.lines - 1)
            )
        )

    @staticmethod
    def _apply_plain_lines(screen: _FastTerminalScreen, parts: list[str]) -> None:
        last_index = len(parts) - 1
        for index, part in enumerate(parts):
            if part:
                if "\r" in part:
                    cr_parts = part.split("\r")
                    if cr_parts[0]:
                        screen._draw_ascii_run(cr_parts[0])
                    for sub in cr_parts[1:]:
                        screen.carriage_return()
                        if sub:
                            screen._draw_ascii_run(sub)
                else:
                    screen._draw_ascii_run(part)
            if index < last_index:
                screen.linefeed()

    def _feed_plain_block(self, screen: _FastTerminalScreen, block: str) -> None:
        if "\n" not in block:
            self._apply_plain_lines(screen, [block])
            return
        parts = block.split("\n")
        rows = screen.lines
        if len(parts) > rows * 2:
            cols = screen.columns
            lnm = pyte_modes.LNM in screen.mode
            cut = len(parts) - rows - 1
            x = screen.cursor.x
            advances = screen.cursor.y
            for index in range(cut + 1):
                x, wraps = _advance_plain_segment(parts[index], x, cols)
                advances += wraps + 1
                if lnm:
                    x = 0
            if advances >= rows:
                screen.buffer.clear()
                screen.cursor.y = rows - 1
                screen.cursor.x = x
                screen.dirty.update(range(rows))
                self._apply_plain_lines(screen, parts[cut + 1:])
                return
        self._apply_plain_lines(screen, parts)

    def feed(self, data: str) -> None:
        if pyte.Stream.feed is not _ORIGINAL_STREAM_FEED:
            pyte.Stream.feed(self, data)
            return
        listener = self.listener
        if not isinstance(listener, _FastTerminalScreen):
            super().feed(data)
            return
        send = self._send_to_parser
        draw = listener.draw
        match_text = self._text_pattern.match
        taking_plain_text = self._taking_plain_text
        length = len(data)
        offset = 0
        while offset < length:
            if taking_plain_text:
                if self._can_fast_plain(listener):
                    plain = _PLAIN_LINES_RE.match(data, offset)
                    if plain:
                        start, offset = plain.span()
                        self._feed_plain_block(listener, data[start:offset])
                        continue
                match = match_text(data, offset)
                if match:
                    start, offset = match.span()
                    draw(data[start:offset])
                else:
                    taking_plain_text = False
            else:
                taking_plain_text = send(data[offset:offset + 1])
                offset += 1
        self._taking_plain_text = taking_plain_text


class TerminalScreenProjection:
    def __init__(self, condition):
        self._condition = condition
        self._screens = {}
        self._metadata_parsers = {}
        self._screen_snapshots = {}
        self.screen_bytes_parsed = 0

    def _screen_state(self, terminal_id: str, cols: int, rows: int):
        state = self._screens.get(terminal_id)
        if state is None:
            screen = _FastTerminalScreen(cols, rows)
            state = (
                screen,
                _FastTerminalStream(screen),
                codecs.getincrementaldecoder("utf-8")(errors="replace"),
            )
            self._screens[terminal_id] = state
        return state

    def _feed_worker_screen(self, update: Any) -> None:
        screen, stream, decoder = self._screen_state(
            update.terminal_id, update.cols, update.rows
        )
        stream.feed(decoder.decode(update.data, final=False))
        self.screen_bytes_parsed += len(update.data)
        parser = self._metadata_parsers.setdefault(
            update.terminal_id, OscMetadataParser()
        )
        metadata = parser.feed(update.data, start_seq=update.start_seq)
        if metadata and update.metadata_loop is not None:
            update.metadata_loop.call_soon_threadsafe(
                update.metadata_callback, update.terminal_id, tuple(metadata)
            )
        snapshot = self._screen_body((screen, stream, decoder))
        with self._condition:
            self._screen_snapshots[update.terminal_id] = (
                update.next_seq, snapshot
            )

    @staticmethod
    def _screen_body(state: tuple[Any, Any, Any]) -> dict[str, Any]:
        screen = state[0]
        lines = [str(line).rstrip() for line in screen.display]
        while lines and not lines[-1]:
            lines.pop()
        return {
            "rows": int(screen.lines),
            "cols": int(screen.columns),
            "cursor": {
                "x": int(screen.cursor.x),
                "y": int(screen.cursor.y),
                "visible": not bool(getattr(screen.cursor, "hidden", False)),
            },
            "screenText": "\n".join(lines),
        }

    def cached_screen(
        self, terminal_id: str, minimum_seq: int,
    ) -> dict[str, Any] | None:
        with self._condition:
            entry = self._screen_snapshots.get(terminal_id)
            if entry is None or entry[0] < minimum_seq:
                return None
            return dict(entry[1])

    def read(self, terminal_id, cols, rows, output_start_seq, next_seq, *, read_history):
        state = self._screens.get(terminal_id)
        if state is None:
            state = self._screen_state(terminal_id, cols, rows)
            _oldest, _start, data = read_history(
                terminal_id, output_start_seq, next_seq, output_start_seq
            )
            if data:
                state[1].feed(state[2].decode(data, final=False))
        body = self._screen_body(state)
        with self._condition:
            self._screen_snapshots[terminal_id] = (next_seq, body)
        return body

    def resize(self, item):
        state = self._screens.get(item.terminal_id)
        if state is not None:
            state[0].resize(lines=item.rows, columns=item.cols)
            with self._condition:
                previous = self._screen_snapshots.get(
                    item.terminal_id, (0, {})
                )
                self._screen_snapshots[item.terminal_id] = (
                    previous[0], self._screen_body(state)
                )

    def reset_metadata(self, terminal_id):
        self._metadata_parsers.pop(terminal_id, None)

    def remove(self, terminal_id):
        self._screens.pop(terminal_id, None)
        self._metadata_parsers.pop(terminal_id, None)
        with self._condition:
            self._screen_snapshots.pop(terminal_id, None)
