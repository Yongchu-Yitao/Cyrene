"""Deterministic permission boundaries owned by fixed filesystem Plugins.

Ordinary workspace operations (including bounded ``.cyrene/scratch`` cleanup)
return ``None``; only an actual scope elevation or risky/irreversible operation
returns a permission request for review or user confirmation.
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any

from ..plugin import PluginContext
from .shell_segments import (
    ShellSegment,
    normalize_executable,
    split_shell_segments,
    strip_quoted_heredocs,
)
from .shell_targets import (
    expand_safe_home,
    expand_simple_braces,
    extract_delete_targets,
    extract_overwrite_args,
    extract_truncate_targets,
    inspect_segment_reads,
    is_broad_read_root,
    is_empty_cyrene_rmdir_target,
    is_sensitive_read_path,
    resolve_scratch_target,
    resolve_temp_mutation_target,
    resolve_workspace_mutation_target,
    substitute_literal_vars,
    tokens_have_disallowed_chars,
    within_root,
)

_RE_AND_SPLIT = re.compile(r"\s*&&\s*")
_RE_RM_CMD = re.compile(r"(?:^|[;&|\n]\s*)(?:sudo\s+)?(?:\\|/[\w./-]+/)?(?:rm|rmdir|unlink)\b")
_RE_RM_IFS = re.compile(r"(?:^|\s)(?:rm|rmdir|unlink)(?:\$IFS|\$\{IFS\})")
_RE_GIT_RESET_HARD = re.compile(r"\bgit\s+reset\b[^\n;&|]*\s--hard\b")
_RE_GIT_CLEAN_FORCE = re.compile(r"\bgit\s+clean\b[^\n;&|]*\s-[^\s;&|]*f")
_RE_MKFS_SHRED = re.compile(r"(?:^|[;&|\n]\s*)(?:sudo\s+)?(?:mkfs(?:\.[\w-]+)?|shred)\b")
_RE_DD_CMD = re.compile(r"(?:^|[;&|\n]\s*)(?:sudo\s+)?dd\b")
_RE_TRUNCATE_CMD = re.compile(r"(?:^|[;&|\n]\s*)(?:sudo\s+)?truncate\b")
_RE_FORCE_OVERWRITE = re.compile(r"(?:^|[;&|\n]\s*)(?:sudo\s+)?(?:mv|cp|install)\b[^\n;&|]*(?:\s-f\b|\s--force\b)")
_RE_WRITE_IFS = re.compile(r"\b(?:rm|mv|cp|dd|tee)(?:\$IFS|\$\{IFS\})")
_RE_FILE_EXT = re.compile(r"\.[A-Za-z0-9]{1,8}$")
_RE_REDIRECT_TARGET = re.compile(r"(?:^|\s)(\d*)>>?\s*([^\s;&|]+)")
_RE_AMP_REDIRECT_TARGET = re.compile(r"(?:^|\s)&\s*>\s*([^\s;&|]+)")
_RE_SHELL_SEGMENT_SPLIT = re.compile(r"\s*(?:&&|\|\||[;|])\s*")

_WRITE_COMMANDS = frozenset({
    "rm", "mv", "cp", "mkdir", "touch", "tee", "truncate", "install",
    "rmdir", "unlink", "dd", "ln",
})
_WRITE_GUARD_FIRST_COMMANDS = _WRITE_COMMANDS | frozenset({"sed"})
_NON_DESTRUCTIVE_WRITE_COMMANDS = frozenset({
    "mv", "cp", "mkdir", "touch", "tee", "install", "ln", "sed",
})
_DIRECTORY_COMMANDS = frozenset({"cd", "pushd"})
_SHELL_SEPARATORS = frozenset({"&&", "||", "|", ";"})
_XARGS_DESTRUCTIVE_COMMANDS = frozenset({
    "rm", "rmdir", "unlink", "shred", "dd", "truncate", "mv", "cp", "install",
    "sh", "bash", "zsh", "dash",
})
_FIND_EXEC_FLAGS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_SHELL_WRAPPER_COMMANDS = frozenset({"sh", "bash", "zsh", "dash"})
_OPAQUE_READ_COMMANDS = frozenset({
    "cat", "du", "file", "find", "grep", "head", "less", "ls", "more",
    "rg", "sed", "stat", "tail", "wc",
})

_COMMAND_PREVIEW_LIMIT = 800
_RANK_READ = 10
_RANK_WRITE = 20
_RANK_SUBSHELL = 30
_RANK_WORKSPACE_DESTRUCTIVE = 40
_RANK_TEMP_DESTRUCTIVE = 45
_RANK_BROAD_READ = 50
_RANK_SENSITIVE_READ = 55
_RANK_UNBOUNDED_DESTRUCTIVE = 60


def resolved_path(raw_path: Any, context: PluginContext) -> Path:
    value = str(raw_path or "").strip()
    if not value:
        raise ValueError("path cannot be empty")
    candidate = Path(value).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    if context.workspace is None:
        raise ValueError("a workspace is required for relative paths")
    return (Path(context.workspace).expanduser().resolve() / candidate).resolve()


def _workspace_session_scope(
    operation: str,
    context: PluginContext,
    *,
    tier: str = "",
) -> dict[str, str]:
    workspace = (
        str(Path(context.workspace).expanduser().resolve())
        if context.workspace is not None
        else str(Path.cwd().resolve())
    )
    scope = {"operation": operation, "workspace": workspace}
    if tier:
        scope["tier"] = tier
    return scope


def path_boundary(
    raw_path: Any,
    context: PluginContext,
    *,
    kind: str,
    operation: str,
) -> dict[str, Any] | None:
    path = resolved_path(raw_path, context)
    workspace = (
        Path(context.workspace).expanduser().resolve()
        if context.workspace is not None
        else None
    )
    if workspace is not None and within_root(path, workspace):
        return None
    return {
        "kind": kind,
        "operation": operation,
        "path_hint": str(path),
        "reason": f"目标路径位于当前 workspace 之外：{path}",
        "scope_hint": "workspace 之外的 ",
        "requires_human": False,
        "session_scope": _workspace_session_scope(kind, context),
    }


def _first_command(raw: str) -> str:
    try:
        first = shlex.split(str(raw or ""), posix=True)[0]
    except (IndexError, ValueError):
        first = str(raw or "").strip().split(" ", 1)[0]
    return normalize_executable(first)


def _command_preview(command: str, trigger: str = "") -> str:
    raw = str(command or "").strip()
    if len(raw) <= _COMMAND_PREVIEW_LIMIT:
        return raw
    trig = str(trigger or "").strip()
    if trig and trig != raw:
        return trig[:_COMMAND_PREVIEW_LIMIT]
    return raw[:_COMMAND_PREVIEW_LIMIT] + "…"


def _format_reason(cause: str, command: str, trigger: str = "") -> str:
    raw = str(command or "").strip()
    trig = str(trigger or "").strip()
    parts: list[str] = []
    if cause:
        parts.append(cause)
    if trig and trig != raw and len(raw) > 240:
        parts.append(f"触发片段：{trig[:240]}")
    preview = _command_preview(raw, trig)
    if parts:
        return "\n".join(parts) + f"\n命令：{preview}"
    return f"命令：{preview}"


def _temp_roots() -> tuple[Path, ...]:
    """Return OS temporary roots safe for bounded temp_bounded review (excluding app caches/updates)."""
    roots: list[Path] = []
    for raw in ("/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp"):
        candidate = Path(raw)
        if candidate.exists():
            resolved = candidate.resolve()
            if resolved not in roots:
                roots.append(resolved)
    return tuple(roots)


def _is_safe_review_directory_refresh(command: str, context: PluginContext) -> bool:
    segments = _RE_AND_SPLIT.split(str(command or ""), maxsplit=2)
    if len(segments) < 2:
        return False
    try:
        delete_tokens = shlex.split(segments[0], posix=True)
        clone_tokens = shlex.split(segments[1], posix=True)
    except ValueError:
        return False
    if len(delete_tokens) != 3 or delete_tokens[:2] != ["rm", "-rf"]:
        return False
    if len(clone_tokens) < 4 or clone_tokens[:2] != ["git", "clone"]:
        return False
    target_text = delete_tokens[2]
    if clone_tokens[-1] != target_text:
        return False
    if not any(token.startswith("https://") for token in clone_tokens[2:-1]):
        return False
    if not target_text or any(token in target_text for token in ("*", "?", "[", "]", "$", "`")):
        return False
    workspace = (
        Path(context.workspace).expanduser().resolve()
        if context.workspace is not None
        else None
    )
    if workspace is None:
        return False
    target = Path(target_text)
    target = target if target.is_absolute() else workspace / target
    try:
        resolved = target.resolve(strict=False)
    except OSError:
        return False
    allowed_roots = [(workspace / ".cyrene" / "scratch").resolve()]
    try:
        from cyrene.platform.paths import TEMP_DIR

        allowed_roots.append((TEMP_DIR / "reviews").resolve())
    except Exception:
        pass
    return (
        any(root in resolved.parents for root in allowed_roots)
        and resolved.name.casefold().endswith(("-review", "_review"))
        and not target.is_symlink()
    )


def _destructive_regex_match(command: str) -> dict[str, str] | None:
    raw = str(command or "").strip()
    lowered = raw.lower()
    first = _first_command(raw)
    if first in {"rm", "rmdir", "unlink"} or _RE_RM_CMD.search(lowered) or _RE_RM_IFS.search(raw):
        return {"operation": "文件删除操作", "kind": "file_delete"}
    if _RE_GIT_RESET_HARD.search(lowered):
        return {"operation": "Git 硬重置", "kind": "git_reset_hard"}
    if _RE_GIT_CLEAN_FORCE.search(lowered):
        return {"operation": "Git 清理未跟踪文件", "kind": "git_clean_force"}
    if first in {"mkfs", "shred"} or _RE_MKFS_SHRED.search(lowered):
        return {"operation": "磁盘/文件破坏性操作", "kind": "destructive_system_command"}
    if first == "dd" or _RE_DD_CMD.search(lowered):
        return {"operation": "低级别写入操作", "kind": "dd_write"}
    if first == "truncate" or _RE_TRUNCATE_CMD.search(lowered):
        return {"operation": "截断文件操作", "kind": "file_truncate"}
    if _RE_FORCE_OVERWRITE.search(lowered):
        return {"operation": "覆盖文件操作", "kind": "file_overwrite"}
    return None


def _has_force_flag(tokens: tuple[str, ...]) -> bool:
    for tok in tokens[1:]:
        if tok == "--":
            break
        if tok == "--force" or (tok.startswith("-") and not tok.startswith("--") and "f" in tok[1:]):
            return True
    return False


def _is_git_destructive(tokens: tuple[str, ...]) -> tuple[str, str] | None:
    if len(tokens) < 3:
        return None
    sub, rest = tokens[1], tokens[2:]
    if sub == "reset" and "--hard" in rest:
        return "git_reset_hard", "Git 硬重置"
    if sub == "clean" and any(
        tok == "--force" or (tok.startswith("-") and not tok.startswith("--") and "f" in tok[1:])
        for tok in rest
    ):
        return "git_clean_force", "Git 清理未跟踪文件"
    return None


def _is_xargs_destructive(tokens: tuple[str, ...]) -> bool:
    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        idx += 1
        if tok == "--":
            break
        if tok.startswith("-"):
            if tok in {"-I", "-J", "-L", "-n", "-P", "-s", "-d", "-E", "-R"}:
                idx += 1
            continue
        return normalize_executable(tok) in _XARGS_DESTRUCTIVE_COMMANDS
    return idx < len(tokens) and normalize_executable(tokens[idx]) in _XARGS_DESTRUCTIVE_COMMANDS


def _is_find_destructive(tokens: tuple[str, ...]) -> bool:
    for idx, tok in enumerate(tokens[1:], start=1):
        if tok == "-delete":
            return True
        if tok in _FIND_EXEC_FLAGS and idx + 1 < len(tokens):
            if normalize_executable(tokens[idx + 1]) in _XARGS_DESTRUCTIVE_COMMANDS:
                return True
    return False


def _is_shell_dash_c_destructive(tokens: tuple[str, ...]) -> dict[str, str] | None:
    for idx, tok in enumerate(tokens[1:], start=1):
        if tok in {"-c", "-lc", "-cl"} and idx + 1 < len(tokens):
            return _destructive_regex_match(tokens[idx + 1])
    return None


def _make_destructive_request(
    *,
    kind_op: str,
    operation: str,
    cause: str,
    command: str,
    trigger: str,
    context: PluginContext,
    requires_human: bool,
    single_use: bool,
    tier: str,
    paths: list[str] | None = None,
) -> dict[str, Any]:
    request: dict[str, Any] = {
        "kind": "destructive_confirmation",
        "operation": operation,
        "reason": _format_reason(cause, command, trigger),
        "requires_human": requires_human,
        "single_use": single_use,
        "session_scope": _workspace_session_scope(kind_op, context, tier=tier),
    }
    if paths:
        request["paths"] = paths
    return request


def _classify_bounded_mutation_targets(
    raw_targets: list[str],
    possible_cwds: tuple[Path, ...],
    workspace: Path,
    temp_roots: tuple[Path, ...],
    *,
    allow_temp_glob: bool,
    exe: str = "",
) -> tuple[list[str], list[str], list[str]]:
    ws_paths: list[str] = []
    temp_paths: list[str] = []
    unbounded: list[str] = []
    for token in raw_targets:
        if exe and all(
            resolve_scratch_target(token, root, workspace) is not None
            or (exe == "rmdir" and is_empty_cyrene_rmdir_target(token, root, workspace))
            for root in possible_cwds
        ):
            continue
        ws_resolved = [resolve_workspace_mutation_target(token, root, workspace) for root in possible_cwds]
        if all(item is not None for item in ws_resolved):
            ws_paths.extend(p for p in ws_resolved if p is not None and p not in ws_paths)
            continue
        tmp_resolved = [
            resolve_temp_mutation_target(token, root, temp_roots, allow_prefixed_glob=allow_temp_glob)
            for root in possible_cwds
        ]
        if all(item is not None for item in tmp_resolved):
            temp_paths.extend(p for p in tmp_resolved if p is not None and p not in temp_paths)
            continue
        unbounded.append(token)
    return ws_paths, temp_paths, unbounded


def _resolve_command_tokens(
    tokens: tuple[str, ...],
    literal_vars: dict[str, str],
    *,
    allow_glob: bool,
    allow_braces: bool = False,
) -> list[str] | None:
    """Substitute known literal vars & safe home prefixes; fail closed on unknown syntax."""
    resolved: list[str] = []
    for tok in tokens:
        sub = substitute_literal_vars(tok, literal_vars)
        if sub is None:
            return None
        if sub.startswith("~"):
            home_sub = expand_safe_home(sub)
            if home_sub is None:
                return None
            sub = home_sub
        if allow_braces and ("{" in sub or "}" in sub):
            expanded = expand_simple_braces(sub)
            if expanded is None:
                return None
            if tokens_have_disallowed_chars(expanded, allow_glob=allow_glob):
                return None
            resolved.extend(expanded)
            continue
        if tokens_have_disallowed_chars((sub,), allow_glob=allow_glob):
            return None
        resolved.append(sub)
    return resolved


def _update_literal_vars(
    seg: ShellSegment,
    literal_vars: dict[str, str],
    *,
    in_group: bool,
) -> None:
    if not seg.env_assignments:
        return
    unconditional = not in_group and seg.op_before in {"", "&&", ";"} and not seg.tokens
    for item in seg.env_assignments:
        name, sep, value = item.partition("=")
        if not sep or not name:
            continue
        resolved = substitute_literal_vars(value, literal_vars) if unconditional and value else None
        if resolved and resolved.startswith("~"):
            resolved = expand_safe_home(resolved)
        if (
            resolved
            and ".." not in Path(resolved).parts
            and not tokens_have_disallowed_chars((resolved,), allow_glob=False)
        ):
            literal_vars[name] = resolved
        else:
            literal_vars.pop(name, None)


def _classify_delete_segment(
    seg: ShellSegment,
    possible_cwds: tuple[Path, ...],
    cwd_unknown: bool,
    workspace: Path | None,
    temp_roots: tuple[Path, ...],
    literal_vars: dict[str, str],
    command: str,
    context: PluginContext,
) -> tuple[int, dict[str, Any]] | None:
    exe = normalize_executable(seg.tokens[0])
    if seg.sudo or seg.op_before == "|" or cwd_unknown or workspace is None:
        return _RANK_UNBOUNDED_DESTRUCTIVE, _make_destructive_request(
            kind_op="file_delete", operation="文件删除操作",
            cause="删除操作包含 sudo、管道输入或无法静态确定当前目录",
            command=command, trigger=seg.raw_text, context=context,
            requires_human=True, single_use=True, tier="unbounded",
        )
    resolved_tokens = _resolve_command_tokens(
        seg.tokens, literal_vars, allow_glob=True, allow_braces=True,
    )
    if resolved_tokens is None:
        return _RANK_UNBOUNDED_DESTRUCTIVE, _make_destructive_request(
            kind_op="file_delete", operation="文件删除操作",
            cause="删除参数包含无法静态验证的特殊字符或变量展开",
            command=command, trigger=seg.raw_text, context=context,
            requires_human=True, single_use=True, tier="unbounded",
        )
    raw_targets = extract_delete_targets(tuple(resolved_tokens))
    if not raw_targets:
        return _RANK_UNBOUNDED_DESTRUCTIVE, _make_destructive_request(
            kind_op="file_delete", operation="文件删除操作",
            cause="无法静态解析删除命令参数",
            command=command, trigger=seg.raw_text, context=context,
            requires_human=True, single_use=True, tier="unbounded",
        )
    ws_paths, temp_paths, unbounded = _classify_bounded_mutation_targets(
        raw_targets, possible_cwds, workspace, temp_roots, allow_temp_glob=True, exe=exe,
    )
    if unbounded:
        return _RANK_UNBOUNDED_DESTRUCTIVE, _make_destructive_request(
            kind_op="file_delete", operation="文件删除操作",
            cause=f"包含工作区外、受保护目录或通配范围不可控的删除目标：{', '.join(unbounded[:5])}",
            command=command, trigger=seg.raw_text, context=context,
            requires_human=True, single_use=True, tier="unbounded",
        )
    if temp_paths:
        return _RANK_TEMP_DESTRUCTIVE, _make_destructive_request(
            kind_op="file_delete", operation="文件删除操作",
            cause=f"删除临时目录文件：{', '.join(temp_paths[:5])}",
            command=command, trigger=seg.raw_text, context=context,
            requires_human=False, single_use=True, tier="temp_bounded",
            paths=ws_paths + temp_paths,
        )
    if ws_paths:
        return _RANK_WORKSPACE_DESTRUCTIVE, _make_destructive_request(
            kind_op="file_delete", operation="文件删除操作",
            cause=f"删除工作区内文件：{', '.join(ws_paths[:5])}",
            command=command, trigger=seg.raw_text, context=context,
            requires_human=False, single_use=False, tier="workspace_bounded",
            paths=ws_paths,
        )
    return None


def _extract_mutation_targets_for_overwrite(
    exe: str,
    tokens: tuple[str, ...],
) -> tuple[list[str], list[str]] | None:
    if exe == "truncate":
        targets = extract_truncate_targets(tokens)
        return (targets, []) if targets else None
    parsed = extract_overwrite_args(tokens)
    if parsed is None:
        return None
    sources, dests = parsed
    mutated = (sources + dests) if exe == "mv" else dests
    read_sources = [] if exe == "mv" else sources
    return mutated, read_sources


def _record_outside_read_sources(
    read_sources: list[str],
    possible_cwds: tuple[Path, ...],
    workspace: Path,
    outside_reads: list[str],
) -> None:
    for src in read_sources:
        expanded = expand_safe_home(src)
        if not expanded:
            continue
        for root in possible_cwds:
            resolved = (Path(expanded) if Path(expanded).is_absolute() else root / expanded).resolve()
            if not within_root(resolved, workspace) and str(resolved) not in outside_reads:
                outside_reads.append(str(resolved))


def _classify_overwrite_or_truncate(
    seg: ShellSegment,
    possible_cwds: tuple[Path, ...],
    cwd_unknown: bool,
    workspace: Path | None,
    temp_roots: tuple[Path, ...],
    literal_vars: dict[str, str],
    command: str,
    context: PluginContext,
    outside_reads: list[str],
) -> tuple[int, dict[str, Any]]:
    exe = normalize_executable(seg.tokens[0])
    kind_op = "file_truncate" if exe == "truncate" else "file_overwrite"
    operation = "截断文件操作" if exe == "truncate" else "覆盖文件操作"
    resolved_tokens = (
        None
        if (seg.sudo or cwd_unknown or workspace is None)
        else _resolve_command_tokens(seg.tokens, literal_vars, allow_glob=False)
    )
    extracted = (
        _extract_mutation_targets_for_overwrite(exe, tuple(resolved_tokens))
        if resolved_tokens is not None
        else None
    )
    if extracted is None or workspace is None:
        return _RANK_UNBOUNDED_DESTRUCTIVE, _make_destructive_request(
            kind_op=kind_op, operation=operation,
            cause="无法静态验证覆盖/截断操作的目录或参数",
            command=command, trigger=seg.raw_text, context=context,
            requires_human=True, single_use=True, tier="unbounded",
        )
    mutated, read_sources = extracted
    _record_outside_read_sources(read_sources, possible_cwds, workspace, outside_reads)
    ws_paths, temp_paths, unbounded = _classify_bounded_mutation_targets(
        mutated, possible_cwds, workspace, temp_roots, allow_temp_glob=False,
    )
    if unbounded:
        return _RANK_UNBOUNDED_DESTRUCTIVE, _make_destructive_request(
            kind_op=kind_op, operation=operation,
            cause=f"包含工作区外或受保护目录的写入/覆盖目标：{', '.join(unbounded[:5])}",
            command=command, trigger=seg.raw_text, context=context,
            requires_human=True, single_use=True, tier="unbounded",
        )
    if temp_paths:
        return _RANK_TEMP_DESTRUCTIVE, _make_destructive_request(
            kind_op=kind_op, operation=operation,
            cause=f"涉及临时目录的覆盖操作：{', '.join((ws_paths + temp_paths)[:5])}",
            command=command, trigger=seg.raw_text, context=context,
            requires_human=False, single_use=True, tier="temp_bounded",
            paths=ws_paths + temp_paths,
        )
    return _RANK_WORKSPACE_DESTRUCTIVE, _make_destructive_request(
        kind_op=kind_op, operation=operation,
        cause=f"工作区内覆盖/截断目标：{', '.join(ws_paths[:5])}",
        command=command, trigger=seg.raw_text, context=context,
        requires_human=False, single_use=False, tier="workspace_bounded",
        paths=ws_paths,
    )


def _update_cd_cwds(
    seg: ShellSegment,
    next_op: str,
    possible_cwds: tuple[Path, ...],
    literal_vars: dict[str, str],
    temp_roots: tuple[Path, ...],
) -> tuple[tuple[Path, ...], bool]:
    if len(seg.tokens) != 2 or seg.tokens[1] == "-":
        return possible_cwds, True
    sub = substitute_literal_vars(seg.tokens[1], literal_vars)
    expanded = expand_safe_home(sub) if sub is not None else None
    if expanded is None or tokens_have_disallowed_chars((expanded,), allow_glob=False):
        return possible_cwds, True
    directory = Path(expanded)
    resolved_targets: list[Path] = []
    for root in possible_cwds:
        raw_dir = directory if directory.is_absolute() else root / directory
        resolved = raw_dir.resolve()
        if raw_dir.is_symlink() and not (raw_dir.is_absolute() and resolved in temp_roots):
            return possible_cwds, True
        if resolved not in resolved_targets:
            resolved_targets.append(resolved)
    if seg.op_before in {"", "&&"} and next_op == "&&":
        return tuple(resolved_targets), False
    return tuple(dict.fromkeys((*possible_cwds, *resolved_targets))), False


def _collect_non_destructive_write_tokens(seg: ShellSegment) -> list[str]:
    targets = [t for op, t in seg.redirections if ">" in op and t.rstrip("/") != os.devnull]
    exe = normalize_executable(seg.tokens[0]) if seg.tokens else ""
    if exe not in _NON_DESTRUCTIVE_WRITE_COMMANDS:
        return targets
    if exe in {"mv", "cp", "install"}:
        parsed = extract_overwrite_args(seg.tokens)
        if parsed is not None:
            sources, dests = parsed
            targets.extend((sources + dests) if exe == "mv" else dests)
        return targets
    if exe == "sed":
        if any(tok == "-i" or tok.startswith("-i") for tok in seg.tokens[1:]):
            targets.extend(tok for tok in seg.tokens[1:] if not tok.startswith("-"))
        return targets
    targets.extend(tok for tok in seg.tokens[1:] if not tok.startswith("-"))
    return targets


def _inspect_non_destructive_writes(
    seg: ShellSegment,
    possible_cwds: tuple[Path, ...],
    workspace: Path | None,
    literal_vars: dict[str, str],
) -> list[str]:
    outside: list[str] = []
    for tok in _collect_non_destructive_write_tokens(seg):
        if not tok:
            continue
        sub = substitute_literal_vars(tok, literal_vars)
        expanded = expand_safe_home(sub) if sub is not None else None
        if expanded is None or workspace is None:
            outside.append(tok)
            continue
        if expanded.rstrip("/") == os.devnull:
            continue
        candidate = Path(expanded)
        if any(not within_root((candidate if candidate.is_absolute() else root / candidate).resolve(), workspace) for root in possible_cwds):
            if tok not in outside:
                outside.append(tok)
    return outside


def _match_unbounded_destructive_exe(exe: str, tokens: tuple[str, ...]) -> tuple[str, str, str] | None:
    if exe == "git":
        git_hit = _is_git_destructive(tokens)
        return (git_hit[0], git_hit[1], "不可逆 Git 清理/重置操作") if git_hit is not None else None
    if exe in {"mkfs", "shred"} or exe.startswith("mkfs."):
        return "destructive_system_command", "磁盘/文件破坏性操作", "高危磁盘/文件破坏性命令"
    if exe == "dd":
        return "dd_write", "低级别写入操作", "低级别 dd 写入操作"
    if (exe == "find" and _is_find_destructive(tokens)) or (exe == "xargs" and _is_xargs_destructive(tokens)):
        return "file_delete", "文件删除操作", "通过 find -delete/-exec 或 xargs 动态执行破坏性操作"
    if exe in _SHELL_WRAPPER_COMMANDS:
        nested = _is_shell_dash_c_destructive(tokens)
        if nested is not None:
            return nested["kind"], nested["operation"], "子 Shell -c 脚本包含破坏性操作"
    return None


def _inspect_segment_destructive(
    seg: ShellSegment,
    possible_cwds: tuple[Path, ...],
    cwd_unknown: bool,
    workspace: Path | None,
    temp_roots: tuple[Path, ...],
    literal_vars: dict[str, str],
    command: str,
    context: PluginContext,
    outside_reads: list[str],
) -> tuple[int, dict[str, Any]] | None:
    if not seg.tokens:
        return None
    exe = normalize_executable(seg.tokens[0])
    if exe in {"rm", "rmdir", "unlink"}:
        return _classify_delete_segment(
            seg, possible_cwds, cwd_unknown, workspace, temp_roots, literal_vars, command, context,
        )
    if (exe in {"mv", "cp", "install"} and _has_force_flag(seg.tokens)) or exe == "truncate":
        return _classify_overwrite_or_truncate(
            seg, possible_cwds, cwd_unknown, workspace, temp_roots, literal_vars, command, context, outside_reads,
        )
    hit = _match_unbounded_destructive_exe(exe, seg.tokens)
    if hit is None:
        return None
    return _RANK_UNBOUNDED_DESTRUCTIVE, _make_destructive_request(
        kind_op=hit[0], operation=hit[1], cause=hit[2], command=command, trigger=seg.raw_text,
        context=context, requires_human=True, single_use=True, tier="unbounded",
    )


def _inspect_input_redirections(
    seg: ShellSegment,
    possible_cwds: tuple[Path, ...],
    workspace: Path | None,
    literal_vars: dict[str, str],
) -> tuple[list[str], list[str]]:
    outside: list[str] = []
    sensitive: list[str] = []
    for op, target in seg.redirections:
        if "<" not in op or target.rstrip("/") == os.devnull:
            continue
        sub = substitute_literal_vars(target, literal_vars)
        expanded = expand_safe_home(sub) if sub is not None else None
        if expanded is None:
            continue
        candidate = Path(expanded)
        for root in possible_cwds:
            resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
            if workspace is None or not within_root(resolved, workspace):
                bucket = sensitive if is_sensitive_read_path(resolved) else outside
                if str(resolved) not in bucket:
                    bucket.append(str(resolved))
    return outside, sensitive


def _merge_outside_verification_paths(
    request: dict[str, Any],
    outside: list[str],
) -> dict[str, Any]:
    if not outside:
        return request
    existing = list(request.get("verification_paths") or [])
    new_paths = [path for path in outside if path not in existing]
    if not new_paths:
        return request
    merged = {
        **request,
        "verification_paths": existing + new_paths,
        "reason": str(request.get("reason") or "") + "\nFile checks: " + ", ".join(new_paths),
    }
    if isinstance(merged.get("session_scope"), dict):
        merged["session_scope"] = {**merged["session_scope"], "outside_file_checks": True}
    return merged


def _evaluate_subshell_segment(
    seg: ShellSegment,
    command: str,
    context: PluginContext,
) -> tuple[tuple[int, dict[str, Any]], bool]:
    hit = _destructive_regex_match(seg.raw_text)
    if hit is not None:
        return (
            _RANK_UNBOUNDED_DESTRUCTIVE,
            _make_destructive_request(
                kind_op=hit["kind"], operation=hit["operation"],
                cause="破坏性命令包含 $() 或反引号命令替换，无法静态验证目标路径",
                command=command, trigger=seg.raw_text, context=context,
                requires_human=True, single_use=True, tier="unbounded",
            ),
        ), False
    cd_unknown = bool(seg.tokens and normalize_executable(seg.tokens[0]) in _DIRECTORY_COMMANDS)
    return (
        _RANK_SUBSHELL,
        {
            "kind": "subshell_elevation",
            "operation": "包含命令替换的 Shell 操作",
            "reason": _format_reason(
                "命令包含 $() 或反引号，其展开路径无法静态验证。",
                command, seg.raw_text,
            ),
            "requires_human": False,
            "session_scope": _workspace_session_scope("subshell_elevation", context),
        },
    ), cd_unknown


def _append_read_findings(
    seg: ShellSegment,
    possible_cwds: tuple[Path, ...],
    workspace: Path | None,
    literal_vars: dict[str, str],
    command: str,
    context: PluginContext,
    findings: list[tuple[int, dict[str, Any]]],
    outside_read_paths: list[str],
) -> None:
    ok, out_reads, broad_reads, sens_reads = inspect_segment_reads(
        seg, possible_cwds, workspace, literal_vars,
    )
    in_reads, in_sens = _inspect_input_redirections(seg, possible_cwds, workspace, literal_vars)
    out_reads.extend(p for p in in_reads if p not in out_reads)
    sens_reads.extend(p for p in in_sens if p not in sens_reads)
    if sens_reads:
        findings.append((_RANK_SENSITIVE_READ, {
            "kind": "read_elevation",
            "operation": "读取敏感凭据或密钥路径",
            "path_hint": ", ".join(sens_reads[:5]),
            "reason": _format_reason(f"目标涉及敏感凭据或密钥目录：{', '.join(sens_reads[:5])}", command, seg.raw_text),
            "requires_human": True,
            "single_use": True,
        }))
        return
    if broad_reads:
        paths = ", ".join(dict.fromkeys(tok for tok, _p in broad_reads))
        findings.append((_RANK_BROAD_READ, {
            "kind": "broad_read_confirmation",
            "operation": "递归扫描大范围目录",
            "path_hint": paths,
            "reason": _format_reason(f"触发递归扫描大范围目录：{paths}", command, seg.raw_text),
            "requires_human": True,
            "single_use": True,
        }))
        return
    if not ok:
        findings.append((_RANK_READ, {
            "kind": "read_elevation",
            "operation": "读取 workspace 之外的文件或目录",
            "reason": _format_reason("读取命令包含无法静态展开的 shell 变量路径", command, seg.raw_text),
            "requires_human": False,
            "session_scope": _workspace_session_scope("read_elevation", context),
        }))
        return
    outside_read_paths.extend(p for p in out_reads if p not in outside_read_paths)
    if out_reads:
        findings.append((_RANK_READ, {
            "kind": "read_elevation",
            "operation": "读取 workspace 之外的文件或目录",
            "path_hint": ", ".join(outside_read_paths[:5]),
            "reason": _format_reason(f"读取当前 workspace 之外的路径：{', '.join(outside_read_paths[:5])}", command, seg.raw_text),
            "requires_human": False,
            "session_scope": _workspace_session_scope("read_elevation", context),
        }))


def _evaluate_regular_segment(
    seg: ShellSegment,
    possible_cwds: tuple[Path, ...],
    cwd_unknown: bool,
    workspace: Path | None,
    temp_roots: tuple[Path, ...],
    literal_vars: dict[str, str],
    command: str,
    context: PluginContext,
    findings: list[tuple[int, dict[str, Any]]],
    outside_read_paths: list[str],
) -> None:
    dest_finding = _inspect_segment_destructive(
        seg, possible_cwds, cwd_unknown, workspace, temp_roots, literal_vars,
        command, context, outside_read_paths,
    )
    if dest_finding is not None:
        findings.append(dest_finding)
    else:
        out_writes = _inspect_non_destructive_writes(seg, possible_cwds, workspace, literal_vars)
        if out_writes:
            findings.append((
                _RANK_WRITE,
                {
                    "kind": "write_permission_request",
                    "operation": "Shell 写入/删除操作",
                    "path_hint": ", ".join(out_writes[:5]),
                    "reason": _format_reason(
                        f"写入目标位于当前 workspace 之外：{', '.join(out_writes[:5])}",
                        command, seg.raw_text,
                    ),
                    "requires_human": False,
                    "session_scope": _workspace_session_scope("write_permission_request", context),
                },
            ))
    _append_read_findings(
        seg, possible_cwds, workspace, literal_vars, command, context, findings, outside_read_paths,
    )


def _record_for_header_outside_items(
    seg: ShellSegment,
    cwd: Path,
    workspace: Path | None,
    outside_read_paths: list[str],
) -> None:
    if workspace is None:
        return
    for item in seg.for_items:
        expanded = expand_safe_home(item)
        if not expanded:
            continue
        cand = Path(expanded)
        resolved = (cand if cand.is_absolute() else cwd / cand).resolve()
        if not within_root(resolved, workspace) and str(resolved) not in outside_read_paths:
            outside_read_paths.append(str(resolved))


def _finalize_segment_findings(
    findings: list[tuple[int, dict[str, Any]]],
    outside_read_paths: list[str],
) -> dict[str, Any] | None:
    if not findings:
        return None
    top_rank, top_request = max(findings, key=lambda item: item[0])
    if top_rank == _RANK_READ and outside_read_paths:
        return {
            **top_request,
            "path_hint": ", ".join(outside_read_paths[:5]),
            "verification_paths": list(outside_read_paths),
        }
    if top_rank in {_RANK_WORKSPACE_DESTRUCTIVE, _RANK_TEMP_DESTRUCTIVE, _RANK_UNBOUNDED_DESTRUCTIVE}:
        return _merge_outside_verification_paths(top_request, outside_read_paths)
    return top_request


def _evaluate_segment_list(
    segments: list[ShellSegment],
    command: str,
    context: PluginContext,
) -> dict[str, Any] | None:
    workspace = Path(context.workspace).expanduser().resolve() if context.workspace is not None else None
    initial_cwd = workspace or Path.cwd().resolve()
    temp_roots = _temp_roots()
    possible_cwds: tuple[Path, ...] = (initial_cwd,)
    chain_start_cwds: tuple[Path, ...] = (initial_cwd,)
    group_saved_cwds: tuple[Path, ...] | None = None
    literal_vars: dict[str, str] = {}
    cwd_unknown = False
    findings: list[tuple[int, dict[str, Any]]] = []
    outside_read_paths: list[str] = []

    for idx, seg in enumerate(segments):
        if seg.op_before in {";", "||", "&"}:
            possible_cwds = tuple(dict.fromkeys((*possible_cwds, *chain_start_cwds)))
            chain_start_cwds = possible_cwds
        if seg.entered_group and group_saved_cwds is None:
            group_saved_cwds = possible_cwds
        _update_literal_vars(seg, literal_vars, in_group=group_saved_cwds is not None)
        if seg.has_subshell:
            finding, sub_cd_bad = _evaluate_subshell_segment(seg, command, context)
            findings.append(finding)
            cwd_unknown = cwd_unknown or sub_cd_bad
        elif seg.is_for_header:
            _record_for_header_outside_items(seg, possible_cwds[0], workspace, outside_read_paths)
        elif seg.tokens and normalize_executable(seg.tokens[0]) in _DIRECTORY_COMMANDS:
            next_op = segments[idx + 1].op_before if idx + 1 < len(segments) else ""
            possible_cwds, cd_bad = _update_cd_cwds(
                seg, next_op, possible_cwds, literal_vars, temp_roots,
            )
            cwd_unknown = cwd_unknown or cd_bad
        else:
            _evaluate_regular_segment(
                seg, possible_cwds, cwd_unknown, workspace, temp_roots, literal_vars,
                command, context, findings, outside_read_paths,
            )
        if seg.exited_group and group_saved_cwds is not None:
            possible_cwds = group_saved_cwds
            group_saved_cwds = None

    return _finalize_segment_findings(findings, outside_read_paths)


def _is_path_like_write_arg(active: str, value: str) -> bool:
    return active in {"cp", "mv"} or active in _DIRECTORY_COMMANDS or (
        value.startswith(("/", "./", "../")) or "/" in value or bool(_RE_FILE_EXT.search(value))
    )


def _opaque_write_targets(command: str) -> list[str]:
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError as exc:
        raise ValueError("Shell write command could not be parsed safely") from exc
    active = ""
    candidates: list[str] = []
    for token in tokens:
        value = token.strip()
        if not value:
            continue
        normalized = normalize_executable(value)
        if value in _SHELL_SEPARATORS:
            active = ""
        elif normalized in _WRITE_COMMANDS or normalized in _DIRECTORY_COMMANDS:
            active = normalized
        elif value.startswith((">", ">>")):
            target = value.lstrip(">").strip()
            if target:
                candidates.append(target)
            active = ""
        elif active and not value.startswith("-") and _is_path_like_write_arg(active, value):
            candidates.append(value)
    candidates.extend(m.group(2) for m in _RE_REDIRECT_TARGET.finditer(command) if not m.group(2).startswith("&"))
    candidates.extend(m.group(1) for m in _RE_AMP_REDIRECT_TARGET.finditer(command))
    return candidates


def _opaque_read_boundary(stripped: str, raw_command: str, context: PluginContext) -> dict[str, Any] | None:
    workspace = Path(context.workspace).expanduser().resolve() if context.workspace is not None else None
    root = workspace or Path.cwd().resolve()
    broad: list[str] = []
    outside: list[str] = []
    for part in _RE_SHELL_SEGMENT_SPLIT.split(stripped):
        try:
            tokens = shlex.split(part, posix=True)
        except ValueError:
            continue
        if not tokens:
            continue
        exe = normalize_executable(tokens[0])
        if exe not in _OPAQUE_READ_COMMANDS:
            continue
        for tok in tokens[1:]:
            if not (tok in {".", ".."} or tok.startswith(("/", "~/", "./", "../"))):
                continue
            expanded = os.path.expandvars(os.path.expanduser(tok.strip("'\"")))
            if expanded.rstrip("/") == os.devnull:
                continue
            resolved = (Path(expanded) if Path(expanded).is_absolute() else root / expanded).resolve()
            if workspace is None or not within_root(resolved, workspace):
                if exe in {"find", "du", "rg"} and is_broad_read_root(resolved):
                    if tok not in broad:
                        broad.append(tok)
                elif tok not in outside:
                    outside.append(tok)
    if broad:
        return {
            "kind": "broad_read_confirmation",
            "operation": "递归扫描大范围目录",
            "path_hint": ", ".join(broad),
            "reason": _format_reason(f"触发递归扫描大范围目录：{', '.join(broad)}", raw_command),
            "requires_human": True,
            "single_use": True,
        }
    if outside:
        return {
            "kind": "read_elevation",
            "operation": "读取 workspace 之外的文件或目录",
            "path_hint": ", ".join(outside[:5]),
            "reason": _format_reason(f"读取当前 workspace 之外的路径：{', '.join(outside[:5])}", raw_command),
            "requires_human": False,
            "session_scope": _workspace_session_scope("read_elevation", context),
        }
    return None


def _opaque_shell_boundary(stripped: str, raw_command: str, context: PluginContext) -> dict[str, Any] | None:
    """Fail-closed fallback when *stripped* cannot be split cleanly into segments."""
    destructive = _destructive_regex_match(stripped)
    if destructive is not None:
        return _make_destructive_request(
            kind_op=destructive["kind"], operation=destructive["operation"],
            cause="命令包含无法静态拆分的语法（如未加引号的 heredoc、续行符或进程替换）",
            command=raw_command, trigger="", context=context,
            requires_human=True, single_use=True, tier="unbounded",
        )
    if "$(" in stripped or "`" in stripped:
        return {
            "kind": "subshell_elevation",
            "operation": "包含命令替换的 Shell 操作",
            "reason": _format_reason("命令包含 $() 或反引号，其展开路径无法静态验证。", raw_command),
            "requires_human": False,
            "session_scope": _workspace_session_scope("subshell_elevation", context),
        }
    workspace = Path(context.workspace).expanduser().resolve() if context.workspace is not None else None
    lowered = stripped.lower()
    needs_write = (
        any(tok in lowered for tok in (" rm ", "rm -", "mv ", "cp ", "mkdir ", "touch ", "tee ", "sed -i", "truncate ", "install ", "rmdir ", "unlink ", ">"))
        or bool(_RE_WRITE_IFS.search(lowered))
        or " ln -f " in f" {lowered} "
        or " ln --force " in f" {lowered} "
        or _first_command(lowered) in _WRITE_GUARD_FIRST_COMMANDS
    )
    if not needs_write:
        return _opaque_read_boundary(stripped, raw_command, context)
    if workspace is None:
        return {
            "kind": "write_permission_request",
            "operation": "Shell 写入/删除操作",
            "reason": _format_reason("未设置工作区，写入操作需审核。", raw_command),
            "requires_human": False,
            "session_scope": _workspace_session_scope("write_permission_request", context),
        }
    try:
        targets = _opaque_write_targets(stripped)
    except ValueError:
        targets = ["<无法静态解析>"]
    outside = [
        tok for tok in targets
        if (exp := os.path.expandvars(os.path.expanduser(tok.strip("'\"")))).rstrip("/") != os.devnull
        and not within_root((Path(exp) if Path(exp).is_absolute() else workspace / exp).resolve(), workspace)
    ]
    if not outside:
        return _opaque_read_boundary(stripped, raw_command, context)
    return {
        "kind": "write_permission_request",
        "operation": "Shell 写入/删除操作",
        "path_hint": ", ".join(outside[:5]),
        "reason": _format_reason(f"写入目标位于当前 workspace 之外：{', '.join(outside[:5])}", raw_command),
        "requires_human": False,
        "session_scope": _workspace_session_scope("write_permission_request", context),
    }


def _shell_boundary(arguments: dict[str, Any], context: PluginContext) -> dict[str, Any] | None:
    command = str(arguments.get("command") or "").strip()
    if not command or _is_safe_review_directory_refresh(command, context):
        return None
    stripped = strip_quoted_heredocs(command)
    if _RE_RM_IFS.search(stripped) or _RE_WRITE_IFS.search(stripped):
        return _make_destructive_request(
            kind_op="file_delete", operation="文件删除操作",
            cause="检测到 $IFS 拆分的高风险命令写法",
            command=command, trigger="", context=context,
            requires_human=True, single_use=True, tier="unbounded",
        )
    segments = split_shell_segments(stripped)
    if segments is None:
        return _opaque_shell_boundary(stripped, command, context)
    return _evaluate_segment_list(segments, command, context)


def bash_boundary(
    arguments: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any] | None:
    from .bash_checks import prepare_file_checks

    checks = prepare_file_checks(arguments, context)
    request = _shell_boundary(arguments, context)
    workspace = Path(context.workspace).expanduser().resolve() if context.workspace is not None else None
    # lstat inspects the final directory entry, not a symlink's target.
    outside = [
        str(path) for path, _ in checks
        if workspace is None or not within_root(path.parent.resolve() / path.name, workspace)
    ]
    if not outside:
        return request
    if request is None:
        return {
            "kind": "read_elevation",
            "operation": "检查 workspace 之外的文件或目录",
            "path_hint": ", ".join(outside),
            "reason": "Explicit file postconditions inspect these exact paths.",
            "requires_human": False,
            "session_scope": _workspace_session_scope("read_elevation", context),
        }
    return _merge_outside_verification_paths(request, outside)


__all__ = ["bash_boundary", "path_boundary", "resolved_path"]
