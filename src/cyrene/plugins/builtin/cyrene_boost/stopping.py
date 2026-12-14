"""Two-phase stop. Never wait for worker teardown under the scheduler lock."""

import asyncio
import logging

from .store import utc_now_iso

logger = logging.getLogger(__name__)
STOP_TIMEOUT = 15.0
ACTIVE = frozenset({"starting", "running", "awaiting_user", "stopping"})


def stopping_group(group):
    return any(t["status"] == "stopping" and t["usage"].get("stop_group") for t in group["tasks"])


def cancel_task(service, group_id, task):
    key = task["task_key"]
    usage = dict(task["usage"])
    for field in ("stop_group", "stop_request", "pending_peer_askers", "pending_resume_message"):
        usage.pop(field, None)
    service.store.update_task(group_id, key, status="cancelled", pending_question={}, error="", usage=usage)


def cascade(service, group_id, tasks, key):
    cancelled = {key}
    downstream = []
    while True:
        before = len(cancelled)
        for task in tasks:
            if (task["task_key"] not in cancelled and task["status"] == "waiting_deps"
                    and cancelled.intersection(task["depends_on"])):
                cancel_task(service, group_id, task)
                downstream.append(task["task_key"])
                cancelled.add(task["task_key"])
        if before == len(cancelled):
            return downstream


async def stop_workers(service, owner, group_id, key, *, effect, workspace, receipt, fingerprint):
    whole = key is None
    async with service._get_lock():
        replay = service.store.replay_receipt(receipt, fingerprint)
        if replay is not None:
            return replay
        group = service.store.get_group_snapshot(group_id, include_messages=False)
        if not group or group["owner_session_id"] != owner:
            raise ValueError(f"Boost group not found: {group_id}")
        if stopping_group(group) and not whole:
            raise ValueError("Group stop already in progress")
        targets = [t for t in group["tasks"] if whole or t["task_key"] == key]
        if not targets:
            raise ValueError(f"Unknown task key '{key}'")
        targets = [t for t in targets if not whole or t["status"] in ACTIVE | {"queued", "waiting_deps"}]
        pending = []
        for task in targets:
            name = task["task_key"]
            if task["session_id"] and not task["is_self_work"] and task["status"] in ACTIVE:
                usage = {**task["usage"], "stop_request": receipt, "stop_group": whole}
                service.store.update_task(group_id, name, status="stopping", usage=usage)
                pending.append(task)
            else:
                cancel_task(service, group_id, task)
            if not whole:
                for other in group["tasks"]:
                    if name in other["usage"].get("pending_peer_askers", ()):
                        service._clear_pending_peer_asker(group_id, other["task_key"], name)
        downstream = [] if whole else cascade(service, group_id, group["tasks"], key)

    async def stop_one(task):
        name = task["task_key"]
        try:
            async with asyncio.timeout(STOP_TIMEOUT):
                result = await service._sm().command(
                    owner, "session_stop", {"session_id": task["session_id"], "discard_pending": True},
                    f"{effect}:stop:{name}", group["workspace_path"] or workspace,
                )
                if result.get("status") != "stopped":
                    raise ValueError(result.get("message") or "Stop not acknowledged")
        except Exception as exc:
            logger.warning("Boost stop unconfirmed group=%s task=%s: %r", group_id, name, exc)
            return str(exc) or type(exc).__name__
        return ""

    if pending:
        await service._publish(service.store.get_group_snapshot(group_id))
    results = await asyncio.gather(*(stop_one(t) for t in pending))
    async with service._get_lock():
        errors = []
        for task, error in zip(pending, results):
            name = task["task_key"]
            current = service.store.get_task(group_id, name)
            if (not current or current["session_id"] != task["session_id"]
                    or current["usage"].get("stop_request") != receipt):
                if not current or current["status"] != "cancelled":
                    errors.append(f"{name}: stop superseded")
                continue
            if error:
                errors.append(f"{name}: {error}")
                service.store.update_task(group_id, name, error=f"停止待确认 · {error[:300]}")
            else:
                cancel_task(service, group_id, current)
        if errors:
            service._sync_group_status_locked(group_id)
            await service._publish(service.store.get_group_snapshot(group_id))
            raise ValueError("Stop unconfirmed: " + ", ".join(errors))
        response = {"group_id": group_id, "status": "cancelled"}
        if whole:
            service.store.update_group(group_id, status="cancelled", ended_at=utc_now_iso())
            response["stopped_tasks"] = [t["task_key"] for t in targets if not t["is_self_work"]]
        else:
            started = await service._schedule_locked(group_id, effect_prefix=f"{effect}:after_stop")
            service._sync_group_status_locked(group_id)
            response.update(task_key=key, cancelled_downstream=downstream, started_tasks=started)
        if whole or downstream:
            service.store.append_message(
                group_id, message_id=f"boost_stop_{receipt}", sender_kind="system",
                sender_name="调度器", msg_kind="ruling", target_keys=downstream,
                content="已停止整组任务，取消排队项与在途任务。" if whole else
                        f"已停止 @{targets[0]['name']}，同步取消下游任务 {'、'.join(downstream)}。",
            )
        service.store.save_receipt(receipt, fingerprint, response)
        await service._publish(service.store.get_group_snapshot(group_id))
        return response
