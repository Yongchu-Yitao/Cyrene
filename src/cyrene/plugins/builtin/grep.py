"""Standalone Grep Plugin."""

from __future__ import annotations

import asyncio
import fnmatch
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path, PurePath
from typing import Any

from cyrene.core.plugin import Plugin, PluginContext, PluginInputValidationError
from cyrene.plugins.native_runtime import resolve_workspace_path

_IGNORED_PARTS = frozenset({".git", ".hg", ".svn", ".venv", "node_modules", "__pycache__"})
_GLOB_META = frozenset("*?[")
_SCAN_SECONDS = 20.0
_MAX_CANDIDATES = 50_000
_MAX_FILE_BYTES = 4 * 1024 * 1024
_MAX_MATCHES = 200


def _workspace(context: PluginContext) -> Path:
    if context.workspace is None:
        raise ValueError("a workspace is required")
    workspace = Path(context.workspace).expanduser().resolve()
    if not workspace.is_dir():
        raise ValueError(f"workspace is not a directory: {workspace}")
    return workspace


def _has_magic(segment: str) -> bool:
    return any(ch in _GLOB_META for ch in segment)


def _segment_to_regex(segment: str) -> str:
    out: list[str] = []
    i, n = 0, len(segment)
    while i < n:
        ch = segment[i]
        i += 1
        if ch == "*":
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        elif ch == "[":
            j = i
            if j < n and segment[j] in ("!", "^"):
                j += 1
            if j < n and segment[j] == "]":
                j += 1
            while j < n and segment[j] != "]":
                j += 1
            if j >= n:
                out.append(r"\[")
            else:
                stuff = segment[i:j].replace("\\", r"\\")
                if stuff.startswith("!"):
                    stuff = "^" + stuff[1:]
                elif stuff.startswith("^"):
                    stuff = "\\" + stuff
                out.append(f"(?!/)([{stuff}])")
                i = j + 1
        else:
            out.append(re.escape(ch))
    return "".join(out)


def _compile_recursive_glob(parts: list[str]) -> re.Pattern[str]:
    regex_parts: list[str] = ["^"]
    last = len(parts) - 1
    for idx, part in enumerate(parts):
        if part == "**":
            if idx == last:
                regex_parts.append(".*")
            else:
                regex_parts.append("(?:[^/]+/)*")
        else:
            regex_parts.append(_segment_to_regex(part))
            if idx < last and parts[idx + 1] != "**":
                regex_parts.append("/")
            elif idx < last:
                regex_parts.append("(?:/|$)")
    regex_parts.append("$")
    flags = re.IGNORECASE if os.name == "nt" else 0
    return re.compile("".join(regex_parts), flags)


def _within_workspace(path: Path, workspace: Path) -> bool:
    try:
        path.resolve().relative_to(workspace)
        return True
    except (OSError, ValueError):
        return False


def _iter_pruned_files(
    workspace: Path,
    search_root: Path,
    file_pattern: str,
    deadline: float,
) -> Iterator[tuple[Path, str]]:
    """Yield (file_path, relative_to_workspace) while pruning ignored dirs upfront."""
    if not search_root.is_dir():
        return
    try:
        base_rel = search_root.relative_to(workspace)
    except ValueError:
        return
    if any(part in _IGNORED_PARTS for part in base_rel.parts):
        return
    base_rel_str = "" if base_rel == Path(".") else str(base_rel)

    dirs_only = file_pattern.endswith("/") or (os.sep != "/" and file_pattern.endswith(os.sep))
    if dirs_only:
        return

    raw_parts = [p for p in PurePath(file_pattern).parts if p != "."]
    if not raw_parts or any(p == ".." for p in raw_parts):
        for index, candidate in enumerate(search_root.glob(file_pattern), start=1):
            if index > _MAX_CANDIDATES or (index & 255 == 0 and time.monotonic() >= deadline):
                return
            try:
                relative = candidate.relative_to(workspace)
                if any(part in _IGNORED_PARTS for part in relative.parts):
                    continue
                if not _within_workspace(candidate, workspace):
                    continue
                if not candidate.is_file() or candidate.stat().st_size > _MAX_FILE_BYTES:
                    continue
            except (OSError, ValueError):
                continue
            yield candidate, str(relative)
        return
    if any(p in _IGNORED_PARTS for p in raw_parts):
        return

    parts: list[str] = []
    for part in raw_parts:
        if part == "**" and parts and parts[-1] == "**":
            continue
        parts.append(part)

    try:
        star_idx = parts.index("**")
    except ValueError:
        star_idx = -1

    prefix = parts if star_idx == -1 else parts[:star_idx]
    suffix = [] if star_idx == -1 else parts[star_idx:]
    candidates = 0

    def budget_exhausted() -> bool:
        return candidates > _MAX_CANDIDATES or (
            candidates & 255 == 0 and time.monotonic() >= deadline
        )

    roots: list[tuple[Path, str, bool]] = [(search_root, base_rel_str, False)]
    for seg_idx, segment in enumerate(prefix):
        is_last_overall = star_idx == -1 and seg_idx == len(prefix) - 1
        next_roots: list[tuple[Path, str, bool]] = []
        if not _has_magic(segment):
            for cur_dir, rel_prefix, through_link in roots:
                candidates += 1
                if budget_exhausted():
                    return
                target = cur_dir / segment
                try:
                    is_link = target.is_symlink()
                    child_link = through_link or is_link
                    if is_last_overall:
                        if not target.is_file():
                            continue
                        if child_link and not _within_workspace(target, workspace):
                            continue
                        if target.stat().st_size > _MAX_FILE_BYTES:
                            continue
                        rel_str = os.path.join(rel_prefix, segment) if rel_prefix else segment
                        yield target, rel_str
                    else:
                        if not target.is_dir():
                            continue
                        if child_link and not _within_workspace(target, workspace):
                            continue
                        rel_str = os.path.join(rel_prefix, segment) if rel_prefix else segment
                        next_roots.append((target, rel_str, child_link))
                except OSError:
                    continue
        else:
            for cur_dir, rel_prefix, through_link in roots:
                try:
                    with os.scandir(cur_dir) as it:
                        for entry in it:
                            candidates += 1
                            if budget_exhausted():
                                return
                            name = entry.name
                            if name in _IGNORED_PARTS or not fnmatch.fnmatch(name, segment):
                                continue
                            try:
                                is_link = entry.is_symlink()
                                child_link = through_link or is_link
                                rel_str = os.path.join(rel_prefix, name) if rel_prefix else name
                                entry_path = Path(entry.path)
                                if is_last_overall:
                                    if not entry.is_file(follow_symlinks=True):
                                        continue
                                    if child_link and not _within_workspace(entry_path, workspace):
                                        continue
                                    if entry.stat(follow_symlinks=True).st_size > _MAX_FILE_BYTES:
                                        continue
                                    yield entry_path, rel_str
                                else:
                                    if not entry.is_dir(follow_symlinks=True):
                                        continue
                                    if child_link and not _within_workspace(entry_path, workspace):
                                        continue
                                    next_roots.append((entry_path, rel_str, child_link))
                            except OSError:
                                continue
                except OSError:
                    continue
        roots = next_roots
        if not roots:
            return

    if not suffix or suffix == ["**"]:
        return

    match_all = suffix == ["**", "*"]
    tail_pattern = suffix[1] if len(suffix) == 2 and suffix[0] == "**" and suffix[1] != "*" else None
    compiled_suffix = (
        None
        if (match_all or tail_pattern is not None)
        else _compile_recursive_glob(suffix)
    )

    for start_dir, start_rel, start_link in roots:
        stack: list[tuple[str, str, str, bool]] = [(str(start_dir), start_rel, "", start_link)]
        while stack:
            cur_path, rel_ws, rel_sub_posix, through_link = stack.pop()
            try:
                with os.scandir(cur_path) as it:
                    for entry in it:
                        candidates += 1
                        if budget_exhausted():
                            return
                        name = entry.name
                        if name in _IGNORED_PARTS:
                            continue
                        try:
                            is_link = entry.is_symlink()
                            is_real_dir = (not is_link) and entry.is_dir(follow_symlinks=False)
                        except OSError:
                            continue
                        child_ws = os.path.join(rel_ws, name) if rel_ws else name
                        child_sub = f"{rel_sub_posix}/{name}" if rel_sub_posix else name
                        child_link = through_link or is_link

                        if is_real_dir:
                            stack.append((entry.path, child_ws, child_sub, child_link))
                            continue

                        if match_all:
                            matched = True
                        elif tail_pattern is not None:
                            matched = fnmatch.fnmatch(name, tail_pattern)
                        else:
                            assert compiled_suffix is not None
                            matched = compiled_suffix.match(child_sub) is not None
                        if not matched:
                            continue

                        try:
                            if not entry.is_file(follow_symlinks=True):
                                continue
                            entry_path = Path(entry.path)
                            if child_link and not _within_workspace(entry_path, workspace):
                                continue
                            if entry.stat(follow_symlinks=True).st_size > _MAX_FILE_BYTES:
                                continue
                        except OSError:
                            continue
                        yield entry_path, child_ws
            except OSError:
                continue


def _scan(
    workspace: Path,
    search_root: Path,
    file_pattern: str,
    content_pattern: re.Pattern[str],
) -> list[str]:
    matches: list[str] = []
    deadline = time.monotonic() + _SCAN_SECONDS
    pat_text = content_pattern.pattern
    can_prefilter_direct = not any(tok in pat_text for tok in ("^", "$", r"\A", r"\Z", r"\z"))
    multiline_prefilter: re.Pattern[str] | None = None
    if not can_prefilter_direct and not any(tok in pat_text for tok in (r"\A", r"\Z", r"\z")):
        multiline_prefilter = re.compile(pat_text, content_pattern.flags | re.MULTILINE)

    for candidate, relative in _iter_pruned_files(workspace, search_root, file_pattern, deadline):
        try:
            content = candidate.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if can_prefilter_direct:
            if content_pattern.search(content) is None:
                continue
        elif multiline_prefilter is not None and ("\r" not in content or "$" not in pat_text):
            if multiline_prefilter.search(content) is None:
                continue
        for line_number, line in enumerate(content.splitlines(), start=1):
            if content_pattern.search(line):
                matches.append(f"{relative}:{line_number}:{line}")
                if len(matches) >= _MAX_MATCHES:
                    return matches
    return matches


async def grep(arguments: dict[str, Any], context: PluginContext) -> str:
    workspace = _workspace(context)
    search_root = resolve_workspace_path(str(arguments.get("path") or "."), context)
    try:
        content_pattern = re.compile(str(arguments["pattern"]))
    except re.error as exc:
        raise PluginInputValidationError(
            f"Invalid regular expression: {exc}", path="arguments.pattern",
            reason=f"正则表达式无效（{exc}）",
        ) from exc
    file_pattern = str(arguments.get("glob") or "**/*")
    matches = await asyncio.to_thread(
        _scan,
        workspace,
        search_root,
        file_pattern,
        content_pattern,
    )
    return "\n".join(matches) if matches else "No matches."


plugin = Plugin(
    name="Grep",
    description="Search file contents by regex pattern inside the workspace.",
    input_schema={
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "Python regular expression to search for.",
            },
            "path": {
                "type": "string",
                "description": "Workspace-relative directory or file root. Defaults to the workspace.",
            },
            "glob": {
                "type": "string",
                "minLength": 1,
                "description": "Glob used to select files below path. Defaults to **/*.",
            },
        },
        "required": ["pattern"],
        "additionalProperties": False,
    },
    handler=grep,
    metadata={
        "agent_exposure": "direct",
        "read_only": True,
        "resource_effects": ({
            "argument_path": ("path",),
            "kind": "directory",
            "access": "scan",
            "phase": "both",
        },),
    },
    allow_parallel=True,
    timeout_seconds=30.0,
)


__all__ = ["plugin"]
