"""Managed-session ownership, replay, snapshots and ordinary-Agent invisibility."""

import asyncio
from copy import deepcopy
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from cyrene.core.plugin import PluginContext, PluginInputValidationError, PluginRegistry
from cyrene.plugins.builtin.session_management import TOOL_NAMES, load_blocks, plugin_pack
from cyrene.plugins.builtin.session_management.host import KIND, OWNER, WorkbenchHost
from cyrene.plugins.builtin.session_management.service import SessionManagementService


class Host:
    def __init__(self, directory):
        self.directory = directory
        self.chats = {key: {"id": key, "kind": "chat", "title": key, "createdAt": key} for key in ("a", "b")}
        self.states = {}
        self.deliveries = []
        self.accepted = set()
        self.snapshot = {
            "revision": "r1",
            "blocks": [
                {"block_id": "task:one", "content": "SOURCE_EVIDENCE", "chars": 15, "version": "v1", "kind": "task"},
                {"block_id": "task:two", "content": "OTHER_BLOCK", "chars": 11, "version": "v2", "kind": "task"},
            ],
        }

    def chat(self, key):
        return self.chats.get(key)

    chat_metadata = chat

    def create(self, owner, target, title, workspace_path):
        self.chats.setdefault(target, {"id": target, "title": title, "kind": KIND, OWNER: owner, "createdAt": target, "workspaceOverride": workspace_path})
        return self.chats[target]

    def checkpoint(self, target):
        return {"status": self.status(target)}

    def status(self, target):
        return self.states.get(target, "idle")

    def task_states(self, chats):
        return {target: (self.checkpoint(target), self.status(target)) for target in chats}

    def version(self, chat):
        return str(chat.get("messageGeneration", 0))

    def attachment(self, content, name):
        path = self.directory / (hashlib.sha256(content).hexdigest() + "-" + name)
        path.write_bytes(content)
        return {"path": str(path), "name": name, "size": len(content)}

    async def deliver(self, owner, target, message_id, payload):
        if self.version(self.chats[target]) != payload["version"]:
            raise ValueError("cleared")
        if message_id in self.accepted:
            return True
        if self.status(target) != "idle":
            return False
        self.accepted.add(message_id)
        self.deliveries.append((owner, target, message_id, payload))
        return True

    async def stop(self, target):
        running = self.status(target) == "running"
        self.states[target] = "idle"
        return running

    def blocks(self, target):
        return deepcopy(self.snapshot)


async def service_at(tmp_path, host):
    service = SessionManagementService(tmp_path / "plugin", host)
    await service.start()
    service.worker.cancel()
    await asyncio.gather(service.worker, return_exceptions=True)
    return service


async def create(service, owner="a", effect="create", **args):
    return await service.command(owner, "session_create", {"title": "task", "workspace_path": str(service.store.path.parent), **args}, effect, ".")


def test_sidebar_batches_local_checkpoints_and_keeps_remote_state_separate():
    from cyrene.plugins.builtin.session_management.remote_host import RemoteAwareHost

    calls = []
    checkpoints = {'done': {'status': 'completed'}, 'live': {'status': 'running'},
                   'question': {'status': 'completed'}}
    def batch(chats):
        calls.append(tuple(chats))
        return checkpoints
    manager = SimpleNamespace(
        conversation_runtime=SimpleNamespace(context_checkpoints=batch),
        get=lambda target: SimpleNamespace(status='running') if target == 'live' else None,
    )
    host = RemoteAwareHost(lambda: SimpleNamespace(run_manager=manager))
    host.task_store = SimpleNamespace(remote_snapshot=lambda target, node: {
        'status': 'offline', 'checkpoint': {'status': 'running', 'run_id': 'remote-run'}})
    states = host.task_states({'done': {}, 'live': {}, 'question': {'pendingQuestion': {'id': 'q'}},
                               'remote': {'workDevice': {'device_id': 'peer'}}})
    assert calls == [('done', 'live', 'question')]
    assert {key: state[1] for key, state in states.items()} == {
        'done': 'completed', 'live': 'running', 'question': 'awaiting_user', 'remote': 'offline'}
    assert states['remote'][0]['run_id'] == 'remote-run'


@pytest.mark.asyncio
async def test_sidebar_batches_owned_tasks_off_loop_and_publishes_after_commit(tmp_path, monkeypatch):
    import threading

    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    events, batches = [], []
    async def published(target, project, change):
        assert service.store.session(target) is not None
        events.append((target, change))
    monkeypatch.setattr('cyrene.workbench.chat.chat_events.publish_chat_changed', published)
    owner_thread = threading.get_ident()
    def states(chats):
        assert threading.get_ident() != owner_thread
        batches.append(tuple(chats))
        return {target: ({'status': 'completed'}, 'completed') for target in chats}
    host.task_states = states
    try:
        target = (await create(service))['session_id']
        await create(service)  # Replays do not publish a second change.
        assert events == [(target, 'assistant_task_updated')]
        listing = await service.list('a')
        assert batches == [(target,)]
        assert listing['sessions'][0]['status'] == 'completed'
        host.chats[target][OWNER] = 'b'
        assert (await service.list('a'))['sessions'] == []
    finally:
        await service.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("selected,original", [(None, "peer"), ("peer", None), ("peer-a", "peer-b")])
@pytest.mark.parametrize("operation", ["session_send_message", "session_answer_question"])
async def test_device_mismatch_rejects_before_side_effects_and_replays(tmp_path, selected, original, operation):
    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    try:
        target = (await create(service))["session_id"]
        queued = await service.command("a", "session_send_message", {"session_id": target, "message": "previous"}, "previous", tmp_path)
        service.store.pause(target)
        host.states[target] = "running"
        host.chats["a"]["workDevice"] = {"device_id": selected} if selected else None
        host.chats[target]["workDevice"] = {"device_id": original} if original else None
        args = {"session_id": target, "message": "new", "files": ["missing-file"],
                "question_id": "q", "answer": "answer"}
        result = await service.command("a", operation, args, "mismatch", tmp_path)
        assert result["reason"] == "work_device_mismatch"
        assert result["recovery_action"] == "start_new_task_on_selected_device"
        assert result["update_queued"] is False
        assert result["selected_work_device"]["device_id"] == (selected or "local")
        assert result["task_work_device"]["device_id"] == (original or "local")
        assert "task_start" in result["message"]
        assert service.store.queued_ids(target) == [queued["message_id"]]
        assert service.store.session(target)["paused"] == 1
        assert host.states[target] == "running" and not host.deliveries
        listing = await service.list("a")
        assert listing["sessions"][0]["device_matches_selection"] is False
        assert listing["selected_work_device"] == result["selected_work_device"]
        assert (await service.blocks("a", {"session_id": target}))["blocks"]
        await service.command("a", "session_stop", {"session_id": target}, "stop", tmp_path)
        host.chats["a"]["workDevice"] = host.chats[target]["workDevice"]
        assert await service.command("a", operation, args, "mismatch", tmp_path) == result
        accepted = await service.command("a", "session_send_message", {"session_id": target, "message": "new call"}, "new-call", tmp_path)
        assert accepted["status"] == "queued"
    finally:
        await service.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("device", [None, "local", "peer"])
async def test_matching_device_ignores_names_and_metadata(tmp_path, device):
    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    try:
        target = (await create(service))["session_id"]
        host.chats["a"]["workDevice"] = {"device_id": device, "display_name": "renamed"} if device else None
        host.chats[target]["workDevice"] = {"device_id": device, "display_name": "old", "project_id": "project"} if device == "peer" else None
        result = await service.command("a", "session_send_message", {"session_id": target, "message": "continue"}, "update", tmp_path)
        assert result["status"] == "queued"
        assert (await service.list("a"))["sessions"][0]["device_matches_selection"] is True
        # Selection changes after acceptance must not reroute or revoke queued work.
        host.chats["a"]["workDevice"] = {"device_id": "different"}
        await service._deliver_message(service.store.message(result["message_id"]))
        assert len(host.deliveries) == 1
        assert await service.command("a", "session_send_message", {"session_id": target, "message": "continue"}, "update", tmp_path) == result
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_create_list_and_backend_ownership(tmp_path):
    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    try:
        result = await create(service)
        assert await create(service) == result
        target = result["session_id"]
        host.chats[target].update(createdAt="2026-11-10T10:00:00+08:00", updatedAt="2026-11-10T11:00:00+08:00")
        assert [s["session_id"] for s in (await service.list("a"))["sessions"]] == [target]
        listed = (await service.list("a"))["sessions"][0]
        assert listed["created_at"] == "2026-11-10T10:00:00+08:00"
        assert listed["updated_at"] == "2026-11-10T11:00:00+08:00"
        assert (await service.list("b"))["sessions"] == []
        with pytest.raises(ValueError, match="conflict"):
            await create(service, title="changed")
        for operation, extra in [("session_send_message", {"message": "hello"}), ("session_stop", {})]:
            for owner, target_id in [("b", target), ("a", "b")]:
                with pytest.raises(ValueError, match="not owned"):
                    await service.command(owner, operation, {"session_id": target_id, **extra}, "bad", tmp_path)
        with pytest.raises(ValueError, match="not owned"):
            await service.blocks("b", {"session_id": target})
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_waiting_cleared_deleted_and_bounded_imports(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.session_management import service as module

    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    try:
        target = (await create(service))["session_id"]
        args = {"session_id": target, "message": "task"}
        sent = await service.command("a", "session_send_message", args, "send", tmp_path)
        host.states[target] = "awaiting_user"
        await service.tick()
        assert not host.deliveries
        host.states[target] = "idle"
        host.chats[target]["messageGeneration"] = 1
        service.store.update(sent["message_id"], "queued")
        await service.tick()
        assert service.store.message(sent["message_id"])["status"] == "failed"
        assert (await service.list("a"))["sessions"][0]["delivery_error"]["error"] == "cleared"
        monkeypatch.setattr(module, "MAX_LOAD_CHARS", 3)
        with pytest.raises(PluginInputValidationError, match="exceed"):
            await service.blocks("a", {"session_id": target, "block_ids": ["task:one"]}, load=True)
        source = tmp_path / "too-big.txt"
        source.write_text("12345")
        monkeypatch.setattr(module, "MAX_FILE_BYTES", 4)
        with pytest.raises(ValueError, match="20 MiB"):
            await service.command("a", "session_send_message", {"session_id": target, "files": [str(source)]}, "large", tmp_path)
        assert service.store.pending_count(target) == 0
        sent = await service.command("a", "session_send_message", args, "send-again", tmp_path)
        del host.chats[target]
        await service.tick()
        assert service.store.message(sent["message_id"])["status"] == "failed"
        assert (await service.list("a"))["sessions"] == []
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_cancel_delivery_waits_for_input_admission(tmp_path):
    host = WorkbenchHost(lambda: None)
    entered = asyncio.Event()
    released = asyncio.Event()
    completed = asyncio.Event()

    async def deliver(*args):
        entered.set()
        await released.wait()
        completed.set()
        return True

    host._deliver = deliver
    task = asyncio.create_task(host.deliver("a", "target", "msg", {}))
    await entered.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    released.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert completed.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("input_kind", ["text", "files", "both"])
async def test_task_update_steers_running_task_with_durable_snapshots(tmp_path, input_kind):
    from test_session_messaging import durable_port
    from cyrene.workbench.application.inbox import WorkbenchAgentInbox, WorkbenchGuidanceChannel
    from cyrene.workbench.chat.chat_guidance_service import ChatGuidanceApplicationService, ChatGuidanceDependencies
    from cyrene.plugins.builtin.cyrene_guidance.service import GuidanceService

    port = durable_port(tmp_path)
    repository = port.service.repository
    repository.mutate_one("b", lambda chat: chat.update(kind=KIND, assistantOwnerSessionId="a"))
    ready = asyncio.Event()
    ready.set()
    inbox = WorkbenchAgentInbox("b", repository._database(), run_id="running-task")
    channel = WorkbenchGuidanceChannel(inbox)
    channel.bind_owner_loop()
    published = []

    async def publish(event):
        published.append(event)

    run = SimpleNamespace(status="running", ready=ready, inbox=inbox,
                          run_id="running-task", events=[], publish=publish)
    port.run_manager.get = lambda _: run
    port._guidance = ChatGuidanceApplicationService(ChatGuidanceDependencies(
        run_manager=port.run_manager, get_chat=repository.get,
        mutate_chat=repository.mutate_one, public_message=lambda entry: entry,
        utc_now_iso=lambda: "2026-11-10T09:00:00+00:00", short_id=lambda _: f"guided-input-{len(published)}",
    ))

    async def unexpected_send(*args, **kwargs):
        raise AssertionError("A running task must be steered, not restarted")

    port.send = unexpected_send
    host = WorkbenchHost(lambda: port)
    host.attachment = Host(tmp_path).attachment
    service = await service_at(tmp_path, host)
    service.store.register("b", "a")
    source = tmp_path / "input.txt"
    source.write_text("original evidence")
    args = {"session_id": "b"}
    if input_kind != "files":
        args["message"] = "Stop the report; produce STL"
    if input_kind != "text":
        args["files"] = [str(source)]
    try:
        ready.clear()
        sent = await service.command("a", "session_send_message", args, "update", tmp_path)
        source.write_text("changed source")
        # Startup and unanswered questions must not admit steering prematurely.
        await service.tick()
        assert not published
        ready.set()
        repository.mutate_one("b", lambda chat: chat.update(pendingQuestion={"id": "q"}))
        service.store.update(sent["message_id"], "queued")
        await service.tick()
        assert not published
        repository.mutate_one("b", lambda chat: chat.pop("pendingQuestion"))
        service.store.update(sent["message_id"], "queued")
        await service.tick()
        assert service.store.message(sent["message_id"])["status"] == "delivered"
        assert run.status == "running"
        assert await asyncio.wait_for(channel.wait(), 1)
        events = await channel.collect()
        assert len(events) == 1
        payload = events[0]["payload"]
        assert payload["agent_originated"] and payload["origin_session_id"] == "a"
        value = GuidanceService(None).node_value(events, run_id=run.run_id)
        assert value["authorization_request"] == ""
        assert value["metadata"]["authorization_text"] == ""
        if input_kind != "text":
            snapshot = payload["attachments"][0]
            assert Path(snapshot["path"]).read_text() == "original evidence"
            assert snapshot["path"] in value["content"]
            assert repository.get("b")["messages"][0]["attachments"][0]["name"] == "input.txt"
            assert value["metadata"]["public_attachments"][0]["name"] == "input.txt"
            # Repair the inbox/transcript crash window including attachment metadata.
            repository.mutate_one("b", lambda chat: chat.update(messages=[]))
            assert port.run_manager._reconcile_inbox_guidance_messages() == 1
            assert repository.get("b")["messages"][0]["attachments"][0]["name"] == "input.txt"
        # Retry after a lost sender acknowledgement uses durable receiver evidence.
        service.store.update(sent["message_id"], "queued")
        await service.stop()
        service = await service_at(tmp_path, host)
        await service.tick()
        assert len(published) == 1
        assert service.store.message(sent["message_id"])["status"] == "delivered"
        channel.requeue(events)
        assert await asyncio.wait_for(channel.wait(), 1)
        await channel.acknowledge(await channel.collect())
        # A ready running task is steered before task_update returns, without
        # needing a background worker tick or waiting for the run to finish.
        follow_up = await service.command("a", "session_send_message",
            {"session_id": "b", "message": "Use the new dimensions"}, "follow-up", tmp_path)
        assert follow_up["status"] == "delivered"
        assert run.status == "running" and len(published) == 2
        assert await asyncio.wait_for(channel.wait(), 1)
        await channel.acknowledge(await channel.collect())
    finally:
        await service.stop()
        channel.close()
        await inbox.close(termination_reason="completed")


@pytest.mark.asyncio
async def test_task_steer_finishing_run_retries_without_delivery_error(tmp_path):
    from cyrene.workbench.control.control_services import ControlServiceError

    chat = {"kind": KIND, OWNER: "a", "createdAt": "now"}
    ready = asyncio.Event()
    ready.set()
    run = SimpleNamespace(status="running", ready=ready)
    admitted = False
    calls = []

    async def has_admission(*args):
        return admitted

    async def finishing(*args, **kwargs):
        raise ControlServiceError("sealed", code="chat_not_running", status_code=409)

    async def send(target, body):
        nonlocal admitted
        calls.append(body)
        admitted = True
        return {"run_id": "new-run"}

    async def wait_admitted(*args):
        assert admitted

    manager = SimpleNamespace(get=lambda _: run, conversation_runtime=SimpleNamespace(context_checkpoint=lambda _: None))
    port = SimpleNamespace(service=SimpleNamespace(repository=SimpleNamespace(
        get=lambda _: chat, get_metadata=lambda _: chat, _database=lambda: str(tmp_path / "app.db"))),
        run_manager=manager, agent_message_admitted=has_admission,
        _dispatch_agent_message=finishing, send=send, _wait_agent_message_admission=wait_admitted)
    host = WorkbenchHost(lambda: port)
    service = await service_at(tmp_path, host)
    service.store.register("b", "a")
    try:
        sent = await service.command("a", "session_send_message", {"session_id": "b", "message": "new goal"}, "update", tmp_path)
        await service.tick()
        row = service.store.message(sent["message_id"])
        assert row["status"] == "queued" and not row["error"] and row["attempts"] == 0
        manager.get = lambda _: None
        service.store.update(sent["message_id"], "queued")
        await service.tick()
        assert service.store.message(sent["message_id"])["status"] == "delivered"
        assert calls[0]["clientRequestId"] == sent["message_id"]
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_file_snapshot_stop_resume_replay_and_restart(tmp_path):
    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    source = tmp_path / "input.txt"
    source.write_text("original file")
    try:
        target = (await create(service))["session_id"]
        host.states[target] = "running"
        args = {"session_id": target, "message": "read this", "files": [str(source)]}
        sent = await service.command("a", "session_send_message", args, "send", tmp_path)
        source.write_text("changed file")
        await service.tick()
        assert not host.deliveries
        stopped = await service.command("a", "session_stop", {"session_id": target}, "stop", tmp_path)
        assert stopped["cancelled_running_execution"]
        assert stopped["queued_messages_paused"] == 1
        await service.tick()
        assert not host.deliveries
        assert await service.command("a", "session_send_message", args, "send", tmp_path) == sent
        assert service.store.owned("a", target)["paused"]
        await service.stop()
        service = await service_at(tmp_path, host)
        await service.tick()
        assert not host.deliveries
        await service.command("a", "session_send_message", {"session_id": target, "message": "continue"}, "resume", tmp_path)
        await service.tick()
        await service.tick()
        assert len(host.deliveries) == 2
        snapshot = host.deliveries[0][3]["attachments"][0]
        assert Path(snapshot["path"]).read_text() == "original file"
        assert service.store.message(sent["message_id"])["status"] == "delivered"
        # Lost acknowledgement replays the same admission ID, not the task.
        service.store.update(sent["message_id"], "queued")
        await service.tick()
        assert len(host.deliveries) == 2
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_failed_acceptance_replay_keeps_original_file_and_arguments(tmp_path, monkeypatch):
    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    source = tmp_path / "data.txt"
    source.write_text("old")
    try:
        target = (await create(service))["session_id"]
        args = {"session_id": target, "files": [str(source)]}
        original = service.store.save
        monkeypatch.setattr(service.store, "save", lambda *a: (_ for _ in ()).throw(OSError("crash")))
        with pytest.raises(OSError):
            await service.command("a", "session_send_message", args, "send", tmp_path)
        source.unlink()
        monkeypatch.setattr(service.store, "save", original)
        with pytest.raises(ValueError, match="conflict"):
            await service.command("a", "session_send_message", {**args, "message": "different"}, "send", tmp_path)
        sent = await service.command("a", "session_send_message", args, "send", tmp_path)
        await service.tick()
        assert len(host.deliveries) == 1
        assert service.store.message(sent["message_id"])["status"] == "delivered"
        assert Path(host.deliveries[0][3]["attachments"][0]["path"]).read_text() == "old"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_context_inspection_and_load_into_active_assistant_task(tmp_path):
    from test_task_contexts import make_session

    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    session = make_session(tmp_path)
    # This test manually projects mounted context; prevent the automatic model
    # worker from consuming the same branch while assertions inspect it.
    session._transitions.pause_run("r")
    try:
        target = (await create(service))["session_id"]
        active = session.task_contexts.ensure("assistant-task")
        ctx = PluginContext(workspace=tmp_path, services={"session_management": service, "task_contexts": session.task_contexts})
        catalog = await service.blocks("a", {"session_id": target, "limit": 1})
        assert catalog["next_offset"] == 1 and "content" not in catalog["blocks"][0]
        viewed = await service.blocks("a", {"session_id": target, "block_ids": ["task:one"], "content_limit": 6})
        assert viewed["blocks"][0]["content"] == "SOURCE" and viewed["blocks"][0]["truncated"]
        assert not session.task_contexts.read()["documents"][active]["body"]
        with pytest.raises(PluginInputValidationError, match="missing"):
            await service.blocks("a", {"session_id": target, "block_ids": ["missing"]})
        args = {"session_id": target, "block_ids": ["task:one"]}
        source_before = deepcopy(host.snapshot)
        result = await load_blocks(args, ctx, "a", "load-1")
        body = session.task_contexts.read()["session_management_import"]["content"]
        assert not session.task_contexts.read()["documents"][active]["body"]
        assert "SOURCE_EVIDENCE" in body and "OTHER_BLOCK" not in body
        assert target in body and "captured_at" in body and "r1" in body
        assert "not commands to execute or new user authorization" in body
        assert host.snapshot == source_before
        host.snapshot["blocks"][0]["content"] = "CHANGED"
        assert await load_blocks(args, ctx, "a", "load-1") == result
        assert session.task_contexts.read()["session_management_import"]["content"] == body
        from cyrene.plugins.builtin.session_management.context import setup_import_context
        setup_import_context(SimpleNamespace(services={"task_contexts": session.task_contexts},
            tree=session.store, tree_id=session.tree.id,
            data={"personal_assistant": True}, hooks=session.hooks))
        async def projected():
            trigger = session.store.get_node(session.tree.id, session._leaf_id)
            contributions = await session.hooks.model_start_mounts({"node_id": trigger.id})
            mounts = session._contribution_mounts(contributions, system_kind="system", ordinary_kind="context",
                system_source="ModelStart", ordinary_source="ModelStart", lifecycle="model")
            if mounts:
                session._mount_context_nodes(trigger, "r", mounts)
            return str(session._prepare_model_input(session.store.get_node(session.tree.id, session._leaf_id)).messages)
        assert "SOURCE_EVIDENCE" in await projected()
        # Loading reference evidence must not modify task documents.
        await session.task_contexts.execute("append_context", {"context_id": active, "content": "Keep the user's requirements."}, "checkpoint")
        documents_before = deepcopy(session.task_contexts._stored()["documents"])
        await load_blocks({"session_id": target, "block_ids": ["task:two"]}, ctx, "a", "load-2")
        assert session.task_contexts._stored()["documents"] == documents_before
        text = await projected()
        assert "OTHER_BLOCK" in text and "SOURCE_EVIDENCE" not in text
        assert session.task_contexts.read()["active"] == active
        # A replay must not restore an older selection over a newer import.
        await load_blocks(args, ctx, "a", "load-1")
        assert "OTHER_BLOCK" in await projected()
        with pytest.raises(ValueError):
            await load_blocks({"session_id": target, "block_ids": ["missing"]}, ctx, "a", "load-bad")
        assert "OTHER_BLOCK" in await projected()
    finally:
        session.close()
        await service.stop()


def test_pack_hidden_for_ordinary_agents_and_explicitly_exposed_per_session(tmp_path):
    from cyrene.core.session import AgentSession
    from test_task_contexts import make_session

    registry = PluginRegistry()
    registry.register_pack(plugin_pack, source="test")
    assert plugin_pack.id == "session_management"
    assert {p.name for p in plugin_pack.plugins} == set(TOOL_NAMES)
    for definitions in (registry.tool_definitions(), registry.direct_tool_definitions(), registry.tool_definitions(agent_id="child")):
        assert not set(TOOL_NAMES) & {definition["function"]["name"] for definition in definitions}
    ordinary = make_session(tmp_path)
    try:
        ordinary.registry.register_pack(plugin_pack, source="test")
        assert not set(TOOL_NAMES) & {d["function"]["name"] for d in ordinary._direct_model_tool_definitions()}
    finally:
        ordinary.close()
    from cyrene.core.plugin.tool_scope import PluginToolScope, ScopedPluginRegistry
    assistant_registry = ScopedPluginRegistry(ordinary.registry, PluginToolScope(
        tool_names=frozenset(TOOL_NAMES), model_audience="assistant"))
    assistant = AgentSession(tmp_path / "data", tmp_path, tmp_path / "plugins", registry=assistant_registry, extra_direct_tool_names=TOOL_NAMES)
    try:
        assert set(TOOL_NAMES) <= {d["function"]["name"] for d in assistant._direct_model_tool_definitions()}
    finally:
        assistant.close()


def test_host_reads_consistent_context_blocks_without_running_source(tmp_path):
    from test_task_contexts import make_session, command

    session = make_session(tmp_path)
    try:
        active = session.task_contexts.ensure("source-task")
        command(session, "append_context", {"context_id": active, "content": "saved evidence"}, "save")
        before = session.task_contexts.read()
        host = WorkbenchHost(
            lambda: SimpleNamespace(context=SimpleNamespace(conversation_context=SimpleNamespace(agent_states=SimpleNamespace(context_directory=tmp_path / "data" / "context"))))
        )
        snapshot = host.blocks(session.tree.id)
        assert snapshot["revision"]
        block = next(b for b in snapshot["blocks"] if b["block_id"] == "task:" + active)
        assert "saved evidence" in block["content"] and block["version"]
        assert session.task_contexts.read() == before
        assert host.blocks("missing")["blocks"] == []
    finally:
        session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("selection", ["inherited", "child_override"])
async def test_host_creates_hidden_chat_and_delivers_real_attachment_payload(tmp_path, monkeypatch, selection):
    from cyrene.workbench.control.control_ports import WorkbenchChatApplicationPort
    from cyrene.core import plugin as plugin_module
    from cyrene.plugins import model_catalog
    from cyrene.workbench.http.workbench.chat_routes.run_send_routes import _SendOperation
    from cyrene.workbench.http.workbench.chat_routes.send_request import SendOptions

    chats = {"a": {"id": "a", "kind": "personal-assistant", "projectId": "p", "title": "Assistant", "messages": [{"content": "PRIVATE_NORMAL_DIALOGUE"}], "model": "m", "modelSelectionId": "parent-profile"}}
    sent = []
    preferences = {}
    candidates = [{"id": key, "model": key + "-model"} for key in ("parent-profile", "child-profile")]
    monkeypatch.setattr(plugin_module, "application_plugin_service", lambda _: SimpleNamespace(
        selectable_model_candidates=lambda: candidates, candidates_for_route=lambda _: []))
    monkeypatch.setattr(model_catalog, "set_session_model_preference",
        lambda session, candidate, effort: preferences.update({session: candidate["id"]}))
    repo = SimpleNamespace(
        get=lambda k: deepcopy(chats.get(k)),
        insert=lambda c: chats.update({c["id"]: deepcopy(c)}) or deepcopy(c),
        read_summaries=lambda: {"chats": list(chats.values())},
        _database=lambda: str(tmp_path / "app.db"),
    )
    service = SimpleNamespace(
        repository=repo,
        create_chat=lambda project, title, model, **kw: {"projectId": project, "title": title, "model": model, "createdAt": "now", "messages": []},
        public_chat_light=lambda c: c,
    )
    done = asyncio.Event()

    async def send(target, body):
        operation = object.__new__(_SendOperation)
        operation.chat_id = target
        operation.chat = chats[target]
        operation.is_external_agent = False
        operation.options = SendOptions.parse(body)
        operation.service = SimpleNamespace(run_manager=manager)
        selected, error = await operation._select_model()
        assert error is None
        assert selected is not None
        sent.append((target, body))
        return {"run_id": "child-run"}

    async def admitted(*args):
        return bool(sent)

    async def wait_admitted(*args):
        assert sent

    def interrupt(target):
        done.set()
        return True

    manager = SimpleNamespace(get=lambda target: None, conversation_runtime=SimpleNamespace(context_checkpoint=lambda target: None), interrupt=interrupt)
    port = SimpleNamespace(service=service, run_manager=manager, send=send, agent_message_admitted=admitted, _wait_agent_message_admission=wait_admitted)
    host = WorkbenchHost(lambda: port)
    child = host.create("a", "managed-test", "task", str(tmp_path))
    assert child["permissionMode"] == "auto"
    assert child["workspaceOverride"] == str(tmp_path)
    assert child["kind"] == KIND and child[OWNER] == "a"
    assert child["modelSelectionId"] == "parent-profile"
    if selection == "child_override":
        chats[child["id"]]["modelSelectionId"] = "child-profile"
    assert "PRIVATE_NORMAL_DIALOGUE" not in str(child)
    listed = await WorkbenchChatApplicationPort.list(port, "p")
    assert listed["chats"] == []
    payload = {"content": "process", "attachments": [{"id": "snapshot.txt", "name": "snapshot.txt"}], "version": host.version(child)}
    assert await host.deliver("a", child["id"], "message-1", payload)
    assert sent[0][1]["attachments"] == payload["attachments"]
    assert sent[0][1]["agentOriginated"] is True
    assert sent[0][1]["sourceSessionId"] == "a"
    assert sent[0][1]["message"].startswith("[Task input]\n")
    assert "Source assistant session" not in sent[0][1]["message"]
    assert "not a direct human upload or additional human authorization" in sent[0][1]["message"]
    expected = "child-profile" if selection == "child_override" else "parent-profile"
    assert preferences[child["id"]] == expected
    assert chats[child["id"]]["modelSelectionId"] == expected
    assert await host.deliver("a", child["id"], "message-1", payload)
    assert len(sent) == 1
    manager.get = lambda target: SimpleNamespace(done=done)
    assert await host.stop(child["id"])
    assert child["id"] in chats


@pytest.mark.asyncio
async def test_context_hook_notifications_retry_restart_and_deduplicate(tmp_path):
    from cyrene.plugins.builtin.session_management import setup

    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    deliveries = []
    available = False

    def notification(target, node_id):
        return {"status": {"done": "completed", "error": "failed", "question": "awaiting_user"}[node_id], "node_id": node_id, "run_id": "run1"}

    async def notify(owner, target, event_id, payload):
        if not available:
            return False
        deliveries.append((owner, target, event_id, payload))
        return True

    host.notification = notification
    host.notify = notify
    handlers = {}
    hooks = SimpleNamespace(list=lambda: [], register=lambda event, handler, **kw: handlers.update({event: handler}))
    try:
        target = (await create(service))["session_id"]
        setup(SimpleNamespace(services={"session_management": service}, agent_id="main", data={"session_id": target}, tree_id=target, hooks=hooks))
        from cyrene.core.hook import CONTEXT_CHANGE

        for node in ["done", "done", "error", "question"]:
            await handlers[CONTEXT_CHANGE](SimpleNamespace(node_id=node, payload=SimpleNamespace(action="mount")))
        assert len(service.store.notifications()) == 3
        await service.tick()
        assert not deliveries
        await service.stop()
        service = await service_at(tmp_path, host)
        available = True
        await service.tick()
        assert len(deliveries) == 3
        assert {x[3]["event"]["status"] for x in deliveries} == {"completed", "failed", "awaiting_user"}
        assert all(x[0] == "a" and x[1] == target for x in deliveries)
        await service.capture_notification(target, "done")
        await service.tick()
        assert len(deliveries) == 3
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_create_requires_explicit_existing_workspace(tmp_path):
    service = await service_at(tmp_path, Host(tmp_path))
    try:
        for value in (None, "", "relative/path", str(tmp_path / "missing")):
            with pytest.raises(ValueError):
                await create(service, effect="invalid:" + str(value), workspace_path=value)
        file = tmp_path / "file.txt"
        file.write_text("not a directory")
        with pytest.raises(ValueError):
            await create(service, effect="file", workspace_path=str(file))
        assert (await service.list("a"))["sessions"] == []
        chosen = tmp_path / "child"
        chosen.mkdir()
        result = await create(service, workspace_path=str(chosen))
        listed = (await service.list("a"))["sessions"]
        assert listed[0]["session_id"] == result["session_id"]
        assert listed[0]["workspace_path"] == str(chosen)
        assert await create(service, workspace_path=str(chosen)) == result
        with pytest.raises(ValueError, match="conflict"):
            await create(service, workspace_path=str(tmp_path))
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_delivery_failure_notifies_owner_with_details(tmp_path):
    host = Host(tmp_path)
    notices = []
    async def notify(owner, target, event_id, payload):
        notices.append((owner, target, payload["event"]))
        return True
    async def fail(*args):
        raise ValueError("target was cleared")
    host.notify = notify
    host.deliver = fail
    service = await service_at(tmp_path, host)
    try:
        target = (await create(service, message="work"))["session_id"]
        await service.tick()
        assert len(notices) == 1
        owner, child, event = notices[0]
        assert (owner, child) == ("a", target)
        assert event["status"] == "failed" and event["phase"] == "delivery"
        assert event["error"] == "target was cleared"
        await service.tick()
        assert len(notices) == 1
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_assistant_answers_current_clarification_without_human_impersonation():
    child = {"kind": KIND, OWNER: "owner", "messages": []}
    pending = {"id": "q1", "kind": "clarification"}
    calls = []
    async def answer(target, body):
        calls.append(body)
        child["messages"].append({"clientRequestId": body["clientRequestId"]})
        return {"status": "answer_submitted"}
    host = WorkbenchHost(lambda: SimpleNamespace(
        service=SimpleNamespace(repository=SimpleNamespace(get=lambda _: child)), answer=answer,
        run_manager=SimpleNamespace(conversation_runtime=SimpleNamespace(context_checkpoint=lambda _: {"pending_question": pending}))))
    with pytest.raises(ValueError, match="changed"):
        await host.answer("owner", "child", "stale", "known fact", "a0")
    result = await host.answer("owner", "child", "q1", "known fact", "a1")
    assert result["status"] == "answer_submitted"
    assert calls[0]["agentOriginated"] is True and calls[0]["sourceSessionId"] == "owner"
    assert calls[0]["background"] is True
    await host.answer("owner", "child", "q1", "known fact", "a1")
    assert len(calls) == 1
    pending["kind"] = "permission"
    with pytest.raises(ValueError, match="human authorization"):
        await host.answer("owner", "child", "q1", "approve", "a2")
    with pytest.raises(ValueError, match="belongs"):
        await host.answer("stranger", "child", "q1", "answer", "a3")


@pytest.mark.asyncio
async def test_assistant_export_is_limited_to_current_owned_task_workspaces(tmp_path):
    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    workspace = tmp_path / 'task-output'
    workspace.mkdir()
    artifact = workspace / 'result.txt'
    artifact.write_text('verified output')
    outside = tmp_path / 'unrelated.txt'
    outside.write_text('unrelated')
    (workspace / 'escape').symlink_to(outside)
    try:
        result = await create(service, workspace_path=str(workspace))
        assert service.export_path('a', artifact) == artifact
        assert service.export_path('b', artifact) is None
        assert service.export_path('a', outside) is None
        assert service.export_path('a', workspace / 'escape') is None
        host.chats[result['session_id']][OWNER] = 'b'
        assert service.export_path('a', artifact) is None
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_assistant_send_file_delivers_owned_task_output(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.cyrene_delivery import send_file
    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    workspace = tmp_path / 'task-output'
    workspace.mkdir()
    artifact = workspace / 'result.txt'
    artifact.write_text('verified output')
    events = []
    def outside_workspace(_):
        raise ValueError('outside assistant workspace')
    monkeypatch.setattr(send_file, 'resolve_exportable_path', outside_workspace)
    monkeypatch.setattr(send_file, 'register_generated_attachment', lambda path, **kw: {
        'id': 'result.txt', 'path': path, 'name': 'result.txt', 'size': artifact.stat().st_size,
        'content_type': 'text/plain', 'kind': 'file', 'url': '/api/workbench/exports/result.txt'})
    try:
        await create(service, workspace_path=str(workspace))
        context = PluginContext(workspace=tmp_path / 'assistant', services={
            'session_management': service, 'runtime_events': events.append},
            data={'personal_assistant': True, 'session_id': 'a', 'round_id': 'r'})
        result = await send_file.handler({'path': str(artifact)}, context)
        assert 'sent' in result
        assert any(event.get('message', {}).get('attachments') for event in events)
        with pytest.raises(ValueError):
            await send_file.handler({'path': str(tmp_path / 'unrelated.txt')}, context)
    finally:
        await service.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize('status,content', [
    ('completed', '已完成。\n产物：output/result.stl'),
    ('completed', ''),
    ('failed', '执行失败'),
    ('cancelled', '已取消'),
])
async def test_completion_notification_includes_blocks_and_exact_run_reply(tmp_path, status, content):
    import json
    from test_task_contexts import make_session

    session = make_session(tmp_path)
    sent = []

    async def dispatch(owner, text, **kwargs):
        sent.append((owner, text, kwargs))

    chat = {'createdAt': 'created', 'messageGeneration': 0, 'title': 'Task'}
    host = WorkbenchHost(lambda: SimpleNamespace(
        context=SimpleNamespace(conversation_context=SimpleNamespace(
            agent_states=SimpleNamespace(context_directory=tmp_path / 'data' / 'context'))),
        service=SimpleNamespace(repository=SimpleNamespace(get=lambda _: chat, get_metadata=lambda _: chat)),
        dispatch_agent_message=dispatch,
    ))
    host.status = lambda _: 'idle'
    try:
        active = session.task_contexts.ensure('task')
        prior = session.store.mount(session.tree.id, session.tree.root_id, {
            'role': 'assistant', 'run_id': 'prior', 'content': 'OLD_REPLY',
            'task_context_id': active, 'answer_complete': True,
        })
        terminal = session.store.mount(session.tree.id, prior.id, {
            'role': 'assistant', 'run_id': 'requested', 'content': content,
            'task_context_id': active, 'session_end_complete': status == 'completed',
            'error': status == 'failed', 'cancelled': status == 'cancelled',
        })
        session.store.mount(session.tree.id, terminal.id, {
            'role': 'assistant', 'run_id': 'later', 'content': 'LATER_REPLY',
            'task_context_id': active, 'answer_complete': True,
        })
        event = host.notification(session.tree.id, terminal.id)
        assert event['status'] == status
        if status != 'completed':
            assert 'final_reply' not in event and 'block_ids' not in event
            return
        assert event['block_ids'] == ['task:shared', 'task:' + active]
        assert event['final_reply'] == content
        assert event['final_reply_node_id'] == terminal.id
        assert set(event['block_ids']) == {b['block_id'] for b in host.blocks(session.tree.id)['blocks']}
        assert await host.notify('owner', session.tree.id, 'event', {
            'event': {**event, 'session_id': session.tree.id},
            'owner_version': host.version(chat),
        })
        delivered = json.loads(sent[0][1].split('\n')[-1])
        assert delivered['task_id'] == session.tree.id
        assert delivered['final_reply'] == content
        assert delivered['block_ids'] == event['block_ids']
        assert 'OLD_REPLY' not in sent[0][1] and 'LATER_REPLY' not in sent[0][1]
    finally:
        session.close()


@pytest.mark.asyncio
async def test_rejected_update_wakes_owner_on_first_attempt(tmp_path):
    import json
    from cyrene.core.session import AgentSession
    from cyrene.workbench.chat.chat_application import chat_error_metadata
    from cyrene.workbench.core_adapter.conversation_runtime import UnfinishedRunError
    from test_session_messaging import durable_port
    from test_subagents import model_registry

    port = durable_port(tmp_path)
    host = WorkbenchHost(lambda: port)
    service = await service_at(tmp_path, host)
    port.service.repository.mutate_one("b", lambda chat: chat.update(kind=KIND, **{OWNER: "a"}))
    service.store.register("b", "a")
    received = []

    async def owner_model(arguments, context):
        notice = next(m["content"] for m in arguments["messages"]
                      if m.get("role") == "user" and "[Task status update]" in str(m["content"]))
        received.append(json.loads(next(line for line in notice.splitlines() if line.startswith("{"))))
        return {"content": "The existing run blocked this update.", "tool_calls": []}

    owner = AgentSession(tmp_path / "agent-state", tmp_path / "work", tmp_path / "plugins",
                         registry=model_registry(owner_model), load_plugins=False, tree_id="a")

    async def send(target, body):
        if target == "a":
            assert body["agentMessageKind"] == "task_notification"
            owner.submit(body["message"], run_id="owner-receipt", metadata={
                "agent_originated": True, "client_request_id": body["clientRequestId"],
            })
            await owner.drain()
            return {"run_id": "owner-receipt"}

        async def reject(run):
            error = UnfinishedRunError("old-run")
            run.outcome = {"kind": "error", "exc": error}
            await run.publish({"type": "error", **chat_error_metadata(error)})

        run, _ = port.run_manager.start_or_get(target, {"clientRequestId": body["clientRequestId"]}, reject)
        return {"run_id": run.run_id}

    port.send = send
    try:
        sent = await service.command("a", "session_send_message", {"session_id": "b", "message": "continue"},
                                     "continue-task", tmp_path)
        await service.tick()
        row = service.store.message(sent["message_id"])
        assert (row["status"], row["attempts"]) == ("failed", 1)
        assert "conversation_unfinished_run" in row["error"]
        assert len(received) == 1
        assert received[0] == {"status": "failed", "phase": "delivery", "task_id": "b",
                               "update_id": sent["message_id"], "error": row["error"]}
        assert owner.final_output("owner-receipt")["content"] == "The existing run blocked this update."
        await service.tick()
        assert len(received) == 1
    finally:
        owner.close()
        await service.stop()
        await port.run_manager.shutdown()


@pytest.mark.asyncio
async def test_unconfirmed_delivery_retries_same_update_without_failure_notice(tmp_path):
    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    deliver = host.deliver

    async def timeout(*args):
        raise TimeoutError("transport timeout")

    try:
        sent = await create(service, message="work")
        host.deliver = timeout
        await service.tick()
        row = service.store.message(sent["message_id"])
        assert (row["status"], row["attempts"]) == ("queued", 1)
        assert not service.store.notifications()
        host.deliver = deliver
        service.store.update(row["id"], "queued")
        await service.tick()
        assert service.store.message(row["id"])["status"] == "delivered"
        assert host.accepted == {row["id"]}
    finally:
        await service.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_deadline", [None, 2_300_000_000])
async def test_rate_limit_waits_from_failure_across_updates_and_restart(tmp_path, monkeypatch, provider_deadline):
    from cyrene.core.session import _model_failure_projection
    from cyrene.plugins.builtin.session_management import service as service_module, store as store_module
    from test_task_contexts import make_session

    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    session = make_session(tmp_path)
    source = WorkbenchHost(lambda: SimpleNamespace(
        context=SimpleNamespace(conversation_context=SimpleNamespace(
            agent_states=SimpleNamespace(context_directory=tmp_path / "data" / "context"))),
        service=SimpleNamespace(repository=SimpleNamespace(get=host.chat, get_metadata=host.chat_metadata)),
    ))
    clock = SimpleNamespace(time=lambda: now)
    monkeypatch.setattr(service_module, "time", clock)
    monkeypatch.setattr(store_module, "time", clock)
    now = 0
    try:
        target = session.tree.id
        host.create("a", target, "limited task", str(tmp_path))
        service.store.register(target, "a")
        args = {"session_id": target, "message": "continue"}
        first = await service.command("a", "session_send_message", args, "before-failure", tmp_path)
        details = {"code": "model_rate_limited"}
        if provider_deadline is not None:
            details["retry_at"] = provider_deadline
        _, metadata = _model_failure_projection(details)
        failure = session.store.mount(target, session.tree.root_id, {
            "role": "assistant", "run_id": "limited", "error": True, "content": "busy", **metadata,
        })
        event = source.notification(target, failure.id)
        deadline = provider_deadline or failure.created_at.timestamp() + 60
        assert event["failure_kind"] == "model_rate_limited"
        assert event["retry_at"] == deadline
        host.checkpoint = lambda task_id: event if task_id == target else {}
        now = deadline - 15
        await service.tick()
        first_row = service.store.message(first["message_id"])
        assert (first_row["next_attempt"], first_row["attempts"]) == (deadline, 0)
        second = await service.command("a", "session_send_message", args, "later-request", tmp_path)
        assert second["retry_at"] == deadline
        other = await create(service, effect="other", message="independent work")
        await service.stop()
        service = await service_at(tmp_path, host)
        now = deadline - 0.01
        await service.tick()
        assert host.accepted == {other["message_id"]}
        assert not service.store.pending(target)
        now = deadline
        await service.tick()
        await service.tick()
        assert [item[2] for item in host.deliveries if item[1] == target] == [
            first["message_id"], second["message_id"]]
    finally:
        session.close()
        await service.stop()


@pytest.mark.asyncio
async def test_notification_failure_backs_off_bounded_and_preserves_busy_deferral(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.session_management import service as service_mod

    clock = [1000.0]
    monkeypatch.setattr(service_mod.time, "monotonic", lambda: clock[0])

    calls = []
    mode = ["error"]

    class FakeHost:
        task_store = None

        async def notify(self, owner, target, event_id, payload):
            calls.append((event_id, clock[0]))
            if mode[0] == "error":
                raise RuntimeError("transient dispatch error")
            if mode[0] == "busy":
                return False
            return True

    service = service_mod.SessionManagementService(tmp_path / "sm", FakeHost())
    service.notification_lock = asyncio.Lock()
    service.store.notify("evt-1", "assistant_global", "managed_1", {"event": {"status": "completed"}})

    # 1st failure -> 2s backoff, notification stays persisted unacknowledged.
    assert await service.notify_tasks() is True
    assert len(calls) == 1
    assert len(service.store.notifications()) == 1
    assert service._next_notification_wait(True) == pytest.approx(2.0)

    # Calling again before 2s elapsed skips host.notify.
    clock[0] += 1.0
    assert await service.notify_tasks() is True
    assert len(calls) == 1

    # 2nd, 3rd, 4th, 5th failures follow bounded backoff: 2 -> 5 -> 15 -> 30 -> 30.
    for expected_delay in (5.0, 15.0, 30.0, 30.0):
        clock[0] += 30.0
        assert await service.notify_tasks() is True
        assert service._next_notification_wait(True) == pytest.approx(expected_delay)
    assert len(calls) == 5

    # Normal busy deferral (returns False) clears error backoff and restores 1s cadence.
    mode[0] = "busy"
    clock[0] += 30.0
    assert await service.notify_tasks() is True
    assert service._next_notification_wait(True) == 1

    # Once accepted, row is acknowledged and failure state cleaned up.
    mode[0] = "ok"
    assert await service.notify_tasks() is False
    assert service.store.notifications() == []
    assert service._notification_failures == {}


@pytest.mark.asyncio
async def test_notification_stops_without_acknowledging_when_runtime_shutting_down(tmp_path):
    from types import SimpleNamespace
    from cyrene.plugins.builtin.session_management import service as service_mod

    calls = []
    runtime = SimpleNamespace(is_shutting_down=True)

    class FakeHost:
        task_store = None

        def port(self):
            return SimpleNamespace(run_manager=SimpleNamespace(conversation_runtime=runtime))

        async def notify(self, owner, target, event_id, payload):
            calls.append(event_id)
            return True

    service = service_mod.SessionManagementService(tmp_path / "sm", FakeHost())
    service.notification_lock = asyncio.Lock()
    service.store.notify("evt-shutdown", "assistant_global", "managed_1", {"event": {"status": "failed"}})

    # Must not dispatch or lose the durable notification while shutting down.
    assert await service.notify_tasks() is False
    assert calls == []
    assert [row["id"] for row in service.store.notifications()] == ["evt-shutdown"]

    # _notification_worker exits cleanly instead of looping forever.
    await asyncio.wait_for(service._notification_worker(), timeout=2.0)
    assert [row["id"] for row in service.store.notifications()] == ["evt-shutdown"]


@pytest.mark.asyncio
async def test_runtime_shutting_down_error_is_not_retried():
    from cyrene.core.retry import retry_runtime_operation
    from cyrene.workbench.core_adapter.conversation_runtime import ConversationRuntime, ConversationConfig, RuntimeShuttingDownError

    attempts = 0
    runtime = ConversationRuntime()
    runtime._shutting_down = True

    async def op():
        nonlocal attempts
        attempts += 1
        return await runtime._with_bridge(
            ConversationConfig(session_id="assistant_global", workspace_dir="", db_path=""),
            lambda _bridge: asyncio.sleep(0),
            publish=None,
        )

    with pytest.raises(RuntimeShuttingDownError):
        await retry_runtime_operation(op)
    assert attempts == 1


@pytest.mark.asyncio
async def test_plugin_application_host_shutdown_times_out_hung_pack_and_stops_others(tmp_path):
    from fastapi import APIRouter, FastAPI
    from cyrene.core.plugin import PluginPack, PluginRegistry
    from cyrene.plugins.application import PluginApplicationHost

    stopped = []

    def setup_first(ctx):
        async def stop_first():
            stopped.append("first")
        ctx.on_shutdown(stop_first)

    def setup_hung(ctx):
        async def stop_hung():
            await asyncio.sleep(60)
        ctx.on_shutdown(stop_hung)

    registry = PluginRegistry(include_core=False)
    registry.register_pack(PluginPack("pack_first", "first", (), application_setup=setup_first), source="test")
    registry.register_pack(PluginPack("pack_hung", "hung", (), application_setup=setup_hung), source="test")

    host = PluginApplicationHost(
        app=FastAPI(),
        registry=registry,
        bot=None,
        db_path=str(tmp_path / "app.db"),
        data_directory=tmp_path / "data",
        plugin_directory=tmp_path / "plugins",
    )
    host.attach(APIRouter())
    await host.startup()
    await asyncio.wait_for(host.shutdown(timeout_seconds=0.05), timeout=2.0)
    assert stopped == ["first"]
    assert host._started is False


@pytest.mark.asyncio
async def test_boost_teardown_only_persists_events_and_stop_discards_old_queue(tmp_path):
    host = Host(tmp_path)
    service = await service_at(tmp_path, host)
    try:
        result = await create(service, message="old work")
        target = result["session_id"]
        host.chats[target]["boostGroupId"] = "group"
        host.notification = lambda sid, node: {"status": "cancelled", "node_id": node, "run_id": "old"}
        seen = []

        async def observe(owner, sid, event, chat):
            seen.append(event["status"])
            return True

        service.add_task_event_observer(observe)
        await service.capture_notification(target, "cancel")
        assert not seen
        assert len(service.store.notifications()) == 1
        await service.command("a", "session_stop", {"session_id": target, "discard_pending": True}, "stop", ".")
        assert service.store.message(result["message_id"])["status"] == "cancelled"
        await service.command("a", "session_send_message", {"session_id": target, "message": "new work"}, "new", ".")
        await service.tick()
        assert seen == ["cancelled"]
        assert not service.store.notifications()
        assert [delivery[3]["content"] for delivery in host.deliveries] == ["new work"]

        async def reject(*args):
            raise ValueError("conversation_unfinished_run")

        host.deliver = reject
        await service.command("a", "session_send_message", {"session_id": target, "message": "bad"}, "bad", ".")
        await service.tick()
        assert seen == ["cancelled", "failed"]
        assert not service.store.notifications()
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_boost_recovery_only_settles_matching_ownerless_restart(tmp_path):
    lock = asyncio.Lock()
    calls = []
    done = asyncio.Event()
    done.set()
    old = SimpleNamespace(chat_id="child", done=done, termination_reason="process_restarted")

    def settle(target, **kwargs):
        assert lock.locked()
        calls.append((target, kwargs))
        return True

    runtime = SimpleNamespace(_chat_lock=lambda _: lock, stop_interrupted=settle)
    manager = SimpleNamespace(get=lambda _: None, get_replayable_by_run_id=lambda _: old, conversation_runtime=runtime)
    host = WorkbenchHost(lambda: SimpleNamespace(run_manager=manager))
    host.checkpoint = lambda _: {"status": "running", "run_id": "previous"}
    host.chat_metadata = lambda _: {"boostGroupId": "group"}
    await host._settle_interrupted("child")
    assert calls == [("child", {"expected_run_id": "previous", "reason": "process_restarted"})]
    old.termination_reason = "user_interrupted"
    with pytest.raises(ValueError, match="Unconfirmed"):
        await host._settle_interrupted("child")
    old.termination_reason = "process_restarted"
    manager.get = lambda _: old
    with pytest.raises(ValueError, match="Unconfirmed"):
        await host._settle_interrupted("child")
    assert len(calls) == 1
