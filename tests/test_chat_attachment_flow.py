import json
from unittest.mock import AsyncMock

import pytest


def test_managed_attachment_path_rebases_after_portable_restore(
    monkeypatch, tmp_path
):
    from cyrene.platform import attachments

    data = tmp_path / "new-home" / "data"
    uploads = data / "webui_uploads"
    exports = data / "webui_exports"
    uploads.mkdir(parents=True)
    exports.mkdir()
    monkeypatch.setattr(attachments, "UPLOADS_DIR", uploads)
    monkeypatch.setattr(attachments, "EXPORTS_DIR", exports)

    exported = exports / "report_deadbeef.html"
    exported.write_text("<h1>restored</h1>", encoding="utf-8")
    old_posix_path = (
        "/Users/old/Library/Application Support/Cyrene/"
        "data/webui_exports/report_deadbeef.html"
    )
    old_windows_path = (
        r"C:\Users\old\AppData\Roaming\Cyrene\data\webui_exports"
        r"\report_deadbeef.html"
    )

    assert attachments.resolve_managed_attachment_path(old_posix_path) == exported
    assert attachments.resolve_managed_attachment_path(old_windows_path) == exported
    assert attachments.is_exported_attachment_path(old_posix_path) is True
    assert (
        attachments.resolve_managed_attachment_path(
            "/Users/old/Documents/report_deadbeef.html"
        )
        is None
    )
    assert (
        attachments.resolve_managed_attachment_path(
            "/Users/old/data/webui_exports/../../secret.txt"
        )
        is None
    )


@pytest.mark.asyncio
async def test_analyze_attachment_missing_file_returns_terminal_upload_error(tmp_path):
    from cyrene.core.plugin import PluginContext
    from cyrene.plugins.builtin.cyrene_content.analyze_attachment import (
        _tool_analyze_attachment,
    )
    from cyrene.platform.attachments import UPLOADS_DIR

    result = await _tool_analyze_attachment(
        {"path": str(UPLOADS_DIR / "missing-test-attachment.png")},
        PluginContext(),
    )

    payload = json.loads(result)
    assert payload["error"] == "attachment_unavailable"
    assert payload["action"] == "stop_attachment_analysis"
    assert payload["search_elsewhere"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["en", "zh"])
async def test_analyze_attachment_retries_with_workspace_path_in_same_run(
    tmp_path, monkeypatch, language,
):
    from cyrene.core.plugin import PluginContext, PluginRegistry, PluginRuntime
    from cyrene.plugins.builtin.cyrene_content import analyze_attachment, plugin_pack

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "screenshot.png"
    inside = workspace / "screenshot.png"
    analysis = AsyncMock(return_value={"vision_text": "screenshot analyzed"})
    monkeypatch.setattr(analyze_attachment, "analyze_attachment", analysis)
    registry = PluginRegistry()
    registry.register_pack(plugin_pack, source="test")
    runtime = PluginRuntime(registry)
    context = PluginContext(
        workspace=workspace, data={"language": language, "run_id": "same-run"},
    )

    async def invoke(path):
        return await runtime.call("toolbox", {
            "operation": "invoke", "name": "analyze_attachment",
            "arguments": {"path": str(path)},
        }, context)

    failed = await invoke(outside)
    error = failed.value["error"]
    assert error["error_code"] == "plugin_invalid_arguments"
    assert str(outside) in error["message"]
    assert str(workspace) in error["message"]
    assert ("超出当前工作区" if language == "zh" else "outside the active Plugin workspace") in error["message"]
    assert error["retryable"] and error["retry_scope"] == "different_arguments"
    assert error["circuit_scope"] == "none"
    analysis.assert_not_awaited()

    corrected = await invoke(inside.name)
    assert json.loads(corrected.value["result"]) == analysis.return_value
    analysis.assert_awaited_once()
    assert analysis.await_args.args == (str(inside.resolve()),)


@pytest.mark.asyncio
async def test_read_and_analyze_attachment_use_native_image_observation_for_vision_primary(
    tmp_path, monkeypatch,
):
    from pathlib import Path
    from PIL import Image
    from cyrene.core.context.images import (
        IMAGE_TYPE,
        retire_historical_images,
    )
    from cyrene.core.context.projection import project_model_messages
    from cyrene.core.plugin import PluginContext, PluginRegistry, PluginRuntime
    from cyrene.platform import attachments
    from cyrene.plugins import model_router
    from cyrene.plugins.builtin.cyrene_content import plugin_pack as content_pack

    monkeypatch.setattr(attachments, "ANALYSIS_CACHE_DIR", tmp_path / "attachment_cache")
    monkeypatch.setattr(attachments, "session_primary_supports_vision", lambda ctx: ctx is not None)

    vision_called = []

    async def fail_if_vision_called(*args, **kwargs):
        vision_called.append((args, kwargs))
        raise AssertionError("Standalone vision LLM should not run when primary model supports vision")

    monkeypatch.setattr(attachments, "run_vision_chat", fail_if_vision_called)

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    img_path = workspace / "frame.png"
    Image.new("RGB", (3200, 1600), color=(20, 120, 220)).save(img_path, format="PNG")

    registry = PluginRegistry()
    registry.register_pack(content_pack, source="test")
    runtime = PluginRuntime(registry)
    context = PluginContext(workspace=workspace, data={"session_id": "s1", "language": "en"})

    # 1. Read loads image directly and resizes oversized (>2048px) snapshot proportionally.
    read_res = await runtime.call("Read", {"path": "frame.png"}, context)
    assert read_res.success is True
    assert isinstance(read_res.value, dict)
    assert read_res.value["kind"] == "image"
    assert read_res.value["image_meta"]["width"] == 3200
    assert read_res.value["image_meta"]["height"] == 1600
    obs = read_res.value["_cyrene_image_observation"]
    assert obs["width"] == 2048
    assert obs["height"] == 1024
    snap_path = tmp_path / "attachment_cache" / "snapshots"
    assert str(obs["path"]).startswith(str(snap_path.resolve()))
    snap_bytes_before = Path(obs["path"]).read_bytes()

    # Overwriting the source file must not alter the content-addressed snapshot (KV cache stability).
    Image.new("RGB", (64, 64), color=(255, 0, 0)).save(img_path, format="PNG")
    assert Path(obs["path"]).read_bytes() == snap_bytes_before

    # 2. analyze_attachment via toolbox skips run_vision_chat and projects native observation.
    aa_res = await runtime.call(
        "toolbox",
        {"operation": "invoke", "name": "analyze_attachment", "arguments": {"path": "frame.png"}},
        context,
    )
    assert aa_res.success is True
    aa_payload = json.loads(aa_res.value["result"])
    assert aa_payload["native_vision"] is True
    assert aa_payload["_cyrene_image_observation"]["source_path"] == str(img_path.resolve())
    assert vision_called == []

    # 3. Projection emits cyrene_local_image observations and strips internal metadata from role=tool.
    from dataclasses import dataclass

    @dataclass
    class _Node:
        id: str
        value: dict

    path_nodes = [
        _Node(id="n0", value={"role": "system", "content": "sys"}),
        _Node(id="n1", value={"role": "user", "content": "check image", "run_id": "r1"}),
        _Node(id="n2", value={
            "role": "assistant", "content": "", "run_id": "r1",
            "tool_calls": [
                {"id": "c1", "name": "Read", "arguments": {"path": "frame.png"}},
                {"id": "c2", "name": "toolbox", "arguments": {"operation": "invoke", "name": "analyze_attachment", "arguments": {"path": "frame.png"}}},
            ],
        }),
        _Node(id="n3", value={
            "role": "tool_results", "run_id": "r1",
            "results": [
                {"call_id": "c1", "name": "Read", "success": True, "value": read_res.value, "error": ""},
                {"call_id": "c2", "name": "toolbox", "success": True, "value": aa_res.value, "error": ""},
            ],
        }),
    ]
    projected = project_model_messages(path_nodes)
    tool_msgs = [m for m in projected if m.get("role") == "tool"]
    assert len(tool_msgs) == 2
    assert "_cyrene_image_observation" not in tool_msgs[0]["content"]
    assert "_cyrene_image_observation" not in tool_msgs[1]["content"]
    obs_msgs = [m for m in projected if m.get("tool_image_observation") is True]
    assert len(obs_msgs) == 2
    assert obs_msgs[0]["content"][1]["type"] == IMAGE_TYPE
    assert "`Read`" in obs_msgs[0]["content"][0]["text"]
    assert "`analyze_attachment`" in obs_msgs[1]["content"][0]["text"]

    # 4. Mid-conversation switch to a text-only model degrades tool image observations safely.
    text_only_candidates = [{"id": "txt", "model": "text-only", "capabilities": ["chat"]}]
    _, degraded = await model_router._prepare_image_request(text_only_candidates, projected)
    assert not any(
        isinstance(b, dict) and b.get("type") == IMAGE_TYPE
        for m in degraded if isinstance(m.get("content"), list) for b in m["content"]
    )
    assert any(
        "[Historical image:" in str(b.get("text") or "")
        for m in degraded if isinstance(m.get("content"), list) for b in m["content"]
    )

    # 5. Both plain and toolbox-wrapped observations become source references.
    answered = project_model_messages([
        *path_nodes, _Node(id="reply", value={"role": "assistant", "content": "Seen", "run_id": "r1"}),
    ])
    assert not any(m.get("tool_image_observation") for m in answered)
    historical = [json.loads(m["content"])["value"] for m in answered if m["role"] == "tool"]
    assert historical[0]["note"] == f"[Historical image: {img_path.resolve()}]"
    assert json.loads(historical[1]["result"])["note"] == historical[0]["note"]
    assert project_model_messages(path_nodes) == projected

    # 6. Context transition retires earlier tool_results image observations.
    path_with_switch = [
        *path_nodes,
        _Node(id="n4", value={
            "role": "tool_results", "run_id": "r1",
            "results": [{"call_id": "c3", "name": "switch_context", "success": True, "value": {}, "error": ""}],
        }),
        _Node(id="n5", value={"role": "user", "content": "next task", "run_id": "r2"}),
    ]
    retired = retire_historical_images(path_with_switch)
    projected_after = project_model_messages(retired)
    assert not any(m.get("tool_image_observation") for m in projected_after)


def test_vision_routes_downgrade_high_reasoning_effort():
    from cyrene.plugins.model_router import _provider_arguments

    # Model with selectable ['low', 'medium', 'high', 'xhigh'] -> lowest is 'low'.
    candidate = {
        "model": "gpt-5.3-codex",
        "reasoning_effort": "high",
        "capabilities": ["chat", "vision"],
        "supported_reasoning_efforts": ["low", "medium", "high", "xhigh"],
    }
    for caller in (
        "vision",
        "browser_vision",
        "workbench_session_namer",
        "workbench_chat_group_metadata",
        "workbench_memory",
        "compactor",
        "context_compactor",
        "memory_steward",
        "skill_param_extractor",
        "plugin:example_summary",
        "pdf_context_planner",
        "doctor_probe",
    ):
        args = _provider_arguments(
            {},
            candidate,
            [{"role": "user", "content": "describe"}],
            model_call_kind="auxiliary",
            caller=caller,
        )
        assert args["reasoning_effort"] == "low"

    # DeepSeek selectable efforts are ('low', 'high', 'max') -> max/high downgrade to 'low'.
    deepseek = {
        "model": "deepseek-v4.1-flash",
        "reasoning_effort": "max",
        "capabilities": ["chat", "vision"],
    }
    ds_default_args = _provider_arguments(
        {},
        deepseek,
        [{"role": "user", "content": "describe"}],
        model_call_kind="auxiliary",
        caller="vision",
    )
    assert ds_default_args["reasoning_effort"] == "low"
    # Explicit provider metadata still bounds the lowest selectable effort.
    ds_args = _provider_arguments(
        {},
        deepseek,
        [{"role": "user", "content": "describe"}],
        model_call_kind="auxiliary",
        caller="vision",
        provider_metadata={"supported_reasoning_efforts": ["high", "max"]},
    )
    assert ds_args["reasoning_effort"] == "high"

    # Main / deep reasoning callers preserve configured effort.
    for kind, caller in (
        ("agent", "main_agent"),
        ("deep_reflection", "deep_reflection"),
        ("auxiliary", "doctor"),
        ("auxiliary", "skill_learning_agent"),
        ("auxiliary", "pdf_analysis"),
    ):
        kept = _provider_arguments(
            {},
            candidate,
            [{"role": "user", "content": "solve"}],
            model_call_kind=kind,
            caller=caller,
        )
        assert kept["reasoning_effort"] == "high"
