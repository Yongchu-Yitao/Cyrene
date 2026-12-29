"""Lightweight Git-status workspace diffing for isolated Boost Git worktrees.

Avoids spawning per-worktree ``watchfiles.awatch`` handles and full-repository
``os.walk`` / SHA-256 scans when a Boost worker executes inside an isolated
worktree under ``.cyrene/worktrees/``.  Produces the exact same
``WorkspaceSnapshot`` pair consumed by :func:`build_change_set`.
"""

from __future__ import annotations

import hashlib
import logging
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from cyrene.platform.paths import CYRENE_DIR_NAME
from cyrene.workbench.workspaces.workspace_changes import (
    WorkspaceFileState,
    WorkspaceSnapshot,
    is_cyrene_managed_workspace_path,
)

logger = logging.getLogger(__name__)

_MAX_TEXT_BYTES = 1_000_000
_MAX_HASH_BYTES = 16_000_000
_WORKTREE_MARKER = f"/{CYRENE_DIR_NAME}/worktrees/"


@dataclass(frozen=True, slots=True)
class GitWorktreeBaseline:
    root: Path
    head_sha: str
    captured_at: str
    dirty_before: dict[str, WorkspaceFileState | None]


def is_isolated_git_worktree(workspace_dir: str | Path) -> bool:
    """True only for Cyrene-managed isolated Git worktrees."""
    try:
        path = Path(workspace_dir).expanduser().resolve()
    except OSError:
        return False
    posix = path.as_posix()
    return _WORKTREE_MARKER in posix and (path / ".git").is_file()


def _run_git(root: Path, *args: str, text: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(root),
        capture_output=True,
        text=text,
        check=False,
        timeout=15.0,
    )


def _state_from_bytes(data: bytes) -> WorkspaceFileState:
    digest = hashlib.sha256(data).hexdigest() if len(data) <= _MAX_HASH_BYTES else ""
    text: str | None = None
    if len(data) <= _MAX_TEXT_BYTES and b"\x00" not in data:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = None
    return WorkspaceFileState(mtime_ns=0, size=len(data), digest=digest, text=text)


def _state_from_disk(target: Path) -> WorkspaceFileState | None:
    try:
        if not target.is_file() or target.is_symlink():
            return None
        st = target.stat()
        data = target.read_bytes() if st.st_size <= _MAX_HASH_BYTES else b""
        digest = hashlib.sha256(data).hexdigest() if st.st_size <= _MAX_HASH_BYTES else ""
        text: str | None = None
        if st.st_size <= _MAX_TEXT_BYTES and b"\x00" not in data:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = None
        return WorkspaceFileState(
            mtime_ns=int(st.st_mtime_ns),
            size=int(st.st_size),
            digest=digest,
            text=text,
            ctime_ns=int(st.st_ctime_ns),
            inode=int(st.st_ino),
        )
    except OSError:
        return None


def _v2_entry_path(entry: bytes) -> str:
    tag = entry[:1]
    if tag == b"?":
        return entry[2:].decode("utf-8", errors="replace").replace("\\", "/")
    split_count = {b"1": 8, b"2": 9, b"u": 10}.get(tag)
    if split_count is None:
        return ""
    parts = entry.split(b" ", split_count)
    return parts[split_count].decode("utf-8", errors="replace").replace("\\", "/") if len(parts) > split_count else ""


def _parse_porcelain_v2_z(raw: bytes) -> tuple[str, list[str]]:
    head_sha = ""
    paths: list[str] = []
    tokens = raw.split(b"\x00")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if not entry:
            continue
        if entry.startswith(b"# "):
            if entry.startswith(b"# branch.oid "):
                oid = entry[13:].decode("ascii", errors="replace").strip()
                if oid and oid != "(initial)":
                    head_sha = oid
            continue
        rel = _v2_entry_path(entry)
        if rel and not is_cyrene_managed_workspace_path(rel):
            paths.append(rel)
        if entry[:1] == b"2" and i < len(tokens):
            orig = tokens[i].decode("utf-8", errors="replace").replace("\\", "/")
            i += 1
            if orig and not is_cyrene_managed_workspace_path(orig):
                paths.append(orig)
    return head_sha, paths


def _git_head_and_changed_paths(root: Path, base_head: str) -> tuple[str, list[str]]:
    status_proc = _run_git(root, "status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all", text=False)
    if status_proc.returncode != 0:
        raise RuntimeError(f"git status failed: {status_proc.returncode}")
    cur_head, raw_paths = _parse_porcelain_v2_z(status_proc.stdout)
    seen: set[str] = set()
    ordered: list[str] = []
    for rel in raw_paths:
        if rel not in seen:
            seen.add(rel)
            ordered.append(rel)
    if base_head and cur_head and cur_head != base_head:
        diff_proc = _run_git(root, "diff", "--name-only", "--no-renames", "-z", base_head, "HEAD", text=False)
        if diff_proc.returncode == 0:
            for token in diff_proc.stdout.split(b"\x00"):
                rel = token.decode("utf-8", errors="replace").replace("\\", "/")
                if rel and rel not in seen and not is_cyrene_managed_workspace_path(rel):
                    seen.add(rel)
                    ordered.append(rel)
    return cur_head, ordered


def _git_blob_state(root: Path, head_sha: str, rel: str) -> WorkspaceFileState | None:
    if not head_sha:
        return None
    proc = _run_git(root, "show", f"{head_sha}:{rel}", text=False)
    if proc.returncode != 0:
        return None
    return _state_from_bytes(proc.stdout)


def capture_git_worktree_baseline(workspace_dir: str | Path) -> GitWorktreeBaseline | None:
    """Capture HEAD + any pre-existing dirty files in one git subprocess."""
    try:
        root = Path(workspace_dir).expanduser().resolve()
        head_sha, dirty_paths = _git_head_and_changed_paths(root, "")
        dirty_before = {rel: _state_from_disk(root / rel) for rel in dirty_paths}
        return GitWorktreeBaseline(
            root=root,
            head_sha=head_sha,
            captured_at=datetime.now(timezone.utc).isoformat(),
            dirty_before=dirty_before,
        )
    except Exception:
        logger.debug("Git worktree baseline capture fell back for %s", workspace_dir, exc_info=True)
        return None


def finalize_git_worktree_snapshots(
    baseline: GitWorktreeBaseline,
) -> tuple[WorkspaceSnapshot, WorkspaceSnapshot]:
    """Compute minimal before/after WorkspaceSnapshots covering only changed paths."""
    _cur_head, changed_list = _git_head_and_changed_paths(baseline.root, baseline.head_sha)
    changed = set(changed_list)
    changed.update(baseline.dirty_before.keys())
    before_files: dict[str, WorkspaceFileState] = {}
    after_files: dict[str, WorkspaceFileState] = {}
    for rel in sorted(changed):
        if rel in baseline.dirty_before:
            before_state = baseline.dirty_before[rel]
        else:
            before_state = _git_blob_state(baseline.root, baseline.head_sha, rel)
        after_state = _state_from_disk(baseline.root / rel)
        if before_state is not None:
            before_files[rel] = before_state
        if after_state is not None:
            after_files[rel] = after_state
    now_iso = datetime.now(timezone.utc).isoformat()
    return (
        WorkspaceSnapshot(root=baseline.root, files=before_files, captured_at=baseline.captured_at),
        WorkspaceSnapshot(root=baseline.root, files=after_files, captured_at=now_iso),
    )


__all__ = [
    "GitWorktreeBaseline",
    "capture_git_worktree_baseline",
    "finalize_git_worktree_snapshots",
    "is_isolated_git_worktree",
]
