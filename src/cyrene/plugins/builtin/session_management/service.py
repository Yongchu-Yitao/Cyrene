"""Assistant-owned sessions, serialized control and durable attachment delivery."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from weakref import WeakValueDictionary

from cyrene.core.plugin import PluginInputValidationError
from cyrene.platform.database_notifications import database_changes, wait_for_database_change
from datetime import datetime, timezone
import hashlib
import json
import logging
import time
from pathlib import Path

from .host import KIND, OWNER
from .store import Store
from . import followup
from .organization import organize_task
from .inspection import content_page, inspection_view

logger = logging.getLogger(__name__)
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_LOAD_CHARS = 60000


def _select_task_blocks(blocks, ids):
    # Only task evidence is exposed, never executor system prompts.
    task_blocks = [block for block in blocks if block.get("kind") == "task"]
    if not ids:
        return task_blocks
    by_id = {block["block_id"]: block for block in task_blocks}
    for block_id in ids:
        if block_id not in by_id:
            raise PluginInputValidationError(
                f"Unknown context block ID {block_id!r}; refresh the block directory.",
                path="arguments.block_ids", reason=f"上下文块 {block_id!r} 不存在，请刷新块目录",
            )
    return [by_id[block_id] for block_id in dict.fromkeys(ids)]


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def work_device(chat):
    device = (chat or {}).get("workDevice") or {}
    if not device.get("device_id") or device["device_id"] == "local":
        return {"device_id": "local", "display_name": "当前设备（本机）"}
    return dict(device)


class SessionManagementService:
    def __init__(self, directory, host):
        self.store = Store(Path(directory) / "sessions.sqlite3")
        self.host = host
        self.host.task_store = self.store
        self.loop = None
        self.lock = None
        self._target_locks = WeakValueDictionary()
        self.notification_lock = None
        self.worker = None
        self._notification_failures = {}
        self._task_event_observers = []
        self._task_lifecycle_observers = []

    def add_task_event_observer(self, observer):
        if observer not in self._task_event_observers:
            self._task_event_observers.append(observer)

    def remove_task_event_observer(self, observer):
        if observer in self._task_event_observers:
            self._task_event_observers.remove(observer)

    def add_task_lifecycle_observer(self, observer):
        if observer not in self._task_lifecycle_observers:
            self._task_lifecycle_observers.append(observer)

    def remove_task_lifecycle_observer(self, observer):
        if observer in self._task_lifecycle_observers:
            self._task_lifecycle_observers.remove(observer)

    async def _emit_lifecycle_event(self, event_name, owner, target, details):
        for observer in list(self._task_lifecycle_observers):
            try:
                maybe = observer(event_name, owner, target, dict(details))
                if asyncio.iscoroutine(maybe):
                    await maybe
            except Exception:
                logger.exception("Task lifecycle observer failed for %s (%s)", target, event_name)

    _NOTIFICATION_RETRY_BACKOFF_SECONDS = (2.0, 5.0, 15.0, 30.0)

    def target_lock(self, target):
        # Only accessed on the owner loop. Keep a lock alive while it has
        # holders or waiters, without retaining every historical conversation.
        return self._target_locks.setdefault(target, asyncio.Lock())

    def _host_is_shutting_down(self):
        try:
            port_fn = getattr(self.host, "port", None)
            port = port_fn() if callable(port_fn) else None
            run_manager = getattr(port, "run_manager", None) if port is not None else None
            runtime = getattr(run_manager, "conversation_runtime", None) if run_manager is not None else None
            return bool(
                runtime is not None
                and (
                    getattr(runtime, "is_shutting_down", False)
                    or getattr(runtime, "_stopping", False)
                    or getattr(runtime, "_shutting_down", False)
                )
            )
        except Exception:
            return False

    def initialize_assistant(self):
        """Create the one application-wide assistant if it does not exist."""
        from cyrene.workbench.projects.assistant import ASSISTANT_ID, ASSISTANT_SCOPE_ID

        chat = self.host.chat(ASSISTANT_ID)
        if chat:
            return chat
        port = self.host.port()
        chat = port.service.create_chat(
            ASSISTANT_SCOPE_ID, "Cyrene", soul_active=True,
            workspace_active=True, project_memory_active=False,
        )
        chat.update(id=ASSISTANT_ID, kind="personal-assistant")
        return port.service.repository.insert(chat)

    async def reset_assistant(self):
        from cyrene.workbench.projects.assistant import ASSISTANT_ID

        async def perform():
            async with self.lock, AsyncExitStack() as locks:
                # Creation and device selection are excluded by self.lock.
                # Drain any admissions/commands before removing their receipts.
                for record in self.store.sessions(ASSISTANT_ID):
                    await locks.enter_async_context(self.target_lock(record["id"]))
                await asyncio.to_thread(self.initialize_assistant)
                return await asyncio.to_thread(self.host.reset_assistant, ASSISTANT_ID, self.store)

        return await self._on_owner(perform)

    async def start(self):
        self.loop = asyncio.get_running_loop()
        self.lock = asyncio.Lock()
        self.notification_lock = asyncio.Lock()
        self.worker = asyncio.create_task(self._worker(), name="session-management-delivery")

    async def stop(self):
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
            self.worker = None
        self.loop = None

    async def _on_owner(self, operation):
        if self.loop is None or self.loop.is_closed():
            raise RuntimeError("Task execution is not running")
        if asyncio.get_running_loop() is self.loop:
            return await operation()
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(operation(), self.loop))

    def _owned(self, owner, target):
        record = self.store.owned(owner, target)
        chat = self.host.chat_metadata(target)
        if not chat or chat.get("kind") != KIND or chat.get(OWNER) != owner:
            raise ValueError("Task was deleted or its ownership changed")
        if not self.host.chat_metadata(owner):
            raise ValueError("Task owner no longer exists")
        return record, chat

    def _files(self, paths, workspace):
        if len(paths) > 10:
            raise ValueError("At most ten files can be attached")
        result = []
        total = 0
        for raw in paths:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = Path(workspace) / path
            if not path.is_file():
                raise ValueError(f"Attachment is not a file: {path}")
            # Bound the actual read too; a file may grow between stat and read.
            with path.open("rb") as stream:
                content = stream.read(MAX_FILE_BYTES + 1)
            total += len(content)
            if not content or total > MAX_FILE_BYTES:
                raise ValueError("Attachments must be nonempty and total at most 20 MiB")
            result.append(self.host.attachment(content, path.name))
        return result

    def _prepare_files(self, paths, workspace, *, allow_large_remote=False):
        if not allow_large_remote:
            return self._files(paths, workspace), []
        if len(paths) > 10:
            raise ValueError("At most ten files can be attached")
        from cyrene.plugins.remote_tasks import (
            MAX_REMOTE_TRANSFER_BYTES,
            stream_sha256_and_size,
        )

        attachments = []
        remote_transfers = []
        inline_total = 0
        transfer_total = 0
        for raw in paths:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = Path(workspace) / path
            if not path.is_file():
                raise ValueError(f"Attachment is not a file: {path}")
            size = path.stat().st_size
            if size <= 0:
                raise ValueError("Attachments must be nonempty")
            if size <= MAX_FILE_BYTES and inline_total + size <= MAX_FILE_BYTES:
                with path.open("rb") as stream:
                    content = stream.read(MAX_FILE_BYTES + 1)
                if not content:
                    raise ValueError("Attachments must be nonempty")
                if len(content) <= MAX_FILE_BYTES and inline_total + len(content) <= MAX_FILE_BYTES:
                    inline_total += len(content)
                    attachments.append(self.host.attachment(content, path.name))
                    continue
            actual_size, sha256 = stream_sha256_and_size(path)
            if actual_size <= 0:
                raise ValueError("Attachments must be nonempty")
            transfer_total += actual_size
            if transfer_total > MAX_REMOTE_TRANSFER_BYTES:
                raise ValueError("Remote file transfers must total at most 2 GiB")
            remote_transfers.append(
                {
                    "local_path": str(path.resolve()),
                    "name": path.name,
                    "size": actual_size,
                    "sha256": sha256,
                }
            )
        return attachments, remote_transfers

    def export_path(self, owner, path):
        """Allow the assistant to deliver files from its own task workspaces."""
        resolved = Path(path).expanduser().resolve()
        for record in self.store.sessions(owner):
            try:
                _, chat = self._owned(owner, record["id"])
            except ValueError:
                continue
            if chat.get("workDevice"):
                continue  # A remote path grants no access to this machine.
            workspace = chat.get("workspaceOverride")
            if workspace and resolved.is_relative_to(Path(workspace).expanduser().resolve()):
                return resolved
        return None

    async def command(self, owner, operation, args, effect, workspace, *, origin_context_id=""):
        async def perform():
            key = f"{owner}:{operation}:{effect}"
            async with AsyncExitStack() as locks:
                if operation == "session_create":
                    await locks.enter_async_context(self.lock)
                    target = "managed_" + digest(key)[:24]
                else:
                    target = args["session_id"]
                    await locks.enter_async_context(self.target_lock(target))
                fingerprint = digest(args)
                replay = self.store.replay(key, fingerprint)
                if replay is not None:
                    return replay
                self.store.reserve(key, fingerprint)
                if operation == "session_create":
                    await locks.enter_async_context(self.target_lock(target))
                    owner_chat = self.host.chat_metadata(owner) or {}
                    task_workspace = str(args.get("workspace_path") or owner_chat.get("workspaceOverride") or workspace or "").strip()
                    if not owner_chat.get("workDevice"):
                        from cyrene.workbench.chat.chat_application import normalize_workspace_override
                        task_workspace = normalize_workspace_override(task_workspace)
                    if not task_workspace:
                        raise ValueError("workspace_path is required")
                    create_kwargs = {}
                    for opt_key in (
                        "permission_mode",
                        "reasoning_effort",
                        "boost_group_id",
                        "boost_task_key",
                        "executor_id",
                        "agent_binding",
                        "acp_config_values",
                        "permission_policy",
                    ):
                        if args.get(opt_key):
                            create_kwargs[opt_key] = args[opt_key]
                    await asyncio.to_thread(self.host.create, owner, target, args["title"], task_workspace, **create_kwargs)
                    self.store.register(target, owner, origin_context_id=origin_context_id)
                    result = {"session_id": target, "status": "idle",
                              "work_device": (self.host.chat_metadata(target) or {}).get("workDevice") or {"device_id": "local"}}
                    if args.get("message") or args.get("files"):
                        message = await self._enqueue(owner, target, args, key, workspace)
                        result.update(message)
                else:
                    self._owned(owner, target)
                    try:
                        result = await self._command_existing(owner, target, operation, args, key, workspace)
                    except (ConnectionError, TimeoutError) as exc:
                        self.work_device_unavailable(owner, target, str(exc))
                        raise
                self.store.save(key, fingerprint, result)
                from cyrene.workbench.chat.chat_events import publish_chat_changed
                chat = self.host.chat_metadata(target) or self.host.chat_metadata(owner) or {}
                await self._emit_lifecycle_event(
                    operation,
                    owner,
                    target,
                    {
                        "title": str(args.get("title") or chat.get("title") or ""),
                        "origin_context_id": str(origin_context_id or self.store.origin_context_id(target) or ""),
                        "result": dict(result) if isinstance(result, dict) else {},
                    },
                )
                await publish_chat_changed(target, chat.get("projectId", ""), "assistant_task_updated")
                return result

        return await self._on_owner(perform)

    async def _command_existing(self, owner, target, operation, args, key, workspace):
        if operation in {"session_send_message", "session_answer_question"}:
            selected = work_device(self.host.chat_metadata(owner))
            original = work_device(self.host.chat_metadata(target))
            if selected["device_id"] != original["device_id"]:
                return {
                    "session_id": target,
                    "status": "blocked",
                    "reason": "work_device_mismatch",
                    "selected_work_device": selected,
                    "task_work_device": original,
                    "update_queued": False,
                    "recovery_action": "start_new_task_on_selected_device",
                    "message": (
                        f"当前选定的任务执行设备是「{selected.get('display_name') or selected['device_id']}」，"
                        f"但这个旧子任务绑定在「{original.get('display_name') or original['device_id']}」。"
                        "本次操作未执行、未入队。请使用 task_start 在当前选定设备上重新创建子任务，"
                        "不要继续复用旧任务，也不要要求用户重新选择设备。"
                        "可以读取旧任务的历史和结果作为背景，但必须使用当前设备上的工作区路径。"
                        "旧任务及其已有队列未被停止或迁移；若仍在运行或状态未知，先核实以避免重复执行。"
                    ),
                }
        if operation == "session_organize":
            result = organize_task(self.store, self.host, owner, target, args)
        elif operation == "session_send_message":
            result = await self._enqueue(owner, target, args, key, workspace)
            # Boost invokes commands while reserving scheduler slots. Leave
            # admission to the delivery worker instead of awaiting a worker
            # that may be calling back into its commander.
            if args.get("agent_message_kind") != "boost_worker_message" and self.host.status(target) == "running":
                # Admit updates to ready running tasks during this tool call.
                # Durable ordering/retries still cover blocked targets and crashes.
                for row in self.store.pending(target=target):
                    if row["id"] == result["message_id"]:
                        await self._deliver_message(row)
                result["status"] = self.store.message(result["message_id"])["status"]
        elif operation == "session_answer_question":
            result = await self.host.answer(owner, target, args["question_id"], args["answer"], "managed_answer_" + digest(key)[:24])
        elif operation == "session_stop":
            self.store.pause(target, discard_pending=bool(args.get("discard_pending")))
            stopped = await self.host.stop(target)
            result = {
                "session_id": target,
                "status": "stopped",
                "cancelled_running_execution": bool(stopped),
                "queued_messages_paused": self.store.pending_count(target),
            }
            if hasattr(self.host, "remote") and self.host.remote(target):
                snap = self.host.cached(target) if hasattr(self.host, "cached") else {}
                result["remote_stop_confirmed"] = bool(snap.get("remote_stop_confirmed", True))
                result["remote_stop_pending"] = bool(snap.get("remote_stop_pending", False))
                if result["remote_stop_pending"]:
                    result["note"] = (
                        "远程工作设备当前离线，本地已停止跟踪并禁止该任务继续请求模型；"
                        "待设备重新上线后将自动补发停止指令，远端进程的当前状态暂无法确认。"
                    )
        else:
            raise ValueError("Unknown session operation")
        return result

    async def _enqueue(self, owner, target, args, key, workspace):
        message_id = "managed_msg_" + digest(key)[:24]
        # A crash after acceptance must reuse the original file snapshots.
        existing = self.store.message(message_id)
        if existing is None:
            _, chat = self._owned(owner, target)
            text = str(args.get("message") or "").strip()
            if len(text) > 60000 or (not text and not args.get("files")):
                raise ValueError("Provide a message (at most 60000 characters) or files")
            is_remote = bool(chat.get("workDevice"))
            attachments, remote_transfers = await asyncio.to_thread(
                self._prepare_files,
                args.get("files", []),
                workspace,
                allow_large_remote=is_remote,
            )
            checkpoint = await asyncio.to_thread(self.host.checkpoint, target)
            payload = {
                "content": text,
                "attachments": attachments,
                "version": self.host.version(chat),
            }
            if remote_transfers:
                payload["remote_transfers"] = remote_transfers
            agent_message_kind = str(args.get("agent_message_kind") or "").strip()
            if agent_message_kind:
                payload["agent_message_kind"] = agent_message_kind
            self.store.enqueue(
                owner,
                target,
                message_id,
                payload,
                retry_at=checkpoint.get("retry_at", 0),
            )
        row = self.store.message(message_id)
        result = {"session_id": target, "message_id": message_id, "status": row["status"]}
        if row["status"] == "queued" and row["next_attempt"] > time.time():
            result["retry_at"] = row["next_attempt"]
        return result

    def _list(self, owner, *, sidebar=False):
        # Only the sidebar needs the public previews. Reuse the same records
        # for ownership, status and projection inside this worker.
        read_chat = self.host.chat if sidebar else self.host.chat_metadata
        owner_chat = read_chat(owner)
        if sidebar and owner_chat is None:
            owner_chat = self.initialize_assistant()
        selected = work_device(owner_chat)
        result = []
        records = self.store.sessions(owner) if owner_chat else []
        owned = {}
        for record in records:
            chat = read_chat(record["id"])
            if chat and chat.get("kind") == KIND and chat.get(OWNER) == owner:
                owned[record["id"]] = chat
        states = self.host.task_states(owned)
        for record in records:
            chat = owned.get(record["id"])
            if chat is None:
                continue
            checkpoint, status = states[record["id"]]
            if chat.get("workDevice"):
                if chat.get("workDeviceStopped"):
                    status = "stopped"
                elif chat.get("workDeviceError") and status not in {"completed", "failed", "cancelled", "stopped"}:
                    status = "unknown"
            elif record["paused"]:
                status = "stopped"
            result.append(
                {
                    **{key: checkpoint[key] for key in
                       ("run_id", "node_id", "cancel_reason", "interruption_kind", "recovery_action", "failure_kind", "retry_at") if key in checkpoint},
                    "session_id": record["id"],
                    **({"context_id": record["origin_context_id"]} if record.get("origin_context_id") else {}),
                    "presentation": self.store.presentation(record["id"]),
                    "title": chat.get("title", ""),
                    "workspace_path": chat.get("workspaceOverride", ""),
                    "work_device": work_device(chat),
                    "device_matches_selection": work_device(chat)["device_id"] == selected["device_id"],
                    "device_error": chat.get("workDeviceError", ""),
                    **(
                        {"remote_stop_pending": True}
                        if chat.get("workDevice")
                        and hasattr(self.host, "cached")
                        and self.host.cached(record["id"]).get("remote_stop_pending")
                        else {}
                    ),
                    "status": status,
                    "pending_messages": self.store.pending_count(record["id"]),
                    "delivery_error": self.store.delivery_error(record["id"]),
                    "pending_question": chat.get("pendingQuestion"),
                    "created_at": chat.get("createdAt", ""),
                    "updated_at": chat.get("updatedAt", ""),
                }
            )
        listing = {"sessions": result, "selected_work_device": selected}
        if sidebar:
            project = self.host.port().service.public_chat_light
            listing["chats"] = [project(chat) for chat in (owner_chat, *owned.values())]
        return listing

    async def list(self, owner, *, sidebar=False):
        async def perform():
            async with self.lock:
                return await asyncio.to_thread(self._list, owner, sidebar=sidebar)

        return await self._on_owner(perform)

    async def remote_devices_status(self, owner):
        async def perform():
            from cyrene.core.plugin import application_plugin_service
            from cyrene.plugins.remote_tasks import check_task_device

            owner_chat = await asyncio.to_thread(self.host.chat_metadata, owner)
            selected = work_device(owner_chat)
            selected_id = str(selected.get("device_id") or "local")
            remote = application_plugin_service("remote")
            if remote is None:
                return {
                    "remote_enabled": False,
                    "selected_work_device": selected,
                    "devices": [],
                }
            settings = await remote.projection.settings()
            enabled = bool(settings.get("enabled"))
            peers = [
                peer
                for peer in (settings.get("peers") or [])
                if isinstance(peer, dict) and not str(peer.get("revoked_at") or "")
            ]
            if not peers:
                return {
                    "remote_enabled": enabled,
                    "local_device_name": str(settings.get("device_name") or ""),
                    "selected_work_device": selected,
                    "devices": [],
                }
            probes = (
                await asyncio.gather(*(check_task_device(str(peer["device_id"])) for peer in peers))
                if enabled
                else [
                    {
                        "device_id": str(peer["device_id"]),
                        "task_eligible": False,
                        "task_state": "offline",
                        "task_error": "本机远程访问未开启",
                    }
                    for peer in peers
                ]
            )
            devices = []
            for peer, probe in zip(peers, probes):
                device_id = str(peer.get("device_id") or "")
                devices.append(
                    {
                        "device_id": device_id,
                        "display_name": str(peer.get("display_name") or device_id),
                        "selected": device_id == selected_id,
                        "lan_address": str(peer.get("lan_address") or ""),
                        "last_seen_at": str(peer.get("last_seen_at") or ""),
                        "state": str(probe.get("task_state") or "offline"),
                        "online": probe.get("task_state") == "online",
                        "task_eligible": bool(probe.get("task_eligible")),
                        "error": str(probe.get("task_error") or ""),
                        "version": str(probe.get("version") or ""),
                        "projects": list(probe.get("projects") or []),
                        "shared_project_count": len(
                            probe.get("projects")
                            or peer.get("received_project_scopes")
                            or []
                        ),
                        "file_transfer_capable": bool(probe.get("file_transfer_capable")),
                    }
                )
            return {
                "remote_enabled": enabled,
                "local_device_name": str(settings.get("device_name") or ""),
                "selected_work_device": selected,
                "devices": devices,
            }

        if self.loop is not None and not self.loop.is_closed():
            return await self._on_owner(perform)
        return await perform()

    async def transfer_work_device_file(self, owner, args, workspace):
        async def perform():
            from cyrene.plugins.remote_tasks import (
                download_work_device_file,
                upload_work_device_file,
            )

            owner_chat = await asyncio.to_thread(self.host.chat_metadata, owner)
            if not owner_chat:
                raise ValueError("Task owner no longer exists")
            selected = work_device(owner_chat)
            device = owner_chat.get("workDevice")
            if not isinstance(device, dict) or not device.get("device_id") or device.get("device_id") == "local":
                raise ValueError(
                    "当前选定的工作设备是本机，无法执行远程文件传输；请先在助理顶部切换工作设备到目标远程设备。"
                )
            requested_device = str(args.get("device_id") or "").strip()
            if requested_device and requested_device != str(device["device_id"]):
                return {
                    "status": "blocked",
                    "reason": "work_device_mismatch",
                    "selected_work_device": selected,
                    "requested_device_id": requested_device,
                    "message": (
                        f"当前选定的工作设备是「{selected.get('display_name') or selected['device_id']}」，"
                        f"与请求的设备 {requested_device} 不一致；请先切换工作设备或省略 device_id 使用当前选定设备。"
                    ),
                }
            direction = str(args.get("direction") or "").strip().lower()
            if direction not in {"upload", "download"}:
                raise ValueError("direction must be 'upload' or 'download'")
            raw_local = str(args.get("local_path") or "").strip()
            raw_remote = str(args.get("remote_path") or "").strip()
            if not raw_local or not raw_remote:
                raise ValueError("local_path and remote_path are required")
            local_path = Path(raw_local).expanduser()
            if not local_path.is_absolute():
                base_dir = Path(str(workspace or owner_chat.get("workspaceOverride") or "")).expanduser()
                if not str(base_dir):
                    raise ValueError("local_path must be absolute when no local workspace is active")
                local_path = base_dir / local_path
            project_id = str(args.get("project_id") or "").strip()
            conflict_policy = str(
                args.get("conflict_policy") or ("overwrite" if direction == "upload" else "fail")
            ).strip().lower()
            if direction == "upload":
                return await upload_work_device_file(
                    device,
                    local_path,
                    raw_remote,
                    project_id=project_id,
                    conflict_policy=conflict_policy,
                )
            if conflict_policy not in {"fail", "overwrite"}:
                raise ValueError("download conflict_policy must be 'fail' or 'overwrite'")
            return await download_work_device_file(
                device,
                raw_remote,
                local_path,
                project_id=project_id,
                overwrite=(conflict_policy == "overwrite"),
            )

        if self.loop is not None and not self.loop.is_closed():
            return await self._on_owner(perform)
        return await perform()

    async def _inspect_latest_result(self, target, chat, args):
        snapshot = await asyncio.to_thread(self.host.latest_result, target, args.get("node_id"))
        status = snapshot["status"]
        result = {"session_id": target, "title": chat.get("title", ""),
                  "captured_at": datetime.now(timezone.utc).isoformat(),
                  **{k: v for k, v in snapshot.items() if k != "content"},
                  "execution_status": status}
        expected = args.get("expected_revision")
        if expected is not None and expected != snapshot["revision"]:
            return {**result, "status": "stale_revision"}
        if status != "completed":
            return result
        if not snapshot.get("final_reply_node_id"):
            return {**result, "status": "no_final_reply"}
        result.update(content_page(snapshot["content"], args))
        return result

    async def blocks(self, owner, args, *, load=False):
        view = None if load else inspection_view(args)

        async def perform():
            async with self.lock:
                target = args["session_id"]
                _, chat = self._owned(owner, target)
                if view == "latest_result":
                    return await self._inspect_latest_result(target, chat, args)
                snapshot = await asyncio.to_thread(self.host.blocks, target)
                result = {"session_id": target, "title": chat.get("title", ""), "revision": snapshot["revision"], "captured_at": datetime.now(timezone.utc).isoformat()}
                expected = args.get("expected_revision")
                if not load and expected is not None and expected != snapshot["revision"]:
                    return {**result, "status": "stale_revision"}
                ids = args.get("block_ids", [])
                blocks = _select_task_blocks(snapshot["blocks"], ids)
                if load and not ids:
                    raise ValueError("Select explicit block_ids to load")
                if load:
                    if sum(len(b["content"]) for b in blocks) > MAX_LOAD_CHARS:
                        raise PluginInputValidationError(
                            f"Selected blocks exceed {MAX_LOAD_CHARS} characters; inspect smaller blocks first",
                            path="arguments.block_ids", reason=f"所选块超过 {MAX_LOAD_CHARS} 个字符，请减少块数或选择更小的块",
                        )
                    result["blocks"] = blocks
                else:
                    offset, limit = args.get("offset", 0), args.get("limit", 50)
                    page = blocks[offset : offset + limit]
                    result["blocks"] = [
                        {k: v for k, v in b.items() if k != "content"}
                        | {"content_length": len(b["content"]), "is_empty": not b["content"]}
                        | (
                            content_page(b["content"], args)
                            if view == "content"
                            else {"preview": b["content"][:200]}
                        )
                        for b in page
                    ]
                    result["next_offset"] = offset + len(page) if offset + len(page) < len(blocks) else None
                return result

        return await self._on_owner(perform)

    async def capture_notification(self, target, node_id):
        # Called by the tree's ContextChange Hook after a committed mutation.
        if not self.store.is_managed_session(target):
            return
        record = self.store.session(target)
        if record is None:
            return
        owner = record["owner"]
        try:
            _, chat = self._owned(owner, target)
        except ValueError:
            return
        event = await asyncio.to_thread(self.host.notification, target, node_id)
        if event and self.store.session(target) == record and self.host.chat_metadata(target):
            event = {**event, "session_id": target}
            # Never await Boost on the worker's teardown path. Its stop command
            # may itself be waiting for this run to finish.
            event_id = "managed_event_" + digest([target, self.host.version(chat), event.get("run_id"), event.get("node_id"), event["status"]])
            self.store.notify(
                event_id,
                owner,
                target,
                {
                    "event": event,
                    "target_version": self.host.version(chat),
                    "owner_version": self.host.version(self.host.chat_metadata(owner)),
                },
            )

    def record_external_task_event(self, target: str, event: dict) -> bool:
        """Bridge external ACP terminal/permission events into managed task notifications."""
        if not target or not isinstance(event, dict) or not self.store.is_managed_session(target):
            return False
        record = self.store.session(target)
        if record is None:
            return False
        owner = record["owner"]
        try:
            _, chat = self._owned(owner, target)
        except ValueError:
            return False
        owner_chat = self.host.chat_metadata(owner)
        if not owner_chat:
            return False
        normalized = {**event, "session_id": target}
        pq = normalized.get("pending_question") if isinstance(normalized.get("pending_question"), dict) else {}
        token = str(normalized.get("node_id") or pq.get("id") or normalized.get("run_id") or "")
        event_id = "managed_ext_" + digest([target, self.host.version(chat), token, normalized.get("status")])
        self.store.notify(
            event_id,
            owner,
            target,
            {
                "event": normalized,
                "target_version": self.host.version(chat),
                "owner_version": self.host.version(owner_chat),
            },
        )
        return True

    async def _notify_observers(self, row, payload):
        event = payload.get("event") or {}
        if event.get("phase") not in {None, "delivery"} or not event.get("session_id"):
            return False
        owner, target = row["owner"], row["target"]
        chat = self.host.chat_metadata(target)
        if not chat:
            return False
        if "target_version" in payload and self.host.version(chat) != payload["target_version"]:
            return True
        owner_chat = self.host.chat_metadata(owner)
        if (not owner_chat or self.host.version(owner_chat) != payload["owner_version"]
                or chat.get(OWNER) != owner):
            return True
        observers = list(self._task_event_observers)
        if chat.get("boostGroupId"):
            from cyrene.core.plugin import application_plugin_service

            handler = getattr(application_plugin_service("boost"), "handle_task_event", None)
            if callable(handler) and handler not in observers:
                observers.append(handler)
        handled = False
        for observer in observers:
            if await observer(owner, target, event, chat):
                handled = True
        return handled

    async def notify_tasks(self):
        # Notifications only serialize with each other; host.notify checks owner
        # versions and dispatches with the durable event ID for replay safety.
        async with self.notification_lock:
            return await self._notify_tasks()

    @staticmethod
    def _notification_clock():
        monotonic = getattr(time, "monotonic", None)
        return monotonic() if callable(monotonic) else time.time()

    async def _notify_tasks(self):
        if self._host_is_shutting_down():
            return False
        rows = self.store.notifications()
        active_ids = {row["id"] for row in rows}
        for stale_id in list(self._notification_failures):
            if stale_id not in active_ids:
                self._notification_failures.pop(stale_id, None)
        now = self._notification_clock()
        remaining = False
        for row in rows:
            if self._host_is_shutting_down():
                return False
            failure = self._notification_failures.get(row["id"])
            if failure is not None and now < failure[1]:
                remaining = True
                continue
            try:
                payload = json.loads(row["payload"])
                if (await self._notify_observers(row, payload)
                        or await self.host.notify(row["owner"], row["target"], row["id"], payload)):
                    self.store.acknowledge(row["id"])
                    self._notification_failures.pop(row["id"], None)
                else:
                    self._notification_failures.pop(row["id"], None)
                    remaining = True
            except Exception as exc:
                if getattr(exc, "retryable", None) is False or self._host_is_shutting_down():
                    logger.warning(
                        "Managed session notification deferred because runtime is shutting down: %s",
                        row["id"],
                    )
                    return False
                attempts = (failure[0] if failure is not None else 0) + 1
                delays = self._NOTIFICATION_RETRY_BACKOFF_SECONDS
                delay = delays[min(attempts - 1, len(delays) - 1)]
                self._notification_failures[row["id"]] = (attempts, self._notification_clock() + delay)
                remaining = True
                logger.exception(
                    "Managed session notification will retry after %.0fs (attempt %d)",
                    delay,
                    attempts,
                )
        return remaining

    def delivery_failed(self, row, error, *, finish_update=False):
        owner = self.host.chat_metadata(row["owner"])
        notice = ("delivery_failure_" + row["id"], row["owner"], row["target"], {
            "owner_version": self.host.version(owner),
            "event": {"status": "failed", "phase": "delivery", "session_id": row["target"],
                      "message_id": row["id"], "error": error},
        }) if owner is not None else None
        if finish_update:
            self.store.update(row["id"], "failed", error, notification=notice)
        elif notice:
            self.store.notify(*notice)

    def work_device_unavailable(self, owner_id, target, error):
        owner, chat = self.host.chat_metadata(owner_id), self.host.chat_metadata(target)
        if not owner or not chat or not chat.get("workDevice"):
            return False
        notice = self.store.remote_snapshot(target, "connection_notice")
        if chat.get("workDeviceError") != error:
            repo = self.host.port().service.repository
            mutator = getattr(repo, "mutate_metadata", None) or repo.mutate_one
            mutator(target, lambda c: c.update(workDeviceError=error))
        if notice.get("active"):
            return True
        generation = int(notice.get("generation", 0)) + 1
        self.store.notify(f"work_device_unavailable:{target}:{generation}", owner_id, target, {
            "owner_version": self.host.version(owner),
            "event": {"status": "blocked", "phase": "work_device_connection", "session_id": target,
                      "work_device": chat["workDevice"], "error": error, "connection_retries": 3,
                      "recovery_action": "ask_user", "execution_state": "unknown"},
        })
        self.store.save_remote_snapshot(target, {"active": True, "generation": generation}, "connection_notice")
        return True

    async def tick(self, *, dispatch=None, active=()):
        """Schedule ready inputs, or drain them inline without background workers."""
        if dispatch is None:
            await self.notify_tasks()
        pending_rows = self.store.pending(exclude=active)
        if dispatch is not None:
            for row in pending_rows:
                dispatch(row)
        elif pending_rows:
            await asyncio.gather(*(self._deliver_pending(row) for row in pending_rows))
            await self.notify_tasks()
        await followup.deliver_due(self)

    async def _deliver_pending(self, row):
        async with self.target_lock(row["target"]):
            # A command, receipt or reset may have superseded this selection.
            if self.store.message(row["id"]) == row:
                await self._deliver_message(row)

    async def _deliver_message(self, row):
        try:
            record, _chat = self._owned(row["owner"], row["target"])
            if record["paused"]:
                return
            # This update may already have been queued when the preceding run failed.
            checkpoint = await asyncio.to_thread(self.host.checkpoint, row["target"])
            retry_at = checkpoint.get("retry_at", 0)
            if retry_at > time.time():
                self.store.defer(row["id"], until=retry_at)
                return
            accepted = await self.host.deliver(row["owner"], row["target"], row["id"], json.loads(row["payload"]))
            if accepted:
                self.store.update(row["id"], "delivered")
            else:
                self.store.defer(row["id"])
        except Exception as exc:
            if isinstance(exc, (ConnectionError, TimeoutError)) and self.work_device_unavailable(
                row["owner"], row["target"], str(exc)
            ):
                self.store.update(row["id"], "queued", str(exc))
                self.store.pause(row["target"])
                return
            failed = (isinstance(exc, ValueError) or getattr(exc, "code", "") == "agent_input_rejected"
                      or row["attempts"] >= 11)
            if failed:
                self.delivery_failed(row, str(exc), finish_update=True)
            else:
                self.store.update(row["id"], "queued", str(exc))

    async def _worker(self):
        # Each consumer can progress independently through remote timeouts.
        async with asyncio.TaskGroup() as workers:
            workers.create_task(self._notification_worker(), name="session-management-notifications")
            workers.create_task(self._delivery_worker(), name="session-management-inputs")
            if getattr(self.host, "refresh_remote", None):
                workers.create_task(self._remote_worker(), name="session-management-remote")

    async def _remote_worker(self):
        with database_changes(self.store.path) as changed:
            while True:
                changed.clear()
                try:
                    active = await self.host.refresh_remote(self)
                except Exception:
                    logger.exception("Managed remote task refresh failed")
                    active = True
                if active:
                    # Snapshot commits also signal changed. Bound the refresh rate.
                    delay = self.host.next_refresh_delay() if hasattr(self.host, "next_refresh_delay") else 1.0
                    if delay > 1.0:
                        await wait_for_database_change(changed, timeout=delay)
                    else:
                        await asyncio.sleep(1)
                else:
                    await wait_for_database_change(changed)

    def _next_notification_wait(self, pending):
        if not pending:
            return 60
        rows = self.store.notifications()
        if not rows:
            return 60
        now = self._notification_clock()
        # Any pending row without an error backoff is a normal busy deferral -> 1s cadence.
        if any(row["id"] not in self._notification_failures for row in rows):
            return 1
        earliest = min(self._notification_failures[row["id"]][1] for row in rows)
        return min(60.0, max(1.0, earliest - now))

    async def _notification_worker(self):
        with database_changes(self.store.path) as changed:
            while True:
                changed.clear()
                pending = True
                try:
                    result = await self.notify_tasks()
                    if self._host_is_shutting_down():
                        return
                    pending = result if isinstance(result, bool) else bool(self.store.notifications())
                except Exception:
                    logger.exception("Managed session notification queue failed")
                # Retry deferred notices (e.g. an owner awaiting a user answer),
                # while commits wake newly completed work even during that wait.
                await wait_for_database_change(changed, timeout=self._next_notification_wait(pending))

    async def _delivery_worker(self):
        active = set()

        async def deliver(row):
            try:
                await self._deliver_pending(row)
            except Exception:
                logger.exception("Managed task input failed for %s", row["target"])
            finally:
                active.remove(row["target"])

        # The dispatcher stays subscribed while individual admissions are in
        # flight. Waiting for a whole batch here would block later arrivals.
        async with asyncio.TaskGroup() as deliveries:
            def dispatch(row):
                active.add(row["target"])
                deliveries.create_task(deliver(row))

            with database_changes(self.store.path) as changed:
                while True:
                    changed.clear()
                    timeout = 1
                    try:
                        await self.tick(dispatch=dispatch, active=active)
                        if not await asyncio.to_thread(self.store.has_pending):
                            timeout = followup.deadline(self.store)
                    except Exception:
                        logger.exception("Managed session queue failed")
                    await wait_for_database_change(changed, timeout=timeout)
