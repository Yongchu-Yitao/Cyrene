"""Target extraction and path classification helpers for Bash permission boundaries."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable, Mapping

from .shell_segments import ShellSegment, normalize_executable

_VAR_REF_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
_SIMPLE_BRACE_RE = re.compile(r"^([^{}]*)\{([A-Za-z0-9_.-]+(?:,[A-Za-z0-9_.-]+)+)\}([^{}]*)$")
_MAX_BRACE_ALTERNATIVES = 16


GLOB_CHARS = "*?[]"
DISALLOWED_BOUNDED_TOKEN_CHARS = "~$`{}<>|;\n\r\\"

_RM_SHORT_FLAGS = frozenset({"f", "r", "R", "v", "d"})
_RM_LONG_FLAGS = frozenset({"--force", "--recursive", "--verbose", "--dir"})
_RMDIR_SHORT_FLAGS = frozenset({"p", "v"})
_RMDIR_LONG_FLAGS = frozenset({"--parents", "--verbose", "--ignore-fail-on-non-empty"})
_OVERWRITE_BOOL_SHORT_FLAGS = frozenset({
    "f", "n", "v", "r", "R", "a", "p", "d", "i", "u", "b", "T", "D", "C", "L", "P", "H",
})
_OVERWRITE_BOOL_LONG_FLAGS = frozenset({
    "--force", "--verbose", "--recursive", "--archive", "--no-clobber",
    "--update", "--parents", "--no-target-directory", "--backup", "--preserve",
})
_OVERWRITE_VALUE_SHORT_FLAGS = frozenset({"S", "m", "o", "g"})
_OVERWRITE_VALUE_LONG_FLAGS = frozenset({
    "--suffix", "--mode", "--owner", "--group", "--backup", "--preserve",
})
_OVERWRITE_TARGET_DIR_FLAGS = frozenset({"-t", "--target-directory"})

_TEST_OPERATORS = frozenset({
    "-e", "-f", "-d", "-r", "-w", "-x", "-s", "-L", "-h",
    "-b", "-c", "-p", "-S", "-u", "-g", "-k", "-O", "-G", "-N", "-t",
    "-z", "-n", "=", "==", "!=",
    "-eq", "-ne", "-lt", "-le", "-gt", "-ge",
    "-nt", "-ot", "-ef", "!", "-a", "-o", "(", ")", "--",
})
_TEST_FILE_UNARY_OPERATORS = frozenset({
    "-e", "-f", "-d", "-r", "-w", "-x", "-s", "-L", "-h",
    "-b", "-c", "-p", "-S", "-u", "-g", "-k", "-O", "-G", "-N",
})
_TEST_FILE_BINARY_OPERATORS = frozenset({"-nt", "-ot", "-ef"})

_GREP_VALUE_SHORT_FLAGS = frozenset({"e", "f", "m", "A", "B", "C", "D", "d", "g", "t", "T", "M"})
_GREP_VALUE_LONG_FLAGS = frozenset({
    "--regexp", "--file", "--max-count", "--after-context", "--before-context",
    "--context", "--devices", "--directories", "--include", "--exclude",
    "--exclude-dir", "--exclude-from", "--glob", "--iglob", "--type", "--type-not",
    "--max-depth", "--color", "--colour", "--binary-files", "--label",
})
_GREP_PATTERN_FLAGS = frozenset({"-e", "--regexp", "-f", "--file"})
_FIND_LEADING_FLAGS = frozenset({"-H", "-L", "-P", "-E", "-X", "-s", "-d", "-x"})
_SIMPLE_READ_COMMANDS = frozenset({
    "ls", "stat", "cat", "head", "tail", "wc", "du", "file", "less", "more", "sed",
})
_SIMPLE_READ_VALUE_FLAGS: dict[str, frozenset[str]] = {
    "head": frozenset({"-n", "-c"}),
    "tail": frozenset({"-n", "-c"}),
    "stat": frozenset({"-f", "-t", "-c", "--format", "--printf"}),
    "du": frozenset({"-d", "--max-depth", "-I", "-B", "--block-size"}),
    "sed": frozenset({"-e", "-f", "-i"}),
    "ls": frozenset({"-w", "-T", "--color", "--time-style", "--sort", "--format"}),
    "file": frozenset({"-m", "-F", "-e"}),
}
_SENSITIVE_HOME_DIRS = frozenset({".ssh", ".aws", ".gnupg", ".kube"})
_SENSITIVE_FILENAMES = frozenset({
    ".netrc", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "credentials",
})
_BROAD_TOP_LEVEL_NAMES = frozenset({
    "users", "home", "system", "library", "volumes", "applications",
    "private", "var", "usr", "etc", "opt", "bin", "sbin", "dev", "proc", "sys",
})
_TEMP_ROOT_NAMES = frozenset({"/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp"})


def within_root(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def tokens_have_disallowed_chars(tokens: Iterable[str], *, allow_glob: bool) -> bool:
    disallowed = (
        DISALLOWED_BOUNDED_TOKEN_CHARS
        if allow_glob
        else (DISALLOWED_BOUNDED_TOKEN_CHARS + GLOB_CHARS)
    )
    return any(any(ch in token for ch in disallowed) for token in tokens)


def expand_safe_home(token: str) -> str | None:
    """Expand ``~``, ``$HOME``, and ``${HOME}``; reject any other shell variable."""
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


def is_sensitive_read_path(path: Path) -> bool:
    """Return True for private credential directories/files outside workspace."""
    resolved = path.resolve()
    home = Path.home().resolve()
    if within_root(resolved, home) and resolved != home:
        rel_parts = resolved.relative_to(home).parts
        if rel_parts and rel_parts[0] in _SENSITIVE_HOME_DIRS:
            return True
        if len(rel_parts) >= 2 and rel_parts[0] == "Library" and rel_parts[1] == "Keychains":
            return True
    return resolved.name in _SENSITIVE_FILENAMES


def is_broad_read_root(path: Path) -> bool:
    """Return True for broad/sensitive roots where recursive scans need gating."""
    resolved = path.resolve()
    home = Path.home().resolve()
    if resolved == Path(resolved.anchor) or resolved == home:
        return True
    if str(resolved) in _TEMP_ROOT_NAMES or str(path) in _TEMP_ROOT_NAMES:
        return False
    return resolved.is_absolute() and len(resolved.parts) == 2 and resolved.parts[1].lower() in _BROAD_TOP_LEVEL_NAMES


def is_valid_scratch_root(root: Path, workspace: Path) -> bool:
    return (
        root.name == "scratch"
        and root.parent.name == ".cyrene"
        and workspace in root.parents
        and not root.is_symlink()
        and root.resolve() == root
    )


def _find_scratch_root(path: Path, workspace: Path) -> Path | None:
    if is_valid_scratch_root(path, workspace):
        return path
    return next(
        (parent for parent in path.parents if is_valid_scratch_root(parent, workspace)),
        None,
    )


def is_empty_cyrene_rmdir_target(token: str, cwd: Path, workspace: Path) -> bool:
    """Allow ``rmdir .cyrene`` (empty-only) inside workspace; never ``rm -rf .cyrene``."""
    if not token or any(ch in token for ch in GLOB_CHARS):
        return False
    path = Path(token)
    if ".." in path.parts:
        return False
    target = Path(os.path.abspath(path if path.is_absolute() else cwd / path))
    return (
        target.name == ".cyrene"
        and workspace in target.parents
        and not target.is_symlink()
        and target.resolve() == target
    )


def _resolve_scratch_glob(token: str, cwd: Path, workspace: Path) -> str | None:
    stripped = token.rstrip("/")
    if not stripped:
        return None
    parent_text, sep, name = stripped.rpartition("/")
    if any(ch in parent_text for ch in GLOB_CHARS) or not name or name in {".", ".."} or name.startswith("."):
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


def resolve_scratch_target(token: str, cwd: Path, workspace: Path) -> str | None:
    """Resolve *token* if and only if it stays strictly inside a valid ``.cyrene/scratch``."""
    if not token or token in {".", ".."}:
        return None
    if any(ch in token for ch in GLOB_CHARS):
        return _resolve_scratch_glob(token, cwd, workspace)
    path = Path(token)
    target = Path(os.path.abspath(path if path.is_absolute() else cwd / path))
    if target.name == "scratch" and target.parent.name == ".cyrene":
        return str(target) if is_valid_scratch_root(target, workspace) else None
    root = next(
        (parent for parent in target.parents if is_valid_scratch_root(parent, workspace)),
        None,
    )
    if root is None:
        return None
    resolved_parent = target.parent.resolve()
    if resolved_parent != root and root not in resolved_parent.parents:
        return None
    resolved = target.resolve()
    return str(resolved) if root in resolved.parents else None


def _is_protected_workspace_path(rel_parts: tuple[str, ...]) -> bool:
    if not rel_parts or ".git" in rel_parts:
        return True
    return rel_parts[0] == ".cyrene" and not (len(rel_parts) >= 2 and rel_parts[1] == "scratch")


def resolve_workspace_mutation_target(token: str, cwd: Path, workspace: Path) -> str | None:
    """Resolve an explicit non-sensitive target strictly inside *workspace*."""
    if not token or token in {".", ".."} or any(ch in token for ch in GLOB_CHARS):
        return None
    path = Path(token)
    if ".." in path.parts:
        return None
    target = Path(os.path.abspath(path if path.is_absolute() else cwd / path))
    if workspace not in target.parents or _is_protected_workspace_path(target.relative_to(workspace).parts):
        return None
    resolved_parent = target.parent.resolve()
    if resolved_parent != target.parent or not within_root(resolved_parent, workspace):
        return None
    resolved = target.resolve()
    if workspace not in resolved.parents or _is_protected_workspace_path(resolved.relative_to(workspace).parts):
        return None
    return str(resolved)


def _is_bounded_temp_glob_name(name: str) -> bool:
    if not name or name in {".", ".."} or name.startswith("."):
        return False
    first_glob = min((name.find(ch) for ch in GLOB_CHARS if ch in name), default=-1)
    if first_glob < 3:
        return False
    return all(ch.isalnum() or ch in {"_", "-", "."} for ch in name[:first_glob])


def substitute_literal_vars(token: str, literal_vars: Mapping[str, str]) -> str | None:
    """Substitute ``$VAR`` / ``${VAR}`` only when every variable is a known literal."""
    if "$" not in token:
        return token
    expanded = expand_safe_home(token)
    if expanded is not None:
        return expanded
    if not literal_vars:
        return None
    missing = False

    def replace(match: re.Match[str]) -> str:
        nonlocal missing
        name = match.group(1) or match.group(2)
        if name == "HOME":
            return str(Path.home().resolve())
        if name not in literal_vars:
            missing = True
            return match.group(0)
        return literal_vars[name]

    result = _VAR_REF_RE.sub(replace, token)
    if missing or "$" in result:
        return None
    return result


def expand_simple_braces(token: str) -> list[str] | None:
    """Expand a single flat ``{a,b}`` brace group with safe filename alternatives."""
    if "{" not in token and "}" not in token:
        return [token]
    match = _SIMPLE_BRACE_RE.match(token)
    if not match:
        return None
    prefix, body, suffix = match.groups()
    parts = body.split(",")
    if len(parts) > _MAX_BRACE_ALTERNATIVES or any(part in {".", ".."} for part in parts):
        return None
    return [f"{prefix}{part}{suffix}" for part in parts]


def _resolve_temp_glob(
    expanded: str,
    cwd: Path,
    temp_roots: tuple[Path, ...],
) -> str | None:
    parent_text, sep, name = expanded.rstrip("/").rpartition("/")
    if any(ch in parent_text for ch in GLOB_CHARS) or not _is_bounded_temp_glob_name(name):
        return None
    if sep:
        raw_parent = Path(parent_text or "/")
        base_dir = Path(os.path.abspath(raw_parent if raw_parent.is_absolute() else cwd / raw_parent))
    else:
        base_dir = cwd
    resolved_base = base_dir.resolve()
    if not any(within_root(resolved_base, root) for root in temp_roots):
        return None
    return f"{resolved_base}/{name}"


def resolve_temp_mutation_target(
    token: str,
    cwd: Path,
    temp_roots: tuple[Path, ...],
    *,
    allow_prefixed_glob: bool = True,
) -> str | None:
    """Resolve a specific named item strictly below ``/tmp`` or app temp dirs."""
    if not token or token in {".", ".."}:
        return None
    expanded = expand_safe_home(token)
    if expanded is None:
        return None
    raw_path = Path(expanded)
    if ".." in raw_path.parts:
        return None
    if any(ch in expanded for ch in GLOB_CHARS):
        return _resolve_temp_glob(expanded, cwd, temp_roots) if allow_prefixed_glob else None
    target = Path(os.path.abspath(raw_path if raw_path.is_absolute() else cwd / raw_path))
    resolved = target.resolve()
    matched_root = next((root for root in temp_roots if root in resolved.parents), None)
    if matched_root is None:
        return None
    resolved_parent = target.parent.resolve()
    if resolved_parent != matched_root and matched_root not in resolved_parent.parents:
        return None
    return str(resolved)


def extract_delete_targets(tokens: tuple[str, ...]) -> list[str] | None:
    executable = normalize_executable(tokens[0])
    if executable not in {"rm", "rmdir", "unlink"}:
        return None
    targets: list[str] = []
    options = True
    for token in tokens[1:]:
        if options and token == "--":
            options = False
            continue
        if options and token.startswith("-"):
            if executable == "rm" and (
                token in _RM_LONG_FLAGS
                or (not token.startswith("--") and len(token) > 1 and all(f in _RM_SHORT_FLAGS for f in token[1:]))
            ):
                continue
            if executable == "rmdir" and (
                token in _RMDIR_LONG_FLAGS
                or (not token.startswith("--") and len(token) > 1 and all(f in _RMDIR_SHORT_FLAGS for f in token[1:]))
            ):
                continue
            return None
        targets.append(token)
    return targets or None


def _consume_overwrite_flag(tokens: tuple[str, ...], idx: int) -> tuple[int, str | None] | None:
    token = tokens[idx]
    if token in _OVERWRITE_TARGET_DIR_FLAGS:
        return (idx + 2, tokens[idx + 1]) if idx + 1 < len(tokens) else None
    if token.startswith("--target-directory="):
        value = token.split("=", 1)[1]
        return (idx + 1, value) if value else None
    if token in _OVERWRITE_BOOL_LONG_FLAGS:
        return idx + 1, None
    if token in _OVERWRITE_VALUE_LONG_FLAGS:
        return (idx + 2, None) if idx + 1 < len(tokens) else None
    if token.startswith("--") and "=" in token:
        return (idx + 1, None) if token.split("=", 1)[0] in _OVERWRITE_VALUE_LONG_FLAGS else None
    if not token.startswith("--") and len(token) > 1:
        short = token[1:]
        if short[0] in _OVERWRITE_VALUE_SHORT_FLAGS:
            if len(short) == 1:
                return (idx + 2, None) if idx + 1 < len(tokens) else None
            return idx + 1, None
        if all(f in _OVERWRITE_BOOL_SHORT_FLAGS for f in short):
            return idx + 1, None
    return None


def extract_overwrite_args(tokens: tuple[str, ...]) -> tuple[list[str], list[str]] | None:
    """Return ``(sources, destinations)`` for ``mv``, ``cp``, or ``install``."""
    if normalize_executable(tokens[0]) not in {"mv", "cp", "install"}:
        return None
    positional: list[str] = []
    target_dir: str | None = None
    options = True
    idx = 1
    while idx < len(tokens):
        token = tokens[idx]
        if options and token == "--":
            options = False
            idx += 1
            continue
        if options and token.startswith("-"):
            consumed = _consume_overwrite_flag(tokens, idx)
            if consumed is None:
                return None
            idx, maybe_dir = consumed
            if maybe_dir is not None:
                target_dir = maybe_dir
            continue
        positional.append(token)
        idx += 1
    if target_dir is not None:
        return (positional, [target_dir]) if positional else None
    return (positional[:-1], [positional[-1]]) if len(positional) >= 2 else None


def extract_truncate_targets(tokens: tuple[str, ...]) -> list[str] | None:
    if normalize_executable(tokens[0]) != "truncate":
        return None
    targets: list[str] = []
    options = True
    idx = 1
    while idx < len(tokens):
        token = tokens[idx]
        idx += 1
        if options and token == "--":
            options = False
            continue
        if options and token.startswith("-"):
            if token in {"-c", "--no-create", "-o", "--io-blocks"} or token.startswith(("--size=", "--reference=")) or (token.startswith("-s") and len(token) > 2):
                continue
            if token in {"-s", "--size", "-r", "--reference"} and idx < len(tokens):
                idx += 1
                continue
            return None
        targets.append(token)
    return targets or None


def _extract_depth_flag(tokens: tuple[str, ...], flags: frozenset[str]) -> int | None:
    for idx, tok in enumerate(tokens[1:], start=1):
        if tok in flags and idx + 1 < len(tokens) and tokens[idx + 1].isdigit():
            return int(tokens[idx + 1])
        for prefix in flags:
            if prefix.startswith("--") and tok.startswith(f"{prefix}="):
                val = tok.split("=", 1)[1]
                if val.isdigit():
                    return int(val)
    return None


def _has_recursive_flag(tokens: tuple[str, ...], long_flags: frozenset[str], short_chars: str) -> bool:
    for tok in tokens[1:]:
        if tok == "--":
            break
        if tok in long_flags:
            return True
        if tok.startswith("-") and not tok.startswith("--") and any(ch in tok[1:] for ch in short_chars):
            return True
    return False


def _is_segment_recursive(exe: str, tokens: tuple[str, ...]) -> bool:
    if exe == "find":
        depth = _extract_depth_flag(tokens, frozenset({"-maxdepth"}))
        return depth is None or depth >= 2
    if exe == "du":
        if any(tok in {"-s", "--summarize"} for tok in tokens[1:]):
            return False
        depth = _extract_depth_flag(tokens, frozenset({"-d", "--max-depth"}))
        return depth is None or depth >= 2
    if exe == "rg":
        depth = _extract_depth_flag(tokens, frozenset({"--max-depth"}))
        return depth is None or depth >= 2
    if exe == "ls":
        return _has_recursive_flag(tokens, frozenset({"--recursive"}), "R")
    if exe == "grep":
        return _has_recursive_flag(tokens, frozenset({"--recursive", "--dereference-recursive"}), "rR")
    return False


def _step_grep_flag(tok: str) -> tuple[bool, int]:
    """Return ``(supplies_pattern, extra_tokens_consumed)`` for a grep flag."""
    if tok in _GREP_PATTERN_FLAGS:
        return True, 1
    if tok.startswith(("--regexp=", "--file=")):
        return True, 0
    if tok in _GREP_VALUE_LONG_FLAGS:
        return False, 1
    if tok.startswith("--"):
        return False, 0
    if tok[1] in {"e", "f"}:
        return True, 1 if len(tok) == 2 else 0
    if len(tok) == 2 and tok[1] in _GREP_VALUE_SHORT_FLAGS:
        return False, 1
    return False, 0


def _extract_grep_paths(tokens: tuple[str, ...]) -> list[str]:
    has_pattern = False
    paths: list[str] = []
    options = True
    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        idx += 1
        if options and tok == "--":
            options = False
            continue
        if options and tok.startswith("-") and len(tok) > 1:
            supplied, extra = _step_grep_flag(tok)
            has_pattern = has_pattern or supplied
            idx += extra
            continue
        if not has_pattern:
            has_pattern = True
            continue
        paths.append(tok)
    return paths


def _extract_find_paths(tokens: tuple[str, ...]) -> list[str]:
    paths: list[str] = []
    idx = 1
    while idx < len(tokens) and tokens[idx] in _FIND_LEADING_FLAGS:
        idx += 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok.startswith("-") or tok in {"(", ")", "!", ","}:
            break
        paths.append(tok)
        idx += 1
    return paths


def _extract_simple_read_paths(exe: str, tokens: tuple[str, ...]) -> list[str]:
    value_flags = _SIMPLE_READ_VALUE_FLAGS.get(exe, frozenset())
    paths: list[str] = []
    options = True
    skip_script_for_sed = exe == "sed"
    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        idx += 1
        if options and tok == "--":
            options = False
            continue
        if options and tok.startswith("-") and len(tok) > 1:
            if tok in value_flags:
                if exe == "sed" and tok in {"-e", "-f"}:
                    skip_script_for_sed = False
                idx += 1
            continue
        if skip_script_for_sed:
            skip_script_for_sed = False
            continue
        paths.append(tok)
    return paths


def _resolve_read_var_token(
    token: str,
    literal_vars: Mapping[str, str],
) -> str | None:
    sub = substitute_literal_vars(token, literal_vars)
    if sub is None:
        return None
    return expand_safe_home(sub) if sub.startswith("~") else sub


def _is_foreign_tilde(token: str) -> bool:
    return token.startswith("~") and token != "~" and not token.startswith("~/")


def _inspect_test_paths(
    tokens: tuple[str, ...],
    literal_vars: Mapping[str, str],
) -> tuple[bool, list[str], list[str]]:
    args = list(tokens[1:])
    if tokens[0] == "[":
        if not args or args[-1] != "]":
            return False, [], []
        args = args[:-1]
    paths: list[str] = []
    foreign: list[str] = []
    prev_op = ""
    for idx, tok in enumerate(args):
        if tok in _TEST_OPERATORS:
            prev_op = tok
            continue
        if tok.startswith("-") and prev_op not in {"=", "==", "!=", "-z", "-n"}:
            return False, [], foreign
        next_op = args[idx + 1] if idx + 1 < len(args) else ""
        resolved = _resolve_read_var_token(tok, literal_vars)
        check_tok = resolved if resolved is not None else tok
        is_path = (
            prev_op in _TEST_FILE_UNARY_OPERATORS
            or prev_op in _TEST_FILE_BINARY_OPERATORS
            or next_op in _TEST_FILE_BINARY_OPERATORS
            or check_tok in {".", ".."}
            or check_tok.startswith(("/", "~", "./", "../", "$HOME", "${HOME}"))
            or "/" in check_tok
        )
        prev_op = ""
        if not is_path:
            if "$" in tok and resolved is None:
                return False, [], foreign
            continue
        if _is_foreign_tilde(tok):
            foreign.append(tok)
            continue
        if resolved is None:
            return False, [], foreign
        paths.append(resolved)
    return True, paths, foreign


def _extract_segment_read_operands(
    segment: ShellSegment,
    literal_vars: Mapping[str, str],
) -> tuple[bool, list[str], list[str], bool, bool]:
    """Return ``(ok, raw_paths, foreign_tildes, recursive, path_like_only)`` for *segment*."""
    if not segment.tokens:
        return True, [], [], False, False
    exe = normalize_executable(segment.tokens[0])
    if exe in {"test", "["}:
        ok, paths, foreign = _inspect_test_paths(segment.tokens, literal_vars)
        return ok, paths, foreign, False, False
    if exe in {"grep", "rg"}:
        return True, _extract_grep_paths(segment.tokens), [], _is_segment_recursive(exe, segment.tokens), True
    if exe == "find":
        return True, _extract_find_paths(segment.tokens), [], _is_segment_recursive(exe, segment.tokens), False
    if exe in _SIMPLE_READ_COMMANDS:
        path_only = exe in {"sed", "wc", "head", "tail"}
        return True, _extract_simple_read_paths(exe, segment.tokens), [], _is_segment_recursive(exe, segment.tokens), path_only
    return True, [], [], False, False


def _classify_read_token(
    token: str,
    roots: tuple[Path, ...],
    workspace: Path | None,
    literal_vars: Mapping[str, str],
    *,
    recursive: bool,
    outside: list[str],
    broad: list[tuple[str, Path]],
    sensitive: list[str],
) -> bool:
    if _is_foreign_tilde(token):
        if token not in sensitive:
            sensitive.append(token)
        return True
    expanded = _resolve_read_var_token(token, literal_vars)
    if expanded is None:
        return not ("$" in token or token.startswith("~"))
    if expanded.rstrip("/") == os.devnull:
        return True
    candidate = Path(expanded)
    for root in roots:
        raw_path = Path(os.path.abspath(candidate if candidate.is_absolute() else root / candidate))
        entry_path = raw_path.parent.resolve() / raw_path.name
        resolved = raw_path.resolve()
        if workspace is not None and within_root(entry_path, workspace) and within_root(resolved, workspace):
            continue
        reported = str(entry_path if workspace is not None and not within_root(entry_path, workspace) else resolved)
        if is_sensitive_read_path(resolved):
            if reported not in sensitive:
                sensitive.append(reported)
        elif recursive and is_broad_read_root(resolved):
            if all(existing != resolved for _, existing in broad):
                broad.append((token, resolved))
        elif reported not in outside:
            outside.append(reported)
    return True


def inspect_segment_reads(
    segment: ShellSegment,
    roots: tuple[Path, ...],
    workspace: Path | None,
    literal_vars: Mapping[str, str] | None = None,
) -> tuple[bool, list[str], list[tuple[str, Path]], list[str]]:
    """Inspect filesystem reads in *segment*."""
    vars_map = literal_vars or {}
    ok, raw_paths, foreign_tildes, recursive, path_only = _extract_segment_read_operands(segment, vars_map)
    sensitive: list[str] = list(foreign_tildes)
    if not ok or not raw_paths:
        return ok, [], [], sensitive
    outside: list[str] = []
    broad: list[tuple[str, Path]] = []
    for token in raw_paths:
        if not token:
            continue
        resolved_tok = _resolve_read_var_token(token, vars_map)
        check_tok = resolved_tok if resolved_tok is not None else token
        if path_only and not (
            check_tok in {".", ".."}
            or check_tok.startswith(("/", "~", "./", "../", "$HOME", "${HOME}"))
            or "/" in check_tok
        ):
            continue
        if not _classify_read_token(
            token, roots, workspace, vars_map,
            recursive=recursive, outside=outside, broad=broad, sensitive=sensitive,
        ):
            return False, [], [], sensitive
    return True, outside, broad, sensitive


__all__ = [
    "DISALLOWED_BOUNDED_TOKEN_CHARS",
    "GLOB_CHARS",
    "expand_safe_home",
    "expand_simple_braces",
    "extract_delete_targets",
    "extract_overwrite_args",
    "extract_truncate_targets",
    "inspect_segment_reads",
    "is_broad_read_root",
    "is_empty_cyrene_rmdir_target",
    "is_sensitive_read_path",
    "is_valid_scratch_root",
    "resolve_scratch_target",
    "resolve_temp_mutation_target",
    "resolve_workspace_mutation_target",
    "substitute_literal_vars",
    "tokens_have_disallowed_chars",
    "within_root",
]
