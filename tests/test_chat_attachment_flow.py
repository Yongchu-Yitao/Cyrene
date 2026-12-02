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
            "operation": "invoke", "name": "AnalyzeAttachment",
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
