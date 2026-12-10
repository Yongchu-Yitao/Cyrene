"""Standalone Glob Plugin."""

from __future__ import annotations

import asyncio
import fnmatch
import os
import re
import time
from pathlib import Path, PurePath
from typing import Any

from cyrene.core.plugin import Plugin, PluginContext, PluginInputValidationError

_IGNORED_PARTS = frozenset({".git", ".hg", ".svn", ".venv", "node_modules", "__pycache__"})
_GLOB_META = frozenset("*?[")
_SCAN_SECONDS = 20.0
_MAX_CANDIDATES = 50_000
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
    """Translate a single glob path segment without crossing '/'."""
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
    """Compile normalized glob parts starting with '**' into a POSIX path regex."""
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


def _fallback_scan(workspace: Path, pattern: str, deadline: float) -> list[str]:
    matches: list[str] = []
    for index, candidate in enumerate(workspace.glob(pattern), start=1):
        if index > _MAX_CANDIDATES or (index & 255 == 0 and time.monotonic() >= deadline):
            break
        try:
            relative = candidate.relative_to(workspace)
        except ValueError:
            continue
        if any(part in _IGNORED_PARTS for part in relative.parts):
            continue
        if not _within_workspace(candidate, workspace):
            continue
        matches.append(str(relative))
        if len(matches) >= _MAX_MATCHES:
            break
    return sorted(matches)


def _scan(workspace: Path, pattern: str) -> list[str]:
    deadline = time.monotonic() + _SCAN_SECONDS
    dirs_only = pattern.endswith("/") or (os.sep != "/" and pattern.endswith(os.sep))
    raw_parts = [p for p in PurePath(pattern).parts if p != "."]
    if not raw_parts or any(p == ".." for p in raw_parts):
        return _fallback_scan(workspace, pattern, deadline)
    if any(p in _IGNORED_PARTS for p in raw_parts):
        return []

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
    matches: list[str] = []
    seen_matches: set[str] = set()
    candidates = 0

    def budget_exhausted() -> bool:
        return candidates > _MAX_CANDIDATES or (
            candidates & 255 == 0 and time.monotonic() >= deadline
        )

    def add_match(path: Path, rel_str: str, needs_resolve: bool) -> bool:
        if rel_str in seen_matches:
            return len(matches) >= _MAX_MATCHES
        if needs_resolve and not _within_workspace(path, workspace):
            return False
        seen_matches.add(rel_str)
        matches.append(rel_str)
        return len(matches) >= _MAX_MATCHES

    # Expand fixed / non-recursive prefix segments first.
    roots: list[tuple[Path, str, bool]] = [(workspace, "", False)]
    for seg_idx, segment in enumerate(prefix):
        is_last_overall = star_idx == -1 and seg_idx == len(prefix) - 1
        need_dir = (not is_last_overall) or dirs_only
        next_roots: list[tuple[Path, str, bool]] = []
        if not _has_magic(segment):
            for cur_dir, rel_prefix, through_link in roots:
                candidates += 1
                if budget_exhausted():
                    return sorted(matches)
                target = cur_dir / segment
                try:
                    is_link = target.is_symlink()
                    if need_dir:
                        if not target.is_dir():
                            continue
                    elif not target.exists():
                        continue
                except OSError:
                    continue
                child_link = through_link or is_link
                rel_str = os.path.join(rel_prefix, segment) if rel_prefix else segment
                if is_last_overall:
                    if add_match(target, rel_str, child_link):
                        return sorted(matches)
                else:
                    if child_link and not _within_workspace(target, workspace):
                        continue
                    next_roots.append((target, rel_str, child_link))
        else:
            for cur_dir, rel_prefix, through_link in roots:
                try:
                    with os.scandir(cur_dir) as it:
                        for entry in it:
                            candidates += 1
                            if budget_exhausted():
                                return sorted(matches)
                            name = entry.name
                            if name in _IGNORED_PARTS or not fnmatch.fnmatch(name, segment):
                                continue
                            try:
                                is_link = entry.is_symlink()
                                if need_dir and not entry.is_dir(follow_symlinks=True):
                                    continue
                            except OSError:
                                continue
                            child_link = through_link or is_link
                            rel_str = os.path.join(rel_prefix, name) if rel_prefix else name
                            entry_path = Path(entry.path)
                            if is_last_overall:
                                if add_match(entry_path, rel_str, child_link):
                                    return sorted(matches)
                            else:
                                if child_link and not _within_workspace(entry_path, workspace):
                                    continue
                                next_roots.append((entry_path, rel_str, child_link))
                except OSError:
                    continue
        roots = next_roots
        if not roots:
            return sorted(matches)

    if not suffix:
        return sorted(matches)

    # Pruned recursive walk for suffix starting with '**'.
    match_all = suffix == ["**", "*"]
    match_dirs_only_star = suffix == ["**"]
    tail_pattern = suffix[1] if len(suffix) == 2 and suffix[0] == "**" and suffix[1] != "*" else None
    compiled_suffix = (
        None
        if (match_all or match_dirs_only_star or tail_pattern is not None)
        else _compile_recursive_glob(suffix)
    )

    for start_dir, start_rel, start_link in roots:
        if match_dirs_only_star and start_rel:
            if add_match(start_dir, start_rel, start_link):
                return sorted(matches)
        stack: list[tuple[str, str, str, bool]] = [(str(start_dir), start_rel, "", start_link)]
        while stack:
            cur_path, rel_ws, rel_sub_posix, through_link = stack.pop()
            try:
                with os.scandir(cur_path) as it:
                    for entry in it:
                        candidates += 1
                        if budget_exhausted():
                            return sorted(matches)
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

                        if match_dirs_only_star:
                            try:
                                matched = is_real_dir or (is_link and entry.is_dir(follow_symlinks=True))
                            except OSError:
                                matched = False
                        elif match_all:
                            matched = True
                        elif tail_pattern is not None:
                            matched = fnmatch.fnmatch(name, tail_pattern)
                        else:
                            assert compiled_suffix is not None
                            matched = compiled_suffix.match(child_sub) is not None

                        if not matched:
                            continue
                        if dirs_only:
                            try:
                                if not (is_real_dir or entry.is_dir(follow_symlinks=True)):
                                    continue
                            except OSError:
                                continue
                        if add_match(Path(entry.path), child_ws, child_link):
                            return sorted(matches)
            except OSError:
                continue

    return sorted(matches)


async def glob(arguments: dict[str, Any], context: PluginContext) -> str:
    workspace = _workspace(context)
    pattern = str(arguments["pattern"])
    if Path(pattern).anchor:
        raise PluginInputValidationError(
            f"Glob pattern {pattern!r} must be relative to {workspace}.",
            path="arguments.pattern", reason=f"请使用相对于工作区 {workspace} 的匹配模式，收到 {pattern!r}",
        )
    matches = await asyncio.to_thread(_scan, workspace, pattern)
    return "\n".join(matches) if matches else "No matches."


plugin = Plugin(
    name="Glob",
    description="Find files in the workspace using a glob pattern.",
    input_schema={
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "minLength": 1,
                "description": "Workspace-relative glob pattern, for example **/*.py.",
            }
        },
        "required": ["pattern"],
        "additionalProperties": False,
    },
    handler=glob,
    metadata={"agent_exposure": "direct", "read_only": True},
    allow_parallel=True,
    timeout_seconds=30.0,
)


__all__ = ["plugin"]
