"""Local task ownership and records with execution pinned to a paired device."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from copy import deepcopy
from pathlib import Path, PurePosixPath, PureWindowsPath
from time import monotonic
from uuid import uuid4

from .host import WorkbenchHost, KIND, OWNER


def task_request():
    from cyrene.core.plugin import application_plugin_service
    service = application_plugin_service("remote")
    if service is None:
        raise ConnectionError("工作设备不可用：远程服务未开启。")
    return service.request_task


def select_workspace(device, workspace):
    for project in device.get("projects") or []:
        root = str(project["workspace_path"])
        path_type = PureWindowsPath if PureWindowsPath(root).drive else PurePosixPath
        if ".." not in path_type(workspace).parts and path_type(workspace).is_relative_to(path_type(root)):
            return {**device, "project_id": project["id"], "workspace_path": workspace}
    raise ValueError("请使用所选工作设备上已共享的工作区路径。")


class RemoteAwareHost(WorkbenchHost):
    _REFRESH_BACKOFF = (5, 15, 60)
    _STOP_RECONCILE_BACKOFF = (15, 60, 300)
    _UNCHANGED_POLL_DELAYS = (1.0, 2.0, 3.0, 5.0)

    def __init__(self, port):
        super().__init__(port)
        self._refresh_failures = {}
        self._unchanged_polls = {}
        self._last_poll_sig = {}

    def note_remote_activity(self, target):
        self._unchanged_polls.pop(target, None)

    @staticmethod
    def _peer_last_seen(device_id):
        # Trusted traffic from the device can end a backoff early. This reads
        # the local pairing record without probing the network.
        from cyrene.core.plugin import application_plugin_service
        try:
            remote = application_plugin_service("remote")
            peer = remote.store.get_peer(device_id) if remote else None
            return (peer or {}).get("last_seen_at")
        except Exception:
            # Discovery is optional. Keep timed recovery and failure notices
            # available even if the pairing store is temporarily unavailable.
            logging.getLogger(__name__).debug("Cannot read peer activity", exc_info=True)
            return None

    def reset_assistant(self, owner, store):
        for record in store.sessions(owner):
            if self.remote(record['id']) and self.status(record['id']) in {'running', 'awaiting_user', 'offline', 'dispatching'}:
                raise ValueError("请先停止远程子任务，再清空助理。")
        return super().reset_assistant(owner, store)

    def create(
        self,
        owner,
        session_id,
        title,
        workspace_path,
        *,
        permission_mode=None,
        reasoning_effort=None,
        boost_group_id="",
        boost_task_key="",
        executor_id="",
        agent_binding=None,
        acp_config_values=None,
        permission_policy="",
    ):
        existing = self.chat(session_id)
        if existing:
            if existing.get("kind") != KIND or existing.get(OWNER) != owner:
                raise ValueError("Session ID conflicts with another conversation")
            return existing
        source = self.chat(owner) or {}
        device = source.get("workDevice")
        if not device or not device.get("device_id"):
            return super().create(
                owner,
                session_id,
                title,
                workspace_path,
                permission_mode=permission_mode,
                reasoning_effort=reasoning_effort,
                boost_group_id=boost_group_id,
                boost_task_key=boost_task_key,
                executor_id=executor_id,
                agent_binding=agent_binding,
                acp_config_values=acp_config_values,
                permission_policy=permission_policy,
            )
        from cyrene.agents.builtin import normalize_agent_binding

        binding_obj = normalize_agent_binding(agent_binding) if isinstance(agent_binding, dict) else None
        if binding_obj is not None and not binding_obj.is_builtin:
            raise ValueError("远程工作设备暂不支持外部 Agent 执行器，请切换为本地执行或使用 Cyrene 内置执行器。")
        chosen = select_workspace(device, workspace_path)
        port = self.port()
        resolved_effort = str(reasoning_effort or source.get("reasoningEffort", "") or "")
        resolved_permission = str(permission_mode or "auto")
        chat = port.service.create_chat(source["projectId"], title, source.get("model", ""),
            soul_active=False, workspace_active=True, short_term_memory_active=False,
            project_memory_active=False, reasoning_effort=resolved_effort)
        chat.update(id=session_id, kind=KIND, permissionMode=resolved_permission, workDevice=chosen,
                    workspaceOverride=workspace_path, **{OWNER: owner})
        if boost_group_id:
            chat["boostGroupId"] = str(boost_group_id)
        if boost_task_key:
            chat["boostTaskKey"] = str(boost_task_key)
        if executor_id:
            chat["executorId"] = str(executor_id)
        if permission_policy:
            chat["permissionPolicy"] = str(permission_policy)
        return port.service.repository.insert(chat)

    def remote(self, target):
        chat = self.chat_metadata(target) or {}
        return chat.get("workDevice") if chat.get("kind") == KIND else None

    def cached(self, target, node=""):
        return self.task_store.remote_snapshot(target, node)

    def checkpoint(self, target):
        return self.cached(target).get("checkpoint", {}) if self.remote(target) else super().checkpoint(target)

    def task_states(self, chats):
        local = {target: chat for target, chat in chats.items() if not chat.get("workDevice")}
        result = super().task_states(local) if local else {}
        for target, chat in chats.items():
            if chat.get("workDevice"):
                snapshot = self.cached(target)
                result[target] = (snapshot.get("checkpoint", {}), snapshot.get("status", "idle"))
        return result

    def status(self, target):
        if not self.remote(target):
            return super().status(target)
        return self.cached(target).get("status", "idle")

    def blocks(self, target):
        return self.cached(target).get("blocks", {"revision": "", "blocks": []}) if self.remote(target) else super().blocks(target)

    def latest_result(self, target, node_id=None):
        if not self.remote(target):
            return super().latest_result(target, node_id)
        snapshot = self.cached(target, node_id or "")
        return snapshot.get("result", {"status": snapshot.get("status", "not_found"), "revision": "", "content": ""})

    def notification(self, target, node_id):
        return self.cached(target, node_id).get("notification") if self.remote(target) else super().notification(target, node_id)

    def _set_chat_field(self, target, field, value):
        repo = self.port().service.repository
        current = self.chat_metadata(target)
        if current is not None and current.get(field) == value:
            return
        mutator = getattr(repo, "mutate_metadata", None) or repo.mutate_one
        mutator(target, lambda c: c.update({field: value}))

    async def remote_call(self, target, command, payload=None, key="", *, attempts=4, timeout=10):
        device = self.remote(target)
        if not device:
            raise ValueError("Task no longer has a remote execution device")
        from cyrene.plugins.builtin.cyrene_remote.task_execution import retry_task_request
        return await retry_task_request(lambda: task_request()(device["device_id"], command,
            {"task_id": target, **(payload or {})}, project_id=device["project_id"], key=key),
            timeout=timeout, attempts=attempts)

    def recovered(self, target):
        self._refresh_failures.pop(target, None)
        notice = self.cached(target, "connection_notice")
        if notice.get("active"):
            self.task_store.save_remote_snapshot(target, {**notice, "active": False}, "connection_notice")
        self._set_chat_field(target, "workDeviceError", "")

    async def deliver(self, owner, target, message_id, payload):
        device = self.remote(target)
        if not device:
            return await super().deliver(owner, target, message_id, payload)
        chat = self.chat(target)
        if chat.get(OWNER) != owner or self.version(chat) != payload["version"]:
            raise ValueError("Target was cleared, replaced or changed ownership")
        # Persist the authoritative input before handing execution to the peer.
        def append(current):
            messages = current.setdefault("messages", [])
            if not any(m.get("clientRequestId") == message_id for m in messages):
                messages.append({"id": message_id, "role": "user", "content": payload["content"],
                    "attachments": payload["attachments"], "clientRequestId": message_id,
                    "createdAt": self.port().service.utc_now_iso()})
        self.port().service.repository.mutate_one(target, append)
        # Persist the exact transfer so retries/restarts keep the same idempotency fingerprint.
        transfer = self.cached(target, "delivery:" + message_id)
        if not transfer:
            attachments = []
            for item in payload.get("attachments") or []:
                content = await asyncio.to_thread(Path(item["path"]).read_bytes)
                attachments.append({"name": item["name"], "content_type": item.get("content_type"),
                                    "content_base64": base64.b64encode(content).decode()})
            delivered_content = str(payload.get("content") or "")
            remote_transfers = list(payload.get("remote_transfers") or [])
            if remote_transfers:
                from cyrene.platform.attachments import safe_attachment_filename
                from cyrene.plugins.remote_tasks import upload_work_device_file

                transferred_lines = []
                for index, item in enumerate(remote_transfers):
                    safe_name = safe_attachment_filename(str(item.get("name") or "file"), fallback_stem="input-file")
                    remote_rel = f".cyrene/incoming/{message_id}_{index}_{safe_name}"
                    uploaded = await upload_work_device_file(
                        device,
                        Path(str(item["local_path"])),
                        remote_rel,
                        project_id=str(device.get("project_id") or ""),
                        expected_size=item["size"],
                        expected_sha256=item["sha256"],
                        conflict_policy="overwrite",
                        request_fn=task_request(),
                    )
                    transferred_lines.append(
                        f"- {item.get('name') or safe_name} -> {uploaded['remote_path']} "
                        f"({uploaded['size']} bytes, sha256={uploaded['sha256']})"
                    )
                if transferred_lines:
                    note = (
                        "[Transferred input files on this work device]\n"
                        "The controller already streamed these large local files to this work device with SHA-256 verification. "
                        "Use the local paths below directly instead of re-downloading them:\n"
                        + "\n".join(transferred_lines)
                    )
                    delivered_content = f"{delivered_content}\n\n{note}" if delivered_content else note
            from cyrene.plugins.model_catalog import configured_context_limit
            history = [{"role": m.get("role"), "content": m.get("content", "")}
                       for m in chat.get("messages", []) if m.get("role") in {"user", "assistant"}
                       and m.get("clientRequestId") != message_id]
            transfer = {"model_context_limit": configured_context_limit(owner),
                "title": chat["title"], "workspace_path": device["workspace_path"],
                "message_id": message_id, "content": delivered_content, "attachments": attachments,
                "continuation": json.dumps({"messages": history, "blocks": self.cached(target).get("blocks", {})}, ensure_ascii=False)}
            agent_message_kind = str(payload.get("agent_message_kind") or "").strip()
            if agent_message_kind:
                transfer["agent_message_kind"] = agent_message_kind
            self.task_store.save_remote_snapshot(target, transfer, "delivery:" + message_id)
        self.port().service.repository.mutate_one(target, lambda c: c.update(workDeviceStopped=False))
        self._unchanged_polls.pop(target, None)
        self._last_poll_sig.pop(target, None)
        # A missing receipt is an unknown execution, including the very first dispatch.
        self.task_store.save_remote_snapshot(target, {**self.cached(target), "status": "dispatching",
            "checkpoint": {}, "notification": None, "remote_released": False,
            "remote_stop_pending": False, "remote_stop_confirmed": False, "remote_stop_key": "", "snapshot_etag": "",
            "model_connection_error": "", "connection_error": "",
            "result": {"status": "running", "revision": "", "content": ""}})
        result = await self.remote_call(target, "tasks.deliver", transfer, key=message_id)
        if result["accepted"]:
            self.task_store.save_remote_snapshot(target, {**self.cached(target), "status": "running"})
            self.recovered(target)
        return result["accepted"]

    async def answer(self, owner, target, question_id, answer, request_id):
        if not self.remote(target):
            return await super().answer(owner, target, question_id, answer, request_id)
        if (self.chat(target) or {}).get(OWNER) != owner:
            raise ValueError("Task ownership changed")
        result = await self.remote_call(target, "tasks.answer", {
            "question_id": question_id, "answer": answer, "request_id": request_id}, key=request_id)
        self._unchanged_polls.pop(target, None)
        self._last_poll_sig.pop(target, None)
        self.task_store.save_remote_snapshot(target, {**self.cached(target), "status": "running",
            "checkpoint": {}, "notification": None, "model_connection_error": "", "snapshot_etag": ""})
        self.recovered(target)
        return {**result, "session_id": target}

    async def stop(self, target):
        device = self.remote(target)
        if not device:
            return await super().stop(target)
        cached = self.cached(target)
        chat = self.chat_metadata(target) or {}
        if cached.get("remote_released") or (chat.get("workDeviceStopped") and cached.get("status") == "stopped"):
            self._set_chat_field(target, "workDeviceStopped", True)
            self._set_chat_field(target, "status", "stopped")
            return False
        known_offline = bool(
            self.cached(target, "connection_notice").get("active")
            or target in self._refresh_failures
            or chat.get("workDeviceError")
        )
        stop_key = "task-stop-" + uuid4().hex
        stop_attempts, stop_timeout = (1, 3) if known_offline else (2, 5)
        try:
            result = await self.remote_call(
                target,
                "tasks.stop",
                key=stop_key,
                attempts=stop_attempts,
                timeout=stop_timeout,
            )
        except (ConnectionError, TimeoutError):
            # Settle locally so offline devices cannot stall stops or Duplex
            # preemption, revoke controller model access, and reconcile stop on reconnect.
            self._set_chat_field(target, "workDeviceStopped", True)
            self._set_chat_field(target, "status", "stopped")
            self._set_chat_field(target, "workDeviceError", "")
            notice = self.cached(target, "connection_notice")
            if notice.get("active"):
                self.task_store.save_remote_snapshot(target, {**notice, "active": False}, "connection_notice")
            self.task_store.save_remote_snapshot(
                target,
                {
                    **cached,
                    "status": "stopped",
                    "remote_stop_pending": True,
                    "remote_stop_key": stop_key,
                    "remote_stop_confirmed": False,
                },
            )
            self._unchanged_polls.pop(target, None)
            self._last_poll_sig.pop(target, None)
            self._refresh_failures[target] = (
                1,
                monotonic() + self._STOP_RECONCILE_BACKOFF[0],
                self._peer_last_seen(device["device_id"]),
            )
            return False
        self._set_chat_field(target, "workDeviceStopped", True)
        self._set_chat_field(target, "status", "stopped")
        self._set_chat_field(target, "workDeviceError", "")
        # Acknowledged stop is distinct from pausing an undelivered local input.
        self.task_store.save_remote_snapshot(
            target,
            {
                **self.cached(target),
                "status": "stopped",
                "remote_stop_pending": False,
                "remote_stop_confirmed": True,
            },
        )
        self.recovered(target)
        self._unchanged_polls.pop(target, None)
        self._last_poll_sig.pop(target, None)
        try:
            await self.refresh_task(target, attempts=1)
        except (ConnectionError, TimeoutError):
            pass
        return bool(result.get("stopped"))

    async def refresh_task(self, target, *, attempts=4):
        previous = self.cached(target)
        request_payload = {"message_ids": self.task_store.queued_ids(target)}
        if previous.get("snapshot_etag") and previous.get("chat_id") and not previous.get("remote_released"):
            request_payload["known_snapshot_etag"] = previous["snapshot_etag"]
        snapshot = await self.remote_call(
            target, "tasks.snapshot", request_payload, attempts=attempts,
        )
        if snapshot.get("exists") is False:
            if self.cached(target) != previous:
                return True  # A newer dispatch owns the execution state.
            self._last_poll_sig.pop(target, None)
            self.task_store.save_remote_snapshot(target, {**self.cached(target), "remote_released": True,
                "status": self.cached(target).get("status") if self.cached(target).get("status") in {"completed", "failed", "cancelled", "stopped"} else "idle"})
            return True
        if snapshot.get("unchanged") is True:
            for message_id in snapshot.get("admitted_message_ids", []):
                row = self.task_store.message(message_id)
                if row and row["target"] == target and row["status"] == "queued":
                    self.task_store.update(message_id, "delivered")
            if not snapshot.get("model_connection_error"):
                self.recovered(target)
            return False
        chat = self.chat(target)
        if not chat:
            return False
        device = chat["workDevice"]
        snapshot["work_device"] = device
        if snapshot.get("notification"):
            snapshot["notification"]["work_device"] = device
        # All user-visible history and final replies are committed locally.
        remote_chat = snapshot.pop("chat")
        snapshot["last_input_id"] = next((m.get("clientRequestId") for m in reversed(remote_chat.get("messages", []))
                                          if m.get("role") == "user"), None)
        messages = deepcopy(remote_chat.get("messages") or [])
        returned_attachments = []
        local_inputs = {m.get("clientRequestId"): m for m in chat.get("messages", [])
                        if m.get("role") == "user" and m.get("clientRequestId")}
        for message in messages:
            original = local_inputs.get(message.get("clientRequestId"))
            if message.get("role") == "user" and original:
                message.update(deepcopy(original))
                continue
            for attachment in message.get("attachments") or []:
                if attachment.get("id"):
                    local = await self.download_attachment(target, snapshot["chat_id"], attachment)
                    attachment.clear()
                    attachment.update(local)
                    if message.get("role") == "assistant":
                        returned_attachments.append(local)
        if snapshot.get("notification"):
            snapshot["notification"]["attachments"] = returned_attachments
        snapshot["result"]["attachments"] = returned_attachments
        if self.cached(target) != previous:
            return True  # A reply/attachment transfer must not overwrite a concurrent update or stop.
        poll_sig = (
            snapshot.get("status"),
            json.dumps(snapshot.get("checkpoint") or {}, sort_keys=True, ensure_ascii=False, default=str),
            (snapshot.get("blocks") or {}).get("revision", ""),
            len(messages),
            remote_chat.get("updatedAt", ""),
            snapshot.get("model_connection_error", ""),
        )
        changed = self._last_poll_sig.get(target) != poll_sig
        self._last_poll_sig[target] = poll_sig
        def merge(current):
            from cyrene.workbench.chat.chat_application import merge_chat_messages_chronologically
            merge_chat_messages_chronologically(current, messages)
            for field in ("pendingQuestion", "lastRun", "lastModel", "updatedAt", "usage", "completedTurnCount"):
                if field in remote_chat:
                    current[field] = remote_chat[field]
            current["status"] = "stopped" if current.get("workDeviceStopped") else snapshot["status"]
            current["workDeviceError"] = ""
        self.port().service.repository.mutate_one(target, merge)
        if chat.get("workDeviceStopped"):
            snapshot["status"] = "stopped"
        self.task_store.save_remote_snapshot(target, snapshot)
        for message_id in snapshot.get("admitted_message_ids", []):
            row = self.task_store.message(message_id)
            if row and row["target"] == target and row["status"] == "queued":
                self.task_store.update(message_id, "delivered")
        if not snapshot.get("model_connection_error"):
            self.recovered(target)
        from cyrene.workbench.chat.chat_events import publish_chat_changed
        await publish_chat_changed(target, chat["projectId"], "updated")
        return changed

    async def download_attachment(self, target, remote_chat_id, attachment):
        key = "attachment:" + attachment["id"]
        cached = self.task_store.remote_snapshot(target, key)
        if cached:
            return cached
        from cyrene.plugins.builtin.cyrene_remote.status import _download_remote_file
        async def request(args, _context):
            return await self.remote_call(target, "attachments.read", {**args["payload"], "chat_id": remote_chat_id})
        result = await _download_remote_file({"payload": {"attachment_id": attachment["id"]}}, None, request_command=request)
        local = result["attachment"]
        self.task_store.save_remote_snapshot(target, local, key)
        return local

    async def _reconcile_stop(self, target, snapshot, device, failures):
        # Older pending snapshots predate per-stop receipts. Persist their key
        # before sending so a lost reply or restart retries just this stop.
        if not snapshot.get("remote_stop_key"):
            snapshot = {**snapshot, "remote_stop_key": "task-stop-" + uuid4().hex}
            self.task_store.save_remote_snapshot(target, snapshot)
        try:
            await self.remote_call(target, "tasks.stop", key=snapshot["remote_stop_key"], attempts=1, timeout=5)
        except (ConnectionError, TimeoutError):
            delay = self._STOP_RECONCILE_BACKOFF[min(failures, len(self._STOP_RECONCILE_BACKOFF) - 1)]
            self._refresh_failures[target] = (
                failures + 1, monotonic() + delay, self._peer_last_seen(device["device_id"]),
            )
            return True
        self.task_store.save_remote_snapshot(target, {
            **self.cached(target), "status": "stopped",
            "remote_stop_pending": False, "remote_stop_confirmed": True,
        })
        self._refresh_failures.pop(target, None)
        self._unchanged_polls.pop(target, None)
        return False

    async def refresh_remote(self, service):
        async def refresh(record):
            target = record["id"]
            device = self.remote(target)
            if not device:
                return False
            lock = service.target_lock(target)
            if lock.locked():
                return True
            failures, retry_at, last_seen = self._refresh_failures.get(target, (0, 0, None))
            if retry_at > monotonic() and self._peer_last_seen(device["device_id"]) == last_seen:
                return True
            unchanged_count, next_poll_at = self._unchanged_polls.get(target, (0, 0.0))
            if failures == 0 and next_poll_at > monotonic():
                return True
            active = False
            try:
                # Reconcile an offline user stop quietly once the peer comes back online.
                current_snapshot = self.cached(target)
                if current_snapshot.get("remote_stop_pending") and not current_snapshot.get("remote_released"):
                    async with lock:
                        current_snapshot = self.cached(target)
                        if current_snapshot.get("remote_stop_pending") and not current_snapshot.get("remote_released"):
                            return await self._reconcile_stop(target, current_snapshot, device, failures)
                    return False

                # Replay durable notifications even after a terminal snapshot was saved.
                # Observers may issue commands, so call them outside the target lock.
                await self.capture_cached_notification(service, record)
                changed = None
                async with lock:
                    snapshot = self.cached(target)
                    active = not snapshot.get("remote_released") and snapshot.get("status") in {
                        "running", "awaiting_user", "offline", "dispatching",
                    }
                    if active:
                        if failures > 0:
                            changed = await self.refresh_task(target, attempts=1)
                        else:
                            changed = await self.refresh_task(target)
                if active:
                    await self.capture_cached_notification(service, record)
                async with lock:
                    snapshot = self.cached(target)
                    if (snapshot.get("status") in {"completed", "failed", "cancelled"}
                            and not snapshot.get("remote_released") and not self.task_store.queued_ids(target)):
                        active = True
                        result = await self.remote_call(target, "tasks.release", {
                            "node_id": snapshot.get("checkpoint", {}).get("node_id"),
                            "last_input_id": snapshot.get("last_input_id")},
                            key="release:" + target + ":" + str(snapshot.get("checkpoint", {}).get("node_id")))
                        if result.get("released") and self.cached(target) == snapshot:
                            self.task_store.save_remote_snapshot(target, {**snapshot, "remote_released": True})
                            if not snapshot.get("model_connection_error"):
                                self.recovered(target)
                            active = False
                self._refresh_failures.pop(target, None)
                if active and changed is False:
                    next_count = unchanged_count + 1
                    cadence = self._UNCHANGED_POLL_DELAYS[min(next_count, len(self._UNCHANGED_POLL_DELAYS) - 1)]
                    self._unchanged_polls[target] = (next_count, monotonic() + cadence)
                else:
                    self._unchanged_polls.pop(target, None)
            except (ConnectionError, TimeoutError) as exc:
                self._unchanged_polls.pop(target, None)
                delay = self._REFRESH_BACKOFF[min(failures, len(self._REFRESH_BACKOFF) - 1)]
                self._refresh_failures[target] = (
                    failures + 1, monotonic() + delay, self._peer_last_seen(device["device_id"]),
                )
                service.work_device_unavailable(record["owner"], target, str(exc))
                await service.notify_tasks()
                return True
            except Exception as exc:
                self._unchanged_polls.pop(target, None)
                active = True  # Retry local persistence/publication failures, including after completion.
                self._set_chat_field(target, "workDeviceError", str(exc))
                if self.cached(target).get("connection_error") != str(exc):
                    self.task_store.save_remote_snapshot(target, {**self.cached(target), "connection_error": str(exc)})
                    service.delivery_failed({"id": "offline:" + target, "owner": record["owner"], "target": target}, str(exc))
            return active

        # One offline device must not delay another device's notification.
        records = self.task_store.remote_sessions()
        active_ids = {row["id"] for row in records}
        for stale in self._refresh_failures.keys() - active_ids:
            del self._refresh_failures[stale]
        for stale in self._unchanged_polls.keys() - active_ids:
            del self._unchanged_polls[stale]
        for stale in self._last_poll_sig.keys() - active_ids:
            del self._last_poll_sig[stale]
        results = await asyncio.gather(*(refresh(record) for record in records))
        return any(results)

    def next_refresh_delay(self) -> float:
        """Sleep longer between offline backoff or idle unchanged checks while noticing reconnections quickly."""
        now = monotonic()
        records = self.task_store.remote_sessions()
        next_times = []
        for row in records:
            target = row["id"]
            snapshot = self.cached(target)
            is_tracked = (not snapshot.get("remote_released")) and (
                snapshot.get("status") in {"running", "awaiting_user", "offline", "dispatching"}
                or bool(snapshot.get("remote_stop_pending"))
            )
            if not is_tracked:
                continue
            if target in self._refresh_failures:
                next_times.append(self._refresh_failures[target][1])
            elif target in self._unchanged_polls:
                next_times.append(self._unchanged_polls[target][1])
            else:
                return 1.0
        if not next_times:
            return 1.0
        earliest = min(next_times)
        return min(5.0, max(1.0, earliest - now))

    async def capture_cached_notification(self, service, record):
        target = record["id"]
        snapshot = self.cached(target)
        if (self.chat(target) or {}).get("workDeviceStopped"):
            return
        if snapshot.get("model_connection_error"):
            service.work_device_unavailable(record["owner"], target, snapshot["model_connection_error"])
        elif snapshot.get("checkpoint", {}).get("node_id"):
            await service.capture_notification(target, snapshot["checkpoint"]["node_id"])
