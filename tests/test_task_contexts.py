"""Task switching across real model/tool transitions, persistence and isolation."""
import asyncio
import json
from copy import deepcopy
from pathlib import Path

import pytest

from cyrene.core.session import AgentSession
from cyrene.core.plugin import Plugin, PluginPack, PluginRegistry
from cyrene.core.context.tasks import clip_summary
from cyrene.core.context.projection import project_model_messages


def run(coro):
    return asyncio.run(coro)


def make_session(tmp_path, model=None, *, tool_plugins=(), **kwargs):
    async def default(arguments, context):
        return {"content": "answer", "tool_calls": []}
    registry = PluginRegistry()
    registry.register_pack(PluginPack("model", "model", (
        Plugin("MiniMax", "fake", {"type": "object"}, model or default, kind="model"),
        *tool_plugins,
    )), source="test")
    (tmp_path / "plugins").mkdir(exist_ok=True)
    session = AgentSession(tmp_path / "data", tmp_path, tmp_path / "plugins", registry=registry, **kwargs)
    session._configured_compaction_limit = lambda: 0
    return session


def body_content(body):
    """Explicit text entries in the structured body (excluding automatic history)."""
    if isinstance(body, str):
        return body
    parts = []
    for entry in body:
        message = entry.get('message', {})
        content = message.get('content', '')
        if isinstance(content, dict) and 'text_chunks' in content:
            content = ''.join(content['text_chunks'])
        if content.startswith(('[Task context data]\n', '[Shared task context data; sources and scope apply]\n')):
            parts.append(content.split('\n', 1)[1])
    return '\n\n'.join(parts)


def command(s, name, args, receipt):
    return run(s.task_contexts.execute(name, args, receipt))


def test_catalog_core_tools_and_lazy_creation(tmp_path):
    from cyrene.core.context.tasks import VISIBLE_TOOLS
    s = make_session(tmp_path)
    try:
        assert s.task_contexts.read()["active"] is None
        direct_names = {t["function"]["name"] for t in s._direct_model_tool_definitions()}
        assert VISIBLE_TOOLS <= direct_names
        assert "load_context" not in direct_names
        assert "unload_context" not in direct_names
        assert all(s.registry.registered(name).pack_id == "core" for name in VISIBLE_TOOLS)
        with pytest.raises(ValueError):
            command(s, "load_context", {"context_id": "missing"}, "load")
        assert not s.task_contexts.read()["documents"]
        s.submit("new task", run_id="r")
        run(s.drain())
        state = s.task_contexts.read()
        assert state["active"] in state["documents"]
        assert "task_context_catalog" in str(s._messages(s.snapshot()["leaf_id"]))
    finally:
        s.close()


def test_unload_clip_edit_any_context_and_idempotency(tmp_path):
    s = make_session(tmp_path)
    replacement_body = "TASK_A_REPLACEMENT_EVIDENCE_82f1"
    try:
        a = s.task_contexts.ensure("a")
        summary = "首" * 220 + "尾" * 220
        command(s, "unload_context", {"summary": summary}, "unload-a")
        assert s.task_contexts.read()["active"] is None
        assert len(s.task_contexts.read()["documents"][a]["summary"]) == 200
        assert clip_summary(summary).startswith("首") and clip_summary(summary).endswith("尾")
        b = s.task_contexts.ensure("b")
        command(s, "append_context", {"context_id": a, "content": "first"}, "append")
        command(s, "append_context", {"context_id": a, "content": "first"}, "append")
        assert body_content(s.task_contexts.read()["documents"][a]["body"]) == "first"
        command(s, "replace_context", {"context_id": a, "content": replacement_body}, "replace")
        assert s.task_contexts.read()["active"] == b
        assert replacement_body not in str(s._messages(s.tree.root_id))
        with pytest.raises(ValueError):
            command(s, "load_context", {"context_id": a}, "blocked")
        command(s, "unload_context", {"summary": "B paused"}, "unload-b")
        command(s, "load_context", {"context_id": a}, "load-a")
        assert replacement_body in str(s._messages(s.tree.root_id))
        assert "revision" not in str(s.task_contexts.read())
    finally:
        s.close()
    reopened = make_session(tmp_path)
    try:
        assert reopened.task_contexts.read()["active"] == a
        assert body_content(reopened.task_contexts.read()["documents"][a]["body"]) == replacement_body
    finally:
        reopened.close()


def test_real_switch_isolates_prose_and_restores_truncated_calls(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("secret evidence " * 1000)
    inputs = []
    async def model(arguments, context):
        inputs.append(deepcopy(arguments["messages"]))
        index = len(inputs)
        calls = {
            1: ("Read", {"path": str(source)}),
            2: ("switch_context", {"context_id": None, "title": "Next task", "summary": "Read evidence; pending analysis"}),
        }
        if index in calls:
            name, args = calls[index]
            return {"content": "shared prose", "tool_calls": [{"id": f"c{index}", "name": name, "arguments": args}]}
        return {"content": "new task answer", "tool_calls": []}
    s = make_session(tmp_path, model)
    try:
        s.submit("read then switch", run_id="r")
        run(s.drain())
        assert len(inputs) == 3
        assert "secret evidence " * 100 in str(inputs[1])
        assert "secret evidence" not in str(inputs[2])
        assert "shared prose" not in str(inputs[2])
        state = s.task_contexts.read()
        assert len(state["documents"]) == 2
        a = next(key for key in state["documents"] if key != state["active"])
        command(s, "unload_context", {"summary": "pause new task"}, "pause")
        command(s, "load_context", {"context_id": a}, "restore")
        messages = s._messages(s.snapshot()["leaf_id"])
        assert "Historical tool calls" in str(messages)
        assert "snapshot_path" not in str(messages)
        assert "secret evidence " * 100 not in str(messages)
        path = s.store.get_path(s.tree.id, s.snapshot()["leaf_id"])
        assert project_model_messages(path) == messages
        snapshots = list(s.store.artifact_directory(s.tree.id).glob("*.json"))
        assert snapshots and json.loads(snapshots[0].read_text()) == source.read_text()
        directory = s.store.artifact_directory(s.tree.id)
    finally:
        s.close()
    from cyrene.core.context import ContextStoreRouter
    with ContextStoreRouter(tmp_path / "data" / "context") as store:
        store.delete_tree("agent-session")
    assert not directory.exists()


def test_discarded_tool_artifact_is_not_a_load_dependency(tmp_path):
    s = make_session(tmp_path)
    try:
        a = s.task_contexts.ensure("a")
        s.store.mount(s.tree.id, s.tree.root_id, {"role": "tool_results", "task_context_id": a,
            "results": [{"task_reference": {"snapshot_path": str(tmp_path / "missing")}}]})
        command(s, "unload_context", {"summary": "pause"}, "pause")
        command(s, "load_context", {"context_id": a}, "restore")
        assert s.task_contexts.read()["active"] == a
    finally:
        s.close()


def test_mixed_control_batch_does_not_execute_other_tool(tmp_path):
    calls = 0
    async def model(arguments, context):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"content": "", "tool_calls": [
                {"id": "u", "name": "unload_context", "arguments": {"summary": "pause"}},
                {"id": "w", "name": "Write", "arguments": {"path": str(tmp_path / "forbidden"), "content": "bad"}},
            ]}
        assert "must be called alone" in str(arguments["messages"])
        return {"content": "corrected", "tool_calls": []}
    s = make_session(tmp_path, model)
    try:
        s.submit("task", run_id="r")
        run(s.drain())
        assert calls == 2
        assert not (tmp_path / "forbidden").exists()
    finally:
        s.close()


def test_compaction_only_changes_active_document(tmp_path):
    s = make_session(tmp_path)
    try:
        command(s, "replace_context", {"context_id": "shared", "content": "Shared contract; source: spec.md; scope: all"}, "shared")
        shared_before = deepcopy(s.task_contexts.read()["shared"])
        a = s.task_contexts.ensure("a")
        command(s, "replace_context", {"context_id": a, "content": "A untouched"}, "a")
        command(s, "unload_context", {"summary": "A pause"}, "ua")
        b = s.task_contexts.ensure("b")
        command(s, "replace_context", {"context_id": b, "content": "evidence " * 5000}, "b")
        s.submit("shared exact request", run_id="r")
        run(s.drain())
        # Provide a short exact tool episode so the earlier body can be folded.
        leaf = s.snapshot()["leaf_id"]
        call = s.store.mount(s.tree.id, leaf, {"role": "assistant", "content": "shared answer", "task_context_id": b,
            "tool_calls": [{"id": "t", "name": "Read", "arguments": {"path": "x"}}], "run_id": "r"})
        result = s.store.mount(s.tree.id, call.id, {"role": "tool_results", "task_context_id": b, "run_id": "r",
            "results": [{"call_id": "t", "name": "Read", "success": True, "value": "short"}]})
        class Gateway:
            async def complete(self, messages, **kwargs):
                assert "A untouched" not in str(messages)
                assert "Shared contract" not in str(messages)
                assert "shared exact request" not in str(messages)
                return {"content": "task evidence summary"}
        s._plugin_service_values["model"] = Gateway()
        node, outcome = run(s._compact_at_node(result, context_limit=0, force=True, reason="manual", resume_model=False))
        assert outcome["compacted"]
        assert s.task_contexts.read()["shared"] == shared_before
        assert "Shared contract" in str(s._messages(node.id))
        assert body_content(s.task_contexts.read()["documents"][a]["body"]) == "A untouched"
        effective = s._messages(node.id)
        assert "shared exact request" in str(effective)
        assert "shared answer" in str(effective)
        assert "task evidence summary" in str(effective)
        assert "messages" not in node.value
    finally:
        s.close()


def test_serial_gate_covers_read_through_commit(tmp_path):
    s = make_session(tmp_path)
    try:
        a = s.task_contexts.ensure("a")
        async def scenario():
            started = asyncio.Event()
            release = asyncio.Event()
            async def rewrite():
                async with s.task_contexts.serial():
                    state = s.task_contexts.read()
                    started.set()
                    await release.wait()
                    state["documents"][a]["body"] = "rewritten"
                    s.task_contexts.write(state)
            job = asyncio.create_task(rewrite())
            await started.wait()
            append = asyncio.create_task(s.task_contexts.execute("append_context", {"context_id": a, "content": "later"}, "later"))
            await asyncio.sleep(0)
            assert not append.done()
            release.set()
            await asyncio.gather(job, append)
        run(scenario())
        assert body_content(s.task_contexts.read()["documents"][a]["body"]) == "rewritten\n\nlater"
    finally:
        s.close()


def test_task_dialogue_is_hidden_on_unload_and_restored_on_load(tmp_path):
    s = make_session(tmp_path)
    try:
        s.submit("old request " * 1000, run_id="old")
        run(s.drain())
        s.submit("current request", run_id="new")
        run(s.drain())
        state = s.task_contexts.read()
        state["shared_token_budget"] = 50
        s.task_contexts.write(state)
        assert "old request " * 100 in str(s._messages(s._leaf_id))
        command(s, "unload_context", {"summary": "pause"}, "pause")
        messages = s._messages(s._leaf_id)
        assert "old request " * 100 not in str(messages)
        assert "current request" in str(messages)
        assert not s.task_contexts.read().get('shared_snapshot')
        command(s, 'load_context', {'context_id': state['active']}, 'restore')
        assert 'old request ' * 100 in str(s._messages(s._leaf_id))
    finally:
        s.close()


def test_legacy_history_migrates_without_rewriting_prose(tmp_path):
    from cyrene.core.context import ContextStoreRouter
    with ContextStoreRouter(tmp_path / "data" / "context") as store:
        tree = store.create_tree({"role": "system", "content": "original rules"}, tree_id="agent-session", root_id="root")
        user = store.mount(tree.id, tree.root_id, {"role": "user", "content": "legacy question", "run_id": "old"})
        call = store.mount(tree.id, user.id, {"role": "assistant", "content": "legacy answer", "run_id": "old",
            "tool_calls": [{"id": "c", "name": "Read", "arguments": {"path": "x"}}]})
        result = store.mount(tree.id, call.id, {"role": "tool_results", "run_id": "old",
            "results": [{"call_id": "c", "name": "Read", "success": True, "value": "legacy tool"}]})
        end = store.mount(tree.id, result.id, {"role": "assistant", "content": "done", "run_id": "old", "session_end_complete": True})
        store.commit_state(tree.id, end.id, "old")
    s = make_session(tmp_path)
    try:
        assert len(s.task_contexts.read()["documents"]) == 1
        messages = s._messages(end.id)
        assert "legacy question" in str(messages) and "legacy tool" in str(messages)
        command(s, "unload_context", {"summary": "old paused"}, "unload")
        messages = s._messages(end.id)
        assert "legacy answer" not in str(messages)
        assert "legacy tool" not in str(messages)
        owner = next(iter(s.task_contexts.read()['documents']))
        command(s, 'load_context', {'context_id': owner}, 'restore')
        restored = str(s._messages(end.id))
        assert 'legacy question' in restored and 'legacy answer' in restored
        assert 'legacy tool' not in restored
    finally:
        s.close()


def test_unchanged_context_preserves_exact_prefix_and_full_results(tmp_path):
    source = tmp_path / "large.txt"
    source.write_text("cache-sensitive evidence " * 1000)
    inputs = []
    async def model(arguments, context):
        messages = deepcopy(arguments["messages"])
        if inputs:
            assert messages[:len(inputs[-1])] == inputs[-1]
        inputs.append(messages)
        if len(inputs) <= 2:
            return {"content": f"reading {len(inputs)}", "tool_calls": [
                {"id": f"read-{len(inputs)}", "name": "Read", "arguments": {"path": str(source)}}]}
        return {"content": "done", "tool_calls": []}
    s = make_session(tmp_path, model)
    try:
        command(s, "replace_context", {"context_id": "shared", "content": "Stable shared agreement; source: user; scope: all"}, "shared")
        s.submit("read twice", run_id="r")
        run(s.drain())
        assert len(inputs) == 3
        assert all(str(messages).count("Stable shared agreement") == 1 for messages in inputs)
        tools = [m for m in inputs[-1] if m.get("role") == "tool"]
        assert len(tools) == 2
        assert all("cache-sensitive evidence " * 100 in m["content"] for m in tools)
        assert [m["role"] for m in inputs[-1]][-4:] == ["assistant", "tool", "assistant", "tool"]
    finally:
        s.close()


def test_shared_is_always_loaded_editable_and_never_active(tmp_path):
    s = make_session(tmp_path)
    try:
        assert s.task_contexts.read()["shared"] == {"body": []}
        assert s.task_contexts.read()["active"] is None
        assert not s.task_contexts.read()["documents"]
        assert {"id": "shared", "active": False, "always_loaded": True} in s.snapshot()["taskContexts"]
        command(s, "append_context", {"context_id": "shared", "content": "Common API; source: spec.md; scope: all"}, "shared-append")
        assert not s.task_contexts.read()["documents"]
        initial = s._messages(s.tree.root_id)
        assert sum("Common API" in str(m.get("content", "")) for m in initial) == 1
        assert next(m for m in initial if "Common API" in m.get("content", ""))["role"] == "user"
        a = s.task_contexts.ensure("a")
        command(s, "unload_context", {"summary": "A paused"}, "ua")
        assert "Common API" in str(s._messages(s.tree.root_id))
        with pytest.raises(ValueError, match="always loaded"):
            command(s, "load_context", {"context_id": "shared"}, "bad-load")
        assert s.task_contexts.read()["active"] is None
        command(s, "load_context", {"context_id": a}, "la")
        command(s, "replace_context", {"context_id": "shared", "content": "Updated API; source: decision.md; scope: all"}, "shared-replace")
        assert s.task_contexts.read()["active"] == a
        assert "Updated API" in str(s._messages(s.tree.root_id))
        assert "Common API" not in str(s._messages(s.tree.root_id))
    finally:
        s.close()
    reopened = make_session(tmp_path)
    try:
        assert body_content(reopened.task_contexts.read()["shared"]["body"]).startswith("Updated API")
        assert reopened.task_contexts.read()["active"] == a
    finally:
        reopened.close()


def test_shared_migration_preserves_existing_task_state(tmp_path):
    s = make_session(tmp_path)
    a = s.task_contexts.ensure("existing")
    command(s, "replace_context", {"context_id": a, "content": "Existing body"}, "existing")
    old_state = s.task_contexts.read()
    old_state.pop("shared")
    s.task_contexts.write(old_state)
    s.close()
    reopened = make_session(tmp_path)
    try:
        state = reopened.task_contexts.read()
        assert state.pop("shared") == {"body": []}
        old_state.pop("shared", None)
        assert state == old_state
    finally:
        reopened.close()


def test_core_tools_edit_shared_through_real_model_transition(tmp_path):
    inputs = []
    async def model(arguments, context):
        inputs.append(deepcopy(arguments["messages"]))
        if len(inputs) == 1:
            return {"content": "", "tool_calls": [{"id": "shared-write", "name": "append_context",
                "arguments": {"context_id": "shared", "content": "Cross-task agreement; source: user; scope: all"}}]}
        assert "Cross-task agreement" in str(arguments["messages"])
        return {"content": "saved", "tool_calls": []}
    s = make_session(tmp_path, model)
    try:
        s.submit("Save our common agreement", run_id="r")
        run(s.drain())
        assert len(inputs) == 2
        assert body_content(s.task_contexts.read()["shared"]["body"]).startswith("Cross-task agreement")
        assert s.task_contexts.read()["active"] != "shared"
    finally:
        s.close()


def test_repeated_tool_call_ids_do_not_import_other_task_results(tmp_path):
    s = make_session(tmp_path)
    try:
        a = s.task_contexts.ensure("a")
        def episode(parent, owner, result):
            call = s.store.mount(s.tree.id, parent, {"role": "assistant", "task_context_id": owner,
                "content": "", "tool_calls": [{"id": "repeated", "name": "Read", "arguments": {"path": "x"}}]})
            return s.store.mount(s.tree.id, call.id, {"role": "tool_results", "task_context_id": owner,
                "results": [{"call_id": "repeated", "name": "Read", "success": True, "value": result}]})
        first = episode(s.tree.root_id, a, "A evidence")
        s._leaf_id = first.id
        command(s, "unload_context", {"summary": "pause"}, "pause")
        b = s.task_contexts.ensure("b")
        second = episode(first.id, b, "B secret evidence")
        s._leaf_id = second.id
        command(s, "unload_context", {"summary": "pause"}, "pause-b")
        command(s, "load_context", {"context_id": a}, "load-a")
        messages = s._messages(second.id)
        assert 'Historical tool calls' in str(messages)
        assert "A evidence" not in str(messages)
        assert "B secret evidence" not in str(messages)
        assert not [m for m in messages if m.get("role") == "tool"]
    finally:
        s.close()


def test_compaction_budget_counts_full_observation_as_task_data(tmp_path):
    s = make_session(tmp_path)
    try:
        owner = s.task_contexts.ensure("a")
        call = s.store.mount(s.tree.id, s.tree.root_id, {"role": "assistant", "task_context_id": owner,
            "content": "", "tool_calls": [{"id": "c", "name": "Read", "arguments": {"path": "x"}}]})
        result = s.store.mount(s.tree.id, call.id, {"role": "tool_results", "task_context_id": owner,
            "results": [{"call_id": "c", "name": "Read", "success": True,
                         "value": "large result " * 2000, "task_reference": {"snapshot_path": "small.json"}}]})
        selected, reserved, before = s._compaction_input(result, None)
        assert "large result " * 1000 in str(selected)
        assert reserved < before / 2
    finally:
        s.close()


def test_pending_compaction_marker_recovers_after_reopen(tmp_path):
    s = make_session(tmp_path)
    s.submit("task", run_id="r")
    run(s.drain())
    state = s.task_contexts.read()
    owner = state["active"]
    state["documents"][owner]["body"] = "Committed compacted body"
    state["pending_compaction"] = {"node_id": "pending-marker", "parent_id": s._leaf_id, "value": {
        "role": "context_compaction", "run_id": "r", "task_context_id": owner,
        "resume_model": False, "trigger_model": False}}
    s.task_contexts.write(state)
    s.close()
    reopened = make_session(tmp_path)
    try:
        assert "pending_compaction" not in reopened.task_contexts.read()
        assert reopened.snapshot()["leaf_id"] == "pending-marker"
        assert "Committed compacted body" in str(reopened._messages("pending-marker"))
    finally:
        reopened.close()


def test_fork_replays_prefix_and_owns_artifacts_after_source_deletion(tmp_path):
    from cyrene.workbench.core_adapter.conversation_runtime import ConversationRuntime
    s = make_session(tmp_path)
    owner = s.task_contexts.ensure("a")
    user = s.store.mount(s.tree.id, s.tree.root_id, {"role": "user", "run_id": "r1", "content": "first"})
    def shared_edit(parent, text, key):
        call = s.store.mount(s.tree.id, parent, {"role": "assistant", "task_control": True, "task_context_id": owner,
            "tool_calls": [{"id": key, "name": "replace_context", "arguments": {"context_id": "shared", "content": text}}]})
        return s.store.mount(s.tree.id, call.id, {"role": "tool_results", "task_control": True, "task_context_id": owner,
            "results": [{"call_id": key, "success": True, "name": "replace_context", "value": {}}]})
    edit = shared_edit(user.id, "original common contract", "first-edit")
    call = s.store.mount(s.tree.id, edit.id, {"role": "assistant", "task_context_id": owner,
        "tool_calls": [{"id": "read", "name": "Read", "arguments": {"path": "x"}}]})
    stored = {"call_id": "read", "name": "Read", "success": True, "value": "snapshot evidence"}
    s.task_contexts.reference(stored, {})
    result = s.store.mount(s.tree.id, call.id, {"role": "tool_results", "task_context_id": owner, "results": [stored]})
    cutoff = s.store.mount(s.tree.id, result.id, {"role": "user", "run_id": "r2", "content": "later change"})
    shared_edit(cutoff.id, "future contract must not leak", "second-edit")
    command(s, "replace_context", {"context_id": "shared", "content": "future contract must not leak"}, "future")
    s.close()
    runtime = ConversationRuntime(str(tmp_path / "workbench.sqlite3"))
    runtime._state_root = lambda: tmp_path / "data"
    fork = runtime.fork_context("agent-session", "fork", user_ordinal=2)
    assert runtime.delete_context("agent-session")
    reopened = make_session(tmp_path, tree_id="fork")
    try:
        assert body_content(reopened.task_contexts.read()["shared"]["body"]) == "original common contract"
        messages = reopened._messages(fork["leaf_id"])
        assert "future contract" not in str(messages)
        node = reopened.store.get_node("fork", result.id)
        artifact = Path(node.value["results"][0]["task_reference"]["snapshot_path"])
        assert artifact.is_file()
        assert reopened.store.artifact_directory("fork") in artifact.parents
        command(reopened, "unload_context", {"summary": "pause"}, "pause")
        command(reopened, "load_context", {"context_id": owner}, "load")
    finally:
        reopened.close()


def test_body_only_compaction_and_snapshot_reference_survive(tmp_path):
    s = make_session(tmp_path)
    try:
        owner = s.task_contexts.ensure("a")
        command(s, "replace_context", {"context_id": owner, "content": "repeated task evidence " * 2000}, "body")
        s.submit("keep this exact request", run_id="r")
        run(s.drain())
        class Gateway:
            async def complete(self, messages, **kwargs):
                return {"content": "verified task summary"}
        s._plugin_service_values["model"] = Gateway()
        outcome = run(s.compact_context(context_limit=0))
        assert outcome["compacted"]
        assert "keep this exact request" in str(s._messages(s._leaf_id))
        assert "verified task summary" in str(s._messages(s._leaf_id))
    finally:
        s.close()


def test_snapshot_reference_is_visible_before_and_after_reload(tmp_path):
    s = make_session(tmp_path)
    try:
        owner = s.task_contexts.ensure("a")
        call = s.store.mount(s.tree.id, s.tree.root_id, {"role": "assistant", "task_context_id": owner,
            "tool_calls": [{"id": "read", "name": "Read", "arguments": {"path": "source"}}]})
        result = {"call_id": "read", "name": "Read", "success": True, "value": "reading evidence"}
        s.task_contexts.reference(result, {})
        node = s.store.mount(s.tree.id, call.id, {"role": "tool_results", "task_context_id": owner, "results": [result]})
        tool = next(m for m in s._messages(node.id) if m.get("role") == "tool")
        payload = json.loads(tool["content"])
        assert payload["value"] == "reading evidence"
        assert Path(payload["reference"]["snapshot_path"]).is_file()
        s._leaf_id = node.id
        command(s, "unload_context", {"summary": "paused"}, "pause")
        command(s, "load_context", {"context_id": owner}, "load")
        restored = s._messages(node.id)
        assert not any(m.get('role') == 'tool' for m in restored)
        assert 'Historical tool calls' in str(restored)
        assert 'reading evidence' not in str(restored)
    finally:
        s.close()


def test_sequential_context_edits_keep_success_receipts_until_switch(tmp_path):
    inputs = []
    async def model(arguments, context):
        inputs.append(deepcopy(arguments['messages']))
        step = len(inputs)
        if step <= 2:
            return {'tool_calls': [{'id': f'edit{step}', 'name': 'append_context',
                'arguments': {'context_id': 'shared', 'content': f'constraint {step}'}}]}
        receipts = [m.get('tool_call_id') for m in arguments['messages'] if m.get('role') == 'tool']
        assert 'edit1' in receipts and 'edit2' in receipts
        return {'content': 'Both edits completed.'}
    s = make_session(tmp_path, model)
    try:
        s.submit('Record two constraints once each', run_id='r')
        run(s.drain())
        assert len(inputs) == 3
        assert body_content(s.task_contexts.read()['shared']['body']).count('constraint 1') == 1
    finally:
        s.close()


def test_unknown_context_error_is_visible_to_the_model(tmp_path):
    calls = 0
    async def model(arguments, context):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {'tool_calls': [{'id': 'missing', 'name': 'load_context',
                'arguments': {'context_id': 'does-not-exist'}}]}
        assert 'Unknown context_id' in str(arguments['messages'])
        if calls == 2:
            return {'tool_calls': [{'id': 'corrected', 'name': 'load_context',
                'arguments': {'context_id': s.task_contexts.read()['active']}}]}
        receipt = next(m for m in arguments['messages'] if m.get('tool_call_id') == 'corrected')
        assert '"saved": true' in receipt['content']
        return {'content': 'The existing context remains active.'}
    s = make_session(tmp_path, model)
    try:
        s.submit('Try an invalid context', run_id='r')
        run(s.drain())
        state = s.task_contexts.read()
        assert len(state['documents']) == 1
        assert state['active'] in state['documents']
    finally:
        s.close()


def test_switch_retains_current_request_control_receipts(tmp_path):
    inputs = []
    async def model(arguments, context):
        inputs.append(deepcopy(arguments['messages']))
        step = len(inputs)
        plan = {
            1: ('switch_context', {'context_id': 'missing', 'summary': 'B paused'}),
            2: ('switch_context', {'context_id': None, 'unload': True, 'summary': 'B paused'}),
            3: ('switch_context', {'context_id': a}),
        }
        if step in plan:
            name, args = plan[step]
            return {'tool_calls': [{'id': f'switch{step}', 'name': name, 'arguments': args}]}
        receipts = {m.get('tool_call_id') for m in arguments['messages'] if m.get('role') == 'tool'}
        assert {'switch1', 'switch2', 'switch3'} <= receipts
        return {'content': 'Recovered A after the invalid ID.'}
    s = make_session(tmp_path, model)
    try:
        a = s.task_contexts.ensure('a')
        command(s, 'unload_context', {'summary': 'A paused'}, 'pause-a')
        s.task_contexts.ensure('b')
        s.submit('Try missing then return to A', run_id='r')
        run(s.drain())
        assert len(inputs) == 4
        assert s.task_contexts.read()['active'] == a
    finally:
        s.close()


def test_atomic_switch_metadata_rollback_and_receipt(tmp_path, monkeypatch):
    from cyrene.core.context.tasks import context_catalog
    from cyrene.core.context import capacity
    s = make_session(tmp_path)
    try:
        a = s.task_contexts.ensure('a')
        args = {'context_id': None, 'title': '网站实现', 'summary': '成绩表已交付'}
        receipt = command(s, 'switch_context', args, 'new-site')
        b = receipt['active_context_id']
        saved = s.task_contexts.read()
        assert saved['documents'][a]['summary'] == '成绩表已交付'
        assert next(d for d in context_catalog(saved) if d['id'] == b)['title'] == '网站实现'
        assert saved['documents'][b]['last_active_at']
        assert command(s, 'switch_context', args, 'new-site') == receipt
        assert s.task_contexts.read() == saved
        for bad in ({'context_id': 'missing', 'summary': 'pause'},
                    {'context_id': 'shared', 'summary': 'pause'},
                    {'context_id': None, 'title': ' '},
                    {'context_id': a}):
            with pytest.raises(ValueError):
                command(s, 'switch_context', bad, 'invalid')
            assert s.task_contexts.read() == saved
        def fail(*args, **kwargs):
            raise ValueError('capacity rejected')
        monkeypatch.setattr(capacity, 'check_load', fail)
        with pytest.raises(ValueError, match='capacity'):
            command(s, 'switch_context', {'context_id': a, 'summary': 'site paused'}, 'capacity')
        assert s.task_contexts.read() == saved
        monkeypatch.undo()
        command(s, 'switch_context', {'context_id': a, 'title': '成绩表', 'summary': 'site paused'}, 'resume')
        assert s.task_contexts.read()['active'] == a
        stamp = s.task_contexts.read()['documents'][a]['last_active_at']
        s.task_contexts.ensure('ordinary-next-step')
        command(s, 'append_context', {'context_id': a, 'content': 'note'}, 'note')
        assert s.task_contexts.read()['documents'][a]['last_active_at'] == stamp
    finally:
        s.close()
    reopened = make_session(tmp_path)
    try:
        assert reopened.task_contexts.read()['documents'][a]['title'] == '成绩表'
    finally:
        reopened.close()


@pytest.mark.parametrize("mount_content", ["", "turn context"])
def test_turn_owner_survives_switch_without_a_root_write_before_first_call(tmp_path, monkeypatch, mount_content):
    from cyrene.core.hook import TURN_START

    calls = []
    async def turn_context(event):
        return {"context": mount_content}

    async def model(arguments, context):
        calls.append(arguments["messages"])
        if len(calls) == 1:
            return {"tool_calls": [{"id": "switch", "name": "switch_context",
                    "arguments": {"context_id": None, "title": "Next task", "summary": "Paused"}}]}
        return {"content": "done"}

    s = make_session(tmp_path, model)
    try:
        first = s.task_contexts.ensure("first")
        s.hooks.register(TURN_START, turn_context, plugin_id="test-owner", hook_id="test-owner", root_only=True)
        prepare = s._prepare_model_input
        root_stamps = []
        def capture(trigger):
            if root_stamps:
                return prepare(trigger)
            root_stamps.append(s.store.get_node(s.tree.id, s.tree.root_id).updated_at)
            prepared = prepare(trigger)
            root_stamps.append(s.store.get_node(s.tree.id, s.tree.root_id).updated_at)
            return prepared

        monkeypatch.setattr(s, "_prepare_model_input", capture)
        user = s.submit("Start next task", run_id="switch")
        run(s.drain())
        assert len(calls) == 2
        assert root_stamps[0] == root_stamps[1]
        assert s.store.get_node(s.tree.id, user.id).value["task_context_id"] == first
        state = s.task_contexts.read()
        second = state["active"]
        assert second != first
        for owner in (first, second):
            assert user.id in [entry.get("id") for entry in state["documents"][owner]["body"]]
        assert user.id not in state["documents"][first].get("user_nodes", [])
    finally:
        s.close()


def test_switch_model_handshake_cache_and_fork(tmp_path):
    from cyrene.core.context.tasks import fork_task_state, context_catalog
    inputs = []
    async def model(arguments, context):
        messages = deepcopy(arguments['messages'])
        inputs.append(messages)
        if len(inputs) == 1:
            return {'content': '', 'tool_calls': [{'id': 'switch', 'name': 'switch_context',
                'arguments': {'context_id': None, 'title': '新目标', 'summary': '旧目标暂停'}}]}
        if len(inputs) == 2:
            assert any(m.get('role') == 'tool' and 'active_context_id' in m.get('content', '') for m in messages)
            return {'content': '', 'tool_calls': [{'id': 'read', 'name': 'Read', 'arguments': {'path': str(tmp_path / 'evidence.txt')}}]}
        assert messages[:len(inputs[-2])] == inputs[-2]
        return {'content': 'done', 'tool_calls': []}
    (tmp_path / 'evidence.txt').write_text('evidence')
    s = make_session(tmp_path, model)
    try:
        s.submit('开始新目标', run_id='switch-run')
        run(s.drain())
        assert len(inputs) == 3
        state = s.task_contexts.read()
        path = s.store.get_path(s.tree.id, s.snapshot()['leaf_id'])
        replayed = fork_task_state(path)
        assert replayed['active'] == state['active']
        assert context_catalog(replayed) == context_catalog(state)
        # Projection and ordinary execution never refresh timestamp-bearing mounts.
        assert s._messages(s.snapshot()['leaf_id']) == s._messages(s.snapshot()['leaf_id'])
    finally:
        s.close()


@pytest.mark.parametrize('question_count', [1, 2])
def test_answered_questions_survive_one_switch_without_changing_owner(tmp_path, monkeypatch, question_count):
    from cyrene.core.context.clarifications import HANDOFF_KEY
    from cyrene.core.context.tasks import fork_task_state, project_tasks, task_messages
    from cyrene.core.context import capacity
    from cyrene.core.hook import TURN_START

    inputs = []
    answers = [f'USER_CORRECTION_{i}: 33⅓ + Ø300 出一版' for i in range(question_count)]

    async def turn_context(event):
        return {'context': 'Workbench turn context'}

    def mount_workbench_context(session):
        # Match Workbench: a durable context child, not the original user node,
        # triggers generation when clarification authorization updates that user.
        if any(h.id == 'clarification-test-context' for h in session.hooks.list()):
            session.hooks.bind_plugin('clarification-test-context', turn_context, replace=True)
        else:
            session.hooks.register(TURN_START, turn_context, plugin_id='clarification-test-context',
                                   hook_id='clarification-test-context', root_only=True)

    async def ask(arguments, context):
        return {'status': 'awaiting_user', 'kind': 'clarification',
                'text': '一半还是一版？', 'options': [{'label': '一版'}]}

    async def model(arguments, context):
        inputs.append(deepcopy(arguments['messages']))
        index = len(inputs)
        if index <= question_count:
            return {'content': '', 'tool_calls': [{'id': f'question-{index}', 'name': 'clarify_test', 'arguments': {}}]}
        if index == question_count + 1:
            return {'content': '', 'tool_calls': [{'id': 'switch-after-answer', 'name': 'switch_context',
                    'arguments': {'context_id': None, 'title': '制作唱片', 'summary': '查证完成'}}]}
        return {'content': '继续处理', 'tool_calls': []}

    s = make_session(tmp_path, model, tool_plugins=(Plugin('clarify_test', 'ask', {'type': 'object'}, ask),))
    mount_workbench_context(s)
    try:
        s.submit('你先出一半吧。', run_id='clarification-run')
        run(s.drain())
        source = s.task_contexts.read()['active']
        for answer in answers:
            pending = s.pending_output()
            assert pending is not None
            s.answer(pending['id'], answer)
            run(s.drain())
        state = s.task_contexts.read()
        destination = state['active']
        assert source != destination
        handoff = state[HANDOFF_KEY]
        assert handoff['source'] == source and handoff['target'] == destination
        assert len(handoff['nodes']) == question_count
        for answer in answers:
            assert json.dumps(inputs[-1], ensure_ascii=False).count(answer) == 1
        for node_id in handoff['nodes']:
            assert s.store.get_node(s.tree.id, node_id).value['task_context_id'] == source
        path = s.store.get_path(s.tree.id, s.snapshot()['leaf_id'])
        replayed = fork_task_state(path)
        assert replayed[HANDOFF_KEY] == handoff
        assert answers[0] in json.dumps(project_tasks(path, replayed), ensure_ascii=False)
        # Compaction/export may retain answers only in their owning task.
        assert answers[0] in json.dumps(task_messages(path, state, source), ensure_ascii=False)
        assert answers[0] not in json.dumps(task_messages(path, state, destination), ensure_ascii=False)

        # Retry, no-op activation, and failed switches do not consume the handoff.
        command(s, 'switch_context', {'context_id': destination}, 'same-context')
        saved = s.task_contexts.read()
        command(s, 'switch_context', {'context_id': destination}, 'same-context')
        assert s.task_contexts.read() == saved
        def reject(*args, **kwargs):
            raise ValueError('capacity rejected')
        monkeypatch.setattr(capacity, 'check_load', reject)
        with pytest.raises(ValueError, match='capacity rejected'):
            command(s, 'switch_context', {'context_id': None, 'title': '第三项', 'summary': '暂停'}, 'failed-switch')
        assert s.task_contexts.read() == saved
        monkeypatch.undo()
    finally:
        s.close()

    s = make_session(tmp_path)
    mount_workbench_context(s)
    try:
        assert s.task_contexts.read()[HANDOFF_KEY] == handoff
        assert answers[0] in json.dumps(s._messages(s.snapshot()['leaf_id']), ensure_ascii=False)
        # A new user turn alone is not another context switch.
        s.submit('继续制作', run_id='follow-up')
        run(s.drain())
        assert answers[0] in json.dumps(s._messages(s.snapshot()['leaf_id']), ensure_ascii=False)
        result = command(s, 'switch_context', {'context_id': None, 'title': '第三项', 'summary': '制作暂停'}, 'third')
        assert HANDOFF_KEY not in s.task_contexts.read()
        assert answers[0] not in json.dumps(s._messages(s.snapshot()['leaf_id']), ensure_ascii=False)
        command(s, 'switch_context', {'context_id': source, 'summary': '第三项暂停'}, 'return-source')
        messages = json.dumps(s._messages(s.snapshot()['leaf_id']), ensure_ascii=False)
        assert all(messages.count(answer) == 1 for answer in answers)
        # Leaving the original context again does not grant a second handoff.
        command(s, 'switch_context', {'context_id': result['context_id'], 'summary': '查证暂停'}, 'leave-again')
        assert answers[0] not in json.dumps(s._messages(s.snapshot()['leaf_id']), ensure_ascii=False)
    finally:
        s.close()


def test_clarification_unload_load_and_mixed_results(tmp_path):
    from cyrene.core.context.clarifications import HANDOFF_KEY

    s = make_session(tmp_path)
    try:
        s.submit('request', run_id='r')
        run(s.drain())
        source = s.task_contexts.read()['active']
        assistant = s.store.mount(s.tree.id, s.snapshot()['leaf_id'], {
            'role': 'assistant', 'task_context_id': source, 'run_id': 'r', 'tool_calls': [
                {'id': 'ask', 'name': 'ask_user', 'arguments': {'text': 'Which version?'}},
                {'id': 'read', 'name': 'Read', 'arguments': {'path': 'private.txt'}}]})
        answer = s.store.mount(s.tree.id, assistant.id, {
            'role': 'tool_results', 'task_context_id': source, 'run_id': 'r',
            'results': [{'call_id': 'ask', 'name': 'ask_user', 'success': True, 'value': {'answer': 'VERSION_TWO'}},
                        {'call_id': 'read', 'name': 'Read', 'success': True, 'value': 'PRIVATE_TOOL_RESULT'}],
            'pending_question': {'id': 'q', 'call_id': 'ask', 'status': 'answered', 'kind': 'clarification',
                                 'text': 'Which version?', 'options': [{'label': 'version two'}], 'answer': 'VERSION_TWO'}})
        s._leaf_id = answer.id
        command(s, 'unload_context', {'summary': 'pause source'}, 'unload')
        assert s.task_contexts.read()[HANDOFF_KEY]['target'] is None
        target = s.task_contexts.ensure('destination')
        messages = json.dumps(s._messages(answer.id), ensure_ascii=False)
        assert messages.count('VERSION_TWO') == 1
        assert 'Which version?' in messages and 'version two' in messages
        assert 'PRIVATE_TOOL_RESULT' not in messages
        command(s, 'unload_context', {'summary': 'pause destination'}, 'unload-destination')
        command(s, 'load_context', {'context_id': source}, 'load-source')
        assert 'VERSION_TWO' in json.dumps(s._messages(answer.id), ensure_ascii=False)
        command(s, 'unload_context', {'summary': 'pause source again'}, 'unload-source-again')
        command(s, 'load_context', {'context_id': target}, 'load-destination')
        assert 'VERSION_TWO' not in json.dumps(s._messages(answer.id), ensure_ascii=False)
    finally:
        s.close()


@pytest.mark.parametrize('target_shared', [False, True])
def test_body_records_all_dialogue_and_append_keeps_request_prefix(tmp_path, target_shared):
    inputs = []
    async def model(arguments, context):
        messages = deepcopy(arguments['messages'])
        if inputs:
            assert messages[:len(inputs[-1])] == inputs[-1]
        inputs.append(messages)
        step = len(inputs)
        if step == 1:
            return {'tool_calls': [{'id': 'read', 'name': 'Read', 'arguments': {'path': str(tmp_path / 'evidence.txt')}}]}
        if step in (2, 3):
            target = 'shared' if target_shared else s.task_contexts.read()['active']
            return {'tool_calls': [{'id': f'append{step}', 'name': 'append_context',
                                   'arguments': {'context_id': target, 'content': f'new fact {step}'}}]}
        return {'content': 'finished'}
    (tmp_path / 'evidence.txt').write_text('original tool evidence')
    s = make_session(tmp_path, model)
    try:
        s.submit('read and record findings', run_id='r')
        run(s.drain())
        assert len(inputs) == 4
        state = s.task_contexts.read()
        active = state['active']
        body = state['documents'][active]['body']
        assert isinstance(body, list)
        roles = [e['value']['role'] for e in body if 'value' in e]
        assert roles[0] == 'user'
        assert roles.count('assistant') == 4
        assert roles.count('tool_results') == 3
        target = state['shared'] if target_shared else state['documents'][active]
        additions = [e for e in target['body'] if 'message' in e]
        assert [e['message']['content'].splitlines()[-1] for e in additions] == ['new fact 2', 'new fact 3']
        if not target_shared:
            for addition in additions:
                index = body.index(addition)
                assert body[index - 1]['value']['role'] == 'tool_results'
                assert body[index - 1]['parent_id'] == addition['after_node_id']
        # The durable body, not just the in-memory projection, contains records.
        durable = s.store.get_node(s.tree.id, s.tree.root_id).value['_task_contexts']
        assert durable['documents'][active]['body'] == body
        before = s._messages(s._leaf_id)
        leaf = s._leaf_id
    finally:
        s.close()
    s = make_session(tmp_path)
    try:
        assert s._messages(leaf) == before
        command(s, 'unload_context', {'summary': 'saved evidence'}, 'pause')
        command(s, 'load_context', {'context_id': active}, 'reload')
        restored = s._messages(leaf)
        # One standalone appended record each (arguments in audit calls are separate).
        notes = [m for m in restored if str(m.get('content', '')).startswith(('[Task context data]', '[Shared task context data;'))]
        assert sum('new fact 2' in m['content'] for m in notes) == 1
        assert sum('new fact 3' in m['content'] for m in notes) == 1
    finally:
        s.close()


def test_legacy_body_migration_and_compacted_messages_are_not_duplicated(tmp_path):
    s = make_session(tmp_path)
    try:
        s.submit('original question', run_id='r')
        run(s.drain())
        root = s.store.get_node(s.tree.id, s.tree.root_id)
        state = deepcopy(root.value['_task_contexts'])
        active = state['active']
        state['documents'][active]['body'] = 'old saved text'
        state['documents'][active]['messages'] = [{'role': 'user', 'content': 'old compacted history'}]
        s.store.update_node(s.tree.id, root.id, {**root.value, '_task_contexts': state})
        leaf = s._leaf_id
    finally:
        s.close()
    s = make_session(tmp_path)
    try:
        s.task_contexts.sync()
        doc = s.task_contexts.read()['documents'][active]
        assert isinstance(doc['body'], list) and 'messages' not in doc
        messages = s._messages(leaf)
        assert str(messages).count('old saved text') == 1
        assert str(messages).count('old compacted history') == 1
        before = deepcopy(doc['body'])
        s.task_contexts.sync()
        assert s.task_contexts.read()['documents'][active]['body'] == before
    finally:
        s.close()


def test_append_to_inactive_body_survives_switch_without_changing_active_input(tmp_path):
    s = make_session(tmp_path)
    try:
        s.submit('task A question', run_id='a')
        run(s.drain())
        a = s.task_contexts.read()['active']
        command(s, 'switch_context', {'context_id': None, 'title': 'B', 'summary': 'A paused'}, 'switch')
        s.submit('task B question', run_id='b')
        run(s.drain())
        before = s._messages(s._leaf_id)
        command(s, 'append_context', {'context_id': a, 'content': 'additional A evidence'}, 'inactive-edit')
        assert s._messages(s._leaf_id) == before
        command(s, 'switch_context', {'context_id': a, 'summary': 'B paused'}, 'return')
        messages = s._messages(s._leaf_id)
        text = str(messages)
        assert text.index('task A question') < text.index('additional A evidence')
        body = s.task_contexts.read()['documents'][a]['body']
        assert body[-1]['message']['content'].endswith('additional A evidence')
    finally:
        s.close()


def test_append_fork_replay_excludes_later_additions(tmp_path):
    from cyrene.core.context.tasks import fork_task_state
    inputs = []
    async def model(arguments, context):
        inputs.append(arguments['messages'])
        if len(inputs) <= 2:
            return {'tool_calls': [{'id': f'c{len(inputs)}', 'name': 'append_context', 'arguments': {
                'context_id': s.task_contexts.read()['active'], 'content': f'fact-{len(inputs)}'}}]}
        return {'content': 'done'}
    s = make_session(tmp_path, model)
    try:
        s.submit('record findings', run_id='r')
        run(s.drain())
        path = s.store.get_path(s.tree.id, s._leaf_id)
        first_result = next(i for i, n in enumerate(path) if n.value.get('role') == 'tool_results')
        prefix = path[:first_result + 1]
        forked = fork_task_state(prefix)
        body = forked['documents'][forked['active']]['body']
        assert body_content(body) == 'fact-1'
        assert 'fact-2' not in str(body)
        roles = [e['value']['role'] for e in body if 'value' in e]
        assert roles == ['user', 'assistant', 'tool_results']
    finally:
        s.close()


def test_body_sync_checkpoint_survives_scope_exit_and_reconciles_external_edits(tmp_path):
    from cyrene.core.context import ContextStoreRouter
    from cyrene.core.context.tasks import STATE_KEY

    s = make_session(tmp_path)
    try:
        owner = s.task_contexts.ensure("initial")
        value = {"role": "assistant", "task_context_id": owner, "content": "first"}
        first = s.store.mount(s.tree.id, s.tree.root_id, value)
        second = s.store.mount(s.tree.id, first.id, dict(value, content="second"))
        s._leaf_id = second.id
        s.task_contexts.sync()

        def persisted():
            state = s.store.get_node(s.tree.id, s.tree.root_id).value[STATE_KEY]
            assert state == s.task_contexts.read()
            return [entry["value"]["content"] for entry in state["documents"][owner]["body"]]

        assert persisted() == ["first", "second"]
        with ContextStoreRouter(s.store.directory) as writer:
            writer.update_node(s.tree.id, first.id, dict(value, content="edited"))
            sibling = writer.mount(s.tree.id, first.id, dict(value, content="sibling"))
        # A local append observes the skipped external revisions before the next read.
        third = s.store.mount(s.tree.id, second.id, dict(value, content="third"))
        s._leaf_id = third.id
        s.task_contexts.sync()
        assert persisted() == ["edited", "second", "third"]
        s._leaf_id = sibling.id
        s.task_contexts.sync()
        assert persisted() == ["edited", "sibling"]
        with s.store._lease(s.tree.id) as store:
            assert not store._model_path.nodes
    finally:
        s.close()


def test_first_append_after_reopen_uses_saved_branch_prefix(tmp_path, monkeypatch):
    s = make_session(tmp_path, resume_on_restore=False)
    try:
        owner = s.task_contexts.ensure("initial")
        value = {"role": "assistant", "task_context_id": owner, "content": "old"}
        first = s.store.mount(s.tree.id, s.tree.root_id, value)
        s._leaf_id = first.id
        s.task_contexts.sync()
    finally:
        s.close()

    s = make_session(tmp_path, resume_on_restore=False)
    try:
        second = s.store.mount(s.tree.id, first.id, dict(value, content="new"))
        s._leaf_id = second.id

        def unexpected_scan(*args):
            pytest.fail("A direct child of a saved body should only sync the appended records")

        with monkeypatch.context() as patch:
            patch.setattr("cyrene.core.context.task_path.visible_suffix", unexpected_scan)
            s.task_contexts.sync()
        state = s.store.get_node(s.tree.id, s.tree.root_id).value["_task_contexts"]
        assert state == s.task_contexts.read()
        assert [entry["id"] for entry in state["documents"][owner]["body"]] == [first.id, second.id]
    finally:
        s.close()
