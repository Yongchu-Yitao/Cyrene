"""Work-device regressions through paired gateways, persistent receipts and the task queue."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from test_assistant_work_device import host_at
from cyrene.plugins.builtin.cyrene_remote import task_execution as transport
from cyrene.plugins.builtin.cyrene_remote.commands import RemoteCommandExecutor
from cyrene.plugins.builtin.cyrene_remote.control import InMemoryRemoteRelay, RemoteControlStore, RemoteGateway
from cyrene.plugins.builtin.cyrene_remote.services import RemoteControlApplicationService
from cyrene.plugins.builtin.session_management import service as management
from cyrene.plugins.builtin.session_management.service import SessionManagementService


@pytest.fixture
async def devices(tmp_path, monkeypatch):
    monkeypatch.setenv("CYRENE_REMOTE_KEYRING", "0")
    controller = RemoteControlStore(str(tmp_path / "controller.db"))
    peer = RemoteControlStore(str(tmp_path / "peer.db"))
    for store, name in ((controller, "Controller"), (peer, "Peer")):
        store.update_settings(enabled=True, relay_url="", device_name=name)
    invitation = peer.create_pairing_invitation(
        capabilities=sorted(transport.TASK_GRANTS),
        project_scopes=["project"],
    )
    peer.complete_pairing_response(controller.accept_pairing_invitation(invitation["invitation"])["response"])
    root = tmp_path / "remote"
    root.mkdir()
    project = {"id": "project", "name": "Demo", "workspacePath": str(root)}
    executor = RemoteCommandExecutor(store=peer, projects=SimpleNamespace(list_projects=AsyncMock(return_value=[project])))
    stops, deliveries = [], []

    async def handle(sender, command, payload, project_id):
        if command == "tasks.stop":
            stops.append(payload)
            return {"ok": True, "stopped": True}
        if command == "tasks.deliver":
            deliveries.append(payload)
            return {"ok": True, "accepted": True}
        return await executor(sender, command, payload, project_id)

    relay = InMemoryRemoteRelay()
    outbound = RemoteGateway(controller, relay, AsyncMock())
    inbound = RemoteGateway(peer, relay, handle)
    await outbound.start()
    await inbound.start()
    try:
        remote = RemoteControlApplicationService(controller, None, SimpleNamespace(gateway=outbound))

        def get_service(name):
            return remote if name == "remote" else None

        monkeypatch.setattr(transport, "application_plugin_service", get_service)
        monkeypatch.setattr("cyrene.core.plugin.application_plugin_service", get_service)
        monkeypatch.setattr("cyrene.plugins.model_catalog.configured_context_limit", lambda _: 32768)
        device = {
            "device_id": peer.identity.device_id,
            "display_name": "Peer",
            "projects": [{"id": "project", "workspace_path": str(root)}],
            "features": {"task_file_transfer_v1": True},
        }
        host, repo = host_at(tmp_path)
        repo.chats["assistant"]["workDevice"] = device
        service = SessionManagementService(tmp_path / "service", host)
        host.create("assistant", "task", "Task", str(root))
        service.store.register("task", "assistant")
        yield SimpleNamespace(
            device=device,
            root=root,
            service=service,
            host=host,
            peer=peer,
            remote=remote,
            stops=stops,
            deliveries=deliveries,
        )
    finally:
        await outbound.stop()
        await inbound.stop()


@pytest.mark.parametrize("policy", ["overwrite", "skip", "rename"])
async def test_repeat_upload_rechecks_destination(devices, tmp_path, policy):
    src = tmp_path / "source"
    src.write_bytes(b"expected")
    target = devices.root / "result.txt"
    target.write_bytes(b"other")
    first = await transport.upload_work_device_file(devices.device, src, target.name, conflict_policy=policy)
    if policy == "skip":
        assert first["skipped"] and target.read_bytes() == b"other"
    elif policy == "rename":
        assert first["relative_path"] == "result (1).txt"
    if policy != "rename":
        target.unlink()
    again = await transport.upload_work_device_file(devices.device, src, target.name, conflict_policy=policy)
    assert again["transfer_id"] != first["transfer_id"]
    expected = "result (2).txt" if policy == "rename" else target.name
    assert again["relative_path"] == expected
    assert (devices.root / expected).read_bytes() == src.read_bytes()
    assert not again["skipped"]


async def test_upload_after_lost_commit_reply_rechecks_the_destination(devices, tmp_path):
    src = tmp_path / "input"
    src.write_bytes(b"original")
    target = devices.root / "output"

    async def lose_reply(device, command, payload, **kwargs):
        result = await transport.request(device, command, payload, **kwargs)
        if command == "tasks.file.commit":
            raise transport.WorkDeviceUnavailable("lost reply")
        return result

    with pytest.raises(transport.WorkDeviceUnavailable):
        await transport.upload_work_device_file(devices.device, src, target.name, request_fn=lose_reply)
    assert target.read_bytes() == b"original"
    target.write_bytes(b"changed")
    await transport.upload_work_device_file(devices.device, src, target.name)
    assert target.read_bytes() == b"original"


async def test_upload_can_commit_after_conflict_is_resolved(devices, tmp_path):
    src = tmp_path / "input"
    src.write_bytes(b"original")
    target = devices.root / "output"
    target.write_bytes(b"other")
    with pytest.raises(ValueError):
        await transport.upload_work_device_file(devices.device, src, target.name, conflict_policy="fail")
    assert target.read_bytes() == b"other"
    target.unlink()
    await transport.upload_work_device_file(devices.device, src, target.name, conflict_policy="fail")
    assert target.read_bytes() == b"original"


async def test_interrupted_upload_resumes_after_reopening_store(devices, tmp_path):
    src = tmp_path / "input.bin"
    src.write_bytes(b"a" * (512 * 1024) + b"last chunk")
    offsets = []

    async def interrupt(device, command, payload, **kwargs):
        if command == "tasks.file.chunk":
            offsets.append(payload["offset"])
            if payload["offset"]:
                raise transport.WorkDeviceUnavailable("offline")
        return await transport.request(device, command, payload, **kwargs)

    with pytest.raises(transport.WorkDeviceUnavailable):
        await transport.upload_work_device_file(devices.device, src, "output.bin", request_fn=interrupt)
    assert offsets == [0, 512 * 1024]
    devices.remote.store = RemoteControlStore(devices.remote.store.db_path)
    result = await transport.upload_work_device_file(devices.device, src, "output.bin")
    assert result["resumed"]
    assert (devices.root / "output.bin").read_bytes() == src.read_bytes()


async def test_download_never_stores_chunk_contents_in_receipts(devices, tmp_path):
    report = devices.root / "report.bin"
    report.write_bytes(b"x" * 1048576)
    dest = tmp_path / "saved"
    await transport.download_work_device_file(devices.device, report.name, dest)
    assert dest.read_bytes() == report.read_bytes()
    # Older senders can still supply a key for a read-only chunk.
    await transport.request(
        devices.device["device_id"],
        "tasks.file.download",
        {"path": report.name, "offset": 0},
        project_id="project",
        key="legacy-download",
    )
    with closing(sqlite3.connect(devices.peer.remote_db_path)) as db:
        assert db.execute("SELECT count(*) FROM remote_command_dedupe WHERE result_json LIKE '%content_base64%'").fetchone()[0] == 0


async def test_download_respects_concurrent_creation_and_explicit_overwrite(devices, tmp_path):
    dest = tmp_path / "output"
    (devices.root / "source").write_bytes(b"remote")

    async def create_during_download(device, command, *args, **kwargs):
        result = await transport.request(device, command, *args, **kwargs)
        if command.endswith("download"):
            dest.write_bytes(b"local")
        return result

    with pytest.raises(ValueError, match="已存在"):
        await transport.download_work_device_file(
            devices.device,
            "source",
            dest,
            request_fn=create_during_download,
            overwrite=False,
        )
    assert dest.read_bytes() == b"local"
    assert not list(tmp_path.glob("*.part"))
    await transport.download_work_device_file(devices.device, "source", dest, overwrite=True)
    assert dest.read_bytes() == b"remote"


async def test_distinct_large_inputs_with_same_sanitized_name(devices, tmp_path, monkeypatch):
    monkeypatch.setattr(management, "MAX_FILE_BYTES", 1)
    for name, data in [("甲.txt", b"111"), ("乙.txt", b"222")]:
        (tmp_path / name).write_bytes(data)
    service = devices.service
    await service._enqueue("assistant", "task", {"message": "read", "files": ["甲.txt", "乙.txt"]}, "call", tmp_path)
    await service._deliver_message(service.store.pending(target="task")[0])
    incoming = sorted((devices.root / ".cyrene/incoming").iterdir())
    assert sorted(p.read_bytes() for p in incoming) == [b"111", b"222"]
    assert all(str(p) in devices.deliveries[0]["content"] for p in incoming)


async def test_changed_queue_input_is_rejected_before_upload(devices, tmp_path, monkeypatch):
    monkeypatch.setattr(management, "MAX_FILE_BYTES", 1)
    src = tmp_path / "batch.txt"
    src.write_bytes(b"first")
    service = devices.service
    await service._enqueue("assistant", "task", {"message": "read", "files": [src.name]}, "call", tmp_path)
    row = service.store.pending(target="task")[0]
    src.write_bytes(b"later")  # Same size, different digest.
    await service._deliver_message(row)
    failed = service.store.message(row["id"])
    assert failed["status"] == "failed" and "入队后已变化" in failed["error"]
    assert not devices.deliveries and not (devices.root / ".cyrene/incoming").exists()


async def test_offline_stop_receipt_is_scoped_to_one_stop(devices):
    host = devices.host
    keys = []
    for n in range(2):
        await host.deliver(
            "assistant",
            "task",
            f"message-{n}",
            {
                "content": "go",
                "attachments": [],
                "version": host.version(host.chat("task")),
            },
        )
        call = host.remote_call
        offline = AsyncMock(side_effect=ConnectionError("offline"))
        host.remote_call = offline
        await host.stop("task")
        keys.append(offline.call_args.kwargs["key"])
        assert host.cached("task")["remote_stop_key"] == keys[-1]
        reconnect = AsyncMock(wraps=call)
        host.remote_call = reconnect
        host._refresh_failures.clear()
        await host.refresh_remote(devices.service)
        assert reconnect.call_args.kwargs["key"] == keys[-1]
        assert host.cached("task")["remote_stop_confirmed"]
        host.remote_call = call
    assert keys[0] != keys[1]
    assert len(devices.stops) == 2
