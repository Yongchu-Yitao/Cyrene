"""HTTP routes for Boost task groups, command-group messages, partial recovery, and approvals."""

from __future__ import annotations

import time

from fastapi import Body
from fastapi.responses import JSONResponse

from .service import BoostGroupService, configured_max_concurrency

_RECONCILE_COOLDOWN_SECONDS = 0.75


async def _maybe_reconcile(
    service: BoostGroupService,
    last_reconciled: dict[str, float],
    group_id: str,
    *,
    include_messages: bool,
    force: bool = False,
):
    now = time.monotonic()
    if not force and (now - last_reconciled.get(group_id, 0.0)) < _RECONCILE_COOLDOWN_SECONDS:
        return service.store.get_group_snapshot(group_id, include_messages=include_messages)
    last_reconciled[group_id] = now
    return await service.reconcile_group(group_id, include_messages=include_messages)


def register_routes(context, service: BoostGroupService) -> None:
    router = context.router
    last_reconciled: dict[str, float] = {}

    @router.get("/api/workbench/executors")
    async def list_workbench_executors(include_external: bool = True):
        from cyrene.agents.executor_pool import list_executors

        return {"executors": [ex.to_public_dict() for ex in list_executors(include_external=bool(include_external))]}

    @router.get("/api/workbench/boost/groups")
    async def list_groups(owner_session_id: str = "", reconcile: bool = False):
        owner = str(owner_session_id or "").strip()
        if not owner:
            return JSONResponse({"error": "owner_session_id is required"}, status_code=400)
        groups = service.store.list_groups_for_owner(owner, include_messages=False)
        reconciled = []
        for g in groups:
            if g.get("status") not in {"completed", "cancelled"}:
                try:
                    updated = await _maybe_reconcile(service, last_reconciled, g["group_id"], include_messages=False, force=bool(reconcile))
                    reconciled.append(updated or g)
                except Exception:
                    reconciled.append(g)
            else:
                reconciled.append(g)
        return {"groups": reconciled, "max_concurrency": configured_max_concurrency()}

    @router.get("/api/workbench/boost/groups/{group_id}")
    async def get_group(group_id: str, reconcile: bool = False):
        snap = await _maybe_reconcile(service, last_reconciled, group_id, include_messages=True, force=bool(reconcile))
        if snap is None:
            return JSONResponse({"error": "Boost task group not found"}, status_code=404)
        return {"group": snap, "max_concurrency": configured_max_concurrency()}

    @router.post("/api/workbench/boost/groups/{group_id}/messages")
    async def post_group_message(group_id: str, body: dict = Body(...)):
        try:
            content = str(body.get("content") or "").strip()
            targets = body.get("targets")
            if isinstance(targets, str):
                targets = [targets]
            result = await service.user_message(
                group_id,
                content,
                targets=targets,
                client_request_id=str(body.get("client_request_id") or body.get("clientRequestId") or "").strip(),
            )
            return result
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @router.post("/api/workbench/boost/groups/{group_id}/tasks/{task_key}/retry")
    async def retry_task(group_id: str, task_key: str, body: dict = Body(default={})):
        group = service.store.get_group(group_id)
        if group is None:
            return JSONResponse({"error": "Boost task group not found"}, status_code=404)
        try:
            req_id = str((body or {}).get("client_request_id") or f"ui_retry_{task_key}_{group['updated_at']}")
            res = await service.control(
                group["owner_session_id"],
                {"group_id": group_id, "action": "retry", "task_key": task_key, "message": str((body or {}).get("message") or "")},
                effect=req_id,
                workspace=group["workspace_path"],
            )
            return {"ok": True, **res, "group": service.store.get_group_snapshot(group_id)}
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @router.post("/api/workbench/boost/groups/{group_id}/tasks/{task_key}/stop")
    async def stop_task(group_id: str, task_key: str, body: dict = Body(default={})):
        group = service.store.get_group(group_id)
        if group is None:
            return JSONResponse({"error": "Boost task group not found"}, status_code=404)
        try:
            req_id = str((body or {}).get("client_request_id") or f"ui_stop_task_{task_key}_{group['updated_at']}")
            res = await service.control(
                group["owner_session_id"],
                {"group_id": group_id, "action": "stop_task", "task_key": task_key},
                effect=req_id,
                workspace=group["workspace_path"],
            )
            return {"ok": True, **res, "group": service.store.get_group_snapshot(group_id)}
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @router.post("/api/workbench/boost/groups/{group_id}/stop")
    async def stop_group(group_id: str, body: dict = Body(default={})):
        group = service.store.get_group(group_id)
        if group is None:
            return JSONResponse({"error": "Boost task group not found"}, status_code=404)
        try:
            req_id = str((body or {}).get("client_request_id") or f"ui_stop_group_{group['updated_at']}")
            res = await service.control(
                group["owner_session_id"],
                {"group_id": group_id, "action": "stop_group"},
                effect=req_id,
                workspace=group["workspace_path"],
            )
            return {"ok": True, **res, "group": service.store.get_group_snapshot(group_id)}
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @router.post("/api/workbench/boost/groups/{group_id}/tasks/{task_key}/approval")
    async def answer_approval(group_id: str, task_key: str, body: dict = Body(...)):
        try:
            return await service.answer_approval(
                group_id,
                task_key,
                question_id=str(body.get("question_id") or "").strip(),
                answer=str(body.get("answer") or "").strip(),
                client_request_id=str(body.get("client_request_id") or "").strip(),
            )
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @router.post("/api/workbench/boost/groups/{group_id}/tasks/{task_key}/reassign")
    async def reassign_task(group_id: str, task_key: str, body: dict = Body(...)):
        group = service.store.get_group(group_id)
        if group is None:
            return JSONResponse({"error": "Boost task group not found"}, status_code=404)
        try:
            executor_id = str((body or {}).get("executor_id") or (body or {}).get("executorId") or "").strip()
            if not executor_id:
                raise ValueError("executor_id is required")
            req_id = str((body or {}).get("client_request_id") or f"ui_reassign_{task_key}_{executor_id}_{group['updated_at']}")
            res = await service.control(
                group["owner_session_id"],
                {
                    "group_id": group_id,
                    "action": "reassign",
                    "task_key": task_key,
                    "executor_id": executor_id,
                    "message": str((body or {}).get("message") or ""),
                },
                effect=req_id,
                workspace=group["workspace_path"],
            )
            return {"ok": True, **res, "group": service.store.get_group_snapshot(group_id)}
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @router.post("/api/workbench/boost/groups/{group_id}/tasks/{task_key}/merge")
    async def merge_task(group_id: str, task_key: str, body: dict = Body(default={})):
        group = service.store.get_group(group_id)
        if group is None:
            return JSONResponse({"error": "Boost task group not found"}, status_code=404)
        try:
            req_id = str((body or {}).get("client_request_id") or f"ui_merge_{task_key}_{group['updated_at']}")
            res = await service.control(
                group["owner_session_id"],
                {"group_id": group_id, "action": "merge", "task_key": task_key},
                effect=req_id,
                workspace=group["workspace_path"],
            )
            return {"ok": True, **res, "group": service.store.get_group_snapshot(group_id)}
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @router.post("/api/workbench/boost/groups/{group_id}/commander")
    async def switch_commander(group_id: str, body: dict = Body(...)):
        group = service.store.get_group(group_id)
        if group is None:
            return JSONResponse({"error": "Boost task group not found"}, status_code=404)
        try:
            executor_id = str((body or {}).get("executor_id") or (body or {}).get("executorId") or "").strip()
            if not executor_id:
                raise ValueError("executor_id is required")
            req_id = str((body or {}).get("client_request_id") or f"ui_cmd_{executor_id}_{group['updated_at']}")
            res = await service.control(
                group["owner_session_id"],
                {"group_id": group_id, "action": "set_commander", "executor_id": executor_id},
                effect=req_id,
                workspace=group["workspace_path"],
            )
            return {"ok": True, **res, "group": service.store.get_group_snapshot(group_id)}
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
