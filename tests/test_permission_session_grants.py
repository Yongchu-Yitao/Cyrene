"""Conversation approvals cover sequential deletions without becoming global."""

import asyncio
import threading
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import pytest

from cyrene.core.plugin import Plugin, PluginContext, PluginPack, PluginRegistry
from cyrene.core.plugin.core_impl.permission_boundaries import bash_boundary
from cyrene.core.plugin.permission_grants import PermissionGrants
from cyrene.core.session import AgentSession
from cyrene.plugins.builtin.cyrene_remote.permission import remote_permission_request
from cyrene.workbench.core_adapter.bridge import WorkbenchSessionBridge


@pytest.mark.parametrize("answer", ["允许这次", "本次会话内总是允许", "拒绝"])
def test_sequential_deletions_respect_once_or_session_and_restore(tmp_path, answer):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    for name in ("first.txt", "second.txt"):
        (workspace / name).write_text("temporary test file")
    commands = iter(["rm first.txt", "rm first.txt" if answer == "拒绝" else "rm second.txt"])
    calls = 0

    async def model(_arguments, _context):
        nonlocal calls
        command = next(commands, None)
        calls += 1
        if command is None:
            return {"content": "done", "tool_calls": []}
        return {"content": "", "tool_calls": [{
            "id": f"delete-{calls}", "name": "Bash",
            "arguments": {"command": command},
        }]}

    registry = PluginRegistry()
    registry.register_pack(PluginPack("model", "model", (
        Plugin("MiniMax", "fake", {"type": "object"}, model, kind="model"),
    )), source="test")
    plugin_directory = tmp_path / "plugins"
    plugin_directory.mkdir()

    def open_session(tree_id="deletions"):
        return AgentSession(
            tmp_path / "data", workspace, plugin_directory,
            registry=registry, tree_id=tree_id,
        )

    session = open_session()
    bridge = WorkbenchSessionBridge(session)
    try:
        result = asyncio.run(bridge.submit_result("Delete the temporary files", run_id="delete-run"))
        pending = result.pending_question.as_dict()
        assert pending["kind"] == "destructive_confirmation"
        assert (workspace / "first.txt").exists()
        choice = next(option for option in pending["options"] if option["label"] == answer)
        skip_exact_hash = patch.object(session, "_permission_fingerprint", side_effect=AssertionError(
            "Session-approved deletions must not serialize or hash the full invocation"
        ))
        with skip_exact_hash if choice["scope"] == "session" else nullcontext():
            resumed = asyncio.run(bridge.answer_result(pending["id"], choice["id"]))
        if answer == "拒绝":
            # A fresh request for the exact same command must survive UI deduplication.
            assert resumed.pending_question.id != pending["id"]
            with pytest.raises(ValueError):
                session.answer(pending["id"], choice["id"])
            assert (workspace / "first.txt").exists()
            assert (workspace / "second.txt").exists()
            assert session.pending_output()["kind"] == "destructive_confirmation"
            return
        assert not (workspace / "first.txt").exists()
        if answer == "允许这次":
            assert (workspace / "second.txt").exists()
            assert session.pending_output()["kind"] == "destructive_confirmation"
            return
        assert not (workspace / "second.txt").exists()
        assert session.pending_output() is None
        assert session.final_output("delete-run")["content"] == "done"
    finally:
        bridge.close()

    def request(session, command, **overrides):
        arguments = {"command": command}
        boundary = bash_boundary(arguments, PluginContext(workspace=workspace))
        return session.request_permission(
            tool_name="Bash", arguments=arguments,
            request={**boundary, **overrides},
        )

    restored = open_session()
    try:
        with patch.object(restored, "_permission_fingerprint", side_effect=AssertionError(
            "Restored session grants must also skip exact fingerprints"
        )):
            assert request(restored, "rm third.txt") is None
        assert request(restored, "git reset --hard")["status"] == "awaiting_user"
        assert request(restored, "rm fourth.txt", single_use=True)["status"] == "awaiting_user"
    finally:
        restored.close()
    separate = open_session("another-conversation")
    try:
        assert request(separate, "rm third.txt")["status"] == "awaiting_user"
    finally:
        separate.close()


def test_upgrade_recovers_pending_card_options_without_granting_or_reissuing(tmp_path):
    from types import SimpleNamespace

    from cyrene.core.context import ContextStoreRouter
    from cyrene.core.plugin.permission_grants import permission_options
    from cyrene.workbench.chat.chat_runs import ChatRunManager
    from cyrene.workbench.http.workbench.chat_routes.run_answer_routes import _AnswerOperation

    manager = ChatRunManager()
    manager.configure(str(tmp_path / "workbench.sqlite3"))
    options = permission_options(allow_session=True)
    pending = {"id": "permission_legacy", "kind": "destructive_confirmation",
               "turn_id": "turn", "options": options}
    with ContextStoreRouter(tmp_path / "agent-state" / "context") as router:
        tree = router.create_tree({"role": "system"}, tree_id="upgrade")
        node = router.mount(tree.id, tree.root_id, {
            "role": "tool_results", "run_id": "run", "trigger_model": False,
            "pending_question": pending,
        })
        router.commit_state(tree.id, node.id, "run")
    manager._repository.insert({
        "id": tree.id, "status": "idle", "messages": [],
        "pendingQuestion": {"id": pending["id"], "options": [item["label"] for item in options]},
    })

    manager.startup()
    card = manager._repository.get(tree.id)["pendingQuestion"]
    assert card == {"id": pending["id"], "options": options}

    # A stale client submitting the old display text cannot consume the card.
    service = SimpleNamespace(repository=manager._repository, run_manager=manager)
    operation = _AnswerOperation(SimpleNamespace(service=service), tree.id, {
        "question_id": card["id"], "answer": options[1]["label"],
    })
    response = asyncio.run(operation.execute())
    assert response.status_code == 400
    assert b"invalid_permission_option" in response.body
    assert manager._repository.get(tree.id)["pendingQuestion"] == card
    assert manager.conversation_runtime.context_checkpoint(tree.id)["status"] == "awaiting_user"


def test_remote_delete_scope_changes_with_device_project_and_operation(tmp_path):
    context = PluginContext(workspace=tmp_path)

    def request(path, operation="delete", device="one", project="project"):
        return remote_permission_request(
            "RemoteCyreneFiles", {"operation": operation, "remote_path": path},
            context, device_id=device, project_id=project,
        )[0]

    grants = PermissionGrants(threading.RLock())
    original = request("first.txt")
    scope = grants.session_fingerprint("RemoteCyreneFiles", original)
    assert scope
    grants.session.add(scope)
    next_delete = request("second", operation="delete_tree")
    assert grants.consume(
        grants.fingerprint("RemoteCyreneFiles", {"remote_path": "second"}, next_delete),
        grants.session_fingerprint("RemoteCyreneFiles", next_delete),
    )
    for other in (
        request("third", device="two"), request("third", project="another"),
        request("third", operation="sync"),
    ):
        assert not grants.consume("different-call", grants.session_fingerprint("RemoteCyreneFiles", other))
    assert not grants.consume("different-tool", grants.session_fingerprint("OtherTool", original))


def test_remote_harness_delete_scope_keeps_capability_and_operation_separate(tmp_path):
    context = PluginContext(workspace=tmp_path)

    def scope(command, capability="shell.run"):
        request, destructive = remote_permission_request(
            "RemoteHarness", {
                "operation": "invoke", "capability_id": capability,
                "arguments": {"command": command},
            }, context, device_id="device", project_id="project",
        )
        assert destructive
        return PermissionGrants.session_fingerprint("RemoteHarness", request)

    assert scope("rm first.txt") == scope("rm second.txt")
    assert scope("rm first.txt") != scope("git reset --hard")
    assert scope("rm first.txt") != scope("rm first.txt", "other.run")


def test_legacy_exact_session_grants_do_not_expand_and_single_use_has_no_scope(tmp_path):
    context = PluginContext(workspace=tmp_path)
    grants = PermissionGrants(threading.RLock())
    first = {"command": "rm first.txt"}
    second = {"command": "rm second.txt"}
    request = bash_boundary(first, context)
    grants.session.add(grants.fingerprint("Bash", first, request))
    assert grants.consume(grants.fingerprint("Bash", first, request))
    assert not grants.consume(
        grants.fingerprint("Bash", second, bash_boundary(second, context)),
        grants.session_fingerprint("Bash", request),
    )
    assert grants.session_fingerprint("Bash", {**request, "single_use": True}) == ""
    assert grants.session_fingerprint("Write", {"kind": "write_permission_request"}) == ""
    different_workspace = bash_boundary(first, PluginContext(workspace=tmp_path / "other"))
    assert grants.session_fingerprint("Bash", request) != grants.session_fingerprint("Bash", different_workspace)


@pytest.mark.parametrize("run_context", [
    {"permission_mode": "full_access"}, {"temporary_full_access": True},
])
def test_full_access_allows_handler_boundaries_without_confirmation(tmp_path, run_context):
    from test_task_contexts import make_session

    session = make_session(tmp_path)
    try:
        session._plugin_context_data["run_context"] = run_context
        for kind in ("self_configuration_confirmation", "external_upload_confirmation",
                     "host_lifecycle_confirmation", "broad_read_confirmation", "destructive_confirmation",
                     "extension_change", "custom_plugin_boundary"):
            result = session.request_permission(
                tool_name="test", arguments={"kind": kind},
                request={"kind": kind, "requires_human": True, "always_review": True, "single_use": True},
            )
            assert result is None, kind
    finally:
        session.close()


@pytest.mark.parametrize("command", [
    "rm -f .cyrene/scratch/check.mjs .cyrene/scratch/screenshot.png",
    "cd '{scratch}' && rm -f check.mjs screenshot.png",
    "rm -rf .cyrene/scratch/temporary-preview",
    "rm -rf .cyrene/scratch",
    "cd .cyrene/scratch && rm -f *.png",
    "cd '{workspace}' && rm -f .cyrene/scratch/shot.py .cyrene/scratch/0*.png",
    "rm -rfv .cyrene/scratch/tmp 2>/dev/null || true",
    "rmdir .cyrene/scratch/empty-dir",
    "cd '{scratch}' && rm -rf snake_smoke layout dead.png 2>&1 | tail -5; echo '--- remaining:'; find . -maxdepth 1 -newermt \"2026-12-12 10:36\" -print | sort",
    "cd '{scratch}' && rm -rf snake_smoke layout; echo 'exit='$?; find . -maxdepth 1 | sort",
    "cd '{scratch}' && rm -rf preview && mkdir -p preview && ls -la preview",
    "cd '{workspace}'; rm -rf .cyrene/scratch; ls -la .cyrene 2>/dev/null | head",
    "cd '{workspace}' && rm -f .cyrene/scratch/probe.js && rmdir .cyrene/scratch 2>/dev/null; rmdir .cyrene 2>/dev/null; git status --short | head",
    "cd '{workspace}' && rm -rf .cyrene/scratch && ls -la dist/app.html && node --check app.js && echo OK",
    "cd '{workspace}' && rm -f .cyrene/scratch/a.js; for f in src/*.js; do node --check \"$f\" || echo BAD; done; echo OK",
    "cd '{workspace}' && rm -rf .cyrene/scratch/prof && rsync -a ./ .cyrene/scratch/prof/ && du -sh .cyrene/scratch/prof",
    "cd '{workspace}' && rm -rf .cyrene/scratch/voxel-garden && ls -lh app.html && python3 - <<'PY'\nprint('ok')\nPY",
])
def test_pure_scratch_cleanup_is_deterministically_allowed(tmp_path, command):
    scratch = tmp_path / ".cyrene" / "scratch"
    scratch.mkdir(parents=True)
    command = command.format(scratch=scratch, workspace=tmp_path)
    assert bash_boundary({"command": command}, PluginContext(workspace=tmp_path)) is None


@pytest.mark.parametrize("command,expected_kind", [
    ("rm -f .cyrene/scratch/../../index.html", "destructive_confirmation"),
    ("rm -f .cyrene/scratch/../*.html", "destructive_confirmation"),
    ("rm -f .cyrene/scratch/*/important.txt", "destructive_confirmation"),
    ("rm -f .cyrene/scratch/.*", "destructive_confirmation"),
    ("rm -f .cyrene/scratch/link/*.txt", "destructive_confirmation"),
    ("cd .cyrene/scratch && rm -f ~/important.txt", "destructive_confirmation"),
    ("cd .cyrene/scratch && rm -f check.mjs; rm -rf *", "destructive_confirmation"),
    ("rm -f .cyrene/scratch/a.py; find / -name foo", "broad_read_confirmation"),
    ("rm -f .cyrene/scratch/a.py; find . -delete", "destructive_confirmation"),
    ("rm -f .cyrene/scratch/a.py | xargs rm", "destructive_confirmation"),
    ("rm -f .cyrene/scratch/link/important.txt", "destructive_confirmation"),
    ("rm -rf *", "destructive_confirmation"),
    ("rm -rf .", "destructive_confirmation"),
    ("rm -rf .git", "destructive_confirmation"),
    ("rm -rf .cyrene", "destructive_confirmation"),
    ("rm -rf /tmp", "destructive_confirmation"),
    ("rm -rf /tmp/*", "destructive_confirmation"),
    ("rm -rf /tmp/*.log", "destructive_confirmation"),
    ("rm -rf $(echo .cyrene/scratch/tmp)", "destructive_confirmation"),
    ("git reset --hard", "destructive_confirmation"),
    ("git clean -fd", "destructive_confirmation"),
])
def test_unbounded_or_high_risk_deletions_still_require_human_confirmation(tmp_path, command, expected_kind, permission_temp_root):
    scratch = tmp_path / ".cyrene" / "scratch"
    scratch.mkdir(parents=True)
    outside = tmp_path / "user-files"
    outside.mkdir()
    (scratch / "link").symlink_to(outside, target_is_directory=True)
    request = bash_boundary({"command": command}, PluginContext(workspace=tmp_path))
    assert request["kind"] == expected_kind
    assert request["requires_human"] is True
    assert request.get("single_use") is True


def test_scratch_cleanup_with_outside_redirect_triggers_write_elevation(tmp_path):
    scratch = tmp_path / ".cyrene" / "scratch"
    scratch.mkdir(parents=True)
    request = bash_boundary(
        {"command": "rm -f .cyrene/scratch/a.py; echo hi > /tmp/pwn"},
        PluginContext(workspace=tmp_path),
    )
    assert request["kind"] == "write_permission_request"
    assert request["requires_human"] is False
    assert "/tmp/pwn" in request["path_hint"]


@pytest.mark.parametrize("command", [
    "rm -f .cyrene/scratch/check.mjs index.html",
    "rm -f build/temp.js",
    "rm -rf dist",
    "rm -rf dist && mkdir -p dist && ls -la dist",
    "mv -f draft.txt final.txt",
    "cp -f a.txt b.txt",
    "truncate -s 0 app.log",
])
def test_scoped_workspace_delete_and_overwrite_respect_permission_mode(tmp_path, command):
    from datetime import datetime, timezone
    from cyrene.core.hook import HookEvent, PRE_TOOL_USE
    from test_task_contexts import make_session

    request = bash_boundary({"command": command}, PluginContext(workspace=tmp_path))
    assert request["kind"] == "destructive_confirmation"
    assert request["requires_human"] is False
    assert request["session_scope"]["workspace"] == str(tmp_path.resolve())
    session = make_session(tmp_path)
    try:
        for mode, expected in (("auto", "review"), ("full_access", "allow"), ("default", "confirm")):
            session._plugin_context_data["run_context"] = {"permission_mode": mode}
            requirement = session._permission_requirement(HookEvent(
                PRE_TOOL_USE, session.tree.id, datetime.now(timezone.utc),
                payload={"tool": {"name": "Bash", "arguments": {"command": command}}, "permission": request},
            ))
            assert requirement.action == expected
    finally:
        session.close()


@pytest.mark.parametrize("style", ["absolute_cd", "relative", "absolute", "scratch_root", "glob"])
def test_nested_project_scratch_cleanup_matches_installed_task_layout(tmp_path, style):
    workspace = tmp_path / "Application Support" / "Cyrene" / "workspace"
    scratch = workspace / "split-bill" / ".cyrene" / "scratch"
    scratch.mkdir(parents=True)
    commands = {
        "absolute_cd": f'cd "{scratch}" && rm -f capture-final.mjs final-numbers.mjs desktop-1280.png',
        "relative": "rm -f split-bill/.cyrene/scratch/capture-final.mjs",
        "absolute": f'rm -f "{scratch}/capture-final.mjs"',
        "scratch_root": "rm -rf split-bill/.cyrene/scratch",
        "glob": "rm -f split-bill/.cyrene/scratch/*.png",
    }
    assert bash_boundary({"command": commands[style]}, PluginContext(workspace=workspace)) is None


@pytest.mark.parametrize("escape", ["symlink_project", "symlink_scratch_root", "outside_workspace"])
def test_nested_scratch_cleanup_keeps_ownership_boundary(tmp_path, escape, permission_temp_root):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    (outside / ".cyrene" / "scratch").mkdir(parents=True)
    (workspace / "linked-project").symlink_to(outside, target_is_directory=True)
    commands = {
        "symlink_project": "rm -f linked-project/.cyrene/scratch/test.mjs",
        "symlink_scratch_root": "rm -rf linked-project/.cyrene/scratch",
        "outside_workspace": f'rm -f "{outside}/.cyrene/scratch/test.mjs"',
    }
    request = bash_boundary({"command": commands[escape]}, PluginContext(workspace=workspace))
    assert request["kind"] == "destructive_confirmation"
    assert request["requires_human"] is True


def test_mixed_scratch_and_deliverable_does_not_classify_as_scratch_cleanup(tmp_path):
    workspace = tmp_path / "workspace"
    (workspace / "split-bill" / ".cyrene" / "scratch").mkdir(parents=True)
    request = bash_boundary(
        {"command": "rm -f split-bill/.cyrene/scratch/test.mjs split-bill/index.html"},
        PluginContext(workspace=workspace),
    )
    assert request["kind"] == "destructive_confirmation"
    assert request["requires_human"] is False


@pytest.mark.parametrize("command_template", [
    (
        'rm -f "{scratch}/guide_preview.png"\n'
        'test -d "$HOME/Desktop/Echo2Gaussian_ICME_Review" '
        '&& test -f "$HOME/Desktop/Echo2Gaussian_ICME_Review/ICME_Review_Guide.md"'
    ),
    (
        'rm -f "{scratch}/guide_preview.png"\n'
        '   \n'
        'test -d "${{HOME}}/Desktop/Echo2Gaussian_ICME_Review" &&\n'
        '[ -f "~/Desktop/Echo2Gaussian_ICME_Review/ICME_Review_Guide.md" ]'
    ),
    (
        'rm -f .cyrene/scratch/guide_preview.png && '
        '[ -d ~/Desktop/Echo2Gaussian_ICME_Review ]'
    ),
    (
        'rm -f "{scratch}/guide2.png"\n'
        'test -f "$HOME/Desktop/Echo2Gaussian_ICME_Review/ICME_Review_Guide.html" '
        '&& grep -q "summary" "$HOME/Desktop/Echo2Gaussian_ICME_Review/ICME_Review_Guide.html"'
    ),
])
def test_multiline_scratch_cleanup_with_home_test_checks_stays_auto_reviewable(
    tmp_path,
    command_template,
):
    from datetime import datetime, timezone
    from cyrene.core.hook import HookEvent, PRE_TOOL_USE
    from test_task_contexts import make_session

    workspace = tmp_path / "Application Support" / "Cyrene" / "workspace"
    scratch = workspace / ".cyrene" / "scratch"
    scratch.mkdir(parents=True)
    command = command_template.format(scratch=scratch)
    request = bash_boundary({"command": command}, PluginContext(workspace=workspace))
    assert request["kind"] == "read_elevation"
    assert request["requires_human"] is False
    home = Path.home().resolve()
    expected_dir = str((home / "Desktop" / "Echo2Gaussian_ICME_Review").resolve())
    assert any(path.startswith(expected_dir) for path in request["verification_paths"])

    session = make_session(workspace)
    try:
        for mode, expected in (("auto", "review"), ("full_access", "allow"), ("default", "confirm")):
            session._plugin_context_data["run_context"] = {"permission_mode": mode}
            requirement = session._permission_requirement(HookEvent(
                PRE_TOOL_USE, session.tree.id, datetime.now(timezone.utc),
                payload={"tool": {"name": "Bash", "arguments": {"command": command}}, "permission": request},
            ))
            assert requirement.action == expected
    finally:
        session.close()


def test_multiline_workspace_delete_with_home_test_keeps_outside_check_scope(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    command = (
        'rm -f build/temp.js\n'
        'test -d "$HOME/Desktop/Deliverable"'
    )
    request = bash_boundary({"command": command}, PluginContext(workspace=workspace))
    assert request["kind"] == "destructive_confirmation"
    assert request["requires_human"] is False
    assert request["session_scope"]["outside_file_checks"] is True
    expected = str((Path.home().resolve() / "Desktop" / "Deliverable").resolve())
    assert request["verification_paths"] == [expected]


@pytest.mark.parametrize("command,expected_kind", [
    ('rm -f "$HOME/Desktop/important.txt"', "destructive_confirmation"),
    ('cd .cyrene/scratch\nrm -rf *', "destructive_confirmation"),
    ('cd /tmp\nrm -rf foo', "destructive_confirmation"),
    ('rm -f .cyrene/scratch/a.png\nrm -rf /Users/other/outside', "destructive_confirmation"),
    ('rm -f .cyrene/scratch/a.png\nfind / -name foo', "broad_read_confirmation"),
    ('rm -f .cyrene/scratch/a.png\ncat "$HOME/.ssh/id_rsa"', "read_elevation"),
    ('rm -f .cyrene/scratch/a.png\ntest -f ~root/foo', "read_elevation"),
    ('cd "$HOME" && grep -rl "secret" .', "broad_read_confirmation"),
    ('mv -f foo.dmg ~/Library/Caches/Cyrene/tmp/updates/Cyrene.dmg', "destructive_confirmation"),
    ('rm -f .cyrene/scratch/a.png\ncat <<EOF\nhi\nEOF', "destructive_confirmation"),
    ('rm -f \\\n.cyrene/scratch/a.png', "destructive_confirmation"),
    ('rm -f .cyrene/scratch/a.png\r\ntest -d "$HOME/Desktop"', "destructive_confirmation"),
])
def test_multiline_and_variable_bypass_attempts_still_require_human_confirmation(
    tmp_path,
    permission_temp_root,
    command,
    expected_kind,
):
    scratch = tmp_path / ".cyrene" / "scratch"
    scratch.mkdir(parents=True)
    request = bash_boundary({"command": command}, PluginContext(workspace=tmp_path))
    assert request["kind"] == expected_kind
    assert request["requires_human"] is True
    assert request.get("single_use") is True


def test_historical_audit_edge_cases_in_bash_boundary(tmp_path):
    workspace = tmp_path / "project"
    (workspace / ".cyrene" / "scratch" / "foo").mkdir(parents=True)
    (workspace / "backups").mkdir(parents=True)
    (workspace / "sub").mkdir(parents=True)
    ctx = PluginContext(workspace=workspace)

    # Flat brace expansion & background operator in scratch are allowed without popups
    assert bash_boundary({"command": "rm -rf .cyrene/scratch/foo/{a,b}"}, ctx) is None
    assert bash_boundary(
        {"command": "rm -rf .cyrene/scratch/foo && nohup python3 dl.py > dl.log 2>&1 & sleep 1"},
        ctx,
    ) is None

    # Literal var propagation works across BOTH delete and subsequent reads
    lit_req = bash_boundary(
        {"command": 'BK="backups/baseline-2026" && rm -rf "$BK" && ls -la "$BK" && du -sh "$BK"'},
        ctx,
    )
    assert lit_req is not None
    assert lit_req["kind"] == "destructive_confirmation"
    assert lit_req["requires_human"] is False
    assert lit_req["single_use"] is False

    # macOS /tmp symlink & relative prefixed globs inside /tmp stay temp_bounded auto-review
    for tmp_cmd in ("cd /tmp && rm -rf upds && mkdir upds", "cd /tmp && rm -f seg_*"):
        tmp_req = bash_boundary({"command": tmp_cmd}, ctx)
        assert tmp_req is not None, tmp_cmd
        assert tmp_req["kind"] == "destructive_confirmation"
        assert tmp_req["requires_human"] is False
        assert tmp_req["single_use"] is True

    # Nested double quotes inside "$(...)" parse cleanly instead of falling back to HUMAN rm
    nested_subshell = (
        f'rm -f "{workspace}/.cyrene/scratch/preview.png"\n'
        'test "$(ls "$HOME/Desktop/demo"/*.pdf 2>/dev/null | wc -l | tr -d \' \')" = "29"'
    )
    sub_req = bash_boundary({"command": nested_subshell}, ctx)
    assert sub_req is not None
    assert sub_req["kind"] == "subshell_elevation"
    assert sub_req["requires_human"] is False

    # Multi-cwd delete where ALL reachable cwds stay strictly inside workspace (never auto-allowed as scratch!)
    for multi_cmd in (
        "cd sub && echo hi > local.txt; rm -f local.txt",
        "cd .cyrene/scratch && rm -f check.mjs; rm index.html",
        "cd .cyrene/scratch\nrm -f a.png",
    ):
        multi_req = bash_boundary({"command": multi_cmd}, ctx)
        assert multi_req is not None, multi_cmd
        assert multi_req["kind"] == "destructive_confirmation"
        assert multi_req["requires_human"] is False

    # Unexpanded loop variables in read commands route to auto-review read_elevation, not HUMAN
    for read_cmd in (
        'rm -f .cyrene/scratch/a.png\ntest -f "$UNKNOWN_VAR/foo"',
        'for f in full dragon; do grep -E "READY|Error" /tmp/shot_$f.log | head -5; done',
    ):
        read_req = bash_boundary({"command": read_cmd}, ctx)
        assert read_req is not None, read_cmd
        assert read_req["kind"] == "read_elevation"
        assert read_req["requires_human"] is False


def test_bounded_tmp_cleanup_and_heredoc_delivery_checks_stay_auto_reviewable(tmp_path):
    scratch = tmp_path / ".cyrene" / "scratch" / "voxel-garden"
    scratch.mkdir(parents=True)
    commands = [
        (
            f'cd "{tmp_path}" && rm -rf .cyrene/scratch/voxel-garden '
            '&& rm -f /tmp/shot_*.log /tmp/playtest_final.log '
            '&& ls -lh app.html && python3 - <<\'PY\'\nprint("ok")\nPY'
        ),
        (
            f'cd "{tmp_path}" && (kill $(cat /tmp/floating_http.pid 2>/dev/null) 2>/dev/null || true) '
            '&& rm -f /tmp/floating_http.pid /tmp/isle_debug.pid && ls .cyrene/scratch | head -30'
        ),
        (
            f'cd "{tmp_path}" && ls a.js | sort > /tmp/.cy_files.txt 2>/dev/null || true; '
            'rm -f /tmp/.cy_files.txt /tmp/.cy_lst.txt; wc -l a.js'
        ),
        (
            f'cd "{tmp_path}" && zip -X /tmp/bundle.zip a.txt > /tmp/zip.log '
            '&& mv -f /tmp/bundle.zip bundle.zip && ls -la bundle.zip'
        ),
    ]
    for command in commands:
        request = bash_boundary({"command": command}, PluginContext(workspace=tmp_path))
        assert request["kind"] == "destructive_confirmation", command
        assert request["requires_human"] is False, command
        assert request["single_use"] is True, command
        assert request["session_scope"]["tier"] == "temp_bounded"


def test_quoted_heredoc_code_does_not_false_positive_as_dd_or_rm(tmp_path):
    command = (
        f'cd "{tmp_path}" && cat > npc.js <<\'EOF\'\n'
        'const x = 1;\n'
        'dd = 2;\n'
        'rm = 3;\n'
        'EOF'
    )
    assert bash_boundary({"command": command}, PluginContext(workspace=tmp_path)) is None
    shell_heredoc = "bash <<'EOF'\nrm -rf /\nEOF"
    blocked = bash_boundary({"command": shell_heredoc}, PluginContext(workspace=tmp_path))
    assert blocked["kind"] == "destructive_confirmation"
    assert blocked["requires_human"] is True


def test_recursive_read_boundary_fixes_false_positives_and_keeps_real_broad_scans(tmp_path):
    # Regression cases from installed usage: none of these recursively scan a broad root.
    non_broad = [
        (
            'ls -la ~/Library/Application\\ Support/Godot/export_templates/; '
            'find ~/Library/Application\\ Support/Godot/export_templates -maxdepth 2 | head -30; '
            '/Applications/Godot.app/Contents/MacOS/Godot --version 2>/dev/null; '
            'ls /Applications | grep -iE "android|java|studio"'
        ),
        'grep -rn "FPS" docs README.md | head -40; ls /Applications | grep -i godot',
        'ls -ltr /Applications | head -10',
        'ls /Volumes; echo ---; hdiutil attach /tmp/a.dmg -nobrowse -mountpoint /Volumes/A 2>&1 | tail -5',
        f'cd "{tmp_path.parent}" && grep -rln "pref" . 2>/dev/null | grep -v "/conversations/" | head -30',
        'find /Users/syw -maxdepth 1 -iname "*godot*" 2>/dev/null',
        'find /tmp -maxdepth 2 -name "*.log" 2>/dev/null',
    ]
    for command in non_broad:
        request = bash_boundary({"command": command}, PluginContext(workspace=tmp_path))
        assert request is None or request["kind"] == "read_elevation", (command, request)
        if request is not None:
            assert request["requires_human"] is False, (command, request)

    # Genuine broad recursive scans still require human confirmation and surface the offending segment.
    home = str(Path.home().resolve())
    long_broad = (
        'echo "--- long prefix checking sdk paths ---"; '
        + ("echo padding_for_reason_truncation_regression; " * 8)
        + f'find "{home}" /private/tmp -maxdepth 4 -iname "*android*" 2>/dev/null | head'
    )
    broad_req = bash_boundary({"command": long_broad}, PluginContext(workspace=tmp_path))
    assert broad_req["kind"] == "broad_read_confirmation"
    assert broad_req["requires_human"] is True
    assert broad_req["single_use"] is True
    assert "触发片段：find " in broad_req["reason"]

    ls_recursive = bash_boundary({"command": f'ls -laR "{home}" | head'}, PluginContext(workspace=tmp_path))
    assert ls_recursive["kind"] == "broad_read_confirmation"
    assert ls_recursive["requires_human"] is True


def test_workspace_session_grant_cannot_authorize_unbounded_or_temp_deletions(tmp_path, permission_temp_root):
    context = PluginContext(workspace=tmp_path)
    grants = PermissionGrants(threading.RLock())
    bounded = bash_boundary({"command": "rm first.txt"}, context)
    assert bounded["single_use"] is False
    bounded_scope = grants.session_fingerprint("Bash", bounded)
    assert bounded_scope
    grants.session.add(bounded_scope)

    outside_cmd = {"command": f'rm -rf "{tmp_path.parent}/outside-dir"'}
    outside_req = bash_boundary(outside_cmd, context)
    assert outside_req["requires_human"] is True
    assert outside_req["single_use"] is True
    assert grants.session_fingerprint("Bash", outside_req) == ""
    assert not grants.consume(
        grants.fingerprint("Bash", outside_cmd, outside_req),
        grants.session_fingerprint("Bash", outside_req),
    )

    tmp_cmd = {"command": f'rm -f "{permission_temp_root}/shot_01.log"'}
    tmp_req = bash_boundary(tmp_cmd, context)
    assert tmp_req["requires_human"] is False
    assert tmp_req["single_use"] is True
    assert grants.session_fingerprint("Bash", tmp_req) == ""
    assert not grants.consume(
        grants.fingerprint("Bash", tmp_cmd, tmp_req),
        grants.session_fingerprint("Bash", tmp_req),
    )


def test_multiline_mixed_scratch_and_workspace_delete_is_not_scratch_cleanup(tmp_path):
    scratch = tmp_path / ".cyrene" / "scratch"
    scratch.mkdir(parents=True)
    request = bash_boundary(
        {"command": "rm -f .cyrene/scratch/a.png\nrm -f index.html"},
        PluginContext(workspace=tmp_path),
    )
    assert request["kind"] == "destructive_confirmation"
    assert request["requires_human"] is False


def test_permission_question_wraps_bash_commands_in_code_block_for_markdown():
    from cyrene.core.plugin.permission_grants import permission_question

    raw_cmd = (
        'rm -f "/tmp/outside.png"\n'
        'test -d "$HOME/Desktop/A" && test -f "$HOME/Desktop/A/B.md"'
    )
    request = {
        "kind": "destructive_confirmation",
        "operation": "文件删除操作",
        "reason": f"命令：{raw_cmd}",
        "requires_human": True,
    }
    question = permission_question(
        request,
        tool_name="Bash",
        operation="文件删除操作",
        kind="destructive_confirmation",
        requires_human=True,
        fingerprint="fp-1",
        session_fingerprint="scope-1",
        round_id="r1",
        client_request_id="c1",
    )
    assert "Agent 尝试执行文件删除操作" in question["text"]
    assert f"原因：命令：\n```sh\n{raw_cmd}\n```" in question["text"]
    for emoji in ("⚠️", "📂", "💡"):
        assert emoji not in question["text"]
    # Raw plain-text reason is preserved for the non-Markdown live confirmation card.
    assert question["permission"]["reason"] == f"命令：{raw_cmd}"

    from cyrene.workbench.core_adapter.bridge import WorkbenchPendingQuestion

    projected = WorkbenchPendingQuestion.from_mapping(question).as_dict()
    assert projected["meta"] == {
        "kind": "destructive_confirmation",
        "tool_name": "Bash",
        "operation": "文件删除操作",
        "reason": f"命令：{raw_cmd}",
    }
    assert "fingerprint" not in projected["meta"]

    tricky_cmd = "echo ``` && rm -f /tmp/a"
    tricky_q = permission_question(
        {"kind": "destructive_confirmation", "reason": f"命令：{tricky_cmd}"},
        tool_name="Bash",
        operation="文件删除操作",
        kind="destructive_confirmation",
        requires_human=True,
        fingerprint="fp-2",
        session_fingerprint="",
        round_id="r1",
        client_request_id="c1",
    )
    assert f"````sh\n{tricky_cmd}\n````" in tricky_q["text"]


def test_elevation_boundaries_declare_session_scope_and_unscoped_hides_session_option(tmp_path):
    from cyrene.core.plugin.core_impl.permission_boundaries import path_boundary
    from cyrene.core.plugin.permission_grants import permission_question

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside_a = tmp_path / "outside-a.txt"
    outside_b = tmp_path / "outside-b.txt"
    context = PluginContext(workspace=workspace)
    grants = PermissionGrants(threading.RLock())

    read_a = path_boundary(str(outside_a), context, kind="read_elevation", operation="读取文件")
    read_b = path_boundary(str(outside_b), context, kind="read_elevation", operation="读取文件")
    write_a = path_boundary(str(outside_a), context, kind="write_permission_request", operation="写入文件")
    subshell_a = bash_boundary({"command": "echo $(date)"}, context)
    subshell_b = bash_boundary({"command": "echo $(uname)"}, context)
    assert read_a["session_scope"] == read_b["session_scope"]
    assert read_a["session_scope"] != write_a["session_scope"]
    assert subshell_a["session_scope"] == subshell_b["session_scope"]

    read_scope = grants.session_fingerprint("Read", read_a)
    assert read_scope
    grants.session.add(read_scope)
    assert grants.consume(
        grants.fingerprint("Read", {"path": str(outside_b)}, read_b),
        grants.session_fingerprint("Read", read_b),
    )
    assert not grants.consume(
        grants.fingerprint("Write", {"path": str(outside_a)}, write_a),
        grants.session_fingerprint("Write", write_a),
    )

    unscoped = permission_question(
        {"kind": "custom_elevation", "reason": "no scope"},
        tool_name="Custom", operation="custom", kind="custom_elevation",
        requires_human=False, fingerprint="fp", session_fingerprint="",
        round_id="r1", client_request_id="c1",
    )
    assert [opt["id"] for opt in unscoped["options"]] == ["allow_once", "deny"]
    scoped = permission_question(
        read_a,
        tool_name="Read", operation="读取文件", kind="read_elevation",
        requires_human=False, fingerprint="fp", session_fingerprint=read_scope,
        round_id="r1", client_request_id="c1",
    )
    assert [opt["id"] for opt in scoped["options"]] == ["allow_once", "allow_session", "deny"]


def test_task_human_permission_is_blocked_without_pausing_or_deleting(tmp_path):
    from test_task_contexts import make_session

    target = tmp_path / "deliverable.txt"
    target.write_text("keep")
    calls = []

    async def model(arguments, context):
        calls.append(arguments)
        if len(calls) == 1:
            return {"content": "", "tool_calls": [{"id": "cleanup", "name": "Bash",
                    "arguments": {"command": "rm deliverable.txt"}}]}
        return {"content": "Kept the file and completed without optional cleanup.", "tool_calls": []}

    session = make_session(tmp_path, model)
    session._plugin_context_data["assistant_owner_session_id"] = "assistant_global"
    session._plugin_context_data["run_context"] = {"permission_mode": "auto"}
    try:
        session.submit("Finish the task", run_id="task-denial")
        asyncio.run(session.drain())
        assert target.read_text() == "keep"
        assert session.pending_output() is None
        assert session.final_output("task-denial")["content"].startswith("Kept the file")
        assert len(calls) == 2
        assert "Task permission request denied by default" in str(calls[1])
    finally:
        session.close()


@pytest.mark.parametrize("task,kind,expected", [
    (True, "destructive_confirmation", "deny"),
    (False, "destructive_confirmation", "confirm"),
    (True, "scratch_cleanup", "review"),
])
def test_task_denial_preserves_auto_review_and_parent_confirmation(tmp_path, task, kind, expected):
    from datetime import datetime, timezone
    from cyrene.core.hook import HookEvent, PRE_TOOL_USE
    from test_task_contexts import make_session

    session = make_session(tmp_path)
    session._plugin_context_data["assistant_owner_session_id"] = "assistant_global" if task else ""
    session._plugin_context_data["run_context"] = {"permission_mode": "auto"}
    try:
        result = session._permission_requirement(HookEvent(
            PRE_TOOL_USE, session.tree.id, datetime.now(timezone.utc),
            payload={"tool": {"name": "Bash", "arguments": {"command": "rm example"}},
                     "permission": {"kind": kind, "operation": "cleanup", "reason": "test"}},
        ))
        assert result.action == expected
    finally:
        session.close()


@pytest.mark.parametrize('answer', ['不同意', '始终拒绝', 'allow_once', 'deny'])
def test_untyped_legacy_options_cannot_grant(answer):
    grants = PermissionGrants(threading.RLock())
    grants.record_answer({'permission': {'fingerprint': 'call'},
                          'options': [{'id': 'allow_once', 'label': answer}]}, answer, None, None)
    assert not grants.consume('call')


def test_explicit_decision_survives_codec_and_does_not_infer_scope_from_label():
    from cyrene.core.plugin.result_codec import question_options
    grants = PermissionGrants(threading.RLock())
    pending = {'permission': {'fingerprint': 'call'}, 'options': question_options([
        {'id': 'once', 'label': '本次会话 始终', 'decision': 'allow', 'scope': 'once'},
        {'id': 'deny', 'label': '不同意', 'decision': 'deny', 'scope': 'none'},
    ])}
    for answer in ('不同意', 'deny', '本次会话 始终', 'unknown'):
        grants.record_answer(pending, answer, None, None)
        assert not grants.consume('call')
    grants.record_answer(pending, 'once', None, None)
    assert grants.consume('call')
    assert not grants.consume('call')
    assert not grants.session


def test_single_use_rejects_session_choice_even_if_stored_pending_is_malformed():
    grants = PermissionGrants(threading.RLock())
    grants.record_answer({'permission': {'fingerprint': 'call', 'single_use': True},
                          'options': [{'id': 'session', 'label': 'approve', 'decision': 'allow', 'scope': 'session'}]},
                         'session', None, None)
    assert not grants.consume('call')


def test_question_builder_rejects_untyped_custom_options():
    from cyrene.core.plugin.permission_grants import permission_question
    question = permission_question({'options': ['不同意']}, tool_name='Bash', operation='delete',
        kind='destructive_confirmation', requires_human=True, fingerprint='call',
        session_fingerprint='', round_id='', client_request_id='')
    assert question['options'] == [{'id': 'deny', 'label': '拒绝', 'decision': 'deny', 'scope': 'none'}]


def test_approved_toolbox_clicks_resume_individually_before_model(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.cyrene_application import _ui_action, ui_click
    from cyrene.workbench.application import app_control

    clicks = []
    model_calls = 0

    async def host(method, args):
        if method == "ui.snapshot.current":
            return {"ok": True, "snapshot_id": "settings", "revision": 4,
                    "root": {"node_id": args["parent_node_id"], "actions": [
                        {"action_id": "invoke", "kind": "invoke", "risk": "R2"},
                    ]}}
        assert method == "ui.gesture.execute_current"
        clicks.append(args["node_id"])
        return {"ok": True, "revision": 4}

    async def no_delegation(*_args):
        return ""

    async def model(_args, _context):
        nonlocal model_calls
        model_calls += 1
        if model_calls > 1:
            return {"content": "finished", "tool_calls": []}
        return {"content": "", "tool_calls": [
            {"id": node, "name": "toolbox", "arguments": {
                "operation": "invoke", "name": "CyreneUIClick", "arguments": {
                    "snapshot_id": "settings", "revision": 4, "node_id": node,
                    "action_id": "invoke", "reason": "Open the provider", "idempotency_key": node,
                },
            }} for node in ("provider-a", "provider-b")
        ]}

    monkeypatch.setattr(_ui_action, "call_host", host)
    monkeypatch.setattr(app_control, "_consume_explicit_user_delegation", no_delegation)
    monkeypatch.setattr(app_control, "_AUDIT_PATH", tmp_path / "audit.jsonl")
    monkeypatch.setattr(app_control, "_IDEMPOTENCY_PATH", tmp_path / "idempotency.json")
    registry = PluginRegistry()
    registry.register_pack(PluginPack("model", "model", (
        Plugin("MiniMax", "fake", {"type": "object"}, model, kind="model"),
    )), source="test")
    registry.register_pack(PluginPack("app", "app", (
        Plugin("CyreneUIClick", "Click", ui_click.TOOL_DEF["function"]["parameters"], ui_click.handler),
    )), source="test")
    plugin_directory = tmp_path / "plugins"
    plugin_directory.mkdir()
    session = AgentSession(tmp_path / "data", tmp_path / "workspace", plugin_directory, registry=registry,
                           plugin_context_data={"run_context": {"conversation_source": "desktop_local"}})
    bridge = WorkbenchSessionBridge(session)
    try:
        first = asyncio.run(bridge.submit_result("Open providers", run_id="open"))
        assert not clicks
        question = first.pending_question
        second = asyncio.run(bridge.answer_result(question.id, "allow_once"))
        assert clicks == ["provider-a"] and model_calls == 1
        with pytest.raises(ValueError):
            session.answer(question.id, "allow_once")
        final = asyncio.run(bridge.answer_result(second.pending_question.id, "deny"))
        assert final.text == "finished"
        assert clicks == ["provider-a"] and model_calls == 2
    finally:
        bridge.close()


def test_manual_permission_approval_omits_trace_while_denial_records_permission_review(tmp_path):
    from cyrene.workbench.chat.run_timeline import RunTimeline
    from cyrene.workbench.core_adapter.tool_activity_projection import project_tool_activity_messages

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    for name in ("first.txt", "second.txt"):
        (workspace / name).write_text("temporary test file")
    commands = iter(["rm first.txt", "rm second.txt"])
    calls = 0

    async def model(_arguments, _context):
        nonlocal calls
        command = next(commands, None)
        calls += 1
        if command is None:
            return {"content": "done", "tool_calls": []}
        return {
            "content": "",
            "tool_calls": [{"id": f"delete-{calls}", "name": "Bash", "arguments": {"command": command}}],
        }

    registry = PluginRegistry()
    registry.register_pack(PluginPack("model", "model", (
        Plugin("MiniMax", "fake", {"type": "object"}, model, kind="model"),
    )), source="test")
    plugin_directory = tmp_path / "plugins"
    plugin_directory.mkdir()
    session = AgentSession(
        tmp_path / "data", workspace, plugin_directory, registry=registry, tree_id="perm-mixed",
    )
    bridge = WorkbenchSessionBridge(session)
    try:
        first = asyncio.run(bridge.submit_result("Delete temporary files", run_id="perm-mixed"))
        assert first.pending_question is not None
        assert first.pending_question.as_dict().get("hideAnswerInChat") is True

        approve_events = []
        second = asyncio.run(
            bridge.answer_result(first.pending_question.id, "allow_once", publish=approve_events.append)
        )
        assert not (workspace / "first.txt").exists()
        assert not any(ev.get("type") == "permission.reviewed" for ev in approve_events)
        assistant_nodes_after_approve = [
            node["value"] for node in session.snapshot()["nodes"]
            if node["value"].get("role") == "assistant" and node["value"].get("tool_calls")
        ]
        assert all(not node.get("permission_reviews") for node in assistant_nodes_after_approve)

        assert second.pending_question is not None
        deny_events = []
        deny_timeline = RunTimeline("run-deny")

        def on_deny_event(ev):
            deny_events.append(ev)
            deny_timeline.apply(ev)

        final = asyncio.run(
            bridge.answer_result(second.pending_question.id, "deny", publish=on_deny_event)
        )
        assert final.text == "done"
        assert (workspace / "second.txt").exists()
        reviewed = [ev for ev in deny_events if ev.get("type") == "permission.reviewed"]
        assert len(reviewed) == 1
        assert reviewed[0]["payload"]["approved"] is False
        assert reviewed[0]["payload"]["decisions"][0]["tool"] == "Bash"
        assert reviewed[0]["payload"]["decisions"][0]["approved"] is False

        perm_traces = [
            entry
            for msg in deny_timeline.messages()
            for entry in msg.get("trace") or ()
            if entry.get("kind") == "permission"
        ]
        assert len(perm_traces) == 1
        assert perm_traces[0]["failed"] is True
        assert perm_traces[0]["status"] == "failed"
        assert "Bash" in perm_traces[0]["preview"]

        projected = project_tool_activity_messages(session.snapshot(), "perm-mixed")
        projected_perms = [
            entry
            for msg in projected
            for entry in msg.get("trace") or ()
            if entry.get("kind") == "permission"
        ]
        assert len(projected_perms) == 1
        assert projected_perms[0]["failed"] is True
        assert projected_perms[0]["status"] == "failed"
        assert "Bash" in projected_perms[0]["preview"]
    finally:
        bridge.close()
