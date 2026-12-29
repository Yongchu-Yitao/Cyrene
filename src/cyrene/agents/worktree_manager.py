"""Git Worktree isolation and lossless auto-merge manager for Swarm / Boost tasks.

Lifecycle:
* Non-Git directories fall back gracefully to the shared workspace path
  (``is_isolated=False``) without failing.
* Git repositories create one isolated worktree per coding task under
  ``<repo_root>/.cyrene/worktrees/<group_id>/<task_key>`` on branch
  ``cyrene/swarm/<group_id>/<task_key>`` forked from ``HEAD``.
* ``.cyrene/worktrees/`` is added to ``.git/info/exclude`` so the user's
  tracked ``.gitignore`` is never modified.
* Merges are serialized per repository via an ``asyncio.Lock`` and use
  ``git merge --no-ff``.
* **Dirty Tree Protection**: if the user's main worktree has uncommitted
  changes when merging, the manager runs ``git stash push -u`` ->
  ``git merge --no-ff`` -> ``git stash pop``.  If either the merge or the
  stash pop conflicts, it immediately aborts/resets to restore the user's
  exact uncommitted changes untouched, keeps the task branch intact, and
  returns ``status="dirty_conflict"`` for the Commander / user to handle.
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9._-]+")
_REPO_LOCKS: dict[str, asyncio.Lock] = {}
_EXCLUDED_REPOS: set[str] = set()
_PRUNED_GROUPS: set[tuple[str, str]] = set()


def _repo_lock(repo_root: str) -> asyncio.Lock:
    key = str(Path(repo_root).resolve())
    lock = _REPO_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _REPO_LOCKS[key] = lock
    return lock


def _safe_segment(value: str, fallback: str) -> str:
    cleaned = _SAFE_SEGMENT_RE.sub("-", str(value or "").strip()).strip("-.")
    return (cleaned[:60] or fallback)


def _run_git(args: list[str], *, cwd: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


@dataclass(frozen=True)
class WorktreeLease:
    """Description of one task's workspace allocation."""

    is_isolated: bool
    workspace_path: str
    worktree_path: str
    repo_root: str = ""
    branch_name: str = ""
    base_commit: str = ""
    group_id: str = ""
    task_key: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "isIsolated": self.is_isolated,
            "workspacePath": self.workspace_path,
            "worktreePath": self.worktree_path,
            "repoRoot": self.repo_root,
            "branchName": self.branch_name,
            "baseCommit": self.base_commit,
            "groupId": self.group_id,
            "taskKey": self.task_key,
        }


@dataclass(frozen=True)
class MergeResult:
    """Outcome of merging a task worktree branch back into the main branch."""

    status: str  # merged | up_to_date | conflict | dirty_conflict | skipped_non_git | failed
    branch_name: str = ""
    merge_commit: str = ""
    conflict_files: list[str] = field(default_factory=list)
    stashed_restored: bool = False
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "branchName": self.branch_name,
            "mergeCommit": self.merge_commit,
            "conflictFiles": list(self.conflict_files),
            "stashedRestored": self.stashed_restored,
            "message": self.message,
        }


def find_git_repo_root(workspace_path: str | Path) -> str | None:
    """Return canonical Git top-level directory, or ``None`` if not a Git repo."""
    raw = str(workspace_path or "").strip()
    if not raw:
        return None
    target = Path(raw)
    if not target.exists() or not shutil.which("git"):
        return None
    proc = _run_git(["rev-parse", "--show-toplevel"], cwd=target)
    if proc.returncode != 0:
        return None
    root = proc.stdout.strip()
    if not root:
        return None
    # Verify repository has at least one commit (HEAD exists).
    head = _run_git(["rev-parse", "--verify", "HEAD"], cwd=root)
    if head.returncode != 0:
        return None
    return str(Path(root).resolve())


def _ensure_git_exclude(repo_root: str) -> None:
    """Add ``.cyrene/worktrees/`` to ``.git/info/exclude`` idempotently."""
    if repo_root in _EXCLUDED_REPOS:
        return
    common_dir = _run_git(["rev-parse", "--git-common-dir"], cwd=repo_root)
    if common_dir.returncode != 0 or not common_dir.stdout.strip():
        return
    git_dir = Path(common_dir.stdout.strip())
    if not git_dir.is_absolute():
        git_dir = (Path(repo_root) / git_dir).resolve()
    exclude_path = git_dir / "info" / "exclude"
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    entry = ".cyrene/worktrees/"
    existing = exclude_path.read_text(encoding="utf-8", errors="replace") if exclude_path.exists() else ""
    lines = [line.strip() for line in existing.splitlines()]
    if entry not in lines:
        prefix = "" if not existing or existing.endswith("\n") else "\n"
        exclude_path.write_text(existing + prefix + entry + "\n", encoding="utf-8")
    _EXCLUDED_REPOS.add(repo_root)


def _create_worktree_sync(
    workspace_path: str,
    group_id: str,
    task_key: str,
    *,
    base_ref: str = "HEAD",
    repo_root: str | None = None,
    base_commit: str = "",
) -> WorktreeLease:
    resolved_root = repo_root or find_git_repo_root(workspace_path)
    if not resolved_root:
        return WorktreeLease(
            is_isolated=False,
            workspace_path=str(workspace_path),
            worktree_path=str(workspace_path),
            group_id=group_id,
            task_key=task_key,
        )
    _ensure_git_exclude(resolved_root)
    if not base_commit:
        base_proc = _run_git(["rev-parse", "--verify", base_ref], cwd=resolved_root)
        if base_proc.returncode != 0:
            return WorktreeLease(
                is_isolated=False,
                workspace_path=str(workspace_path),
                worktree_path=str(workspace_path),
                repo_root=resolved_root,
                group_id=group_id,
                task_key=task_key,
            )
        base_commit = base_proc.stdout.strip()
    safe_group = _safe_segment(group_id, "group")
    safe_task = _safe_segment(task_key, "task")
    branch_name = f"cyrene/swarm/{safe_group}/{safe_task}"
    wt_dir = Path(resolved_root) / ".cyrene" / "worktrees" / safe_group / safe_task
    wt_dir.parent.mkdir(parents=True, exist_ok=True)

    # Reuse if this exact worktree already exists (e.g., retry or restart).
    if wt_dir.is_dir() and (wt_dir / ".git").exists():
        return WorktreeLease(
            is_isolated=True,
            workspace_path=str(workspace_path),
            worktree_path=str(wt_dir),
            repo_root=resolved_root,
            branch_name=branch_name,
            base_commit=base_commit,
            group_id=group_id,
            task_key=task_key,
        )

    # Prune stale worktree metadata at most once per (repo_root, group_id).
    prune_key = (resolved_root, safe_group)
    if prune_key not in _PRUNED_GROUPS:
        _run_git(["worktree", "prune"], cwd=resolved_root)
        if len(_PRUNED_GROUPS) >= 256:
            _PRUNED_GROUPS.clear()
        _PRUNED_GROUPS.add(prune_key)
    proc = _run_git(["worktree", "add", "-b", branch_name, str(wt_dir), base_commit], cwd=resolved_root)
    if proc.returncode != 0 and "already exists" in proc.stderr:
        proc = _run_git(["worktree", "add", str(wt_dir), branch_name], cwd=resolved_root)
    if proc.returncode != 0:
        logger.warning(
            "Failed to create Git worktree %s (%s); falling back to shared workspace",
            wt_dir,
            proc.stderr.strip(),
        )
        return WorktreeLease(
            is_isolated=False,
            workspace_path=str(workspace_path),
            worktree_path=str(workspace_path),
            repo_root=resolved_root,
            group_id=group_id,
            task_key=task_key,
        )
    return WorktreeLease(
        is_isolated=True,
        workspace_path=str(workspace_path),
        worktree_path=str(wt_dir),
        repo_root=resolved_root,
        branch_name=branch_name,
        base_commit=base_commit,
        group_id=group_id,
        task_key=task_key,
    )


def _commit_worktree_changes_sync(lease: WorktreeLease, commit_message: str) -> bool:
    """Commit any uncommitted worktree changes onto the task branch."""
    if not lease.is_isolated or not Path(lease.worktree_path).is_dir():
        return False
    status = _run_git(["status", "--porcelain"], cwd=lease.worktree_path)
    if status.returncode != 0 or not status.stdout.strip():
        return False
    add_proc = _run_git(["add", "-A"], cwd=lease.worktree_path)
    if add_proc.returncode != 0:
        return False
    msg = commit_message.strip() or f"swarm({lease.task_key or 'task'}): apply task changes"
    commit_proc = _run_git(
        [
            "-c", "user.name=Cyrene Swarm",
            "-c", "user.email=swarm@cyrene.local",
            "commit", "-m", msg,
        ],
        cwd=lease.worktree_path,
    )
    return commit_proc.returncode == 0


def _conflict_files_sync(repo_root: str) -> list[str]:
    proc = _run_git(["diff", "--name-only", "--diff-filter=U"], cwd=repo_root)
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _merge_worktree_sync(lease: WorktreeLease, *, commit_message: str = "") -> MergeResult:
    if not lease.is_isolated or not lease.repo_root or not lease.branch_name:
        return MergeResult(status="skipped_non_git", message="Non-Git workspace; no merge needed.")

    _commit_worktree_changes_sync(lease, commit_message)

    # Verify branch has commits not already in current HEAD.
    ahead = _run_git(["rev-list", "--count", f"HEAD..{lease.branch_name}"], cwd=lease.repo_root)
    if ahead.returncode != 0:
        return MergeResult(
            status="failed",
            branch_name=lease.branch_name,
            message=ahead.stderr.strip() or "Unable to inspect task branch",
        )
    if int(ahead.stdout.strip() or "0") == 0:
        return MergeResult(
            status="up_to_date",
            branch_name=lease.branch_name,
            message="Task branch has no new commits to merge.",
        )

    orig_head = _run_git(["rev-parse", "HEAD"], cwd=lease.repo_root).stdout.strip()
    dirty_status = _run_git(["status", "--porcelain"], cwd=lease.repo_root)
    is_dirty = bool(dirty_status.stdout.strip())

    stash_ref = ""
    if is_dirty:
        stash_before = _run_git(["rev-parse", "--verify", "refs/stash"], cwd=lease.repo_root).stdout.strip()
        stash_msg = f"cyrene-swarm-autostash-{_safe_segment(lease.task_key, 'task')}"
        stash_proc = _run_git(["stash", "push", "-u", "-m", stash_msg], cwd=lease.repo_root)
        if stash_proc.returncode != 0:
            return MergeResult(
                status="failed",
                branch_name=lease.branch_name,
                message=f"Could not stash uncommitted changes: {stash_proc.stderr.strip()}",
            )
        stash_after = _run_git(["rev-parse", "--verify", "refs/stash"], cwd=lease.repo_root).stdout.strip()
        if stash_after and stash_after != stash_before:
            stash_ref = "stash@{0}"

    merge_msg = commit_message.strip() or f"Merge {lease.branch_name}"
    merge_proc = _run_git(
        [
            "-c", "user.name=Cyrene Swarm",
            "-c", "user.email=swarm@cyrene.local",
            "merge", "--no-ff", "-m", merge_msg, lease.branch_name,
        ],
        cwd=lease.repo_root,
    )
    if merge_proc.returncode != 0:
        conflicts = _conflict_files_sync(lease.repo_root)
        _run_git(["merge", "--abort"], cwd=lease.repo_root)
        if stash_ref:
            _run_git(["stash", "pop"], cwd=lease.repo_root)
            return MergeResult(
                status="dirty_conflict",
                branch_name=lease.branch_name,
                conflict_files=conflicts,
                stashed_restored=True,
                message="Merge conflicted while main worktree had uncommitted changes; user changes restored untouched.",
            )
        return MergeResult(
            status="conflict",
            branch_name=lease.branch_name,
            conflict_files=conflicts,
            message="Merge conflicted with main branch; task branch preserved for conflict resolution.",
        )

    merge_commit = _run_git(["rev-parse", "HEAD"], cwd=lease.repo_root).stdout.strip()
    if stash_ref:
        pop_proc = _run_git(["stash", "pop"], cwd=lease.repo_root)
        if pop_proc.returncode != 0:
            conflicts = _conflict_files_sync(lease.repo_root)
            # Roll back merge cleanly so the user's uncommitted work restores 100% lossless.
            _run_git(["reset", "--hard", orig_head], cwd=lease.repo_root)
            _run_git(["clean", "-fd"], cwd=lease.repo_root)
            _run_git(["stash", "pop"], cwd=lease.repo_root)
            return MergeResult(
                status="dirty_conflict",
                branch_name=lease.branch_name,
                conflict_files=conflicts,
                stashed_restored=True,
                message="Uncommitted changes conflicted with merged task changes; merge rolled back and user work restored untouched.",
            )
        return MergeResult(
            status="merged",
            branch_name=lease.branch_name,
            merge_commit=merge_commit,
            stashed_restored=True,
            message="Merged task branch and restored uncommitted changes.",
        )

    return MergeResult(
        status="merged",
        branch_name=lease.branch_name,
        merge_commit=merge_commit,
        stashed_restored=False,
        message="Merged task branch cleanly.",
    )


def _inspect_worktree_sync(lease: WorktreeLease) -> dict[str, Any]:
    if not lease.is_isolated or not Path(lease.worktree_path).is_dir():
        return {"isIsolated": False, "worktreePath": lease.worktree_path, "changedFiles": [], "diffStat": ""}
    status = _run_git(["status", "--porcelain"], cwd=lease.worktree_path).stdout.splitlines()
    diff_stat = ""
    changed: list[str] = []
    if lease.base_commit:
        stat_proc = _run_git(["diff", "--stat", lease.base_commit], cwd=lease.worktree_path)
        diff_stat = stat_proc.stdout.strip()
        names_proc = _run_git(["diff", "--name-only", lease.base_commit], cwd=lease.worktree_path)
        changed = [line.strip() for line in names_proc.stdout.splitlines() if line.strip()]
    for line in status:
        if len(line) > 3:
            path = line[3:].strip()
            if path and path not in changed:
                changed.append(path)
    return {
        "isIsolated": True,
        "worktreePath": lease.worktree_path,
        "branchName": lease.branch_name,
        "baseCommit": lease.base_commit,
        "changedFiles": changed,
        "diffStat": diff_stat,
        "dirtyCount": len(status),
    }


def _cleanup_worktree_sync(lease: WorktreeLease, *, delete_branch: bool = False) -> None:
    if not lease.is_isolated or not lease.repo_root:
        return
    if Path(lease.worktree_path).exists():
        _run_git(["worktree", "remove", "--force", lease.worktree_path], cwd=lease.repo_root)
    _run_git(["worktree", "prune"], cwd=lease.repo_root)
    if delete_branch and lease.branch_name:
        _run_git(["branch", "-d", lease.branch_name], cwd=lease.repo_root)


class WorktreeManager:
    """Async facade for Git worktree creation, inspection, serialized merge, and cleanup."""

    async def create(
        self,
        workspace_path: str,
        group_id: str,
        task_key: str,
        *,
        base_ref: str = "HEAD",
    ) -> WorktreeLease:
        repo_root = await asyncio.to_thread(find_git_repo_root, workspace_path)
        if not repo_root:
            return WorktreeLease(
                is_isolated=False,
                workspace_path=str(workspace_path),
                worktree_path=str(workspace_path),
                group_id=group_id,
                task_key=task_key,
            )
        async with _repo_lock(repo_root):
            return await asyncio.to_thread(
                _create_worktree_sync,
                workspace_path,
                group_id,
                task_key,
                base_ref=base_ref,
                repo_root=repo_root,
            )

    async def create_batch(
        self,
        workspace_path: str,
        group_id: str,
        task_keys: list[str],
        *,
        base_ref: str = "HEAD",
    ) -> dict[str, WorktreeLease]:
        """Allocate multiple isolated worktrees sharing one git root/HEAD resolution."""
        if not task_keys:
            return {}
        repo_root = await asyncio.to_thread(find_git_repo_root, workspace_path)
        if not repo_root:
            return {
                key: WorktreeLease(
                    is_isolated=False,
                    workspace_path=str(workspace_path),
                    worktree_path=str(workspace_path),
                    group_id=group_id,
                    task_key=key,
                )
                for key in task_keys
            }

        def _batch_sync() -> dict[str, WorktreeLease]:
            _ensure_git_exclude(repo_root)
            base_proc = _run_git(["rev-parse", "--verify", base_ref], cwd=repo_root)
            base_commit = base_proc.stdout.strip() if base_proc.returncode == 0 else ""
            return {
                key: _create_worktree_sync(
                    workspace_path,
                    group_id,
                    key,
                    base_ref=base_ref,
                    repo_root=repo_root,
                    base_commit=base_commit,
                )
                for key in task_keys
            }

        async with _repo_lock(repo_root):
            return await asyncio.to_thread(_batch_sync)

    async def merge(self, lease: WorktreeLease, *, commit_message: str = "") -> MergeResult:
        if not lease.is_isolated or not lease.repo_root:
            return MergeResult(status="skipped_non_git", message="Non-Git workspace; no merge needed.")
        async with _repo_lock(lease.repo_root):
            return await asyncio.to_thread(_merge_worktree_sync, lease, commit_message=commit_message)

    async def inspect(self, lease: WorktreeLease) -> dict[str, Any]:
        return await asyncio.to_thread(_inspect_worktree_sync, lease)

    async def cleanup(self, lease: WorktreeLease, *, delete_branch: bool = False) -> None:
        if not lease.is_isolated or not lease.repo_root:
            return
        async with _repo_lock(lease.repo_root):
            await asyncio.to_thread(_cleanup_worktree_sync, lease, delete_branch=delete_branch)


_DEFAULT_WORKTREE_MANAGER: WorktreeManager | None = None


def get_worktree_manager() -> WorktreeManager:
    global _DEFAULT_WORKTREE_MANAGER
    if _DEFAULT_WORKTREE_MANAGER is None:
        _DEFAULT_WORKTREE_MANAGER = WorktreeManager()
    return _DEFAULT_WORKTREE_MANAGER


__all__ = [
    "MergeResult",
    "WorktreeLease",
    "WorktreeManager",
    "find_git_repo_root",
    "get_worktree_manager",
]
