import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def _setup_isolated_skills(monkeypatch, tmp_path):
    from cyrene.plugins.builtin.cyrene_skills import skills

    records: list[dict] = []
    storage = tmp_path / "installed_skills"
    monkeypatch.setattr(skills, "_SKILLS_DIR", storage.resolve())
    monkeypatch.setattr(skills, "skill_settings_records", lambda: [dict(r) for r in records])

    def _save(next_records):
        records[:] = [dict(r) for r in next_records]

    monkeypatch.setattr(skills, "save_skill_settings_records", _save)
    return skills, records, storage


def test_installed_skill_uses_migrated_plugin_path(monkeypatch, tmp_path):
    from cyrene.plugins.builtin.cyrene_skills import skills

    installed_root = tmp_path / "current" / "data" / "installed_skills"
    skill_dir = installed_root / "demo-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: Demo Skill\ndescription: Restored skill\n---\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(skills, "_SKILLS_DIR", installed_root)

    payload = skills.skill_payload_from_record({
        "id": "demo-skill",
        "enabled": True,
        "stored_path": str(skill_dir),
    })

    assert payload is not None
    assert payload["name"] == "Demo Skill"
    assert payload["scope"] == "global"
    assert payload["origin"] == "external"
    assert Path(payload["stored_path"]) == skill_dir


def test_legacy_skills_storage_migrates_once_and_rewrites_paths(monkeypatch, tmp_path):
    from cyrene.plugins.builtin.cyrene_skills.application import (
        migrate_legacy_skills_storage,
    )
    from cyrene.plugins.builtin.cyrene_skills import skills

    legacy_root = tmp_path / "data"
    plugin_root = legacy_root / "plugin_data" / "cyrene_skills"
    legacy_skill = legacy_root / "installed_skills" / "demo"
    legacy_skill.mkdir(parents=True)
    (legacy_skill / "SKILL.md").write_text("# Demo\n", encoding="utf-8")

    records = [{
        "id": "demo",
        "enabled": True,
        "stored_path": str(legacy_skill),
    }]
    saved: list[list[dict]] = []
    monkeypatch.setattr(skills, "skill_settings_records", lambda: records)
    monkeypatch.setattr(
        skills,
        "save_skill_settings_records",
        lambda value: saved.append(value),
    )

    migrate_legacy_skills_storage(legacy_root, plugin_root)

    migrated_skill = plugin_root / "installed_skills" / "demo"
    assert migrated_skill.is_dir()
    assert records[0]["stored_path"] == str(migrated_skill)
    assert saved == [records]

    migrate_legacy_skills_storage(legacy_root, plugin_root)
    assert saved == [records]


def test_managed_skill_project_and_global_scoping_and_updates(monkeypatch, tmp_path):
    skills, _records, _storage = _setup_isolated_skills(monkeypatch, tmp_path)

    res_a = skills.save_managed_skill(
        skill_id="release-check",
        name="Release Check",
        description="Verify release builds",
        skill_md="---\nname: Release Check\ndescription: Verify release builds\n---\n\n# Steps\n1. Run build.\n",
        files=[{"path": "scripts/check.py", "content": "print('ok')\n"}],
        scope="project",
        project_id="project_alpha",
        origin="learned",
    )
    assert res_a["ok"] is True
    assert res_a["warnings"] == []
    assert res_a["skill"]["scope"] == "project"
    assert res_a["skill"]["project_id"] == "project_alpha"

    # Same slug in another project auto-suffixes for globally unique /skill:<id>
    res_b = skills.save_managed_skill(
        skill_id="release-check",
        name="Release Check Beta",
        skill_md="---\nname: Release Check Beta\ndescription: Beta checks\n---\n\n# Steps\n",
        scope="project",
        project_id="project_beta",
        origin="learned",
    )
    assert res_b["ok"] is True
    assert res_b["skill"]["id"] == "release-check-2"

    res_g = skills.save_managed_skill(
        skill_id="shared-audit",
        name="Shared Audit",
        skill_md="---\nname: Shared Audit\ndescription: Global audit\n---\n\n# Audit\n",
        scope="global",
        origin="learned",
    )
    assert res_g["ok"] is True

    alpha_ids = {s["id"] for s in skills.build_skills(project_id="project_alpha")}
    beta_ids = {s["id"] for s in skills.build_skills(project_id="project_beta")}
    assert alpha_ids == {"release-check", "shared-audit"}
    assert beta_ids == {"release-check-2", "shared-audit"}

    # Read attached Python script via ReadSkillResource
    res_file = skills.read_skill_resource(
        "release-check", "scripts/check.py", project_id="project_alpha"
    )
    assert res_file["ok"] is True
    assert res_file["binary"] is False
    assert "print('ok')" in res_file["content"]

    # Cannot read alpha's project skill from beta
    blocked = skills.read_skill_resource(
        "release-check", "scripts/check.py", project_id="project_beta"
    )
    assert blocked["ok"] is False

    # Promote alpha skill to global and verify bundle update
    updated = skills.update_managed_skill(
        "release-check",
        scope="global",
        skill_md="---\nname: Release Check\ndescription: Updated global\n---\n\n# Updated\n",
    )
    assert updated["ok"] is True
    assert updated["skill"]["scope"] == "global"
    assert "release-check" in {s["id"] for s in skills.build_skills(project_id="project_beta")}

    bundle = skills.read_managed_skill_bundle("release-check")
    assert bundle is not None
    assert "# Updated" in bundle["skill_md"]
    assert bundle["attached_files"][0]["path"] == "scripts/check.py"


def test_session_start_progressive_disclosure_and_cache_fingerprint(monkeypatch, tmp_path):
    from cyrene.plugins.builtin.cyrene_skills.skill_context import SkillContextHooks

    skills, _records, _storage = _setup_isolated_skills(monkeypatch, tmp_path)
    skills.save_managed_skill(
        skill_id="alpha-only",
        name="Alpha Workflow",
        skill_md="---\nname: Alpha Workflow\ndescription: Alpha steps\n---\n\n# Secret body\n",
        scope="project",
        project_id="project_alpha",
    )
    skills.save_managed_skill(
        skill_id="beta-only",
        name="Beta Workflow",
        skill_md="---\nname: Beta Workflow\ndescription: Beta steps\n---\n\n# Beta body\n",
        scope="project",
        project_id="project_beta",
    )

    hooks = SkillContextHooks(SimpleNamespace(
        tree_id="chat_1",
        data={"project_id": "project_alpha", "language": "en"},
    ))
    event = SimpleNamespace(payload={})

    fp1 = asyncio.run(hooks.session_start_cache_fingerprint(event))
    mounted = asyncio.run(hooks.on_session_start(event))

    assert len(fp1) == 1
    assert fp1[0][0] == "alpha-only"
    assert "Alpha Workflow (ID: alpha-only)" in mounted["context"]
    assert "Beta Workflow" not in mounted["context"]
    assert "Secret body" not in mounted["context"]

    # Updating SKILL.md changes content_hash and invalidates the SessionStart fingerprint
    skills.update_managed_skill(
        "alpha-only",
        skill_md="---\nname: Alpha Workflow\ndescription: Alpha steps\n---\n\n# Updated body\n",
    )
    fp2 = asyncio.run(hooks.session_start_cache_fingerprint(event))
    assert fp2 != fp1


def test_save_skill_tool_writes_managed_storage_without_workspace_files(monkeypatch, tmp_path):
    from cyrene.core.plugin import PluginContext
    from cyrene.plugins.builtin.cyrene_skills import save_skill

    skills, _records, storage = _setup_isolated_skills(monkeypatch, tmp_path)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    ctx = PluginContext(
        workspace=workspace,
        data={
            "run_context": {
                "project_id": "project_demo",
                "session_id": "chat_demo",
                "round_id": "run_1",
                "session_title": "Demo Chat",
            }
        },
    )
    raw = asyncio.run(save_skill._tool_save_skill(
        {
            "name": "Fast Test Runner",
            "description": "Run focused pytest suites",
            "skill_md": "# Fast Test Runner\n\n1. Run `uv run pytest`.\n",
            "files": [{"path": "scripts/run_tests.sh", "content": "#!/bin/sh\nuv run pytest\n"}],
        },
        ctx,
    ))
    payload = json.loads(raw)
    assert payload["ok"] is True
    assert payload["skill"]["scope"] == "project"
    assert payload["skill"]["project_id"] == "project_demo"
    assert payload["skill"]["slash_command"].startswith("/skill:")
    # Workspace remains completely clean
    assert list(workspace.iterdir()) == []
    # Stored in managed storage with provenance
    bundle = skills.read_managed_skill_bundle(payload["skill"]["id"])
    assert bundle is not None
    assert bundle["learned_from"]["chat_id"] == "chat_demo"
    assert (storage / payload["skill"]["id"] / "scripts" / "run_tests.sh").is_file()


def test_distiller_context_tree_and_http_routes(monkeypatch, tmp_path):
    from cyrene.core.context import ContextStoreRouter
    from cyrene.plugins.builtin.cyrene_skills.distiller import (
        SkillDistiller,
        TrajectoryReader,
        redact_sensitive_value,
    )
    from cyrene.plugins.builtin.cyrene_skills.routes import (
        ProjectScopeResolver,
        register_skill_learning_routes,
    )

    skills, _records, _storage = _setup_isolated_skills(monkeypatch, tmp_path)

    # Verify redaction strips credentials
    redacted = redact_sensitive_value({
        "Authorization": "Bearer secret-token-123",
        "command": "curl -H 'api_key=sk-1234567890abcdefghijklmnop' https://example.com",
    })
    assert redacted["Authorization"] == "[redacted]"
    assert "sk-1234567890" not in redacted["command"]

    # Build a real ContextTree with a multi-tool round
    ctx_dir = tmp_path / "context"
    with ContextStoreRouter(ctx_dir) as router:
        tree = router.create_tree({"role": "system"}, tree_id="chat_1")
        u = router.mount(tree.id, tree.root_id, {"role": "user", "content": "Run build and tests", "run_id": "run_1"})
        a1 = router.mount(tree.id, u.id, {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "c1", "name": "Bash", "arguments": {"command": "npm run build"}},
                {"id": "c2", "name": "Bash", "arguments": {"command": "uv run pytest"}},
            ],
        })
        tr = router.mount(tree.id, a1.id, {
            "role": "tool_results",
            "results": [
                {"call_id": "c1", "name": "Bash", "success": True, "value": "built ok"},
                {"call_id": "c2", "name": "Bash", "success": True, "value": "10 passed"},
            ],
        })
        router.mount(tree.id, tr.id, {"role": "assistant", "content": "Build and tests succeeded."})

    reader = TrajectoryReader(tmp_path / "wb.sqlite", context_directory=ctx_dir)

    class FakeRepo:
        def read_summaries(self):
            return {
                "chats": [
                    {
                        "id": "chat_1",
                        "kind": "chat",
                        "title": "Build Verification",
                        "projectId": "project_1",
                        "updatedAt": "2027-01-01T10:00:00Z",
                        "messageCount": 2,
                    }
                ]
            }

        def get(self, chat_id):
            return {"id": chat_id, "title": "Build Verification", "projectId": "project_1", "messages": []}

    monkeypatch.setattr(reader, "_repository", lambda: FakeRepo())

    async def fake_primary_model(system_prompt: str, user_prompt: str) -> str:
        assert "SKILL.md" in system_prompt
        if '"mode":"refine"' in user_prompt:
            return json.dumps({
                "id": "build-verify",
                "name": "Build Verify",
                "description": "Updated build and test checklist",
                "tags": ["build"],
                "change_summary": "Added git status step",
                "skill_md": "---\nname: Build Verify\ndescription: Updated build and test checklist\n---\n\n# Steps\n1. Build\n2. Check git status\n3. Test\n",
                "files": [],
            })
        return json.dumps({
            "id": "build-verify",
            "name": "Build Verify",
            "description": "Build frontend and run pytest",
            "tags": ["build", "test"],
            "change_summary": "",
            "skill_md": "---\nname: Build Verify\ndescription: Build frontend and run pytest\n---\n\n# Steps\n1. Build\n2. Test\n",
            "files": [{"path": "scripts/bad.py", "content": "def broken(:\n"}],
        })

    distiller = SkillDistiller(reader, model_caller=fake_primary_model)
    app = FastAPI()
    router = APIRouter()
    register_skill_learning_routes(
        router,
        projects=ProjectScopeResolver(lambda raw: "project_1" if raw == "default" else None),
        trajectory_reader=reader,
        distiller=distiller,
    )
    app.include_router(router)
    client = TestClient(app)

    chats_resp = client.get("/api/skills-learning/chats", params={"project": "default"})
    assert chats_resp.status_code == 200
    assert chats_resp.json()["chats"][0]["id"] == "chat_1"

    rounds_resp = client.get("/api/skills-learning/chats/chat_1/rounds")
    assert rounds_resp.status_code == 200
    rounds = rounds_resp.json()["rounds"]
    assert len(rounds) == 1
    assert rounds[0]["tool_counts"] == {"Bash": 2}

    draft_resp = client.post("/api/skills-learning/draft", json={
        "mode": "from_chat",
        "project_id": "project_1",
        "chat_id": "chat_1",
        "round_ids": ["run_1"],
    })
    assert draft_resp.status_code == 200
    draft = draft_resp.json()["draft"]
    assert draft["id"] == "build-verify"
    assert draft["scope"] == "project"
    # Syntax warning surfaced without discarding user-editable file
    assert len(draft["validation_warnings"]) == 1
    assert draft["validation_warnings"][0]["path"] == "scripts/bad.py"

    # Save draft via /save
    save_resp = client.post("/api/skills-learning/save", json={
        "id": draft["id"],
        "name": draft["name"],
        "description": draft["description"],
        "skill_md": draft["skill_md"],
        "files": [{"path": "scripts/run.py", "content": "print('ok')\n"}],
        "scope": "project",
        "project_id": "project_1",
        "learned_from": draft["learned_from"],
    })
    assert save_resp.status_code == 200
    assert save_resp.json()["skill"]["id"] == "build-verify"

    # Refine existing skill
    refine_resp = client.post("/api/skills-learning/draft", json={
        "mode": "refine",
        "project_id": "project_1",
        "target_skill_id": "build-verify",
        "instruction": "Add git status step",
    })
    assert refine_resp.status_code == 200
    assert refine_resp.json()["draft"]["change_summary"] == "Added git status step"
    assert refine_resp.json()["draft"]["old_skill_md"] != ""

    # List, update, and delete
    list_resp = client.get("/api/skills-learning/skills", params={"project": "project_1"})
    assert list_resp.status_code == 200
    assert list_resp.json()["counts"]["total"] == 1

    upd_resp = client.put("/api/skills-learning/skills/build-verify", json={"enabled": False})
    assert upd_resp.status_code == 200
    assert upd_resp.json()["skill"]["enabled"] is False

    del_resp = client.delete("/api/skills-learning/skills/build-verify")
    assert del_resp.status_code == 200
    assert skills.build_skills() == []


def test_browser_user_events_ring_buffer_migrated_to_browser_pack():
    from cyrene.core.plugin import PluginContext
    from cyrene.plugins.builtin.cyrene_browser.application import BrowserApplicationService
    from cyrene.plugins.builtin.cyrene_browser import user_events

    service = BrowserApplicationService(Path("/tmp/cyrene-browser-test"))
    asyncio.run(service.record_browser_user_event(
        session_id="chat_b1",
        round_id="r1",
        event_kind="input",
        payload={"value": "super-secret"},
        browser_url="https://example.com/login",
        browser_title="Login",
        target={"type": "password", "name": "password"},
    ))
    asyncio.run(service.record_browser_user_event(
        session_id="chat_b1",
        round_id="r1",
        event_kind="click",
        payload={"x": 10, "y": 20},
        browser_url="https://example.com/login",
        browser_title="Login",
        target={"role": "button", "text": "Sign in"},
    ))

    events = asyncio.run(service.list_recent_browser_user_events(session_id="chat_b1", round_id="r1"))
    assert len(events) == 2
    assert events[0]["payload"]["value"] == "[redacted]"
    assert "Sign in" in events[1]["action_summary"]

    tool_out = asyncio.run(user_events._tool_browser_user_events(
        {"limit": 10},
        PluginContext(
            data={"run_context": {"session_id": "chat_b1", "round_id": "r1"}},
            services={"browser": service},
        ),
    ))
    assert "browser.user.click" in tool_out
    assert "super-secret" not in tool_out


def test_skills_setup_application_exposes_frontend_module_and_routes(tmp_path):
    from cyrene.plugins.context import PluginApplicationContext
    from cyrene.plugins.builtin.cyrene_skills.application import setup_application

    ctx = PluginApplicationContext(
        app=FastAPI(),
        router=APIRouter(),
        data_directory=tmp_path,
        plugin_directory=tmp_path / "plugins",
        db_path=str(tmp_path / "cyrene.sqlite"),
        bot=None,
        services={},
        frontend_modules=[],
        search_providers=[],
        startup_handlers=[],
        shutdown_handlers=[],
    )
    setup_application(ctx)

    assert "skills" in ctx.frontend_modules
    assert "skills" in ctx.services
    paths = {route.path for route in ctx.router.routes}
    assert "/api/skills-learning/skills" in paths
    assert "/api/skills-learning/draft" in paths
    assert "/api/skills-learning/save" in paths
    assert "/api/skills-learning/chats" in paths


def test_skill_edits_keep_omitted_files_and_sync_frontmatter(monkeypatch, tmp_path):
    skills, _, storage = _setup_isolated_skills(monkeypatch, tmp_path)
    source = tmp_path / "bundle"
    source.mkdir()
    original = "---\nname: Original\ndescription: Example\nlicense: MIT\n---\n# Body"
    (source / "SKILL.md").write_text(original)
    assets = {"logo.png": b"\x89PNG\x00", "page.html": b"<p>Hello</p>", "data.csv": b"a,b\r\n"}
    for filename, body in assets.items():
        (source / filename).write_bytes(body)
    assert skills.install_skill_from_path(source)["ok"]
    saved = skills.update_managed_skill("bundle", skill_md=original + " revised")
    assert saved["ok"]
    assert all((storage / "bundle" / path).read_bytes() == body for path, body in assets.items())
    updated = skills.save_managed_skill(
        skill_id="bundle", skill_md=original, replace_existing=True, name='Edited: "abc"',
        files=[{"path": "data.csv", "content": "updated"}],
    )
    assert updated["skill"]["name"] == 'Edited: "abc"'
    assert "license: MIT" in updated["skill"]["preview"]
    assert (storage / "bundle" / "data.csv").read_text() == "updated"
    assert (storage / "bundle" / "logo.png").read_bytes() == assets["logo.png"]


def test_skill_install_and_composer_are_project_scoped(monkeypatch, tmp_path):
    from cyrene.plugins.builtin.cyrene_composer_context.application import ComposerContextService
    from cyrene.plugins.builtin.cyrene_skills.application import SkillsApplication
    from cyrene.workbench.chat import slash_commands

    skills, _, storage = _setup_isolated_skills(monkeypatch, tmp_path)
    source = tmp_path / "workflow.md"
    source.write_text("# Only this project")
    service = SkillsApplication(storage, storage, storage, None, "")
    composer = ComposerContextService(
        SimpleNamespace(list_packs=lambda: []),
        service_resolver=lambda name: service if name == "skills" else None,
    )
    monkeypatch.setattr(slash_commands, "_composer_context_service", lambda: composer)
    monkeypatch.setattr(slash_commands, "_plugin_workflow_catalog", lambda: [])
    monkeypatch.setattr(composer, "_option_catalog", lambda *_: {
        "soul": {"available": False}, "workspace": {"available": True},
        "remoteDevices": {"available": False},
    })
    monkeypatch.setattr(composer, "_mcp_catalog", lambda *_: [])
    monkeypatch.setattr(composer, "_remote_device_catalog", lambda *_: [])
    for pid in ("alpha", "beta"):
        installed = service.install_skill(source, scope="project", project_id=pid)
        assert installed["ok"] and not installed.get("already_installed")
        assert service.install_skill(source, scope="project", project_id=pid)["already_installed"]
        assert len(service.catalog(project_id=pid)) == 1
    assert len(service.catalog()) == 2
    assert not skills.load_skill("workflow")
    assert not skills.load_skill("workflow", project_id="beta")
    assert not skills.read_skill_resource("workflow-2", "workflow.md", project_id="beta")["ok"]
    assert not skills.save_managed_skill(
        skill_id="workflow", project_id="beta", replace_existing=True, skill_md="changed"
    )["ok"]
    assert asyncio.run(slash_commands.resolve_slash_command("skill:workflow", "alpha"))
    assert not asyncio.run(slash_commands.resolve_slash_command("skill:workflow", "beta"))
    assert not asyncio.run(slash_commands.resolve_slash_command("skill:workflow", ""))
    for pid, expected in (("alpha", ["workflow"]), ("beta", []), ("", [])):
        selected = {"skills": ["workflow"]}
        assert composer.resolve(selected, project_id=pid)["skills"] == expected
    services = {"skills": service}
    data = {"project_id": "alpha", "context_activations": {"skills": ["workflow"]}}
    assert "Only this project" in composer.build_session_context(data, workspace=tmp_path, services=services)
    import pytest
    with pytest.raises(ValueError, match="workflow"):
        composer.build_session_context(dict(data, project_id="beta"), workspace=tmp_path, services=services)


def test_distiller_filters_structured_results_and_all_prompt_sources(monkeypatch, tmp_path):
    from cyrene.plugins.builtin.cyrene_skills.distiller import (
        SkillDistiller, _pack_rounds_for_prompt, _rounds_from_context_nodes,
    )

    skills, _, _ = _setup_isolated_skills(monkeypatch, tmp_path)
    assert skills.save_managed_skill(
        skill_id="sample", scope="global", skill_md="# Steps\npassword: demo-secret-a",
        files=[{"path": "config.py", "content": 'api_key = "demo-secret-b"'}],
    )["ok"]
    nodes = [SimpleNamespace(value=value) for value in [
        {"role": "user", "content": "Do something useful"},
        {"role": "assistant", "tool_calls": [{"id": "x", "name": "Read"}, {"id": "y", "name": "Read"}]},
        {"role": "tool_results", "results": [
            {"call_id": "x", "value": json.dumps({"password": "demo-secret-c", "count": 42})},
            {"call_id": "y", "value": {"nested": [{"access_token": "demo-secret-d"}]}},
        ]},
    ]]

    async def trajectory(*_args):
        return {"title": "token=demo-secret-e", "rounds": _pack_rounds_for_prompt(_rounds_from_context_nodes(nodes))}

    async def model(_system, prompt):
        assert "demo-secret-" not in prompt
        assert "42" in prompt and "Do something useful" in prompt
        return json.dumps({"skill_md": "# Done"})

    distiller = SkillDistiller(SimpleNamespace(extract_rounds_trajectory=trajectory), model_caller=model)
    result = asyncio.run(distiller.generate_draft(
        mode="refine", target_skill_id="sample", chat_id="chat",
        previous_draft={"skill_md": 'Example: {"password": "demo-secret-f"}'},
        feedback="Cookie: session=demo-secret-g; extra=demo-secret-h",
    ))
    assert result["ok"]


def test_browser_key_events_never_expose_character_codes():
    from cyrene.plugins.builtin.cyrene_browser.user_events import BrowserUserEventBuffer, _event_label

    buffer = BrowserUserEventBuffer()
    for target in ({}, {"type": "password", "name": "login", "value": "private-input"},
                   {"role": "textbox", "name": "Search", "text": "private-input"}):
        event = buffer.record(
            session_id="demo", event_kind="key", target=target,
            payload={"key": "z", "code": "KeyZ", "keyCode": 90, "modifiers": 1,
                     "text": "private-input", "event": "keyDown"},
        )
        assert event["payload"] == {"key": "[text-key]", "event": "keyDown"}
        label = _event_label(event)
        assert "KeyZ" not in label and "private-input" not in label and "keyCode" not in label
    navigation = buffer.record(session_id="demo", event_kind="key", payload={"key": "Enter", "keyCode": 13})
    assert navigation["payload"] == {"key": "Enter"}


def test_skill_guidance_joins_original_turn_and_preserves_tool_results(monkeypatch, tmp_path):
    from cyrene.plugins.builtin.cyrene_skills.distiller import (
        TrajectoryReader, _rounds_from_chat_document, _rounds_from_context_nodes,
    )

    messages = [
        {"role": "user", "content": "Run tests"},
        {"role": "assistant", "tool_calls": [{"id": "call", "name": "Run"}]},
        {"role": "user", "runtime_guidance": True, "content": "Only unit tests"},
        {"role": "tool_results", "results": [{"call_id": "call", "value": "Passed"}]},
        {"role": "assistant", "content": "Done"},
    ]
    nodes = [SimpleNamespace(id=f"n{i}", value=dict(msg, run_id="r1")) for i, msg in enumerate(messages)]
    rounds = _rounds_from_context_nodes(nodes)
    assert len(rounds) == 1
    assert rounds[0]["user_message"] == "Run tests\n\nOnly unit tests"
    assert rounds[0]["steps"][0]["output"] == "Passed"
    fallback = _rounds_from_chat_document({
        "messages": [dict(msg, id=f"n{i}", runId="r1") for i, msg in enumerate(messages)],
    })
    assert len(fallback) == 1 and fallback[0]["user_message"] == rounds[0]["user_message"]
    reader = TrajectoryReader(tmp_path / "chat.sqlite")
    for source in (rounds, fallback):
        monkeypatch.setattr(reader, "_load_rounds_sync", lambda cid: ({}, source))
        for selected in (["n2"], ["r1", "n0", "n4"]):
            result = asyncio.run(reader.extract_rounds_trajectory("chat", selected))
            assert result["selected_round_ids"] == ["r1"]
            assert result["rounds"][0]["assistant_response"] == "Done"


def test_skill_trajectory_respects_json_budget_and_reports_only_used_rounds(monkeypatch, tmp_path):
    from cyrene.plugins.builtin.cyrene_skills.distiller import (
        SkillDistiller, TrajectoryReader, _MAX_TOTAL_TRAJECTORY_CHARS, _pack_rounds_for_prompt,
    )

    steps = [{"tool": "Read", "args": {"path": "x" * 799}, "output": '"\\\n' * 266} for _ in range(20)]
    steps[11].update(success=False, error="missing file")
    large = {"round_id": "large", "steps": steps, "user_message": "Inspect logs"}
    small = {"round_id": "small", "user_message": "Summarize"}
    for sample in ([large], [large, small]):
        packed = _pack_rounds_for_prompt(sample)
        assert len(json.dumps(packed, ensure_ascii=False)) <= _MAX_TOTAL_TRAJECTORY_CHARS
        assert [r["round_id"] for r in packed] == [r["round_id"] for r in sample]
        assert any(not step["success"] for step in packed[0]["tool_steps"])

    rounds = [dict(large, round_id=f"r{i}") for i in range(13)]
    reader = TrajectoryReader(tmp_path / "chat.sqlite")
    monkeypatch.setattr(reader, "_load_rounds_sync", lambda cid: ({}, rounds))
    sent = []

    async def model(_system, prompt):
        trajectory = json.loads(prompt.split("\n", 1)[1])["conversation"]["rounds"]
        assert len(json.dumps(trajectory, ensure_ascii=False)) <= _MAX_TOTAL_TRAJECTORY_CHARS
        sent.extend(item["round_id"] for item in trajectory)
        return json.dumps({"skill_md": "# Steps"})

    result = asyncio.run(SkillDistiller(reader, model_caller=model).generate_draft(
        mode="from_chat", chat_id="chat", round_ids=[item["round_id"] for item in rounds],
    ))
    assert sent == [f"r{i}" for i in range(12)]
    assert result["draft"]["learned_from"]["round_ids"] == sent
    assert result["draft"]["validation_warnings"]


def test_evaluate_skill_reminder_endpoint_caches_and_fails_closed(tmp_path):
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    from cyrene.plugins.builtin.cyrene_skills import skills
    from cyrene.plugins.builtin.cyrene_skills.distiller import SkillDistiller, TrajectoryReader
    from cyrene.plugins.builtin.cyrene_skills.routes import (
        ProjectScopeResolver,
        register_skill_learning_routes,
    )

    skills.configure_skills_storage(tmp_path / "skills")
    skills.save_managed_skill(
        skill_md="---\nname: existing-ppt\ndescription: Make PPTs\n---\n# PPT",
        skill_id="existing-ppt",
        scope="project",
        project_id="project_1",
        origin="learned",
    )

    calls: list[dict] = []

    async def fake_secondary(_system: str, user_prompt: str) -> str:
        payload = json.loads(user_prompt)
        calls.append(payload)
        if payload.get("assistant_reply_preview", "").startswith("CRASH"):
            raise RuntimeError("secondary model offline")
        return json.dumps({
            "suggest": True,
            "reason": "包含补丁应用与 delivery 打包流程",
        }, ensure_ascii=False)

    reader = TrajectoryReader(tmp_path / "chat.sqlite")
    distiller = SkillDistiller(reader, reminder_model_caller=fake_secondary)
    app = FastAPI()
    router = APIRouter()
    register_skill_learning_routes(
        router,
        projects=ProjectScopeResolver(lambda raw: "project_1" if raw == "default" else None),
        trajectory_reader=reader,
        distiller=distiller,
    )
    app.include_router(router)
    client = TestClient(app)

    req_body = {
        "chat_id": "chat_rem_1",
        "message_id": "msg_rem_1",
        "project_id": "default",
        "user_messages": ["帮我把这个补丁 apply 并更新 delivery 里的 app"],
        "tool_counts": {"Bash": 6, "toolbox": 1},
        "failed_count": 0,
        "assistant_preview": "补丁已应用，delivery 中的 app 已重新构建更新完成。",
    }
    first = client.post("/api/skills-learning/evaluate-reminder", json=req_body)
    assert first.status_code == 200
    assert first.json()["suggest"] is True
    assert first.json()["cached"] is False
    assert "delivery" in first.json()["reason"]
    assert len(calls) == 1
    assert any("existing-ppt" in s for s in calls[0]["existing_skills"])

    # Second identical call hits backend LRU cache with zero extra LLM call
    second = client.post("/api/skills-learning/evaluate-reminder", json=req_body)
    assert second.status_code == 200
    assert second.json()["suggest"] is True
    assert second.json()["cached"] is True
    assert len(calls) == 1

    # Model errors fail closed without breaking chat UI
    fail_resp = client.post("/api/skills-learning/evaluate-reminder", json={
        "chat_id": "chat_rem_2",
        "message_id": "msg_rem_2",
        "project_id": "default",
        "user_messages": ["test failure"],
        "tool_counts": {"Bash": 4},
        "assistant_preview": "CRASH trigger error",
    })
    assert fail_resp.status_code == 200
    assert fail_resp.json()["suggest"] is False
    assert fail_resp.json()["reason"] == ""
