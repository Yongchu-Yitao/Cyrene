"""Tests for standalone Edit plugin: atomic multi-edit, overlap rejection, and parallel locking."""

from __future__ import annotations

import pytest

from cyrene.core.plugin import PluginBatchRunner, PluginCall, PluginContext, PluginRegistry, PluginRuntime
from cyrene.plugins.builtin import edit
from cyrene.plugins.builtin.cyrene_system_prompt.system_prompt import SYSTEM_PROMPT


def _make_runtime() -> PluginRuntime:
    registry = PluginRegistry(include_core=False)
    registry.register_plugin(edit.plugin, source="test")
    return PluginRuntime(registry)


@pytest.mark.asyncio
async def test_edit_multi_hunk_atomic_apply_and_replace_all(tmp_path):
    target = tmp_path / "sample.py"
    target.write_text("alpha = 1\nbeta = 2\ngamma = 1\ndelta = 3\n", encoding="utf-8")
    runtime = _make_runtime()
    context = PluginContext(workspace=tmp_path, data={"language": "en", "run_id": "r1"})

    result = await runtime.call(
        "Edit",
        {
            "path": "sample.py",
            "edits": [
                {"old_string": "= 1", "new_string": "= 10", "replace_all": True},
                {"old_string": "delta = 3", "new_string": "delta = 30"},
            ],
        },
        context,
    )
    assert result.success is True, result.error
    assert "Replacements: 3" in result.value
    assert target.read_text(encoding="utf-8") == "alpha = 10\nbeta = 2\ngamma = 10\ndelta = 30\n"


@pytest.mark.asyncio
async def test_edit_multi_hunk_is_all_or_nothing_and_reports_all_errors(tmp_path):
    original = "foo = 1\nbar = 2\nfoo = 1\n"
    target = tmp_path / "sample.py"
    target.write_text(original, encoding="utf-8")
    runtime = _make_runtime()
    context = PluginContext(workspace=tmp_path, data={"language": "en", "run_id": "r2"})

    result = await runtime.call(
        "Edit",
        {
            "path": "sample.py",
            "edits": [
                {"old_string": "bar = 2", "new_string": "bar = 20"},
                {"old_string": "missing = 9", "new_string": "missing = 90"},
                {"old_string": "foo = 1", "new_string": "foo = 10"},
            ],
        },
        context,
    )
    assert result.success is False
    assert result.failure.error_code == "plugin_invalid_arguments"
    assert "edits[1]" in result.error
    assert "edits[2]" in result.error
    # File must remain completely untouched
    assert target.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
async def test_edit_multi_hunk_rejects_overlapping_matches(tmp_path):
    original = "abcdef\n"
    target = tmp_path / "overlap.txt"
    target.write_text(original, encoding="utf-8")
    runtime = _make_runtime()
    context = PluginContext(workspace=tmp_path, data={"language": "en", "run_id": "r3"})

    result = await runtime.call(
        "Edit",
        {
            "path": "overlap.txt",
            "edits": [
                {"old_string": "abcd", "new_string": "XXXX"},
                {"old_string": "cdef", "new_string": "YYYY"},
            ],
        },
        context,
    )
    assert result.success is False
    assert result.failure.error_code == "plugin_invalid_arguments"
    assert "overlap" in result.error.lower()
    assert target.read_text(encoding="utf-8") == original


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_args",
    [
        {"path": "f.txt"},
        {
            "path": "f.txt",
            "old_string": "a",
            "new_string": "b",
            "edits": [{"old_string": "a", "new_string": "b"}],
        },
    ],
)
async def test_edit_rejects_ambiguous_or_missing_mode(tmp_path, bad_args):
    (tmp_path / "f.txt").write_text("a\n", encoding="utf-8")
    runtime = _make_runtime()
    context = PluginContext(workspace=tmp_path, data={"language": "en", "run_id": "r4"})

    result = await runtime.call("Edit", bad_args, context)
    assert result.success is False
    assert result.failure.error_code == "plugin_invalid_arguments"
    assert result.failure.retryable is True


@pytest.mark.asyncio
async def test_edit_parallel_batch_across_different_and_same_file(tmp_path):
    f1 = tmp_path / "one.txt"
    f2 = tmp_path / "two.txt"
    f1.write_text("first = 1\nsecond = 2\n", encoding="utf-8")
    f2.write_text("other = 1\n", encoding="utf-8")

    runtime = _make_runtime()
    runner = PluginBatchRunner(runtime, max_parallel_tools=4)
    context = PluginContext(workspace=tmp_path, data={"language": "en", "run_id": "r5"})

    assert edit.plugin.allow_parallel is True
    results = await runner.run(
        [
            PluginCall(name="Edit", arguments={"path": "one.txt", "old_string": "first = 1", "new_string": "first = 10"}, id="c1"),
            PluginCall(name="Edit", arguments={"path": "two.txt", "old_string": "other = 1", "new_string": "other = 99"}, id="c2"),
            PluginCall(name="Edit", arguments={"path": "one.txt", "old_string": "second = 2", "new_string": "second = 20"}, id="c3"),
        ],
        context,
    )
    assert all(r.success for r in results), [r.error for r in results]
    assert f1.read_text(encoding="utf-8") == "first = 10\nsecond = 20\n"
    assert f2.read_text(encoding="utf-8") == "other = 99\n"


def test_system_prompt_includes_batch_edit_and_iterative_verification_guidance():
    assert "using `edits`" in SYSTEM_PROMPT
    assert "contact sheets" in SYSTEM_PROMPT
    assert "objective invariants" in SYSTEM_PROMPT
