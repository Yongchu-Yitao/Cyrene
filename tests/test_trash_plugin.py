"""Unit tests for the standalone reversible workspace Trash plugin."""

from __future__ import annotations

import asyncio
import json

import pytest

from cyrene.core.plugin import PluginContext, PluginInputValidationError
from cyrene.plugins.builtin import trash as trash_plugin
from cyrene.plugins.builtin.cyrene_boost.guard import review_worker_tool


def _run(coro):
    return asyncio.run(coro)


def test_trash_removes_scratch_directly_and_moves_workspace_files_reversibly(tmp_path):
    workspace = tmp_path / "repo"
    (workspace / ".git" / "info").mkdir(parents=True)
    scratch_file = workspace / ".cyrene" / "scratch" / "probe.png"
    scratch_file.parent.mkdir(parents=True)
    scratch_file.write_text("temp", encoding="utf-8")

    old_file = workspace / "old.bak"
    old_file.write_text("backup content", encoding="utf-8")
    old_dir = workspace / "legacy_dir"
    old_dir.mkdir()
    (old_dir / "note.txt").write_text("inside dir", encoding="utf-8")

    ctx = PluginContext(workspace=workspace)
    output = _run(
        trash_plugin.plugin.handler(
            {"paths": [".cyrene/scratch/probe.png", "old.bak", "legacy_dir", "missing.txt"]},
            ctx,
        )
    )

    assert not scratch_file.exists()
    assert not old_file.exists()
    assert not old_dir.exists()
    assert "probe.png" in output
    assert "old.bak" in output
    assert "legacy_dir" in output
    assert "missing.txt" in output

    trash_batches = list((workspace / ".cyrene" / "trash").iterdir())
    assert len(trash_batches) == 1
    batch = trash_batches[0]
    assert (batch / "files" / "old.bak").read_text(encoding="utf-8") == "backup content"
    assert (batch / "files" / "legacy_dir" / "note.txt").read_text(encoding="utf-8") == "inside dir"
    meta = json.loads((batch / ".meta.json").read_text(encoding="utf-8"))
    assert {item["original"] for item in meta["items"]} == {"old.bak", "legacy_dir"}

    # Local git exclude updated without creating tracked .gitignore
    exclude = (workspace / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    assert ".cyrene/" in exclude
    assert not (workspace / ".gitignore").exists()


def test_trash_refuses_outside_symlinks_and_protected_metadata(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("do not delete", encoding="utf-8")
    (workspace / "escape_dir").symlink_to(outside, target_is_directory=True)
    (workspace / ".git").mkdir()
    (workspace / ".cyrene" / "trash").mkdir(parents=True)

    ctx = PluginContext(workspace=workspace)
    for bad_path in (
        str(secret),
        "../outside/secret.txt",
        "escape_dir/secret.txt",
        ".",
        ".git",
        ".git/HEAD",
        ".cyrene",
        ".cyrene/trash",
    ):
        with pytest.raises(PluginInputValidationError):
            _run(trash_plugin.plugin.handler({"path": bad_path}, ctx))
    assert secret.exists()


def test_trash_respects_ignore_missing_false(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    ctx = PluginContext(workspace=workspace)
    with pytest.raises(PluginInputValidationError):
        _run(trash_plugin.plugin.handler({"path": "does-not-exist.txt", "ignore_missing": False}, ctx))


def test_boost_guard_blocks_trash_on_sibling_owned_file(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    task_a = {"task_key": "t-a", "name": "Worker A", "files": ["a.py"], "status": "running"}
    task_b = {"task_key": "t-b", "name": "Worker B", "files": ["b.py"], "status": "running"}
    group = {"tasks": [task_a, task_b]}

    allowed = review_worker_tool(group, task_a, "Trash", {"paths": ["a.py", ".cyrene/scratch/x.tmp"]}, workspace)
    blocked = review_worker_tool(group, task_a, "Trash", {"paths": ["a.py", "b.py"]}, workspace)
    assert allowed["decision"] == "allow"
    assert blocked["decision"] == "block"
    assert "b.py" in blocked["reason"]


def test_trash_preserves_user_file_named_like_batch_manifest(tmp_path):
    (tmp_path / ".meta.json").write_bytes(b"user data")
    _run(trash_plugin.plugin.handler({"path": ".meta.json"}, PluginContext(workspace=tmp_path)))
    batch, = (tmp_path / ".cyrene" / "trash").iterdir()
    item, = json.loads((batch / ".meta.json").read_text())["items"]
    assert item["original"] == ".meta.json"
    assert (tmp_path / item["trashed"]).read_bytes() == b"user data"


def test_boost_guard_checks_descendants_only_for_recursive_delete(tmp_path):
    task = {"task_key": "a", "files": ["src"]}
    sibling = {"task_key": "b", "name": "B", "files": ["src/pkg/b.py"], "status": "running"}
    group = {"tasks": [task, sibling]}
    for path, decision in [("src", "block"), ("src/pkg/", "block"), ("src2", "allow"), ("src/pkg2", "allow")]:
        result = review_worker_tool(group, task, "Trash", {"paths": ["a.py", path]}, tmp_path)
        assert result["decision"] == decision
    assert review_worker_tool(group, task, "Edit", {"path": "src"}, tmp_path)["decision"] == "allow"


def test_trash_preflights_missing_and_overlapping_paths(tmp_path):
    child = tmp_path / "pkg" / "file"
    child.parent.mkdir()
    child.write_bytes(b"recover me")
    ctx = PluginContext(workspace=tmp_path)
    with pytest.raises(PluginInputValidationError):
        _run(trash_plugin.plugin.handler({"paths": ["pkg/file", "missing"], "ignore_missing": False}, ctx))
    assert child.exists()
    _run(trash_plugin.plugin.handler({"paths": ["pkg/file", "pkg", "pkg"], "ignore_missing": False}, ctx))
    batch, = (tmp_path / ".cyrene" / "trash").iterdir()
    item, = json.loads((batch / ".meta.json").read_text())["items"]
    assert item["original"] == "pkg"
    assert (tmp_path / item["trashed"] / "file").read_bytes() == b"recover me"


def test_trash_refuses_redirected_trash_directory(tmp_path):
    workspace = tmp_path / "workspace"
    (workspace / ".cyrene").mkdir(parents=True)
    (workspace / ".cyrene" / "trash").symlink_to(tmp_path, target_is_directory=True)
    (workspace / "file").write_bytes(b"stay here")
    with pytest.raises(PluginInputValidationError):
        _run(trash_plugin.plugin.handler({"path": "file"}, PluginContext(workspace=workspace)))
    assert (workspace / "file").exists()
