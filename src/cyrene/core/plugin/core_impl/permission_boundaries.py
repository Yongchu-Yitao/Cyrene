"""Deterministic permission boundaries owned by fixed filesystem Plugins.

These checks are the Plugin-kernel equivalent of the 0.7.13 tool-side guards:
ordinary workspace operations return ``None``; only an actual scope elevation
or irreversible operation returns a permission request for the review Plugin.
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any

from ..plugin import PluginContext


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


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
    if workspace is not None and _within(path, workspace):
        return None
    return {
        "kind": kind,
        "operation": operation,
        "path_hint": str(path),
        "reason": f"目标路径位于当前 workspace 之外：{path}",
        "scope_hint": "workspace 之外的 ",
        "requires_human": False,
    }


def _first_command(raw: str) -> str:
    try:
        first = shlex.split(str(raw or ""), posix=True)[0]
    except (IndexError, ValueError):
        first = str(raw or "").strip().split(" ", 1)[0]
    return Path(first.lstrip("\\")).name.lower().strip("'\"")


_RE_AND_SPLIT = re.compile(r"\s*&&\s*")
_RE_RM_CMD = re.compile(r"(?:^|[;&|]\s*)(?:sudo\s+)?(?:\\|/[\w./-]+/)?(?:rm|rmdir|unlink)\b")
_RE_RM_IFS = re.compile(r"(?:^|\s)(?:rm|rmdir|unlink)(?:\$IFS|\$\{IFS\})")
_RE_GIT_RESET_HARD = re.compile(r"\bgit\s+reset\b[^\n;&|]*\s--hard\b")
_RE_GIT_CLEAN_FORCE = re.compile(r"\bgit\s+clean\b[^\n;&|]*\s-[^\s;&|]*f")
_RE_MKFS_SHRED = re.compile(r"(?:^|[;&|]\s*)(?:sudo\s+)?(?:mkfs(?:\.[\w-]+)?|shred)\b")
_RE_DD_CMD = re.compile(r"(?:^|[;&|]\s*)(?:sudo\s+)?dd\b")
_RE_TRUNCATE_CMD = re.compile(r"(?:^|[;&|]\s*)(?:sudo\s+)?truncate\b")
_RE_FORCE_OVERWRITE = re.compile(r"(?:^|[;&|]\s*)(?:sudo\s+)?(?:mv|cp|install)\b[^\n;&|]*(?:\s-f\b|\s--force\b)")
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
_DIRECTORY_COMMANDS = frozenset({"cd", "pushd"})
_SHELL_SEPARATORS = frozenset({"&&", "||", "|", ";"})


def _dangerous_subshell(command: str) -> bool:
    return "$(" in command or "`" in command


def _is_safe_review_directory_refresh(
    command: str,
    context: PluginContext,
) -> bool:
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


def _scratch_target(token, cwd, workspace):
    path = Path(token)
    target = Path(os.path.abspath(path if path.is_absolute() else cwd / path))
    if target.name == "scratch" and target.parent.name == ".cyrene":
        return None
    root = next((parent for parent in target.parents
                 if parent.name == "scratch" and parent.parent.name == ".cyrene"
                 and workspace in parent.parents), None)
    # Nested task projects may live below the shared workspace. Keep
    # both lexical and resolved ownership checks to reject symlink escapes.
    if root is None or root.resolve() != root:
        return None
    resolved = target.resolve()
    if root not in resolved.parents:
        return None
    return str(resolved)


def _scratch_cleanup(command: str, context: PluginContext) -> list[str] | None:
    """Recognize bounded rm invocations, never interpret arbitrary shell code."""
    if context.workspace is None or any(char in command for char in "~$`*?[]{}<>|;\n\r\\"):
        return None
    try:
        # Use shell word parsing so paths with spaces and punctuation stay intact.
        lexer = shlex.shlex(command, posix=True, punctuation_chars="&")
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
        workspace = Path(context.workspace).expanduser().resolve()
        cwd = workspace
        if tokens[:1] == ["cd"]:
            if len(tokens) < 4 or tokens[2] != "&&":
                return None
            directory = Path(tokens[1])
            cwd = (directory if directory.is_absolute() else workspace / directory).resolve()
            tokens = tokens[3:]
        if not tokens or tokens[0] != "rm" or any("&" in token for token in tokens):
            return None
        targets = []
        options = True
        for token in tokens[1:]:
            if options and token == "--":
                options = False
                continue
            if options and token.startswith("-"):
                if token not in {"-f", "-r", "-rf", "-fr", "-R", "-Rf", "-fR", "--force", "--recursive"}:
                    return None
                continue
            resolved = _scratch_target(token, cwd, workspace)
            if resolved is None:
                return None
            targets.append(resolved)
        return targets or None
    except (ValueError, OSError, RuntimeError):
        return None


def _destructive_shell(
    command: str,
    context: PluginContext,
) -> dict[str, str] | None:
    raw = str(command or "").strip()
    lowered = raw.lower()
    first = _first_command(raw)
    if _is_safe_review_directory_refresh(raw, context):
        return None
    if first in {"rm", "rmdir", "unlink"} or _RE_RM_CMD.search(lowered) or _RE_RM_IFS.search(raw):
        return {
            "operation": "文件删除操作",
            "kind": "file_delete",
            "detail": f"命令：{raw[:240]}",
        }
    if _RE_GIT_RESET_HARD.search(lowered):
        return {
            "operation": "Git 硬重置",
            "kind": "git_reset_hard",
            "detail": f"命令：{raw[:240]}",
        }
    if _RE_GIT_CLEAN_FORCE.search(lowered):
        return {
            "operation": "Git 清理未跟踪文件",
            "kind": "git_clean_force",
            "detail": f"命令：{raw[:240]}",
        }
    if first in {"mkfs", "shred"} or _RE_MKFS_SHRED.search(lowered):
        return {
            "operation": "磁盘/文件破坏性操作",
            "kind": "destructive_system_command",
            "detail": f"命令：{raw[:240]}",
        }
    if first == "dd" or _RE_DD_CMD.search(lowered):
        return {
            "operation": "低级别写入操作",
            "kind": "dd_write",
            "detail": f"命令：{raw[:240]}",
        }
    if first == "truncate" or _RE_TRUNCATE_CMD.search(lowered):
        return {
            "operation": "截断文件操作",
            "kind": "file_truncate",
            "detail": f"命令：{raw[:240]}",
        }
    if _RE_FORCE_OVERWRITE.search(lowered):
        return {
            "operation": "覆盖文件操作",
            "kind": "file_overwrite",
            "detail": f"命令：{raw[:240]}",
        }
    return None


def _requires_write_guard(command: str) -> bool:
    lowered = str(command or "").strip().lower()
    if any(token in lowered for token in (
        " rm ", "rm -", "mv ", "cp ", "mkdir ", "touch ", "tee ",
        "sed -i", "truncate ", "install ", "rmdir ", "unlink ", ">",
    )):
        return True
    if _RE_WRITE_IFS.search(lowered):
        return True
    if " ln -f " in f" {lowered} " or " ln --force " in f" {lowered} ":
        return True
    return _first_command(lowered) in _WRITE_GUARD_FIRST_COMMANDS


def _write_targets(command: str) -> list[str]:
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
        normalized = _first_command(value)
        if value in _SHELL_SEPARATORS:
            active = ""
            continue
        if normalized in _WRITE_COMMANDS or normalized in _DIRECTORY_COMMANDS:
            active = normalized
            continue
        if value.startswith((">", ">>")):
            target = value.lstrip(">").strip()
            if target:
                candidates.append(target)
            active = ""
            continue
        if active and not value.startswith("-"):
            if active in {"cp", "mv"} or active in _DIRECTORY_COMMANDS or (
                value.startswith(("/", "./", "../"))
                or "/" in value
                or _RE_FILE_EXT.search(value)
            ):
                candidates.append(value)
    candidates.extend(
        match.group(2)
        for match in _RE_REDIRECT_TARGET.finditer(command)
        if not match.group(2).startswith("&")
    )
    candidates.extend(
        match.group(1)
        for match in _RE_AMP_REDIRECT_TARGET.finditer(command)
    )
    return candidates


_FILESYSTEM_READ_COMMANDS = {
    "cat", "du", "file", "find", "grep", "head", "less", "ls", "more",
    "rg", "sed", "stat", "tail", "wc",
}


def _read_targets(command: str) -> list[tuple[str, str]]:
    """Return path-like arguments used by common filesystem-reading commands."""

    targets: list[tuple[str, str]] = []
    for segment in _RE_SHELL_SEGMENT_SPLIT.split(str(command or "")):
        try:
            tokens = shlex.split(segment, posix=True)
        except ValueError:
            continue
        if not tokens:
            continue
        command_index = 0
        if _first_command(tokens[command_index]) == "sudo":
            command_index += 1
            while command_index < len(tokens) and tokens[command_index].startswith("-"):
                command_index += 1
        if command_index >= len(tokens):
            continue
        executable = _first_command(tokens[command_index])
        if executable not in _FILESYSTEM_READ_COMMANDS:
            continue
        for token in tokens[command_index + 1:]:
            value = token.strip()
            if value in {".", ".."} or value.startswith(("/", "~/", "./", "../")):
                targets.append((executable, value))
    return targets


def _outside_read_targets(
    command: str,
    workspace: Path | None,
) -> list[tuple[str, str, Path]]:
    resolution_root = workspace or Path.cwd().resolve()
    outside: list[tuple[str, str, Path]] = []
    for executable, token in _read_targets(command):
        expanded = os.path.expandvars(os.path.expanduser(token.strip("'\"")))
        if expanded.rstrip("/") == os.devnull:
            continue
        candidate = Path(expanded)
        resolved = (
            candidate if candidate.is_absolute() else resolution_root / candidate
        ).resolve()
        if workspace is None or not _within(resolved, workspace):
            outside.append((executable, token, resolved))
    return outside


def _is_recursive_read(executable: str, command: str) -> bool:
    if executable in {"find", "du", "rg"}:
        return True
    if executable not in {"grep", "ls"}:
        return False
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return False
    return any(
        token == "--recursive"
        or (token.startswith("-") and "r" in token.lower().lstrip("-"))
        for token in tokens
    )


def _is_broad_read_root(path: Path) -> bool:
    home = Path.home().resolve()
    return (
        path == Path(path.anchor)
        or path == home
        or (path.is_absolute() and len(path.parts) <= 2)
    )


def _destructive_boundary(command, context, destructive):
    scratch_targets = _scratch_cleanup(command, context)
    if scratch_targets:
        return {
            "kind": "scratch_cleanup",
            "operation": "任务中间产物清理",
            "reason": "删除目标均位于当前 workspace 或其子项目的 .cyrene/scratch 内。请结合任务证据判断是否为可清理的中间产物。\n命令：" + command,
            "paths": scratch_targets,
            "requires_human": False,
            "always_review": True,
            "single_use": True,
        }
    return {
        "kind": "destructive_confirmation",
        "operation": destructive["operation"],
        "reason": destructive["detail"],
        "requires_human": True,
        "single_use": False,
        "session_scope": {
            "operation": destructive["kind"],
            "workspace": str(Path(context.workspace).expanduser().resolve())
            if context.workspace is not None else str(Path.cwd().resolve()),
        },
    }


def bash_boundary(
    arguments: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any] | None:
    from .bash_checks import prepare_file_checks

    checks = prepare_file_checks(arguments, context)
    request = _shell_boundary(arguments, context)
    workspace = Path(context.workspace).expanduser().resolve() if context.workspace is not None else None
    # lstat inspects the final directory entry, not a symlink's target.
    outside = [str(path) for path, _ in checks
               if workspace is None or not _within(path.parent.resolve() / path.name, workspace)]
    if not outside:
        return request
    if request is None:
        return {"kind": "read_elevation", "operation": "检查 workspace 之外的文件或目录",
                "path_hint": ", ".join(outside), "reason": "Explicit file postconditions inspect these exact paths.",
                "requires_human": False}
    return {**request, "verification_paths": outside,
            "reason": str(request.get("reason") or "") + "\nFile checks: " + ", ".join(outside)}


def _shell_boundary(
    arguments: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any] | None:
    command = str(arguments.get("command") or "").strip()
    if _dangerous_subshell(command):
        return {
            "kind": "subshell_elevation",
            "operation": "包含命令替换的 Shell 操作",
            "reason": f"命令包含 $() 或反引号，其展开路径无法静态验证。\n命令：{command[:240]}",
            "requires_human": False,
        }
    destructive = _destructive_shell(command, context)
    if destructive is not None:
        return _destructive_boundary(command, context, destructive)
    workspace = (
        Path(context.workspace).expanduser().resolve()
        if context.workspace is not None
        else None
    )
    outside_reads = _outside_read_targets(command, workspace)
    broad_reads = [
        (token, resolved)
        for executable, token, resolved in outside_reads
        if _is_recursive_read(executable, command) and _is_broad_read_root(resolved)
    ]
    if broad_reads:
        paths = ", ".join(dict.fromkeys(token for token, _path in broad_reads))
        return {
            "kind": "broad_read_confirmation",
            "operation": "递归扫描大范围目录",
            "path_hint": paths,
            "reason": command[:240],
            "requires_human": True,
            "single_use": True,
        }
    if not _requires_write_guard(command):
        if not outside_reads:
            return None
        paths = ", ".join(dict.fromkeys(token for _exe, token, _path in outside_reads))
        return {
            "kind": "read_elevation",
            "operation": "读取 workspace 之外的文件或目录",
            "path_hint": paths,
            "reason": command[:240],
            "requires_human": False,
        }
    if workspace is None:
        return {
            "kind": "write_permission_request",
            "operation": "Shell 写入/删除操作",
            "reason": command[:240],
            "requires_human": False,
        }
    try:
        targets = _write_targets(command)
    except ValueError:
        targets = ["<无法静态解析>"]
    outside: list[str] = []
    for token in targets:
        expanded = os.path.expandvars(os.path.expanduser(token.strip("'\"")))
        if expanded.rstrip("/") == os.devnull:
            continue
        candidate = Path(expanded)
        resolved = (candidate if candidate.is_absolute() else workspace / candidate).resolve()
        if not _within(resolved, workspace):
            outside.append(token)
    if not outside:
        return None
    return {
        "kind": "write_permission_request",
        "operation": "Shell 写入/删除操作",
        "path_hint": ", ".join(outside[:5]),
        "reason": command[:240],
        "requires_human": False,
    }


__all__ = ["bash_boundary", "path_boundary", "resolved_path"]
