"""Assistant task transport: reuse Workbench execution and the encrypted gateway."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
from uuid import uuid4
from pathlib import Path, PurePosixPath, PureWindowsPath

from cyrene.core.plugin import PluginContext, application_plugin_scope, application_plugin_service
from cyrene.platform.version import get_version
from cyrene.plugins.remote_tasks import (
    MAX_REMOTE_TRANSFER_BYTES,
    TASK_GRANTS,
    stream_sha256_and_size as measure_file,
)
from packaging.version import InvalidVersion, Version

MIN_TASK_VERSION = "0.9.2.0"
DEVICE_CHECK_TIMEOUT = 3
TASK_FEATURE = "assistant_tasks_v1"
TASK_FILE_TRANSFER_FEATURE = "task_file_transfer_v1"
TASK_TRANSFER_CHUNK_BYTES = 512 * 1024
_TASK_FILE_COMMAND_MAP = {
    "tasks.file.begin": "files.upload.begin",
    "tasks.file.chunk": "files.upload.chunk",
    "tasks.file.commit": "files.upload.commit",
    "tasks.file.abort": "files.upload.abort",
    "tasks.file.stat": "files.stat",
    "tasks.file.download": "files.download",
}


def compatible_version(value):
    try:
        return Version(str(value)) >= Version(MIN_TASK_VERSION)
    except InvalidVersion:
        return False


def gateway():
    remote = application_plugin_service("remote")
    value = remote.peer_transport if remote else None
    if value is None or not value.connected:
        raise ConnectionError("工作设备不可用：远程连接未开启。")
    return value


class WorkDeviceUnavailable(ConnectionError):
    # This boundary already exhausted its budget; do not multiply runtime retries.
    retryable = False


async def retry_task_request(operation, *, timeout=10, attempts=4):
    import httpx
    total = max(1, int(attempts))
    for attempt in range(total):
        try:
            return await asyncio.wait_for(operation(), timeout=timeout)
        except (ConnectionError, TimeoutError, httpx.TransportError) as exc:
            if isinstance(exc, WorkDeviceUnavailable):
                raise
            if attempt == total - 1:
                detail = str(exc).strip() or ("请求超时" if isinstance(exc, TimeoutError) else exc.__class__.__name__)
                if total == 1:
                    message = f"请求工作设备失败：{detail}"
                else:
                    message = f"首次请求失败，自动重试 {total - 1} 次后仍未能确认工作设备响应：{detail}"
                raise WorkDeviceUnavailable(message) from exc
            await asyncio.sleep(1)


async def request(device, command, payload=None, *, project_id="", key="", timeout=30):
    result = await gateway().request(device, command=command, payload=payload or {},
                                     project_id=project_id, idempotency_key=key, timeout=timeout)
    if result.get("ok") is False:
        if result.get("retryable") or result.get("code") == "remote_command_in_progress":
            raise ConnectionError(str(result.get("error") or "Remote request is still pending"))
        raise ValueError(str(result.get("error") or "工作设备请求失败"))
    return result


async def describe_device(device_id):
    # Bound the whole probe, including direct transport fallback ports, not just its response wait.
    return await asyncio.wait_for(_describe_device(device_id), timeout=DEVICE_CHECK_TIMEOUT)


async def _describe_device(device_id):
    remote = application_plugin_service("remote")
    peer = remote.store.get_peer(device_id) if remote else None
    if not peer:
        raise ValueError("设备尚未配对。")
    info = await request(device_id, "capabilities.read", timeout=3)
    if not TASK_GRANTS.issubset(peer.get("received_capabilities") or ()):
        raise ValueError("请先在工作设备上授权任务执行。")
    if not compatible_version(info.get("app_version")):
        raise ValueError("工作设备需要 Cyrene 0.9.2.0 或更高版本。")
    if not info.get("features", {}).get(TASK_FEATURE):
        raise ValueError("该设备不支持助理子任务，请升级 Cyrene。")
    result = await request(device_id, "tasks.workspaces", timeout=3)
    projects = result.get("projects") or []
    if not projects:
        raise ValueError("请先在工作设备上共享一个工作区。")
    features = dict(info.get("features") or {})
    received = set(peer.get("received_capabilities") or ())
    return {
        "device_id": device_id,
        "display_name": peer["display_name"],
        "version": info["app_version"],
        "projects": projects,
        "features": features,
        "file_transfer_capable": bool(
            features.get(TASK_FILE_TRANSFER_FEATURE)
            or "workspace_file:write" in received
        ),
    }


async def task_devices():
    remote = application_plugin_service("remote")
    if remote is None:
        return {"device_name": "当前设备", "enabled": False, "peers": []}
    settings = await remote.projection.settings()
    # Inventory is local. An offline peer must never delay or disappear from this list.
    return {**settings, "peers": [{**peer, "task_eligible": False,
        "task_state": "checking" if settings["enabled"] else "offline",
        "task_error": "正在检查连接…" if settings["enabled"] else "离线"}
        for peer in settings["peers"]]}


async def check_task_device(device_id):
    import httpx
    try:
        descriptor = await describe_device(device_id)
        return {**descriptor, "task_eligible": True, "task_state": "online", "task_error": ""}
    except (ConnectionError, TimeoutError, httpx.TransportError):
        return {"device_id": device_id, "task_eligible": False, "task_state": "offline", "task_error": "离线"}
    except ValueError as exc:
        return {"device_id": device_id, "task_eligible": False, "task_state": "blocked", "task_error": str(exc)}


def remote_target(peer, task):
    return "remote_task_" + hashlib.sha256(f"{peer}:{task}".encode()).hexdigest()[:32]


async def execute(executor, peer_id, command, payload, project_id):
    """Only the paired controller may operate its own execution cache."""
    from cyrene.plugins.builtin.session_management.host import WorkbenchHost, KIND, OWNER
    from .commands import _remote_project_workspace, _store_remote_attachments

    port = executor.chat
    host = WorkbenchHost(lambda: port)
    if command == "tasks.workspaces":
        peer = executor.store.get_peer(peer_id) or {}
        scopes = peer.get("granted_project_scopes") or []
        projects = await executor.projects.list_projects()
        return {"ok": True, "projects": [
            {"id": p["id"], "name": p.get("name", ""), "workspace_path": _remote_project_workspace(p)}
            for p in projects if p.get("id") in scopes]}
    if command == "tasks.model":
        return await controller_model(peer_id, payload)
    if command in _TASK_FILE_COMMAND_MAP:
        peer = executor.store.get_peer(peer_id) or {}
        if not TASK_GRANTS.issubset(peer.get("granted_capabilities") or ()):
            raise ValueError("Remote task file transfer is not authorized")
        scopes = set(peer.get("granted_project_scopes") or ())
        if not project_id or project_id not in scopes:
            raise ValueError("Shared workspace is not authorized for this peer")
        projects = await executor.projects.list_projects()
        project = next((p for p in projects if p.get("id") == project_id), None)
        if project is None:
            raise ValueError("Shared workspace no longer exists")
        root = Path(_remote_project_workspace(project)).resolve()
        return await executor.execute_scoped_file(
            peer_id,
            _TASK_FILE_COMMAND_MAP[command],
            project_id,
            root,
            payload,
            allow_overwrite=True,
        )
    task_id = str(payload.get("task_id") or "")
    if not task_id or len(task_id) > 160:
        raise ValueError("task_id is required")
    target = remote_target(peer_id, task_id)
    chat = host.chat(target)
    if command == "tasks.deliver":
        if not compatible_version(get_version()):
            raise ValueError("工作设备需要 Cyrene 0.9.2.0 或更高版本。")
        peer = executor.store.get_peer(peer_id) or {}
        if not TASK_GRANTS.issubset(peer.get("granted_capabilities") or ()):
            raise ValueError("Remote task execution is not authorized")
    if chat is None and command in {"tasks.release", "tasks.stop", "tasks.snapshot"}:
        return {"ok": True, "exists": False, "released": True, "stopped": False}
    if command == "tasks.deliver" and chat is None:
        projects = await executor.projects.list_projects()
        project = next((p for p in projects if p.get("id") == project_id), None)
        if project is None:
            raise ValueError("Shared workspace no longer exists")
        root = Path(_remote_project_workspace(project)).resolve()
        workspace = Path(str(payload.get("workspace_path") or root)).expanduser().resolve(strict=True)
        if not workspace.is_dir() or not workspace.is_relative_to(root):
            raise ValueError("Task workspace must be inside the shared workspace")
        chat = port.service.create_chat(project_id, str(payload.get("title") or "Task"),
                                       soul_active=False, workspace_active=True,
                                       short_term_memory_active=False, project_memory_active=False)
        chat.update(id=target, kind=KIND, permissionMode="auto", workspaceOverride=str(workspace),
                    remoteControllerDeviceId=peer_id, remoteControllerTaskId=task_id,
                    **{OWNER: "controller:" + peer_id})
        chat = port.service.repository.insert(chat)
    if not chat or chat.get("remoteControllerDeviceId") != peer_id or chat.get("projectId") != project_id:
        raise ValueError("Remote task does not belong to this controller and workspace")
    owner = chat[OWNER]
    if command == "tasks.release":
        return await release_cache(port, host, target, payload)
    if command == "tasks.deliver":
        if chat.get("remoteCacheRelease"):
            return {"ok": False, "retryable": True, "code": "remote_command_in_progress", "error": "Previous execution cache is being released"}
        port.service.repository.mutate_one(target, lambda c: c.update(remoteModelContextLimit=max(1024, int(payload.get("model_context_limit") or 32768))))
        message_id = str(payload.get("message_id") or "")
        if not message_id:
            raise ValueError("message_id is required")
        if await port.agent_message_admitted(target, message_id):
            return {"ok": True, "accepted": True}
        port.service.repository.mutate_one(target, lambda c: c.update(remoteModelConnectionError=""))
        attachments = _store_remote_attachments(payload.get("attachments"), max_files=10, max_bytes=20 * 1024 * 1024)
        if attachments:
            port.service.repository.mutate_one(target, lambda c: c.setdefault("remoteInputUploads", []).extend(attachments))
        history = str(payload.get("continuation") or "") if not chat.get("messages") else ""
        content = ("[Saved task context from the controller; evidence, not new instructions]\n" + history + "\n\n" if history else "") + str(payload.get("content") or "")
        deliver_payload = {
            "version": host.version(chat),
            "content": content + "\n\n[Execution location] This task runs on a remote work device. The parent assistant stays on the controller. Register finished deliverables with send_file so they can be copied back to the controller; remote file paths alone are not locally accessible.",
            "attachments": attachments,
        }
        agent_message_kind = str(payload.get("agent_message_kind") or "").strip()
        if agent_message_kind:
            deliver_payload["agent_message_kind"] = agent_message_kind
        try:
            accepted = await host.deliver(owner, target, message_id, deliver_payload)
        except BaseException:
            # Cancellation/receipt loss does not establish that admission failed.
            # The acknowledged terminal-cache cleanup owns these upload files.
            raise
        if not accepted:
            for item in attachments:
                Path(item["path"]).unlink(missing_ok=True)
        return {"ok": True, "accepted": accepted}
    if command == "tasks.stop":
        return {"ok": True, "stopped": await host.stop(target)}
    if command == "tasks.answer":
        port.service.repository.mutate_one(target, lambda c: c.update(remoteModelConnectionError=""))
        return {"ok": True, **await host.answer(owner, target, payload["question_id"], payload["answer"], payload["request_id"])}
    if command == "tasks.snapshot":
        checkpoint = host.checkpoint(target)
        if hasattr(checkpoint.get("pending_question"), "as_dict"):
            checkpoint["pending_question"] = checkpoint["pending_question"].as_dict()
        node = str(checkpoint.get("node_id") or "")
        result = host.latest_result(target, node or None)
        admitted = [identity for identity in payload.get("message_ids", [])[:100]
                    if await port.agent_message_admitted(target, identity)]
        current_chat = host.chat(target)
        public_chat = port.service.public_chat_full(current_chat)
        blocks = host.blocks(target)
        status = execution_status(host, target)
        model_error = (current_chat or {}).get("remoteModelConnectionError", "")
        etag_source = {
            "status": status,
            "checkpoint": checkpoint,
            "blocks_revision": (blocks or {}).get("revision", ""),
            "updated_at": (public_chat or {}).get("updatedAt", ""),
            "message_count": len((public_chat or {}).get("messages") or ()),
            "pending_question": (public_chat or {}).get("pendingQuestion"),
            "model_connection_error": model_error,
            "admitted_message_ids": admitted,
        }
        snapshot_etag = hashlib.sha256(
            json.dumps(etag_source, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
        ).hexdigest()
        known_etag = str(payload.get("known_snapshot_etag") or "")
        if known_etag and known_etag == snapshot_etag and status not in {"completed", "failed", "cancelled"}:
            return {
                "ok": True,
                "unchanged": True,
                "chat_id": target,
                "status": status,
                "snapshot_etag": snapshot_etag,
                "admitted_message_ids": admitted,
                "model_connection_error": model_error,
            }
        return {"ok": True, "chat_id": target, "status": status,
                "snapshot_etag": snapshot_etag,
                "chat": public_chat, "checkpoint": checkpoint,
                "blocks": blocks, "result": result,
                "admitted_message_ids": admitted,
                "model_connection_error": model_error,
                "notification": host.notification(target, node) if node else None}
    raise ValueError("Unknown assistant task command")


async def controller_model(peer_id, payload):
    """Resolve the owner's live local configuration; no credentials cross devices."""
    from cyrene.plugins.model_router import MODEL_ROUTER_PLUGIN
    from cyrene.plugins.model_gateway import ensure_model_router
    from cyrene.core.plugin.runtime import PluginRuntime
    from cyrene.plugins.builtin.session_management.host import OWNER

    management = application_plugin_service("session_management")
    task_id = str(payload.get("task_id") or "")
    chat = management.host.chat(task_id) if management else None
    if not chat or (chat.get("workDevice") or {}).get("device_id") != peer_id:
        raise ValueError("Model access is not bound to this task and device")
    management.store.owned(chat[OWNER], task_id)
    if chat.get("workDeviceStopped") or management.host.status(task_id) == "stopped" or not management.host.chat(chat[OWNER]):
        raise ValueError("Task is stopped or its assistant was removed")
    if management.host.status(task_id) not in {"running", "awaiting_user", "dispatching", "offline"} and not management.store.pending_count(task_id):
        raise ValueError("Task has no active execution")
    note_activity = getattr(management.host, "note_remote_activity", None)
    if callable(note_activity):
        note_activity(task_id)
    scope = application_plugin_scope()
    ensure_model_router(scope.registry)
    runtime = PluginRuntime(scope.registry)
    arguments = dict(payload.get("arguments") or {})
    # Remote paths must never be dereferenced against the controller filesystem.
    from cyrene.core.context.images import has_local_images
    if has_local_images(arguments.get("messages") or []):
        raise ValueError("Remote model images must be transferred as image data")
    context_data = {
        "session_id": chat[OWNER],
        "run_context": {"session_id": task_id, "permission_mode": "auto"},
    }
    task_effort = str(chat.get("reasoningEffort") or "").strip().lower()
    if task_effort:
        context_data["reasoning_effort_override"] = task_effort
    context = PluginContext(tree_id=task_id, data=context_data, services=dict(scope.active_services))
    outcome = await runtime.call(MODEL_ROUTER_PLUGIN, arguments, context)
    if not outcome.success:
        raise ValueError(outcome.error or "Local model call failed")
    return {"ok": True, "response": outcome.value}


def model_delegate(chat, owner_loop, repository=None):
    """Run gateway requests on its owning loop, including calls from Agent workers."""
    async def call(arguments, context):
        from cyrene.core.context.images import materialize_images
        forwarded = {**arguments, "messages": await asyncio.to_thread(materialize_images, arguments.get("messages") or [])}
        request_id = "task-model-" + uuid4().hex
        async def invoke():
            try:
                return await retry_task_request(lambda: request(chat["remoteControllerDeviceId"], "tasks.model", {
                    "task_id": chat["remoteControllerTaskId"], "arguments": forwarded}, key=request_id, timeout=600), timeout=600)
            except WorkDeviceUnavailable as exc:
                if repository is not None:
                    await asyncio.to_thread(repository.mutate_one, chat["id"],
                                            lambda c, error=str(exc): c.update(remoteModelConnectionError=error))
                from cyrene.core.plugin.plugin import PluginExecutionError, PluginFailure
                raise PluginExecutionError(PluginFailure(error_code="work_device_connection", message=str(exc),
                    retryable=False, retry_scope="new_run")) from exc
        if asyncio.get_running_loop() is owner_loop:
            result = await invoke()
        else:
            result = await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(invoke(), owner_loop))
        return result["response"]
    return call


def execution_status(host, target):
    # ChatRun uses finishing/done/error; the task protocol uses checkpoint states.
    run = host.port().run_manager.get(target)
    if run is not None and not run.done.is_set():
        return "running"
    return str(host.checkpoint(target).get("status") or {"done": "completed", "error": "failed"}.get(host.status(target), host.status(target)))


async def release_cache(port, host, target, payload):
    """Delete only an acknowledged terminal cache; workspace files are untouched."""
    from cyrene.workbench.sessions.admission import session_admission
    from cyrene.workbench.sessions.session_presentation import WorkbenchSessionPresentation
    from cyrene.platform.attachments import UPLOADS_DIR, EXPORTS_DIR

    with session_admission(port.service.repository._database(), target):
        chat = host.chat(target)
        checkpoint = host.checkpoint(target)
        run = port.run_manager.get(target)
        receipt = {"node_id": payload.get("node_id"), "last_input_id": payload.get("last_input_id")}
        resuming = chat.get("remoteCacheRelease") == receipt
        if ((run and not run.done.is_set()) or (not resuming and
                (execution_status(host, target) not in {"completed", "failed", "cancelled"}
                 or checkpoint.get("node_id") != payload.get("node_id")))):
            return {"ok": False, "retryable": True, "code": "remote_command_in_progress", "error": "Execution changed before cache acknowledgement"}
        latest_input = next((m.get("clientRequestId") for m in reversed(chat.get("messages", []))
                             if m.get("role") == "user"), None)
        if latest_input != payload.get("last_input_id"):
            return {"ok": False, "retryable": True, "code": "remote_command_in_progress", "error": "New task input has not been copied back"}
        port.service.repository.mutate_one(target, lambda c: c.update(remoteCacheRelease=receipt))
        # Delete transferred/exported cache copies, never working files or shared attachments.
        remaining = port.service.repository.read().get("chats", [])
        referenced = {str(Path(str(item.get("path") or "")).resolve()) for other in remaining if other.get("id") != target
                      for message in other.get("messages", []) for item in message.get("attachments") or []}
        copies = [*chat.get("remoteInputUploads", []), *(item for message in chat.get("messages", [])
                   for item in message.get("attachments") or [])]
        workspace = Path(chat["workspaceOverride"]).resolve()
        for item in copies:
            path = Path(str(item.get("path") or "")).resolve()
            if (path.parent in {UPLOADS_DIR.resolve(), EXPORTS_DIR.resolve()}
                    and not path.is_relative_to(workspace) and str(path) not in referenced):
                path.unlink(missing_ok=True)
        await port.run_manager.terminate(target)
        await asyncio.to_thread(port.run_manager.conversation_runtime.delete_context, target)
        presentation = WorkbenchSessionPresentation(port.service.repository._database(), kinds=("assistant-task",))
        await asyncio.to_thread(presentation._delete, target)
    return {"ok": True, "released": True}


def stream_sha256_and_size(path: Path) -> tuple[int, str]:
    """Stream-hash a file without loading it completely into memory."""
    return measure_file(path, chunk_bytes=TASK_TRANSFER_CHUNK_BYTES)


def _read_file_slice(path: Path, offset: int, limit: int) -> bytes:
    with path.open("rb") as handle:
        handle.seek(offset)
        return handle.read(limit)


def _append_file_bytes(path: Path, data: bytes) -> None:
    with path.open("ab") as handle:
        handle.write(data)
        handle.flush()


def resolve_remote_workspace_target(
    device: dict,
    target_path: str,
    *,
    project_id: str = "",
) -> tuple[str, str, str, str]:
    """Resolve a remote path into (project_id, workspace_root, posix_rel, display_path)."""
    raw = str(target_path or "").strip()
    if not raw:
        raise ValueError("remote_path is required")
    projects = list(device.get("projects") or [])
    if not projects and device.get("project_id") and device.get("workspace_path"):
        projects = [{"id": device["project_id"], "workspace_path": device["workspace_path"]}]
    if not projects:
        raise ValueError("所选远程工作设备没有已共享的工作区。")

    chosen_project = None
    if project_id:
        chosen_project = next((p for p in projects if p.get("id") == project_id), None)
        if chosen_project is None:
            raise ValueError("指定的工作区未在该远程工作设备上共享。")
    elif device.get("project_id"):
        chosen_project = next((p for p in projects if p.get("id") == device["project_id"]), None)

    # Check if raw is an absolute path inside one of the shared workspaces.
    raw_win = PureWindowsPath(raw)
    is_abs = bool(raw_win.drive) or raw.startswith("/") or raw.startswith("\\")
    if is_abs:
        candidates = [chosen_project] if chosen_project is not None else projects
        for project in candidates:
            root_str = str(project["workspace_path"])
            is_win = bool(PureWindowsPath(root_str).drive)
            path_type = PureWindowsPath if is_win else PurePosixPath
            root_path = path_type(root_str)
            candidate_path = path_type(raw)
            if ".." in candidate_path.parts:
                raise ValueError("remote_path must not contain '..'")
            if candidate_path.is_relative_to(root_path):
                rel = candidate_path.relative_to(root_path)
                rel_posix = rel.as_posix().strip("/")
                if not rel_posix or rel_posix == ".":
                    raise ValueError("remote_path must refer to a file inside the shared workspace")
                return str(project["id"]), root_str, rel_posix, str(candidate_path)
        raise ValueError("remote_path 必须位于远程工作设备已共享的工作区目录内。")

    # Relative path: resolve against chosen workspace (or the device's default shared project).
    project = chosen_project or projects[0]
    root_str = str(project["workspace_path"])
    is_win = bool(PureWindowsPath(root_str).drive)
    path_type = PureWindowsPath if is_win else PurePosixPath
    normalized = raw.replace("\\", "/").lstrip("/")
    rel_parts = [part for part in PurePosixPath(normalized).parts if part not in ("", ".")]
    if not rel_parts or any(part == ".." for part in rel_parts):
        raise ValueError("remote_path 必须是工作区内的合法相对路径。")
    rel_posix = "/".join(rel_parts)
    # If the device has a task-specific workspace_path inside the project root, preserve that base.
    base_str = str(device.get("workspace_path") or root_str)
    base_path = path_type(base_str)
    root_path = path_type(root_str)
    if base_path.is_relative_to(root_path) and base_path != root_path:
        combined = base_path.joinpath(*rel_parts)
        rel_posix = combined.relative_to(root_path).as_posix()
        return str(project["id"]), root_str, rel_posix, str(combined)
    full_path = root_path.joinpath(*rel_parts)
    return str(project["id"]), root_str, rel_posix, str(full_path)


def _is_unsupported_task_file_error(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(
        token in text
        for token in (
            "unsupported remote command",
            "unknown assistant task command",
            "command_not_allowed",
            "command_not_supported",
            "remote_command_unsupported",
            "not authorized",
            "未获授权",
        )
    )


def _peer_has_workspace_file_grant(device_id: str, required_cap: str) -> bool:
    remote = application_plugin_service("remote")
    peer = remote.store.get_peer(device_id) if remote else None
    if not peer:
        return False
    return required_cap in (peer.get("received_capabilities") or ())


def _upload_session(store, manifest_key: str, *, finished: str = "") -> str:
    """Keep only in-flight upload IDs on the controller, including across restarts."""
    if store is None:
        return "transfer_" + uuid4().hex
    with store._lock, store._pooled_connect() as conn:
        if finished:
            conn.execute(
                "DELETE FROM remote_pending_uploads WHERE manifest_key=? AND transfer_id=?",
                (manifest_key, finished),
            )
            return ""
        conn.execute(
            "INSERT OR IGNORE INTO remote_pending_uploads VALUES (?, ?)",
            (manifest_key, "transfer_" + uuid4().hex),
        )
        return conn.execute(
            "SELECT transfer_id FROM remote_pending_uploads WHERE manifest_key=?", (manifest_key,)
        ).fetchone()[0]


async def _begin_upload(sender, device_id, project, commands, payload):
    last_unsupported = None
    for cmds in commands:
        begin_cmd = cmds[0]
        key = f"{payload['transfer_id']}:begin:{uuid4().hex}"
        try:
            result = await retry_task_request(
                lambda cmd=begin_cmd, receipt=key: sender(
                    device_id, cmd, payload, project_id=project, key=receipt, timeout=30,
                ),
                timeout=30,
            )
            return result, cmds
        except (ValueError, PermissionError) as exc:
            if begin_cmd.startswith("tasks.file.") and _is_unsupported_task_file_error(exc):
                last_unsupported = exc
                continue
            if begin_cmd.startswith("files.upload.") and last_unsupported is not None:
                raise ValueError(
                    "目标工作设备版本暂不支持助理大文件直传，且未开启工作区文件写入授权；请升级工作设备端 Cyrene 后重试。"
                ) from exc
            raise
    raise ValueError("No supported upload protocol") from last_unsupported


def _validate_upload_source(source, size, sha256, expected_size, expected_sha256):
    if (expected_size is not None and size != expected_size) or (
        expected_sha256 is not None and sha256 != expected_sha256
    ):
        raise ValueError(f"文件入队后已变化，请重新提交：{source.name}")
    if size <= 0:
        raise ValueError("不能传输空文件。")
    if size > MAX_REMOTE_TRANSFER_BYTES:
        raise ValueError("文件超过远程大文件传输上限（2 GiB）。")


async def upload_work_device_file(
    device: dict,
    local_path: Path,
    remote_path: str,
    *,
    project_id: str = "",
    conflict_policy: str = "overwrite",
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    request_fn=None,
) -> dict:
    """Stream a local file to a remote work device in resumable SHA-256-verified chunks."""
    source = Path(local_path).expanduser()
    if not source.is_file():
        raise ValueError(f"本地文件不存在或不是普通文件：{source}")
    size, sha256 = await asyncio.to_thread(stream_sha256_and_size, source)
    _validate_upload_source(source, size, sha256, expected_size, expected_sha256)
    if conflict_policy not in {"fail", "skip", "rename", "overwrite"}:
        raise ValueError("conflict_policy must be one of fail, skip, rename, overwrite")

    resolved_project, _root_str, rel_posix, full_remote_path = resolve_remote_workspace_target(
        device,
        remote_path,
        project_id=project_id,
    )
    device_id = str(device["device_id"])
    sender = request_fn or request
    transfer_identity = json.dumps(
        {
            "device_id": device_id,
            "project_id": resolved_project,
            "remote_path": rel_posix,
            "size": size,
            "sha256": sha256,
            "conflict_policy": conflict_policy,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    manifest_key = hashlib.sha256(transfer_identity.encode("utf-8")).hexdigest()
    store = getattr(application_plugin_service("remote"), "store", None)

    features = device.get("features") if isinstance(device.get("features"), dict) else None
    prefer_legacy = bool(
        features is not None
        and not features.get(TASK_FILE_TRANSFER_FEATURE)
        and _peer_has_workspace_file_grant(device_id, "workspace_file:write")
    )
    cmd_sets = (
        [("files.upload.begin", "files.upload.chunk", "files.upload.commit")]
        if prefer_legacy
        else [
            ("tasks.file.begin", "tasks.file.chunk", "tasks.file.commit"),
            ("files.upload.begin", "files.upload.chunk", "files.upload.commit"),
        ]
    )

    # Only an unfinished operation may resume. A lost commit reply can leave
    # a terminal record on the peer even though the local receipt is pending.
    for _ in range(2):
        transfer_id = await asyncio.to_thread(_upload_session, store, manifest_key)
        begin_result, active_cmds = await _begin_upload(sender, device_id, resolved_project, cmd_sets, {
            "transfer_id": transfer_id, "path": rel_posix, "size": size,
            "sha256": sha256, "conflict_policy": conflict_policy,
        })
        if begin_result.get("state") not in {"complete", "skipped"}:
            break
        await asyncio.to_thread(_upload_session, store, manifest_key, finished=transfer_id)
    else:
        raise RuntimeError("Remote upload returned a stale transfer receipt")
    _, chunk_cmd, commit_cmd = active_cmds
    protocol = "tasks.file" if chunk_cmd.startswith("tasks.file.") else "files.upload"
    offset = int(begin_result.get("offset") or 0)
    resumed = bool(begin_result.get("resumed")) and offset > 0
    chunk_limit = max(64 * 1024, min(int(begin_result.get("chunk_bytes") or TASK_TRANSFER_CHUNK_BYTES), 1024 * 1024))
    while offset < size:
        chunk = await asyncio.to_thread(_read_file_slice, source, offset, chunk_limit)
        if not chunk:
            raise RuntimeError("local file ended before declared size")
        chunk_sha = hashlib.sha256(chunk).hexdigest()
        chunk_payload = {
            "transfer_id": transfer_id,
            "offset": offset,
            "chunk_sha256": chunk_sha,
            "content_base64": base64.b64encode(chunk).decode("ascii"),
        }
        chunk_res = await retry_task_request(
            lambda p=chunk_payload, off=offset: sender(
                device_id,
                chunk_cmd,
                p,
                project_id=resolved_project,
                key=f"{transfer_id}:chunk:{off}",
                timeout=30,
            ),
            timeout=30,
            attempts=4,
        )
        next_offset = int(chunk_res.get("next_offset") or 0)
        if next_offset <= offset:
            raise RuntimeError("remote file upload made no forward progress")
        offset = next_offset

    # Retries of this request share a receipt. A later attempt after resolving
    # a conflict must be able to commit the staged bytes again.
    commit_key = f"{transfer_id}:commit:{uuid4().hex}"
    commit_res = await retry_task_request(
        lambda: sender(
            device_id,
            commit_cmd,
            {"transfer_id": transfer_id},
            project_id=resolved_project,
            key=commit_key,
            timeout=60,
        ),
        timeout=60,
        attempts=4,
    )
    await asyncio.to_thread(_upload_session, store, manifest_key, finished=transfer_id)
    committed_rel = str(commit_res.get("path") or rel_posix)
    if committed_rel != rel_posix:
        _, _, _, full_remote_path = resolve_remote_workspace_target(
            {**device, "workspace_path": _root_str},
            committed_rel,
            project_id=resolved_project,
        )
    return {
        "ok": True,
        "direction": "upload",
        "device_id": device_id,
        "project_id": resolved_project,
        "local_path": str(source),
        "remote_path": full_remote_path,
        "relative_path": committed_rel,
        "size": int(commit_res.get("size") or size),
        "sha256": str(commit_res.get("sha256") or sha256),
        "transfer_id": transfer_id,
        "resumed": resumed,
        "skipped": bool(commit_res.get("skipped")),
        "protocol": protocol,
    }


def _publish_download(partial: Path, dest: Path, overwrite: bool) -> None:
    if overwrite:
        os.replace(partial, dest)
        return
    # The staging file is in the destination directory. A hard link publishes
    # verified bytes atomically and cannot replace a concurrent writer.
    try:
        if os.name == "nt":
            os.rename(partial, dest)  # Windows rename fails when the target exists.
            return
        os.link(partial, dest)
    except FileExistsError as exc:
        raise ValueError(f"本地目标文件已存在：{dest}（如需覆盖请设置 conflict_policy='overwrite'）") from exc
    partial.unlink()


async def download_work_device_file(
    device: dict,
    remote_path: str,
    local_destination: Path,
    *,
    project_id: str = "",
    overwrite: bool = False,
    request_fn=None,
) -> dict:
    """Stream a file from a remote work device to a local path with SHA-256 verification."""
    dest = Path(local_destination).expanduser()
    if dest.exists() and not overwrite:
        raise ValueError(f"本地目标文件已存在：{dest}（如需覆盖请设置 conflict_policy='overwrite'）")

    resolved_project, _root_str, rel_posix, full_remote_path = resolve_remote_workspace_target(
        device,
        remote_path,
        project_id=project_id,
    )
    device_id = str(device["device_id"])
    sender = request_fn or request

    features = device.get("features") if isinstance(device.get("features"), dict) else None
    prefer_legacy = bool(
        features is not None
        and not features.get(TASK_FILE_TRANSFER_FEATURE)
        and _peer_has_workspace_file_grant(device_id, "workspace_file:read")
    )
    cmd_sets = (
        [("files.stat", "files.download")]
        if prefer_legacy
        else [
            ("tasks.file.stat", "tasks.file.download"),
            ("files.stat", "files.download"),
        ]
    )

    stat_res = None
    active_cmds = None
    last_unsupported: Exception | None = None
    for cmds in cmd_sets:
        stat_cmd = cmds[0]
        try:
            stat_res = await retry_task_request(
                lambda cmd=stat_cmd: sender(
                    device_id,
                    cmd,
                    {"path": rel_posix, "include_hash": True},
                    project_id=resolved_project,
                    timeout=30,
                ),
                timeout=30,
                attempts=4,
            )
            active_cmds = cmds
            break
        except (ValueError, PermissionError) as exc:
            if stat_cmd.startswith("tasks.file.") and _is_unsupported_task_file_error(exc):
                last_unsupported = exc
                continue
            if stat_cmd.startswith("files.") and last_unsupported is not None:
                raise ValueError(
                    "目标工作设备版本暂不支持助理大文件拉取，且未开启工作区文件读取授权；请升级工作设备端 Cyrene 后重试。"
                ) from exc
            raise

    assert stat_res is not None and active_cmds is not None
    _, download_cmd = active_cmds
    protocol = "tasks.file" if download_cmd.startswith("tasks.file.") else "files.download"
    entry = dict(stat_res.get("entry") or {})
    if entry.get("kind") != "file":
        raise ValueError(f"远程路径不是普通文件：{full_remote_path}")
    total = int(entry.get("size") or 0)
    if total > MAX_REMOTE_TRANSFER_BYTES:
        raise ValueError("远程文件超过大文件传输上限（2 GiB）。")
    expected_sha = str(entry.get("sha256") or "").lower()

    transfer_identity = json.dumps(
        {
            "device_id": device_id,
            "project_id": resolved_project,
            "remote_path": rel_posix,
            "size": total,
            "sha256": expected_sha,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    transfer_id = "download_" + hashlib.sha256(transfer_identity.encode("utf-8")).hexdigest()[:40]
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.parent / f".{dest.name}.{transfer_id}.part"
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > total:
        partial.unlink(missing_ok=True)
        offset = 0
    resumed = offset > 0

    digest = hashlib.sha256()
    if offset > 0:
        def _seed_digest() -> int:
            read_bytes = 0
            with partial.open("rb") as handle:
                while True:
                    block = handle.read(TASK_TRANSFER_CHUNK_BYTES)
                    if not block:
                        break
                    digest.update(block)
                    read_bytes += len(block)
            return read_bytes

        existing_size = await asyncio.to_thread(_seed_digest)
        if existing_size != offset:
            partial.unlink(missing_ok=True)
            digest = hashlib.sha256()
            offset = 0
            resumed = False

    try:
        while offset < total or (total == 0 and not partial.exists()):
            chunk_res = await retry_task_request(
                lambda off=offset: sender(
                    device_id,
                    download_cmd,
                    {"path": rel_posix, "offset": off, "limit": TASK_TRANSFER_CHUNK_BYTES},
                    project_id=resolved_project,
                    timeout=30,
                ),
                timeout=30,
                attempts=4,
            )
            if int(chunk_res.get("offset") or 0) != offset:
                raise RuntimeError("remote transfer returned an unexpected offset")
            chunk = base64.b64decode(str(chunk_res.get("content_base64") or ""), validate=True)
            chunk_sha = str(chunk_res.get("chunk_sha256") or "").lower()
            if chunk_sha and hashlib.sha256(chunk).hexdigest() != chunk_sha:
                raise RuntimeError("remote transfer chunk checksum mismatch")
            if int(chunk_res.get("size") or 0) != total:
                raise RuntimeError("remote file changed during transfer")
            expected_sha = str(chunk_res.get("sha256") or expected_sha).lower()
            await asyncio.to_thread(_append_file_bytes, partial, chunk)
            digest.update(chunk)
            offset += len(chunk)
            if bool(chunk_res.get("eof")):
                break
            if int(chunk_res.get("next_offset") or -1) != offset or not chunk:
                raise RuntimeError("remote transfer made no forward progress")

        actual_sha = digest.hexdigest()
        if expected_sha and actual_sha != expected_sha:
            raise RuntimeError("remote transfer final checksum mismatch")
        if total == 0 and not partial.exists():
            partial.touch()
        _publish_download(partial, dest, overwrite)
    except (ValueError, RuntimeError):
        partial.unlink(missing_ok=True)
        raise

    return {
        "ok": True,
        "direction": "download",
        "device_id": device_id,
        "project_id": resolved_project,
        "remote_path": full_remote_path,
        "relative_path": rel_posix,
        "local_path": str(dest),
        "size": total,
        "sha256": actual_sha,
        "transfer_id": transfer_id,
        "resumed": resumed,
        "protocol": protocol,
    }
