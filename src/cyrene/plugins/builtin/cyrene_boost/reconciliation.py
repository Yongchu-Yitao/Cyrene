"""Read worker evidence without holding the Boost scheduler lock."""

from .stopping import ACTIVE


def latest_input(sm, sid):
    latest = getattr(getattr(sm, "store", None), "latest_message", None)
    return (latest(sid) if callable(latest) else None) or {}


def worker_evidence(sm, task):
    host, sid = sm.host, task["session_id"]
    state = task["status"]
    # Do not deserialize a large conversation just to poll a live worker.
    port = getattr(host, "port", None)
    manager = getattr(port(), "run_manager", None) if callable(port) else None
    run = manager.get(sid) if callable(getattr(manager, "get", None)) else None
    if run is not None:
        if state == "stopping" or run.status != "running":
            return None
        return {"status": "running", "run_id": run.run_id}
    live = host.status(sid) if callable(getattr(host, "status", None)) else ""
    if live == "finishing":
        return None
    if state == "stopping":
        # A timed-out stop needs positive confirmation, including the queue
        # pause. A stale checkpoint alone cannot confirm a remote stop.
        if live not in {"idle", "stopped", "completed", "cancelled", "failed"}:
            return None
        if callable(getattr(host, "remote", None)) and host.remote(sid) and live != "stopped":
            return None
        record = sm.store.session(sid)
        if record and record["paused"]:
            return {"status": "stopped"}
        return None

    latest = latest_input(sm, sid)
    if state == "starting" and latest.get("status") == "queued":
        return None
    if live in {"running", "resumed", "queued", "starting"}:
        check = getattr(host, "interrupted_run", None)
        if not callable(check):
            return {"status": live}
        checkpoint = host.checkpoint(sid) or {}
        if not check(sid, checkpoint):
            if manager is not None and not (host.chat_metadata(sid) or {}).get("workDevice"):
                if latest.get("status") == "failed" and state in ACTIVE:
                    return {"status": "failed", "phase": "delivery", "message_id": latest["id"],
                            "error": latest.get("error")}
                return None
            return {"status": live}
        if state == "failed":
            return None
        if latest.get("status") == "queued":
            return None
        return {"status": "failed", "node_id": "interrupted:" + checkpoint["run_id"],
                "error": "进程重启中断了任务，可在原会话重试并保留已有成果。"}

    cp = host.checkpoint(sid) or {}
    status = cp.get("status")
    if (latest.get("status") == "failed" and state in ACTIVE
            and (status not in {"completed", "awaiting_user"}
                 or cp.get("node_id") == task["usage"].get("resume_baseline_node_id"))):
        return {"status": "failed", "phase": "delivery", "message_id": latest["id"],
                "error": latest.get("error"), "node_id": "delivery:" + latest["id"]}
    if status not in {"completed", "failed", "awaiting_user", "cancelled"} or status == state:
        return None
    if state == "failed" and status != "completed":
        return None
    node_id = cp.get("node_id")
    if node_id and callable(getattr(host, "notification", None)):
        return host.notification(sid, node_id) or cp
    return cp
