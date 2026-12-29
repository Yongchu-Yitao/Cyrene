"""Parallel scheduling helpers for BoostGroupService."""

from __future__ import annotations

import asyncio
from typing import Any

from cyrene.agents.worktree_manager import get_worktree_manager

from .store import utc_now_iso


def _needs_new_worktree(group: dict[str, Any], task: dict[str, Any], by_key: dict[str, Any], isolation_enabled: bool) -> bool:
    if task["session_id"] or task.get("worktree_path"):
        return False
    inspect_of = str(task.get("inspect_worktree_of") or "").strip()
    if inspect_of and inspect_of in by_key and by_key[inspect_of].get("worktree_path"):
        return False
    return bool(
        isolation_enabled
        and task.get("role") in {"api", "ui", "general", "metrics"}
        and group.get("workspace_path")
        and (group.get("work_device") or {}).get("device_id", "local") == "local"
    )


def _assemble_kickoff_message(
    task: dict[str, Any],
    by_key: dict[str, Any],
    active_constraint: dict[str, Any] | None,
    constraint_ver: int,
) -> tuple[str, str]:
    queued_resume_msg = str(task["usage"].get("pending_resume_message") or "").strip()
    parts = [queued_resume_msg or task["brief"] or task["goal"]]
    if task["depends_on"]:
        upstream_notes = [
            f"- {dep['name']} ({dep_key}): {dep['latest_summary']}"
            for dep_key in task["depends_on"]
            if (dep := by_key.get(dep_key)) and dep.get("latest_summary")
        ]
        if upstream_notes:
            parts.append("Upstream completed results:\n" + "\n".join(upstream_notes))
    if active_constraint:
        parts.append(f"Active shared constraint (@all v{constraint_ver}): {active_constraint['text']}")
    return "\n\n".join(p for p in parts if p), queued_resume_msg


def _persist_started_task(
    service: Any,
    group: dict[str, Any],
    task: dict[str, Any],
    session_id: str,
    res: Any,
    *,
    queued_resume_msg: str,
    constraint_ver: int,
    newly_ready_keys: set[str],
    digest_fn: Any,
) -> None:
    group_id = group["group_id"]
    task_updates: dict[str, Any] = {
        "session_id": session_id,
        "status": service._admission_status(res),
        "error": "",
        "constraint_version_applied": constraint_ver,
    }
    if queued_resume_msg:
        current = service.store.get_task(group_id, task["task_key"])
        usage = dict(current["usage"])
        usage.pop("pending_resume_message", None)
        task_updates["usage"] = usage
    service.store.update_task(group_id, task["task_key"], **task_updates)
    task["session_id"] = session_id
    task["status"] = task_updates["status"]
    if task["task_key"] in newly_ready_keys:
        service.store.append_message(
            group_id,
            message_id=f"boost_msg_{digest_fn([group_id, 'handoff', task['task_key'], utc_now_iso()])[:16]}",
            sender_kind="commander",
            sender_key="commander",
            sender_name=service._commander_label(group["owner_kind"]),
            msg_kind="handoff",
            target_keys=[task["task_key"]],
            content=f"上游依赖已就绪，启动 @{task['name']}。",
            receipt_text=f"已唤醒「{task['name']}」",
        )


async def _launch_one_task(
    service: Any,
    sm: Any,
    group: dict[str, Any],
    task: dict[str, Any],
    *,
    by_key: dict[str, Any],
    active_constraint: dict[str, Any] | None,
    constraint_ver: int,
    newly_ready_keys: set[str],
    effect_prefix: str,
    digest_fn: Any,
    assert_delivered_fn: Any,
    worker_message_kind: str,
) -> tuple[str | None, Exception | None]:
    group_id = group["group_id"]
    message, queued_resume_msg = _assemble_kickoff_message(task, by_key, active_constraint, constraint_ver)
    if task["session_id"]:
        try:
            await service._record_resume_baseline(group_id, task["task_key"], task["session_id"])
            res = await sm.command(
                group["owner_session_id"],
                "session_send_message",
                {"session_id": task["session_id"], "message": message, "agent_message_kind": worker_message_kind},
                f"{effect_prefix}:resume:{task['task_key']}:{task['retry_count']}:{digest_fn(message)[:8]}",
                group["workspace_path"],
            )
            assert_delivered_fn(res, f"resume task '{task['name']}'")
        except Exception as exc:
            service.store.update_task(group_id, task["task_key"], status="failed", error=str(exc)[:1000])
            task["status"] = "failed"
            service._sync_group_status_locked(group_id)
            return None, None
        _persist_started_task(
            service,
            group,
            task,
            task["session_id"],
            res,
            queued_resume_msg=queued_resume_msg,
            constraint_ver=constraint_ver,
            newly_ready_keys=newly_ready_keys,
            digest_fn=digest_fn,
        )
        return task["task_key"], None

    task_workspace = group["workspace_path"]
    inspect_of = str(task.get("inspect_worktree_of") or "").strip()
    if inspect_of and inspect_of in by_key and by_key[inspect_of].get("worktree_path"):
        task_workspace = by_key[inspect_of]["worktree_path"]
    elif task.get("worktree_path"):
        task_workspace = task["worktree_path"]

    create_args: dict[str, Any] = {
        "title": f"[{group['title']}] {task['name']}"[:80],
        "workspace_path": task_workspace,
        "message": message,
        "permission_mode": group["permission_mode"],
        "reasoning_effort": group["reasoning_effort"],
        "boost_group_id": group_id,
        "boost_task_key": task["task_key"],
    }
    if task.get("executor_id"):
        create_args["executor_id"] = task["executor_id"]
    if isinstance(task.get("agent_binding"), dict) and task["agent_binding"]:
        create_args["agent_binding"] = task["agent_binding"]
    if task.get("permission_policy"):
        create_args["permission_policy"] = task["permission_policy"]

    res = None
    session_id = ""
    try:
        res = await sm.command(
            group["owner_session_id"],
            "session_create",
            create_args,
            f"{effect_prefix}:start:{group_id}:{task['task_key']}:{task.get('executor_id', 'cyrene')}",
            task_workspace,
        )
        if isinstance(res, dict):
            session_id = str(res.get("session_id") or "").strip()
        assert_delivered_fn(res, f"start task '{task['name']}'")
        if not session_id:
            raise ValueError(f"Failed creating worker session for task '{task['name']}'")
    except Exception as exc:
        fail_updates: dict[str, Any] = {"status": "failed", "error": str(exc)[:1000]}
        if session_id:
            fail_updates["session_id"] = session_id
            task["session_id"] = session_id
        service.store.update_task(group_id, task["task_key"], **fail_updates)
        task["status"] = "failed"
        service._sync_group_status_locked(group_id)
        return None, exc

    _persist_started_task(
        service,
        group,
        task,
        session_id,
        res,
        queued_resume_msg=queued_resume_msg,
        constraint_ver=constraint_ver,
        newly_ready_keys=newly_ready_keys,
        digest_fn=digest_fn,
    )
    return task["task_key"], None


async def launch_ready_tasks(
    service: Any,
    group: dict[str, Any],
    candidates: list[dict[str, Any]],
    *,
    by_key: dict[str, Any],
    newly_ready_keys: set[str],
    effect_prefix: str,
    isolation_enabled: bool,
    digest_fn: Any,
    assert_delivered_fn: Any,
    worker_message_kind: str,
) -> list[str]:
    """Allocate worktrees in one batch and launch ready worker sessions concurrently."""
    if not candidates:
        return []
    group_id = group["group_id"]
    active_constraint = group.get("active_constraint")
    constraint_ver = int(active_constraint["version"]) if active_constraint else 0
    sm = service._sm()

    wt_keys = [t["task_key"] for t in candidates if _needs_new_worktree(group, t, by_key, isolation_enabled)]
    if wt_keys:
        leases = await get_worktree_manager().create_batch(group["workspace_path"], group_id, wt_keys)
        for t in candidates:
            lease = leases.get(t["task_key"])
            if lease is not None and lease.is_isolated:
                updates = {
                    "worktree_path": lease.worktree_path,
                    "branch_name": lease.branch_name,
                    "base_commit": lease.base_commit,
                    "merge_status": "isolated",
                }
                service.store.update_task(group_id, t["task_key"], **updates)
                t.update(updates)

    launch_kwargs = dict(
        by_key=by_key,
        active_constraint=active_constraint,
        constraint_ver=constraint_ver,
        newly_ready_keys=newly_ready_keys,
        effect_prefix=effect_prefix,
        digest_fn=digest_fn,
        assert_delivered_fn=assert_delivered_fn,
        worker_message_kind=worker_message_kind,
    )
    results = (
        await asyncio.gather(*(_launch_one_task(service, sm, group, t, **launch_kwargs) for t in candidates))
        if len(candidates) > 1
        else [await _launch_one_task(service, sm, group, candidates[0], **launch_kwargs)]
    )

    started_keys = [key for key, _err in results if key is not None]
    create_errors = [err for _key, err in results if err is not None]
    if create_errors:
        raise create_errors[0]
    return started_keys
