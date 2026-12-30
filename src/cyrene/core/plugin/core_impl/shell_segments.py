"""Lexical shell preprocessing and segment splitting for permission boundaries.

This module performs conservative, quote- and nesting-aware splitting of shell
commands without executing or expanding shell code. Constructs whose execution
structure cannot be verified statically return ``None`` so callers fail closed.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import shlex
from pathlib import Path


_REDIRECTION_OPS = frozenset({">", ">>", "<", "<<", ">&", "<&", "&>", "&>>", "<>"})
_SHELL_INTERPRETERS = frozenset({
    "sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "eval", "source", ".",
})
_CONTROL_PREFIX_KEYWORDS = frozenset({"if", "elif", "then", "else", "do", "while", "until"})
_CONTROL_CLOSER_KEYWORDS = frozenset({"fi", "done", "esac"})
_ENV_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_QUOTED_HEREDOC_RE = re.compile(r"<<-?\s*(?:'([^'\r\n]+)'|\"([^\"\r\n]+)\")")
_FD_REDIR_RE = re.compile(r"^(\d*)(>>?|<<?|>&|<&|&>>?|<>)(.*)$")


@dataclass(frozen=True, slots=True)
class ShellSegment:
    """One top-level simple command segment inside a shell pipeline or list."""

    op_before: str
    tokens: tuple[str, ...]
    redirections: tuple[tuple[str, str], ...]
    raw_text: str
    has_subshell: bool = False
    entered_group: bool = False
    exited_group: bool = False
    is_for_header: bool = False
    for_items: tuple[str, ...] = ()
    env_assignments: tuple[str, ...] = ()
    sudo: bool = False


def normalize_executable(token: str) -> str:
    """Return the normalized lowercase basename of a command token."""
    return Path(str(token or "").lstrip("\\").strip("'\"")).name.lower()


def _line_invokes_shell_for_heredoc(line: str) -> bool:
    before_heredoc = _QUOTED_HEREDOC_RE.split(line, maxsplit=1)[0]
    for piece in re.split(r"&&|\|\||[;|]", line):
        stripped = piece.strip()
        if not stripped:
            continue
        first = stripped.split()[0]
        if _ENV_ASSIGNMENT_RE.match(first):
            continue
        if normalize_executable(first) in _SHELL_INTERPRETERS:
            return True
    return not before_heredoc.strip()


def _consume_heredoc_bodies(
    lines: list[str],
    start: int,
    matches: list[re.Match[str]],
) -> int | None:
    cursor = start
    for match in matches:
        delim = match.group(1) or match.group(2)
        allow_tabs = match.group(0).startswith("<<-")
        while cursor < len(lines):
            candidate = lines[cursor].lstrip("\t") if allow_tabs else lines[cursor]
            cursor += 1
            if candidate == delim:
                break
        else:
            return None
    return cursor


def strip_quoted_heredocs(command: str) -> str:
    """Strip single/double-quoted heredoc bodies fed to non-shell commands."""
    raw = str(command or "")
    if "<<" not in raw or "\r" in raw:
        return raw
    lines = raw.split("\n")
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        matches = list(_QUOTED_HEREDOC_RE.finditer(line))
        if not matches or _line_invokes_shell_for_heredoc(line):
            out.append(line)
            index += 1
            continue
        next_index = _consume_heredoc_bodies(lines, index + 1, matches)
        if next_index is None:
            return raw
        out.append(_QUOTED_HEREDOC_RE.sub("", line).rstrip())
        index = next_index
    return "\n".join(out)


def _has_command_substitution(text: str) -> bool:
    in_single = False
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch == "\\" and not in_single and i + 1 < length:
            i += 2
            continue
        if ch == "'":
            in_single = not in_single
        elif not in_single and (ch == "`" or (ch == "$" and i + 1 < length and text[i + 1] == "(")):
            return True
        i += 1
    return False


class _TopLevelScanner:
    """Quote- and nesting-aware top-level shell segment scanner."""

    def __init__(self, raw: str) -> None:
        self.raw = raw
        self.length = len(raw)
        self.i = 0
        self.chunks: list[tuple[str, str, bool, bool]] = []
        self.op_before = ""
        self.buf: list[str] = []
        self.in_single = False
        self.in_double = False
        self.subshell_frames: list[tuple[bool, bool]] = []
        self.in_backtick = False
        self.group_depth = 0
        self.entered_group = False
        self.just_closed_group = False

    def _flush(self, next_op: str, *, exited: bool = False) -> bool:
        text = "".join(self.buf).strip()
        self.buf = []
        if not text:
            if self.just_closed_group:
                self.op_before = next_op
                self.just_closed_group = False
                return True
            if next_op in {";", "&"} and self.op_before in {"", ";", "&"}:
                return True
            if exited and self.chunks:
                prev_op, prev_text, prev_en, _ = self.chunks[-1]
                self.chunks[-1] = (prev_op, prev_text, prev_en, True)
                self.op_before = next_op
                self.just_closed_group = True
                return True
            return False
        self.chunks.append((self.op_before, text, self.entered_group, exited))
        self.op_before = next_op
        self.entered_group = False
        self.just_closed_group = exited
        return True

    def _step_nested(self, ch: str, nxt: str) -> bool:
        if self.in_single:
            self.buf.append(ch)
            self.in_single = ch != "'"
            self.i += 1
            return True
        if ch == "\\" and self.i + 1 < self.length:
            self.buf.extend((ch, nxt))
            self.i += 2
            return True
        if self.in_backtick:
            self.buf.append(ch)
            self.in_backtick = ch != "`"
            self.i += 1
            return True
        if self.subshell_frames:
            self._step_subshell(ch, nxt)
            return True
        if self.in_double:
            self._step_double_quoted(ch, nxt)
            return True
        return False

    def _step_subshell(self, ch: str, nxt: str) -> None:
        if self.in_double:
            self._step_double_quoted(ch, nxt)
            return
        if ch == "$" and nxt == "(":
            self.buf.append("$(")
            self.subshell_frames.append((True, False))
            self.i += 2
            return
        self.buf.append(ch)
        self.i += 1
        if ch == "'":
            self.in_single = True
            return
        if ch == '"':
            self.in_double = True
            return
        if ch == "`":
            self.in_backtick = True
            return
        if ch == "(":
            self.subshell_frames.append((False, False))
            return
        if ch == ")":
            is_cmd_sub, saved_double = self.subshell_frames.pop()
            if is_cmd_sub:
                self.in_double = saved_double

    def _step_double_quoted(self, ch: str, nxt: str) -> None:
        if ch == "$" and nxt == "(":
            self.buf.append("$(")
            self.subshell_frames.append((True, True))
            self.in_double = False
            self.i += 2
            return
        if ch == "`":
            self.in_backtick = True
        elif ch == '"':
            self.in_double = False
        self.buf.append(ch)
        self.i += 1

    def _step_group_boundary(self, ch: str) -> bool | None:
        if ch == "(" and not "".join(self.buf).strip():
            self.group_depth += 1
            self.entered_group = True
            self.just_closed_group = False
            self.i += 1
            return True
        if ch == ")" and self.group_depth > 0:
            self.group_depth -= 1
            if not self._flush(self.op_before, exited=True):
                return False
            j = self.i + 1
            while j < self.length and self.raw[j] in " \t":
                j += 1
            if j < self.length and self.raw[j] not in ";&|\n)":
                return False
            self.i += 1
            return True
        return None

    def _step_operator(self, ch: str, nxt: str) -> bool | None:
        if (ch in {"<", ">"} and nxt == "(") or (ch == "|" and nxt == "&"):
            return False
        if ch == "&":
            if nxt == "&":
                self.i += 2
                return self._flush("&&")
            if nxt == ">" or (self.buf and self.buf[-1] in {">", "<"}):
                self.buf.append(ch)
                self.i += 1
                return True
            self.i += 1
            return self._flush("&")
        if ch == "|":
            op = "||" if nxt == "|" else "|"
            self.i += len(op)
            return self._flush(op)
        if ch == ";":
            if nxt in {";", "&"}:
                return False
            self.i += 1
            return self._flush(";")
        if ch == "\n":
            self.i += 1
            if "".join(self.buf).strip() or self.just_closed_group:
                return self._flush(";")
            return True
        return None

    def scan(self) -> list[tuple[str, str, bool, bool]] | None:
        while self.i < self.length:
            ch = self.raw[self.i]
            nxt = self.raw[self.i + 1] if self.i + 1 < self.length else ""
            if self._step_nested(ch, nxt):
                continue
            if ch in {"'", '"', "`"}:
                self.in_single = ch == "'"
                self.in_double = ch == '"'
                self.in_backtick = ch == "`"
                self.just_closed_group = False
                self.buf.append(ch)
                self.i += 1
                continue
            if ch == "$" and nxt == "(":
                self.buf.append("$(")
                self.subshell_frames.append((True, False))
                self.just_closed_group = False
                self.i += 2
                continue
            group_res = self._step_group_boundary(ch)
            if group_res is not None:
                if not group_res:
                    return None
                continue
            op_res = self._step_operator(ch, nxt)
            if op_res is not None:
                if not op_res:
                    return None
                continue
            if ch not in " \t":
                self.just_closed_group = False
            self.buf.append(ch)
            self.i += 1
        if self.in_single or self.in_double or self.in_backtick or self.subshell_frames or self.group_depth:
            return None
        tail = "".join(self.buf).strip()
        if tail:
            self.chunks.append((self.op_before, tail, self.entered_group, False))
        elif self.op_before not in {"", ";", "&"} and not self.just_closed_group:
            return None
        return self.chunks or None


def _scan_top_level_chunks(command: str) -> list[tuple[str, str, bool, bool]] | None:
    raw = str(command or "").strip()
    if not raw or "\r" in raw or "\\\n" in raw:
        return None
    return _TopLevelScanner(raw).scan()


def _is_benign_redirection(fd: str, op: str, target: str) -> bool:
    if op == ">&" and fd in {"", "1", "2"} and target in {"1", "2"}:
        return True
    return op in {">", ">>", "&>", "&>>"} and target == "/dev/null"


def _consume_redirection(
    raw_tokens: list[str],
    index: int,
) -> tuple[int, tuple[str, str] | None] | None:
    tok = raw_tokens[index]
    total = len(raw_tokens)
    if tok.isdigit() and index + 1 < total and raw_tokens[index + 1] in _REDIRECTION_OPS:
        op = raw_tokens[index + 1]
        if op in {"<<", "<>"} or index + 2 >= total:
            return None
        target = raw_tokens[index + 2]
        redir = None if _is_benign_redirection(tok, op, target) else (op, target)
        return index + 3, redir
    if tok in _REDIRECTION_OPS:
        if tok in {"<<", "<>"} or index + 1 >= total:
            return None
        target = raw_tokens[index + 1]
        redir = None if _is_benign_redirection("", tok, target) else (tok, target)
        return index + 2, redir
    match = _FD_REDIR_RE.match(tok)
    if match and match.group(2) in _REDIRECTION_OPS:
        fd, op, attached = match.groups()
        if op in {"<<", "<>"}:
            return None
        if attached:
            target, step = attached, 1
        elif index + 1 < total:
            target, step = raw_tokens[index + 1], 2
        else:
            return None
        redir = None if _is_benign_redirection(fd, op, target) else (op, target)
        return index + step, redir
    return -1, None


def _tokenize_chunk(chunk: str) -> tuple[list[str], list[tuple[str, str]]] | None:
    try:
        lexer = shlex.shlex(chunk, posix=True, punctuation_chars="<>")
        lexer.whitespace = " \t"
        lexer.whitespace_split = True
        lexer.commenters = ""
        raw_tokens = list(lexer)
    except ValueError:
        return None
    tokens: list[str] = []
    redirections: list[tuple[str, str]] = []
    index = 0
    while index < len(raw_tokens):
        consumed = _consume_redirection(raw_tokens, index)
        if consumed is None:
            return None
        next_index, redir = consumed
        if next_index >= 0:
            if redir is not None:
                redirections.append(redir)
            index = next_index
            continue
        tokens.append(raw_tokens[index])
        index += 1
    return tokens, redirections


def _unwrap_prefixes(tokens: list[str]) -> tuple[list[str], list[str], bool, bool, list[str]]:
    idx = 0
    while idx < len(tokens) and tokens[idx] in _CONTROL_PREFIX_KEYWORDS:
        idx += 1
    rest = tokens[idx:]
    if not rest:
        return [], [], False, False, []
    if rest[0] == "for" and len(rest) >= 4 and rest[2] == "in":
        return rest, [], False, True, rest[3:]
    env_assigns: list[str] = []
    pos = 0
    while pos < len(rest) and _ENV_ASSIGNMENT_RE.match(rest[pos]):
        env_assigns.append(rest[pos])
        pos += 1
    sudo = False
    while pos < len(rest):
        head = rest[pos]
        if head in {"sudo", "command", "builtin", "nohup", "time", "env"}:
            sudo = sudo or head == "sudo"
            pos += 1
            while pos < len(rest) and (
                rest[pos].startswith("-")
                or (head == "env" and _ENV_ASSIGNMENT_RE.match(rest[pos]))
            ):
                if head == "env" and _ENV_ASSIGNMENT_RE.match(rest[pos]):
                    env_assigns.append(rest[pos])
                pos += 1
            continue
        break
    return rest[pos:], env_assigns, sudo, False, []


def split_shell_segments(command: str) -> list[ShellSegment] | None:
    """Parse *command* into top-level ``ShellSegment`` items or ``None`` if opaque."""
    chunks = _scan_top_level_chunks(command)
    if not chunks:
        return None
    segments: list[ShellSegment] = []
    for op_before, chunk_text, entered_group, exited_group in chunks:
        if _has_command_substitution(chunk_text):
            first_word = chunk_text.split(None, 1)[0] if chunk_text.split() else ""
            segments.append(ShellSegment(
                op_before=op_before,
                tokens=(first_word,) if first_word else (),
                redirections=(),
                raw_text=chunk_text,
                has_subshell=True,
                entered_group=entered_group,
                exited_group=exited_group,
            ))
            continue
        parsed = _tokenize_chunk(chunk_text)
        if parsed is None:
            return None
        raw_tokens, redirections = parsed
        if len(raw_tokens) == 1 and raw_tokens[0] in _CONTROL_CLOSER_KEYWORDS and not redirections:
            continue
        cmd_tokens, env_assigns, sudo, is_for, for_items = _unwrap_prefixes(raw_tokens)
        if not cmd_tokens and not redirections and not env_assigns:
            continue
        segments.append(ShellSegment(
            op_before=op_before,
            tokens=tuple(cmd_tokens),
            redirections=tuple(redirections),
            raw_text=chunk_text,
            entered_group=entered_group,
            exited_group=exited_group,
            is_for_header=is_for,
            for_items=tuple(for_items),
            env_assignments=tuple(env_assigns),
            sudo=sudo,
        ))
    return segments or None


__all__ = [
    "ShellSegment",
    "normalize_executable",
    "split_shell_segments",
    "strip_quoted_heredocs",
]
