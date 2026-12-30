import os

from cyrene.core.plugin import registry as plugin_registry
from cyrene.platform.paths import (
    cleanup_temporary_artifacts,
    cleanup_workspace_ephemeral,
    cleanup_workspace_scratch,
    ensure_git_excludes_cyrene,
    resolve_app_paths,
)


def test_source_paths_use_independent_development_roots():
    paths = resolve_app_paths(
        platform="darwin",
        home="/Users/alice",
        env={},
        bundled=False,
        install_resources="/checkout/Cyrene",
    )

    assert str(paths.install_resources) == "/checkout/Cyrene"
    assert str(paths.user_data) == "/Users/alice/Library/Application Support/Cyrene-dev"
    assert paths.runtime_base == paths.user_data
    assert paths.workspace == paths.user_data / "workspace"
    assert paths.store == paths.user_data / "store"
    assert paths.data == paths.user_data / "data"
    assert str(paths.cache) == "/Users/alice/Library/Caches/Cyrene-dev"
    assert str(paths.temp) == "/Users/alice/Library/Caches/Cyrene-dev/tmp"


def test_source_paths_preserve_explicit_overrides(tmp_path):
    paths = resolve_app_paths(
        platform="darwin",
        home="/Users/alice",
        env={
            "CYRENE_USER_DATA_DIR": str(tmp_path / "custom-data"),
            "CYRENE_CACHE_DIR": str(tmp_path / "custom-cache"),
            "CYRENE_BASE_DIR": str(tmp_path / "custom-runtime"),
        },
        bundled=False,
        install_resources="/checkout/Cyrene",
    )

    assert paths.user_data == tmp_path / "custom-data"
    assert paths.cache == tmp_path / "custom-cache"
    assert paths.temp == tmp_path / "custom-cache" / "tmp"
    assert paths.runtime_base == tmp_path / "custom-runtime"


def test_default_plugin_directory_uses_shared_development_root(monkeypatch, tmp_path):
    development_root = tmp_path / "Cyrene-dev"
    monkeypatch.delenv("CYRENE_PLUGIN_IMPL_DIR", raising=False)
    monkeypatch.setattr(
        plugin_registry,
        "user_data_dir",
        lambda: development_root,
    )

    assert plugin_registry.default_plugin_impl_directory() == (
        development_root / "plugin_impl"
    ).resolve()


def test_packaged_macos_paths_are_separated():
    paths = resolve_app_paths(
        platform="darwin",
        home="/Users/alice",
        env={},
        bundled=True,
        install_resources="/Applications/Cyrene.app/Contents/Resources",
    )

    assert str(paths.install_resources) == "/Applications/Cyrene.app/Contents/Resources"
    assert str(paths.user_data) == "/Users/alice/Library/Application Support/Cyrene"
    assert str(paths.runtime_base) == "/Users/alice/Library/Application Support/Cyrene"
    assert str(paths.workspace) == "/Users/alice/Library/Application Support/Cyrene/workspace"
    assert str(paths.store) == "/Users/alice/Library/Application Support/Cyrene/store"
    assert str(paths.data) == "/Users/alice/Library/Application Support/Cyrene/data"
    assert str(paths.cache) == "/Users/alice/Library/Caches/Cyrene"
    assert str(paths.temp) == "/Users/alice/Library/Caches/Cyrene/tmp"
    assert paths.install_resources != paths.user_data
    assert paths.cache != paths.data
    assert paths.temp != paths.cache


def test_packaged_windows_paths_use_roaming_data_and_local_cache():
    env = {
        "APPDATA": r"C:\Users\Alice\AppData\Roaming",
        "LOCALAPPDATA": r"C:\Users\Alice\AppData\Local",
    }
    paths = resolve_app_paths(
        platform="win32",
        home=r"C:\Users\Alice",
        env=env,
        bundled=True,
        install_resources=r"C:\Program Files\Cyrene\resources",
    )

    assert str(paths.user_data) == os.path.join(env["APPDATA"], "Cyrene")
    assert str(paths.workspace) == os.path.join(env["APPDATA"], "Cyrene", "workspace")
    assert str(paths.cache) == os.path.join(env["LOCALAPPDATA"], "Cyrene", "Cache")
    assert str(paths.temp) == os.path.join(env["LOCALAPPDATA"], "Cyrene", "Cache", "tmp")
    assert paths.install_resources != paths.user_data


def test_packaged_linux_paths_honor_xdg_directories():
    env = {
        "XDG_DATA_HOME": "/home/alice/.local/stateful-data",
        "XDG_CACHE_HOME": "/home/alice/.runtime-cache",
    }
    paths = resolve_app_paths(
        platform="linux",
        home="/home/alice",
        env=env,
        bundled=True,
        install_resources="/opt/Cyrene/resources",
    )

    assert str(paths.user_data) == "/home/alice/.local/stateful-data/Cyrene"
    assert str(paths.workspace) == "/home/alice/.local/stateful-data/Cyrene/workspace"
    assert str(paths.cache) == "/home/alice/.runtime-cache/Cyrene"
    assert str(paths.temp) == "/home/alice/.runtime-cache/Cyrene/tmp"
    assert paths.install_resources != paths.user_data


def test_cleanup_temporary_artifacts_removes_only_expired_children(tmp_path):
    temp_dir = tmp_path / "tmp"
    temp_dir.mkdir()
    old_file = temp_dir / "old.txt"
    new_file = temp_dir / "new.txt"
    old_dir = temp_dir / "old-dir"
    old_dir.mkdir()
    (old_dir / "nested.txt").write_text("stale", encoding="utf-8")
    old_file.write_text("stale", encoding="utf-8")
    new_file.write_text("fresh", encoding="utf-8")

    now = 2_000.0
    os.utime(old_file, (now - 200, now - 200))
    os.utime(old_dir, (now - 200, now - 200))
    os.utime(new_file, (now - 10, now - 10))

    removed = cleanup_temporary_artifacts(temp_dir, ttl_seconds=60, now=now)

    assert set(removed) == {old_file, old_dir}
    assert not old_file.exists()
    assert not old_dir.exists()
    assert new_file.exists()


def test_cleanup_workspace_scratch_reclaims_expired_entries_and_skips_symlinks(tmp_path):
    workspace = tmp_path / "workspace"
    top_scratch = workspace / ".cyrene" / "scratch"
    nested_scratch = workspace / "demo-project" / ".cyrene" / "scratch"
    top_scratch.mkdir(parents=True)
    nested_scratch.mkdir(parents=True)
    deliverable = workspace / "demo-project" / "index.html"
    deliverable.write_text("<h1>keep</h1>", encoding="utf-8")

    stale_dir = top_scratch / "old-run"
    stale_dir.mkdir()
    stale_child = stale_dir / "shot.png"
    stale_child.write_text("old", encoding="utf-8")

    active_dir = top_scratch / "active-run"
    active_dir.mkdir()
    fresh_child = active_dir / "recent.png"
    fresh_child.write_text("new", encoding="utf-8")

    nested_stale = nested_scratch / "verify.mjs"
    nested_stale.write_text("stale", encoding="utf-8")

    outside = tmp_path / "outside-keep"
    outside.mkdir()
    outside_file = outside / "important.txt"
    outside_file.write_text("keep", encoding="utf-8")
    linked_project = workspace / "linked-project"
    linked_project.symlink_to(outside, target_is_directory=True)
    (outside / ".cyrene" / "scratch").mkdir(parents=True)
    outside_scratch_file = outside / ".cyrene" / "scratch" / "stay.txt"
    outside_scratch_file.write_text("stay", encoding="utf-8")

    now = 5_000.0
    for target in (stale_child, stale_dir, active_dir, nested_stale, outside_scratch_file):
        os.utime(target, (now - 300, now - 300))
    os.utime(fresh_child, (now - 10, now - 10))

    removed = cleanup_workspace_scratch(workspace, ttl_seconds=60, now=now)

    assert set(removed) == {stale_dir, nested_stale}
    assert not stale_dir.exists()
    assert not nested_stale.exists()
    assert active_dir.exists() and fresh_child.exists()
    assert deliverable.exists()
    assert outside_file.exists() and outside_scratch_file.exists()


def test_ensure_git_excludes_cyrene_handles_repo_and_worktree_without_touching_gitignore(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git" / "info").mkdir(parents=True)
    exclude = repo / ".git" / "info" / "exclude"
    exclude.write_text("# existing\n*.log\n", encoding="utf-8")

    assert ensure_git_excludes_cyrene(repo) is True
    assert ensure_git_excludes_cyrene(repo) is True
    content = exclude.read_text(encoding="utf-8")
    assert content.count(".cyrene/") == 1
    assert not (repo / ".gitignore").exists()

    # Worktree pointing to common git dir
    worktree = tmp_path / "wt"
    worktree.mkdir()
    wt_gitdir = repo / ".git" / "worktrees" / "wt"
    wt_gitdir.mkdir(parents=True)
    (wt_gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    (worktree / ".git").write_text(f"gitdir: {wt_gitdir}\n", encoding="utf-8")
    exclude.write_text("# fresh\n", encoding="utf-8")

    assert ensure_git_excludes_cyrene(worktree) is True
    assert ".cyrene/" in exclude.read_text(encoding="utf-8")
    assert ensure_git_excludes_cyrene(tmp_path / "non-git") is False


def test_cleanup_workspace_ephemeral_applies_separate_scratch_and_trash_ttls(tmp_path):
    workspace = tmp_path / "ws"
    scratch = workspace / ".cyrene" / "scratch"
    trash = workspace / ".cyrene" / "trash"
    scratch.mkdir(parents=True)
    trash.mkdir(parents=True)

    old_scratch = scratch / "old.png"
    old_scratch.write_text("old", encoding="utf-8")
    recent_trash = trash / "20261228_abc"
    recent_trash.mkdir()
    recent_trash_file = recent_trash / "keep.txt"
    recent_trash_file.write_text("recoverable", encoding="utf-8")
    expired_trash = trash / "20261201_old"
    expired_trash.mkdir()
    expired_trash_file = expired_trash / "gone.txt"
    expired_trash_file.write_text("expired", encoding="utf-8")

    now = 1_000_000.0
    os.utime(old_scratch, (now - 48 * 3600, now - 48 * 3600))
    os.utime(recent_trash_file, (now - 48 * 3600, now - 48 * 3600))
    os.utime(recent_trash, (now - 48 * 3600, now - 48 * 3600))
    os.utime(expired_trash_file, (now - 10 * 24 * 3600, now - 10 * 24 * 3600))
    os.utime(expired_trash, (now - 10 * 24 * 3600, now - 10 * 24 * 3600))

    removed = cleanup_workspace_ephemeral(
        workspace,
        scratch_ttl_seconds=24 * 3600,
        trash_ttl_seconds=7 * 24 * 3600,
        now=now,
    )

    assert set(removed) == {old_scratch, expired_trash}
    assert not old_scratch.exists()
    assert recent_trash.exists() and recent_trash_file.exists()
    assert not expired_trash.exists()
