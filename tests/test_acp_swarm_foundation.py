"""Unit & real-Git tests for PermissionPolicy, ExecutorPool, and WorktreeManager."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

from cyrene.agents.executor_pool import (
    list_executors,
    parse_agent_mentions,
    resolve_executor,
)
from cyrene.agents.permission_policy import evaluate_permission_request
from cyrene.agents.worktree_manager import WorktreeManager


# ---------------------------------------------------------------------------
# Permission Policy tests
# ---------------------------------------------------------------------------

_SAMPLE_OPTS = [
    {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
    {"optionId": "allow_always", "name": "Allow always", "kind": "allow_always"},
    {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"},
]


def test_permission_policy_four_tiers(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    wt.mkdir()
    outside = tmp_path / "secret.txt"

    read_call = {"kind": "read", "locations": [{"path": str(wt / "a.py")}]}
    edit_inside = {"kind": "edit", "locations": [{"path": "src/a.py"}]}
    edit_outside = {"kind": "edit", "locations": [{"path": str(outside)}]}
    exec_call = {"kind": "execute", "rawInput": {"command": "rm -rf /"}}
    unknown_call = {"title": "Mystery tool"}  # missing kind

    # ask_user never auto-approves
    assert evaluate_permission_request("ask_user", read_call, _SAMPLE_OPTS, worktree_path=str(wt)) is None

    # auto_read_only only approves explicit read/search/think
    assert evaluate_permission_request("auto_read_only", read_call, _SAMPLE_OPTS, worktree_path=str(wt)) == "allow_once"
    assert evaluate_permission_request("auto_read_only", edit_inside, _SAMPLE_OPTS, worktree_path=str(wt)) is None
    assert evaluate_permission_request("auto_read_only", unknown_call, _SAMPLE_OPTS, worktree_path=str(wt)) is None

    # auto_in_worktree approves read + edits inside worktree, blocks escapes & execute & unknown
    assert evaluate_permission_request("auto_in_worktree", read_call, _SAMPLE_OPTS, worktree_path=str(wt)) == "allow_once"
    assert evaluate_permission_request("auto_in_worktree", edit_inside, _SAMPLE_OPTS, worktree_path=str(wt)) == "allow_once"
    assert evaluate_permission_request("auto_in_worktree", edit_outside, _SAMPLE_OPTS, worktree_path=str(wt)) is None
    assert evaluate_permission_request("auto_in_worktree", exec_call, _SAMPLE_OPTS, worktree_path=str(wt)) is None
    assert evaluate_permission_request("auto_in_worktree", unknown_call, _SAMPLE_OPTS, worktree_path=str(wt)) is None
    assert evaluate_permission_request("auto_in_worktree", {"kind": "edit"}, _SAMPLE_OPTS, worktree_path=str(wt)) is None

    # auto_all approves everything
    assert evaluate_permission_request("auto_all", exec_call, _SAMPLE_OPTS, worktree_path=str(wt)) == "allow_once"
    assert evaluate_permission_request("auto_all", unknown_call, _SAMPLE_OPTS, worktree_path=str(wt)) == "allow_once"


# ---------------------------------------------------------------------------
# Executor Pool & @mention parsing tests
# ---------------------------------------------------------------------------

def _fake_installed() -> list[dict]:
    return [
        {"installation_id": "agent_codex-acp_default", "agent_id": "codex-acp", "display_name": "Codex ACP", "enabled": True, "install_state": "installed", "driver": "acp_stdio"},
        {"installation_id": "agent_opencode_default", "agent_id": "opencode", "display_name": "OpenCode", "enabled": True, "install_state": "installed", "driver": "acp_stdio"},
        {"installation_id": "agent_gemini_default", "agent_id": "gemini", "display_name": "Gemini CLI", "enabled": True, "install_state": "installed", "driver": "acp_stdio"},
        {"installation_id": "agent_pi-acp_default", "agent_id": "pi-acp", "display_name": "Pi ACP", "enabled": False, "install_state": "installed", "driver": "acp_stdio"},
    ]


def test_executor_resolution_and_mention_parsing() -> None:
    installed = _fake_installed()
    executors = list_executors(installed_records=installed)
    assert [e.executor_id for e in executors] == ["cyrene", "codex-acp", "opencode", "gemini"]

    assert resolve_executor("@codex", installed_records=installed).agent_id == "codex-acp"
    assert resolve_executor("gemini", installed_records=installed).agent_id == "gemini"
    assert resolve_executor("Cyrene", installed_records=installed).is_builtin is True
    assert resolve_executor("pi", installed_records=installed) is None  # disabled

    prompt = "@codex 你来指挥 @gemini 做方案设计、@Cyrene 实现 TokenStore，发给 foo@codex.com 后让 @opencode 审查一遍。"
    mentions = parse_agent_mentions(prompt, installed_records=installed)
    assert [m.executor.executor_id for m in mentions] == ["codex-acp", "gemini", "cyrene", "opencode"]


# ---------------------------------------------------------------------------
# Git Worktree Isolation & Dirty Tree Protection tests
# ---------------------------------------------------------------------------

def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    return repo


@pytest.mark.asyncio
async def test_worktree_non_git_graceful_fallback(tmp_path: Path) -> None:
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    mgr = WorktreeManager()
    lease = await mgr.create(str(plain_dir), "grp_1", "task_a")
    assert lease.is_isolated is False
    assert lease.worktree_path == str(plain_dir)
    res = await mgr.merge(lease)
    assert res.status == "skipped_non_git"


@pytest.mark.asyncio
async def test_worktree_clean_merge_and_concurrent_isolation(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    mgr = WorktreeManager()

    lease_a, lease_b = await asyncio.gather(
        mgr.create(str(repo), "grp_1", "task_a"),
        mgr.create(str(repo), "grp_1", "task_b"),
    )
    assert lease_a.is_isolated and lease_b.is_isolated
    assert lease_a.worktree_path != lease_b.worktree_path

    # .git/info/exclude contains .cyrene/worktrees/ without touching .gitignore
    exclude = (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert ".cyrene/worktrees/" in exclude
    assert not (repo / ".gitignore").exists()

    (Path(lease_a.worktree_path) / "a.py").write_text("A = 1\n", encoding="utf-8")
    (Path(lease_b.worktree_path) / "b.py").write_text("B = 2\n", encoding="utf-8")

    # Concurrent merges serialize safely via per-repo asyncio.Lock
    res_a, res_b = await asyncio.gather(
        mgr.merge(lease_a, commit_message="feat: add a"),
        mgr.merge(lease_b, commit_message="feat: add b"),
    )
    assert res_a.status == "merged"
    assert res_b.status == "merged"
    assert (repo / "a.py").read_text(encoding="utf-8") == "A = 1\n"
    assert (repo / "b.py").read_text(encoding="utf-8") == "B = 2\n"

    await mgr.cleanup(lease_a, delete_branch=True)
    await mgr.cleanup(lease_b, delete_branch=True)
    assert not Path(lease_a.worktree_path).exists()


@pytest.mark.asyncio
async def test_worktree_dirty_tree_non_conflicting_stash_and_restore(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    mgr = WorktreeManager()
    lease = await mgr.create(str(repo), "grp_2", "task_feature")
    (Path(lease.worktree_path) / "feature.py").write_text("FEATURE = True\n", encoding="utf-8")

    # User has both modified tracked file and untracked WIP file in main worktree
    (repo / "README.md").write_text("# Demo\nUser WIP edit\n", encoding="utf-8")
    (repo / "notes.tmp").write_text("untracked wip\n", encoding="utf-8")

    res = await mgr.merge(lease)
    assert res.status == "merged"
    assert res.stashed_restored is True
    assert (repo / "feature.py").read_text(encoding="utf-8") == "FEATURE = True\n"
    assert (repo / "README.md").read_text(encoding="utf-8") == "# Demo\nUser WIP edit\n"
    assert (repo / "notes.tmp").read_text(encoding="utf-8") == "untracked wip\n"


@pytest.mark.asyncio
async def test_worktree_dirty_tree_conflict_rolls_back_losslessly(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    mgr = WorktreeManager()
    lease = await mgr.create(str(repo), "grp_3", "task_edit_app")
    (Path(lease.worktree_path) / "app.py").write_text("VALUE = 200\n", encoding="utf-8")

    # User has conflicting uncommitted edit on the exact same line in app.py
    (repo / "app.py").write_text("VALUE = 999  # user uncommitted\n", encoding="utf-8")
    head_before = _git(repo, "rev-parse", "HEAD")

    res = await mgr.merge(lease)
    assert res.status == "dirty_conflict"
    assert res.stashed_restored is True
    # Main HEAD untouched, user's uncommitted edit 100% restored, task branch preserved!
    assert _git(repo, "rev-parse", "HEAD") == head_before
    assert (repo / "app.py").read_text(encoding="utf-8") == "VALUE = 999  # user uncommitted\n"
    assert _git(repo, "show-ref", "--verify", f"refs/heads/{lease.branch_name}")


@pytest.mark.asyncio
async def test_worktree_clean_branch_conflict_aborts_and_preserves_branch(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    mgr = WorktreeManager()
    lease = await mgr.create(str(repo), "grp_4", "task_conflict")
    (Path(lease.worktree_path) / "app.py").write_text("VALUE = 10\n", encoding="utf-8")

    # Main branch moves forward with conflicting committed edit
    (repo / "app.py").write_text("VALUE = 20\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "main edit")

    res = await mgr.merge(lease)
    assert res.status == "conflict"
    assert "app.py" in res.conflict_files
    assert (repo / "app.py").read_text(encoding="utf-8") == "VALUE = 20\n"
    assert _git(repo, "status", "--porcelain") == ""
