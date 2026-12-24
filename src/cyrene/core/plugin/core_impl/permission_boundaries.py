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


def _workspace_session_scope(
    operation: str,
    context: PluginContext,
) -> dict[str, str]:
    workspace = (
        str(Path(context.workspace).expanduser().resolve())
        if context.workspace is not None
        else str(Path.cwd().resolve())
    )
    return {
        "operation": operation,
        "workspace": workspace,
    }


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
        "session_scope": _workspace_session_scope(kind, context),
    }


def _first_command(raw: str) -> str:
    try:
        first = shlex.split(str(raw or ""), posix=True)[0]
    except (IndexError, ValueError):
        first = str(raw or "").strip().split(" ", 1)[0]
    return Path(first.lstrip("\\")).name.lower().strip("'\"")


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


_GLOB_CHARS = "*?[]"
_DISALLOWED_BOUNDED_TOKEN_CHARS = "~$`{}<>|;\n\r\\"
_RM_SHORT_FLAGS = frozenset({"f", "r", "R", "v", "d"})
_RM_LONG_FLAGS = frozenset({"--force", "--recursive", "--verbose", "--dir"})
_RMDIR_SHORT_FLAGS = frozenset({"p", "v"})
_RMDIR_LONG_FLAGS = frozenset({"--parents", "--verbose", "--ignore-fail-on-non-empty"})
_MKDIR_SHORT_FLAGS = frozenset({"p", "v"})
_MKDIR_LONG_FLAGS = frozenset({"--parents", "--verbose"})
_OVERWRITE_BOOL_SHORT_FLAGS = frozenset({"f", "n", "v", "r", "R", "a", "p", "d", "i", "u", "b", "T", "D", "C", "L", "P", "H"})
_OVERWRITE_BOOL_LONG_FLAGS = frozenset({
    "--force", "--verbose", "--recursive", "--archive", "--no-clobber",
    "--update", "--parents", "--no-target-directory", "--backup", "--preserve",
})
_OVERWRITE_VALUE_SHORT_FLAGS = frozenset({"S", "m", "o", "g"})
_OVERWRITE_VALUE_LONG_FLAGS = frozenset({"--suffix", "--mode", "--owner", "--group", "--backup", "--preserve"})
_OVERWRITE_TARGET_DIR_FLAGS = frozenset({"-t", "--target-directory"})
_SEGMENT_OPERATORS = frozenset({"&&", "||", ";", "|"})
_REDIRECTION_TOKENS = frozenset({">", ">>", "<", "<<", ">&", "<&", "&>", "&>>", "<>"})
_PURE_OUTPUT_COMMANDS = frozenset({
    "echo", "printf", "true", "false", ":", "pwd", "sort", "uniq",
    "cut", "tr", "basename", "dirname",
})
_TEST_OPERATORS = frozenset({
    "-e", "-f", "-d", "-r", "-w", "-x", "-s", "-L", "-h",
    "-b", "-c", "-p", "-S", "-u", "-g", "-k", "-O", "-G", "-N", "-t",
    "-z", "-n",
    "=", "==", "!=",
    "-eq", "-ne", "-lt", "-le", "-gt", "-ge",
    "-nt", "-ot", "-ef",
    "!", "-a", "-o", "(", ")", "--",
})
_TEST_FILE_UNARY_OPERATORS = frozenset({
    "-e", "-f", "-d", "-r", "-w", "-x", "-s", "-L", "-h",
    "-b", "-c", "-p", "-S", "-u", "-g", "-k", "-O", "-G", "-N",
})
_TEST_FILE_BINARY_OPERATORS = frozenset({"-nt", "-ot", "-ef"})
_PATH_READONLY_COMMANDS = frozenset({
    "ls", "stat", "wc", "head", "tail", "cat", "grep", "rg",
})
_UNSAFE_FIND_FLAGS = frozenset({
    "-delete", "-exec", "-execdir", "-ok", "-okdir",
    "-fprint", "-fprint0", "-fprintf", "-fls",
})


def _strip_benign_redirections(tokens: list[str]) -> list[str] | None:
    cleaned: list[str] = []
    index = 0
    while index < len(tokens):
        if tokens[index:index + 3] == ["2", ">&", "1"]:
            index += 3
            continue
        if tokens[index:index + 3] in (["2", ">", "/dev/null"], ["1", ">", "/dev/null"]):
            index += 3
            continue
        if tokens[index:index + 2] == [">", "/dev/null"]:
            index += 2
            continue
        token = tokens[index]
        if token in _REDIRECTION_TOKENS:
            return None
        cleaned.append(token)
        index += 1
    return cleaned


def _normalize_segment_operator(token: str) -> str | None:
    if token in _SEGMENT_OPERATORS:
        return token
    if "\n" not in token:
        return None
    stripped = token.rstrip("\n")
    if not stripped:
        return ";"
    if stripped in _SEGMENT_OPERATORS:
        return stripped
    return None


def _split_shell_segments(command: str) -> list[tuple[str, list[str]]] | None:
    raw = str(command or "").strip()
    if not raw:
        return None
    if any(marker in raw for marker in ("`", "$(", "<(", ">(", "\r", "\\\n")):
        return None
    try:
        lexer = shlex.shlex(raw, posix=True, punctuation_chars=";&|<>\n")
        lexer.whitespace = " \t"
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        return None
    segments: list[tuple[str, list[str]]] = []
    op_before = ""
    current: list[str] = []
    for token in tokens:
        normalized_op = _normalize_segment_operator(token)
        if normalized_op is not None:
            if not current:
                # Ignore blank lines separated by spaces/tabs between commands.
                if token.strip("\n") == "":
                    continue
                return None
            cleaned = _strip_benign_redirections(current)
            if not cleaned:
                return None
            segments.append((op_before, cleaned))
            op_before = normalized_op
            current = []
            continue
        if token in {"&", ";;", ";&", ";;&", "|&"} or "\n" in token:
            return None
        current.append(token)
    if current:
        cleaned = _strip_benign_redirections(current)
        if not cleaned:
            return None
        segments.append((op_before, cleaned))
    elif op_before != ";":
        return None
    return segments or None


def _tokens_have_disallowed_chars(tokens: list[str], *, allow_glob: bool) -> bool:
    disallowed = (
        _DISALLOWED_BOUNDED_TOKEN_CHARS
        if allow_glob
        else (_DISALLOWED_BOUNDED_TOKEN_CHARS + _GLOB_CHARS)
    )
    return any(any(char in token for char in disallowed) for token in tokens)


def _is_within_roots(token: str, roots: tuple[Path, ...], workspace: Path) -> bool:
    if not token or token.startswith("~") or "$" in token:
        return False
    candidate = Path(token)
    for root in roots:
        resolved = (candidate if candidate.is_absolute() else root / candidate).resolve()
        if not _within(resolved, workspace):
            return False
    return True


def _expand_safe_home_token(token: str) -> str | None:
    home = str(Path.home().resolve())
    expanded = token
    if expanded == "~" or expanded.startswith("~/"):
        expanded = home + expanded[1:]
    elif expanded == "$HOME" or expanded.startswith("$HOME/"):
        expanded = home + expanded[5:]
    elif expanded == "${HOME}" or expanded.startswith("${HOME}/"):
        expanded = home + expanded[7:]
    if not expanded or expanded.startswith("~") or "$" in expanded:
        return None
    return expanded


def _inspect_readonly_test_segment(
    tokens: list[str],
    roots: tuple[Path, ...],
    workspace: Path,
) -> tuple[bool, list[str]]:
    exe = tokens[0]
    if exe not in {"test", "["}:
        return False, []
    args = tokens[1:]
    if exe == "[":
        if not args or args[-1] != "]":
            return False, []
        args = args[:-1]
    outside: list[str] = []
    prev_op = ""
    for index, token in enumerate(args):
        if any(char in token for char in ("`", "\n", "\r")) or "$(" in token:
            return False, []
        if token in _TEST_OPERATORS:
            prev_op = token
            continue
        if token.startswith("-") and prev_op not in {"=", "==", "!=", "-z", "-n"}:
            return False, []
        next_op = args[index + 1] if index + 1 < len(args) else ""
        is_path_operand = (
            prev_op in _TEST_FILE_UNARY_OPERATORS
            or prev_op in _TEST_FILE_BINARY_OPERATORS
            or next_op in _TEST_FILE_BINARY_OPERATORS
            or token in {".", ".."}
            or token.startswith(("/", "~", "./", "../", "$HOME", "${HOME}"))
            or "/" in token
        )
        prev_op = ""
        if not is_path_operand:
            if "$" in token:
                return False, []
            continue
        expanded = _expand_safe_home_token(token)
        if expanded is None:
            return False, []
        candidate = Path(expanded)
        for root in roots:
            raw_path = Path(os.path.abspath(candidate if candidate.is_absolute() else root / candidate))
            entry_path = raw_path.parent.resolve() / raw_path.name
            resolved = raw_path.resolve()
            if not _within(entry_path, workspace) or not _within(resolved, workspace):
                reported = str(entry_path if not _within(entry_path, workspace) else resolved)
                if reported not in outside:
                    outside.append(reported)
    return True, outside


def _is_benign_readonly_segment(
    tokens: list[str],
    roots: tuple[Path, ...],
    workspace: Path,
    outside_checks: list[str] | None = None,
) -> bool:
    if not tokens:
        return False
    exe = tokens[0]
    if exe in _PURE_OUTPUT_COMMANDS:
        return not any("`" in token or "$(" in token for token in tokens[1:])
    if exe in {"test", "["}:
        ok, outside = _inspect_readonly_test_segment(tokens, roots, workspace)
        if not ok:
            return False
        if outside:
            if outside_checks is None:
                return False
            for path in outside:
                if path not in outside_checks:
                    outside_checks.append(path)
        return True
    if exe == "find":
        if any(token in _UNSAFE_FIND_FLAGS for token in tokens[1:]):
            return False
        path_tokens: list[str] = []
        for token in tokens[1:]:
            if token.startswith("-") or token in {"(", ")", "!", ","}:
                break
            path_tokens.append(token)
        for path_token in path_tokens:
            if not _is_within_roots(path_token, roots, workspace):
                return False
        return True
    if exe in _PATH_READONLY_COMMANDS:
        for token in tokens[1:]:
            if token == "--" or token.startswith("-"):
                continue
            if exe in {"ls", "stat", "cat"} or (
                token in {".", ".."} or token.startswith(("/", "~", "./", "../")) or "/" in token
            ):
                if not _is_within_roots(token, roots, workspace):
                    return False
        return True
    return False


def _extract_mkdir_targets(tokens: list[str]) -> list[str] | None:
    if tokens[0] != "mkdir":
        return None
    targets: list[str] = []
    options = True
    for token in tokens[1:]:
        if options and token == "--":
            options = False
            continue
        if options and token.startswith("-"):
            if token in _MKDIR_LONG_FLAGS or (
                not token.startswith("--")
                and len(token) > 1
                and all(flag in _MKDIR_SHORT_FLAGS for flag in token[1:])
            ):
                continue
            return None
        targets.append(token)
    return targets or None


def _is_valid_scratch_root(root: Path, workspace: Path) -> bool:
    return (
        root.name == "scratch"
        and root.parent.name == ".cyrene"
        and workspace in root.parents
        and not root.is_symlink()
        and root.resolve() == root
    )


def _find_scratch_root(path: Path, workspace: Path) -> Path | None:
    if _is_valid_scratch_root(path, workspace):
        return path
    return next(
        (parent for parent in path.parents if _is_valid_scratch_root(parent, workspace)),
        None,
    )


def _scratch_target(token: str, cwd: Path, workspace: Path) -> str | None:
    if not token or token in {".", ".."}:
        return None
    if any(char in token for char in _GLOB_CHARS):
        stripped = token.rstrip("/")
        if not stripped:
            return None
        parent_text, sep, name = stripped.rpartition("/")
        # Only allow filename-level globs inside a verified .cyrene/scratch directory.
        if any(char in parent_text for char in _GLOB_CHARS):
            return None
        if not name or name in {".", ".."} or name.startswith("."):
            return None
        if sep:
            raw_parent = Path(parent_text or "/")
            base_dir = Path(os.path.abspath(raw_parent if raw_parent.is_absolute() else cwd / raw_parent))
        else:
            base_dir = cwd
        root = _find_scratch_root(base_dir, workspace)
        if root is None or base_dir.is_symlink():
            return None
        resolved_base = base_dir.resolve()
        if resolved_base != root and root not in resolved_base.parents:
            return None
        return f"{resolved_base}/{name}"
    path = Path(token)
    target = Path(os.path.abspath(path if path.is_absolute() else cwd / path))
    if target.name == "scratch" and target.parent.name == ".cyrene":
        return str(target) if _is_valid_scratch_root(target, workspace) else None
    root = next(
        (parent for parent in target.parents if _is_valid_scratch_root(parent, workspace)),
        None,
    )
    # Nested task projects may live below the shared workspace. Keep
    # both lexical and resolved ownership checks to reject symlink escapes.
    if root is None:
        return None
    resolved_parent = target.parent.resolve()
    if resolved_parent != root and root not in resolved_parent.parents:
        return None
    resolved = target.resolve()
    if root not in resolved.parents:
        return None
    return str(resolved)


def _extract_delete_targets(tokens: list[str]) -> list[str] | None:
    executable = tokens[0]
    if executable not in {"rm", "rmdir", "unlink"}:
        return None
    targets: list[str] = []
    options = True
    for token in tokens[1:]:
        if options and token == "--":
            options = False
            continue
        if options and token.startswith("-"):
            if executable == "rm":
                if token in _RM_LONG_FLAGS or (
                    not token.startswith("--")
                    and len(token) > 1
                    and all(flag in _RM_SHORT_FLAGS for flag in token[1:])
                ):
                    continue
                return None
            if executable == "rmdir":
                if token in _RMDIR_LONG_FLAGS or (
                    not token.startswith("--")
                    and len(token) > 1
                    and all(flag in _RMDIR_SHORT_FLAGS for flag in token[1:])
                ):
                    continue
                return None
            return None
        targets.append(token)
    return targets or None


def _resolve_cd_segment(
    tokens: list[str],
    op_before: str,
    next_op: str,
    cwd: Path,
    workspace: Path,
) -> Path | None:
    if len(tokens) != 2 or op_before not in {"", "&&"} or next_op != "&&":
        return None
    if _tokens_have_disallowed_chars(tokens[1:], allow_glob=False):
        return None
    directory = Path(tokens[1])
    raw_dir = directory if directory.is_absolute() else cwd / directory
    if raw_dir.is_symlink():
        return None
    resolved = raw_dir.resolve()
    if not _within(resolved, workspace):
        return None
    return resolved


def _scratch_cleanup(
    command: str,
    context: PluginContext,
    outside_checks: list[str] | None = None,
) -> list[str] | None:
    """Recognize bounded .cyrene/scratch deletions with optional read-only inspection."""
    if context.workspace is None:
        return None
    try:
        workspace = Path(context.workspace).expanduser().resolve()
        segments = _split_shell_segments(command)
        if not segments:
            return None
        cwd = workspace
        cd_used = False
        cd_guaranteed = True
        targets: list[str] = []
        for idx, (op_before, tokens) in enumerate(segments):
            if op_before in {";", "||"} and cd_used:
                cd_guaranteed = False
            exe = tokens[0]
            if exe == "cd":
                next_op = segments[idx + 1][0] if idx + 1 < len(segments) else ""
                new_cwd = _resolve_cd_segment(tokens, op_before, next_op, cwd, workspace)
                if new_cwd is None:
                    return None
                cwd = new_cwd
                cd_used = True
                cd_guaranteed = True
                continue
            if exe in {"rm", "rmdir", "unlink"}:
                if op_before == "|" or (cd_used and not cd_guaranteed):
                    return None
                if _tokens_have_disallowed_chars(tokens, allow_glob=True):
                    return None
                raw_targets = _extract_delete_targets(tokens)
                if not raw_targets:
                    return None
                for token in raw_targets:
                    resolved = _scratch_target(token, cwd, workspace)
                    if resolved is None:
                        return None
                    targets.append(resolved)
                continue
            if exe == "mkdir":
                if op_before == "|" or (cd_used and not cd_guaranteed):
                    return None
                if _tokens_have_disallowed_chars(tokens, allow_glob=False):
                    return None
                raw_dirs = _extract_mkdir_targets(tokens)
                if not raw_dirs:
                    return None
                for token in raw_dirs:
                    if _scratch_target(token, cwd, workspace) is None:
                        return None
                continue
            roots = (cwd,) if cd_guaranteed else (cwd, workspace)
            if _is_benign_readonly_segment(tokens, roots, workspace, outside_checks=outside_checks):
                continue
            return None
        return targets or None
    except (ValueError, OSError, RuntimeError):
        return None


def _is_protected_workspace_path(rel_parts: tuple[str, ...]) -> bool:
    if not rel_parts:
        return True
    if ".git" in rel_parts:
        return True
    if rel_parts[0] == ".cyrene" and not (len(rel_parts) >= 2 and rel_parts[1] == "scratch"):
        return True
    return False


def _workspace_mutation_target(token: str, cwd: Path, workspace: Path) -> str | None:
    if not token or token in {".", ".."}:
        return None
    path = Path(token)
    if ".." in path.parts:
        return None
    target = Path(os.path.abspath(path if path.is_absolute() else cwd / path))
    if workspace not in target.parents:
        return None
    if _is_protected_workspace_path(target.relative_to(workspace).parts):
        return None
    resolved_parent = target.parent.resolve()
    if resolved_parent != target.parent or not _within(resolved_parent, workspace):
        return None
    resolved = target.resolve()
    if workspace not in resolved.parents:
        return None
    if _is_protected_workspace_path(resolved.relative_to(workspace).parts):
        return None
    return str(resolved)


def _extract_overwrite_targets(tokens: list[str]) -> list[str] | None:
    if tokens[0] not in {"mv", "cp", "install"}:
        return None
    targets: list[str] = []
    options = True
    index = 1
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if options and token == "--":
            options = False
            continue
        if options and token.startswith("-"):
            if token in _OVERWRITE_TARGET_DIR_FLAGS:
                if index >= len(tokens):
                    return None
                targets.append(tokens[index])
                index += 1
                continue
            if token.startswith("--target-directory="):
                value = token.split("=", 1)[1]
                if not value:
                    return None
                targets.append(value)
                continue
            if token in _OVERWRITE_BOOL_LONG_FLAGS:
                continue
            if token in _OVERWRITE_VALUE_LONG_FLAGS:
                if index >= len(tokens):
                    return None
                index += 1
                continue
            if token.startswith("--") and "=" in token:
                flag_name = token.split("=", 1)[0]
                if flag_name in _OVERWRITE_VALUE_LONG_FLAGS:
                    continue
                return None
            if not token.startswith("--") and len(token) > 1:
                short = token[1:]
                if short[0] in _OVERWRITE_VALUE_SHORT_FLAGS:
                    if len(short) == 1:
                        if index >= len(tokens):
                            return None
                        index += 1
                    continue
                if all(flag in _OVERWRITE_BOOL_SHORT_FLAGS for flag in short):
                    continue
            return None
        targets.append(token)
    return targets if len(targets) >= 2 else None


def _extract_truncate_targets(tokens: list[str]) -> list[str] | None:
    if tokens[0] != "truncate":
        return None
    targets: list[str] = []
    options = True
    index = 1
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if options and token == "--":
            options = False
            continue
        if options and token.startswith("-"):
            if token in {"-c", "--no-create", "-o", "--io-blocks"}:
                continue
            if token in {"-s", "--size"}:
                if index >= len(tokens):
                    return None
                index += 1
                continue
            if token.startswith("--size=") or (token.startswith("-s") and len(token) > 2):
                continue
            if token in {"-r", "--reference"}:
                if index >= len(tokens):
                    return None
                targets.append(tokens[index])
                index += 1
                continue
            if token.startswith("--reference="):
                value = token.split("=", 1)[1]
                if not value:
                    return None
                targets.append(value)
                continue
            return None
        targets.append(token)
    return targets or None


def _workspace_destructive_targets(
    command: str,
    context: PluginContext,
    destructive_kind: str,
    outside_checks: list[str] | None = None,
) -> list[str] | None:
    """Recognize explicit, non-sensitive delete/overwrite/truncate targets inside workspace."""
    if context.workspace is None or destructive_kind not in {
        "file_delete", "file_overwrite", "file_truncate",
    }:
        return None
    try:
        workspace = Path(context.workspace).expanduser().resolve()
        segments = _split_shell_segments(command)
        if not segments:
            return None
        cwd = workspace
        cd_used = False
        cd_guaranteed = True
        targets: list[str] = []
        for idx, (op_before, tokens) in enumerate(segments):
            if op_before in {";", "||"} and cd_used:
                cd_guaranteed = False
            exe = tokens[0]
            if exe == "cd":
                next_op = segments[idx + 1][0] if idx + 1 < len(segments) else ""
                new_cwd = _resolve_cd_segment(tokens, op_before, next_op, cwd, workspace)
                if new_cwd is None:
                    return None
                cwd = new_cwd
                cd_used = True
                cd_guaranteed = True
                continue
            if exe in {"rm", "rmdir", "unlink", "mv", "cp", "install", "truncate"}:
                if op_before == "|" or (cd_used and not cd_guaranteed):
                    return None
                if _tokens_have_disallowed_chars(tokens, allow_glob=False):
                    return None
                if exe in {"rm", "rmdir", "unlink"}:
                    raw_targets = _extract_delete_targets(tokens)
                elif exe in {"mv", "cp", "install"}:
                    raw_targets = _extract_overwrite_targets(tokens)
                else:
                    raw_targets = _extract_truncate_targets(tokens)
                if not raw_targets:
                    return None
                for token in raw_targets:
                    resolved = _workspace_mutation_target(token, cwd, workspace)
                    if resolved is None:
                        return None
                    targets.append(resolved)
                continue
            if exe == "mkdir":
                if op_before == "|" or (cd_used and not cd_guaranteed):
                    return None
                if _tokens_have_disallowed_chars(tokens, allow_glob=False):
                    return None
                raw_dirs = _extract_mkdir_targets(tokens)
                if not raw_dirs:
                    return None
                for token in raw_dirs:
                    if _workspace_mutation_target(token, cwd, workspace) is None:
                        return None
                continue
            roots = (cwd,) if cd_guaranteed else (cwd, workspace)
            if _is_benign_readonly_segment(tokens, roots, workspace, outside_checks=outside_checks):
                continue
            return None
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


def _destructive_boundary(command, context, destructive):
    scratch_outside: list[str] = []
    scratch_targets = _scratch_cleanup(command, context, outside_checks=scratch_outside)
    if scratch_targets:
        return _merge_outside_verification_paths({
            "kind": "scratch_cleanup",
            "operation": "任务中间产物清理",
            "reason": "删除目标均位于当前 workspace 或其子项目的 .cyrene/scratch 内。请结合任务证据判断是否为可清理的中间产物。\n命令：" + command,
            "paths": scratch_targets,
            "requires_human": False,
            "always_review": True,
            "single_use": True,
        }, scratch_outside)
    workspace_outside: list[str] = []
    workspace_targets = _workspace_destructive_targets(
        command,
        context,
        destructive["kind"],
        outside_checks=workspace_outside,
    )
    if workspace_targets:
        return _merge_outside_verification_paths({
            "kind": "destructive_confirmation",
            "operation": destructive["operation"],
            "reason": destructive["detail"],
            "paths": workspace_targets,
            "requires_human": False,
            "single_use": False,
            "session_scope": _workspace_session_scope(destructive["kind"], context),
        }, workspace_outside)
    return {
        "kind": "destructive_confirmation",
        "operation": destructive["operation"],
        "reason": destructive["detail"],
        "requires_human": True,
        "single_use": False,
        "session_scope": _workspace_session_scope(destructive["kind"], context),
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
                "requires_human": False,
                "session_scope": _workspace_session_scope("read_elevation", context)}
    return _merge_outside_verification_paths(request, outside)


def _shell_boundary(
    arguments: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any] | None:
    command = str(arguments.get("command") or "").strip()
    destructive = _destructive_shell(command, context)
    if destructive is not None:
        return _destructive_boundary(command, context, destructive)
    if _dangerous_subshell(command):
        return {
            "kind": "subshell_elevation",
            "operation": "包含命令替换的 Shell 操作",
            "reason": f"命令包含 $() 或反引号，其展开路径无法静态验证。\n命令：{command[:240]}",
            "requires_human": False,
            "session_scope": _workspace_session_scope("subshell_elevation", context),
        }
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
            "session_scope": _workspace_session_scope("read_elevation", context),
        }
    if workspace is None:
        return {
            "kind": "write_permission_request",
            "operation": "Shell 写入/删除操作",
            "reason": command[:240],
            "requires_human": False,
            "session_scope": _workspace_session_scope("write_permission_request", context),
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
        "session_scope": _workspace_session_scope("write_permission_request", context),
    }


__all__ = ["bash_boundary", "path_boundary", "resolved_path"]
