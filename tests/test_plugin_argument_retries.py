"""Correctable tool errors must reach the model without opening a run circuit."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from cyrene.core.plugin import PluginContext, PluginRegistry, PluginRuntime
from cyrene.platform import attachments
from cyrene.plugins.builtin import edit, glob, grep
from cyrene.plugins.builtin.cyrene_code import plugin_pack as code_pack
from cyrene.plugins.builtin.cyrene_code.services import CyreneTerminalService
from cyrene.plugins.builtin.cyrene_content import plugin_pack as content_pack
from cyrene.plugins.builtin.cyrene_content import web_fetch
from cyrene.plugins.builtin.cyrene_delivery import plugin_pack as delivery_pack


async def assert_argument_retry(runtime, context, name, invalid, corrected, diagnostic):
    failed = await runtime.call(name, invalid, context)
    assert not failed.success
    assert failed.failure.error_code == "plugin_invalid_arguments"
    assert diagnostic in failed.error
    assert failed.failure.retryable and failed.failure.retry_scope == "different_arguments"
    assert failed.failure.circuit_scope == "none"
    retried = await runtime.call(name, corrected, context)
    assert retried.success, retried.error


@pytest.mark.parametrize(("tool", "bad", "good", "diagnostic"), [
    ("Read", {"path": "missing"}, {"path": "text"}, "missing"),
    ("Read", {"path": "text", "start_line": 2, "end_line": 1}, {"path": "text"}, "end_line"),
    ("Write", {"path": "dir", "content": "x"}, {"path": "dir/file", "content": "x"}, "dir"),
    ("Edit", {"path": "text", "old_string": "a", "new_string": "b"},
     {"path": "text", "old_string": "aa", "new_string": "b"}, "replace_all"),
    ("Grep", {"pattern": "["}, {"pattern": "a"}, "正则表达式"),
    ("Grep", {"path": "..", "pattern": "a"}, {"pattern": "a"}, "工作区"),
    ("send_file", {"path": "../outside"}, {"path": "text"}, "outside"),
])
async def test_file_tool_retry(tmp_path, monkeypatch, tool, bad, good, diagnostic):
    (tmp_path / "text").write_text("aa")
    (tmp_path / "dir").mkdir()
    monkeypatch.setattr(attachments, "EXPORTS_DIR", tmp_path / "exports")
    registry = PluginRegistry()
    registry.register_pack(delivery_pack, source="test")
    for definition in (edit.plugin, grep.plugin):
        registry.register_plugin(definition, source="test")
    context = PluginContext(workspace=tmp_path, data={"language": "zh", "run_id": "one"})
    await assert_argument_retry(PluginRuntime(registry), context, tool, bad, good, diagnostic)


async def test_glob_absolute_pattern_retry(tmp_path):
    registry = PluginRegistry()
    registry.register_plugin(glob.plugin, source="test")
    context = PluginContext(workspace=tmp_path, data={"language": "en", "run_id": "one"})
    await assert_argument_retry(PluginRuntime(registry), context, "Glob",
                                {"pattern": str(tmp_path / "*.txt")}, {"pattern": "*.txt"}, "relative")


@pytest.mark.parametrize(("tool", "bad", "good", "diagnostic"), [
    ("StartShell", {"cwd": ".."}, {"cwd": "."}, "workspace"),
    ("ReadShell", {"shell_id": "one", "view": "command_output"},
     {"shell_id": "one", "view": "command_output", "command_id": "cmd"}, "command_id"),
    ("SendShell", {"shell_id": "one"}, {"shell_id": "one", "text": "hello"}, "text or key"),
    ("ShowShell", {"shell_id": "missing"}, {"shell_id": "one"}, "Terminal not found"),
    ("ShowShell", {"name": "shared"}, {"shell_id": "one"}, "Multiple terminals"),
])
async def test_terminal_tool_retry(tmp_path, monkeypatch, tool, bad, good, diagnostic):
    terminals = CyreneTerminalService()
    client = SimpleNamespace(list=AsyncMock(return_value={"terminals": [
        {"id": "one", "title": "shared"}, {"id": "two", "title": "shared"},
    ]}))
    monkeypatch.setattr(terminals, "_client", lambda: client)
    for operation in ("create", "command_output", "show", "animate", "input", "screen"):
        monkeypatch.setattr(terminals, operation, AsyncMock(return_value={}))
    registry = PluginRegistry()
    registry.register_pack(code_pack, source="test")
    context = PluginContext(workspace=tmp_path, services={"terminals": terminals},
                            data={"language": "en", "run_id": "one", "project_id": "p", "session_id": "s"})
    await assert_argument_retry(PluginRuntime(registry), context, tool, bad, good, diagnostic)


async def test_web_fetch_rejected_page_allows_other_urls(monkeypatch):
    def respond(request):
        return httpx.Response(403 if request.url.path == "/blocked" else 200, text="page")

    client_class = httpx.AsyncClient
    monkeypatch.setattr(web_fetch.httpx, "AsyncClient",
                        lambda **kwargs: client_class(transport=httpx.MockTransport(respond)))
    monkeypatch.setattr(web_fetch, "runtime_settings", lambda _: SimpleNamespace(enabled=False))
    monkeypatch.setattr(web_fetch, "get_effective_search_proxy", lambda: "")
    registry = PluginRegistry()
    registry.register_pack(content_pack, source="test")
    runtime = PluginRuntime(registry)
    context = PluginContext(data={"language": "zh", "run_id": "one"})
    failed = await runtime.call("WebFetch", {"url": "https://example.org/blocked?token=secret"}, context)
    assert "403" in failed.error and "example.org" in failed.error
    assert "secret" not in str(failed.failure.as_dict())
    assert failed.failure.retry_scope == "different_arguments" and failed.failure.circuit_scope == "none"
    other = await runtime.call("WebFetch", {"url": "https://example.org/ok"}, context)
    assert other.success and other.value == "page"


@pytest.mark.parametrize("field", ["reference_paths", "mask_path"])
async def test_media_workspace_error_names_the_file_and_allows_resubmission(tmp_path, field):
    from unittest.mock import Mock
    from cyrene.plugins.builtin.cyrene_media import plugin_pack

    def arguments(path):
        request = {"kind": "image", "prompt": "edit image", "reference_paths": ["inside.png"]}
        request[field] = [path] if field == "reference_paths" else path
        return {"requests": [request]}

    (tmp_path / "inside.png").touch()
    create_batch = Mock(return_value={"batch_id": "queued"})
    context = PluginContext(workspace=tmp_path, services={"media": SimpleNamespace(create_batch=create_batch)},
                            data={"run_id": "one", "language": "zh", "session_id": "s", "project_id": "p"})
    registry = PluginRegistry()
    registry.register_pack(plugin_pack, source="test")
    await assert_argument_retry(PluginRuntime(registry), context, "StartMediaGeneration",
                                arguments("../outside.png"), arguments("inside.png"), "outside.png")
    create_batch.assert_called_once()
