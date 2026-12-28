"""BoostGroupService: DAG task-group scheduler, concurrency pool, command-group router, and recovery."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
from pathlib import Path
import re
from typing import Any

from cyrene.agents.builtin import normalize_agent_binding
from cyrene.agents.executor_pool import executor_agent_binding, resolve_executor
from cyrene.agents.permission_policy import normalize_permission_policy
from cyrene.agents.worktree_manager import WorktreeLease, find_git_repo_root, get_worktree_manager
from cyrene.platform import settings_store
from cyrene.workbench.chat.chat_events import publish_chat_changed

from .reconciliation import latest_input, worker_evidence
from .stopping import ACTIVE, cancel_task, stop_workers, stopping_group
from .store import BoostStore, utc_now_iso

logger = logging.getLogger(__name__)

DEFAULT_MAX_CONCURRENCY = 4
MIN_CONCURRENCY = 1
MAX_CONCURRENCY = 12
MAX_ASKS_PER_TASK = 6
BOOST_WORKER_MESSAGE_KIND = "boost_worker_message"

VALID_ROLES = frozenset({"api", "ui", "metrics", "verify", "general"})


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def configured_max_concurrency() -> int:
    try:
        raw = int(settings_store.get("boost_max_concurrency", DEFAULT_MAX_CONCURRENCY))
    except (TypeError, ValueError):
        raw = DEFAULT_MAX_CONCURRENCY
    return max(MIN_CONCURRENCY, min(MAX_CONCURRENCY, raw))


def configured_allow_external_agents_default() -> bool:
    return bool(settings_store.get("boost_allow_external_agents_default", False))


def configured_worktree_isolation_enabled() -> bool:
    raw = settings_store.get("boost_worktree_isolation_enabled", True)
    if raw is None:
        return True
    return bool(raw)


def _sanitize_key(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(raw or "").strip().lower()).strip("_")
    return (cleaned or fallback)[:48]


def _validate_dag(task_specs: list[dict[str, Any]], known_keys: set[str]) -> None:
    adj: dict[str, list[str]] = {}
    for spec in task_specs:
        key = spec["task_key"]
        raw_deps = list(spec.get("depends_on") or [])
        for dep in raw_deps:
            if dep == key:
                raise ValueError(f"Task '{key}' cannot depend on itself")
            if dep not in known_keys:
                raise ValueError(f"Task '{key}' depends on unknown task '{dep}'")
        adj[key] = raw_deps

    state: dict[str, int] = {}

    def visit(node: str) -> None:
        st = state.get(node, 0)
        if st == 1:
            raise ValueError(f"Dependency cycle detected involving task '{node}'")
        if st == 2:
            return
        state[node] = 1
        for dep in adj.get(node, []):
            if dep in adj:
                visit(dep)
        state[node] = 2

    for key in adj:
        visit(key)


def _assert_command_delivered(res: Any, action_label: str) -> None:
    """Reject blocked / unqueued session_management command responses (e.g. work_device_mismatch)."""
    if not isinstance(res, dict):
        return
    if (
        res.get("status") in {"blocked", "failed", "cancelled"}
        or res.get("update_queued") is False
        or str(res.get("reason") or "") == "work_device_mismatch"
    ):
        detail = str(res.get("message") or res.get("error") or res.get("reason") or f"{action_label} blocked").strip()
        raise ValueError(detail)


def _extract_preview_paths(text: str) -> dict[str, Any]:
    """Extract desktop/mobile preview paths or HTML preview references from a UI task reply."""
    if not text:
        return {}
    paths = re.findall(r"(?:[A-Za-z0-9_./-]+\.(?:png|jpg|jpeg|webp|html))", text)
    if not paths:
        return {}
    desktop = next((p for p in paths if any(k in p.lower() for k in ("desktop", "1280", "wide"))), "")
    mobile = next((p for p in paths if any(k in p.lower() for k in ("mobile", "390", "narrow", "phone"))), "")
    if not desktop and paths:
        desktop = paths[0]
    return {"desktop": desktop, "mobile": mobile, "artifacts": list(dict.fromkeys(paths))[:6]}


def _run_on_owner_loop(method):
    """Marshal Boost service operations onto the long-lived application event loop."""

    @functools.wraps(method)
    async def wrapper(self: "BoostGroupService", *args, **kwargs):
        target_loop = self._resolve_owner_loop()
        if target_loop is None or asyncio.get_running_loop() is target_loop:
            return await method(self, *args, **kwargs)
        return await asyncio.wrap_future(
            asyncio.run_coroutine_threadsafe(method(self, *args, **kwargs), target_loop)
        )

    return wrapper


class BoostGroupService:
    def __init__(self, directory: str | Path, session_management_provider):
        self.store = BoostStore(Path(directory) / "boost.sqlite3")
        self._sm_provider = session_management_provider
        self.loop: asyncio.AbstractEventLoop | None = None
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None
        self._stops: dict[str, asyncio.Task] = {}
        self._monitor: asyncio.Task | None = None

    def _stop_finished(self, group_id, job):
        self._stops.pop(group_id, None)
        if not job.cancelled():
            job.exception()  # Retrieve failures even when the caller has gone away.

    async def _monitor_active_groups(self):
        while True:
            try:
                for group_id in await asyncio.to_thread(self.store.active_group_ids):
                    try:
                        await self.reconcile_group(group_id, include_messages=False)
                    except Exception:
                        logger.exception("Boost reconciliation failed for %s", group_id)
            except Exception:
                logger.exception("Unable to list active Boost groups")
            await asyncio.sleep(15)

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self._lock = asyncio.Lock()
        self._lock_loop = self.loop
        self._monitor = asyncio.create_task(self._monitor_active_groups(), name="boost-reconcile")

    async def stop(self) -> None:
        if self._monitor:
            self._monitor.cancel()
            await asyncio.gather(self._monitor, return_exceptions=True)
            self._monitor = None
        if self._stops:
            await asyncio.gather(*self._stops.values(), return_exceptions=True)
        self.loop = None
        self._lock = None
        self._lock_loop = None

    def _resolve_owner_loop(self) -> asyncio.AbstractEventLoop | None:
        if self.loop is not None and not self.loop.is_closed():
            return self.loop
        try:
            sm = self._sm_provider() if callable(self._sm_provider) else self._sm_provider
            sm_loop = getattr(sm, "loop", None)
            if sm_loop is not None and not sm_loop.is_closed():
                return sm_loop
        except Exception:
            pass
        return None

    def _get_lock(self) -> asyncio.Lock:
        running = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not running:
            self._lock = asyncio.Lock()
            self._lock_loop = running
        return self._lock

    def _sm(self):
        sm = self._sm_provider() if callable(self._sm_provider) else self._sm_provider
        if sm is None:
            raise RuntimeError("session_management service is unavailable")
        if hasattr(sm, "add_task_event_observer"):
            sm.add_task_event_observer(self.handle_task_event)
        return sm

    def _port(self):
        return self._sm().host.port()

    def _owner_chat(self, owner_session_id: str) -> dict[str, Any]:
        sm = self._sm()
        chat = sm.host.chat(owner_session_id)
        if not chat:
            raise ValueError(f"Owner session not found: {owner_session_id}")
        return chat

    @staticmethod
    def _admission_status(result):
        # A successful enqueue reserves capacity until the worker is admitted.
        if result.get("status") in {"idle", "queued", "starting"}:
            return "starting"
        return "running"

    def _commander_label(self, owner_kind: str) -> str:
        return "主助理" if owner_kind == "personal-assistant" else "当前 Agent"

    async def _publish(self, group: dict[str, Any], change: str = "boost_group_updated") -> None:
        try:
            await publish_chat_changed(
                group["owner_session_id"],
                group.get("project_id", ""),
                change,
                group_id=group["group_id"],
            )
        except Exception:
            logger.exception("Failed to publish Boost SSE event for %s", group.get("group_id"))

    def _add_pending_peer_asker(self, group_id: str, target_key: str, asker_key: str) -> None:
        target = self.store.get_task(group_id, target_key)
        if not target:
            return
        usage = dict(target.get("usage") or {})
        pending = list(usage.get("pending_peer_askers") or [])
        if asker_key not in pending:
            pending.append(asker_key)
            usage["pending_peer_askers"] = pending
            self.store.update_task(group_id, target_key, usage=usage)

    def _clear_pending_peer_asker(self, group_id: str, target_key: str, asker_key: str) -> None:
        target = self.store.get_task(group_id, target_key)
        if not target:
            return
        usage = dict(target.get("usage") or {})
        pending = [k for k in (usage.get("pending_peer_askers") or []) if k != asker_key]
        if pending != list(usage.get("pending_peer_askers") or []):
            usage["pending_peer_askers"] = pending
            self.store.update_task(group_id, target_key, usage=usage)

    def _pop_pending_peer_askers(self, group_id: str, target_key: str) -> list[str]:
        target = self.store.get_task(group_id, target_key)
        if not target:
            return []
        usage = dict(target.get("usage") or {})
        pending = list(usage.get("pending_peer_askers") or [])
        if pending:
            usage["pending_peer_askers"] = []
            self.store.update_task(group_id, target_key, usage=usage)
        return pending

    async def _record_resume_baseline(self, group_id: str, task_key: str, session_id: str) -> None:
        """Snapshot the session's pre-resume checkpoint so neither reconcile nor delayed events replay old state."""
        target = self.store.get_task(group_id, task_key)
        if not target or not session_id:
            return
        cp: dict[str, Any] = {}
        try:
            host = getattr(self._sm(), "host", None)
            if host is not None and callable(getattr(host, "checkpoint", None)):
                raw = await asyncio.to_thread(host.checkpoint, session_id)
                if isinstance(raw, dict):
                    cp = raw
        except Exception:
            cp = {}
        usage = dict(target.get("usage") or {})
        usage["resume_baseline_node_id"] = str(cp.get("node_id") or usage.get("last_event_node_id") or "")
        usage["resume_baseline_run_id"] = str(cp.get("run_id") or usage.get("last_event_run_id") or "")
        usage["resume_baseline_status"] = str(cp.get("status") or target.get("status") or "")
        usage["resumed_at"] = utc_now_iso()
        prior_run = usage["resume_baseline_run_id"]
        if prior_run and usage["resume_baseline_status"] != "awaiting_user":
            retired = list(usage.get("retired_runs") or [])
            if prior_run not in retired:
                usage["retired_runs"] = [*retired, prior_run][-24:]
        self.store.update_task(group_id, task_key, usage=usage)

    def _record_event_checkpoint(self, group_id: str, task_key: str, event: dict[str, Any]) -> None:
        """Persist processed event identity for dedupe and clear any prior resume baseline."""
        status = str(event.get("status") or "")
        node_id = str(event.get("node_id") or "")
        run_id = str(event.get("run_id") or "")
        pq = event.get("pending_question") or {}
        qid = str(pq.get("id") or "") if isinstance(pq, dict) else ""
        target = self.store.get_task(group_id, task_key)
        if not target:
            return
        usage = dict(target.get("usage") or {})
        changed = False
        if node_id and usage.get("last_event_node_id") != node_id:
            usage["last_event_node_id"] = node_id
            changed = True
        if run_id and usage.get("last_event_run_id") != run_id:
            usage["last_event_run_id"] = run_id
            changed = True
        if node_id:
            seen_nodes = list(usage.get("processed_node_ids") or [])
            if node_id not in seen_nodes:
                seen_nodes.append(node_id)
                usage["processed_node_ids"] = seen_nodes[-24:]
                changed = True
        ev_token = node_id or qid or run_id
        if status and ev_token:
            ev_key = f"{status}:{ev_token}"
            seen_keys = list(usage.get("processed_event_keys") or [])
            if ev_key not in seen_keys:
                seen_keys.append(ev_key)
                usage["processed_event_keys"] = seen_keys[-24:]
                changed = True
        for key in ("resume_baseline_node_id", "resume_baseline_run_id", "resume_baseline_status"):
            if usage.pop(key, None) is not None:
                changed = True
        if changed:
            self.store.update_task(group_id, task_key, usage=usage)

    @staticmethod
    def _is_stale_or_duplicate_event(task: dict[str, Any], event: dict[str, Any] | None) -> bool:
        """Unified staleness/dedupe check shared by handle_task_event and reconcile_group.
        When node_id is present and NEW, a shared run_id (e.g. approval resume continuing the same run)
        is NOT treated as stale."""
        if not isinstance(event, dict):
            return True
        usage = task.get("usage") or {}
        ev_status = str(event.get("status") or "")
        ev_node = str(event.get("node_id") or "")
        ev_run = str(event.get("run_id") or "")
        pq = event.get("pending_question") or {}
        ev_qid = str(pq.get("id") or "") if isinstance(pq, dict) else ""

        base_node = str(usage.get("resume_baseline_node_id") or "")
        base_run = str(usage.get("resume_baseline_run_id") or "")
        seen_nodes = set(usage.get("processed_node_ids") or [])
        seen_keys = set(usage.get("processed_event_keys") or [])

        if ev_run and ev_run in usage.get("retired_runs", ()):
            return True
        if ev_node:
            if ev_node in seen_nodes:
                return True
            if base_node and ev_node == base_node:
                return True
            return False

        # Fallback when node_id is absent
        if ev_status and (ev_qid or ev_run):
            if f"{ev_status}:{ev_qid or ev_run}" in seen_keys:
                return True
        if ev_run and base_run and ev_run == base_run:
            return True
        return False

    @staticmethod
    def _is_stale_checkpoint(task: dict[str, Any], cp: dict[str, Any] | None) -> bool:
        return BoostGroupService._is_stale_or_duplicate_event(task, cp)

    def _sync_group_status_locked(self, group_id: str) -> str:
        """Single source of truth for non-terminal group status ('running' vs 'blocked')."""
        group = self.store.get_group_snapshot(group_id, include_messages=False)
        if not group:
            return ""
        cur = str(group.get("status") or "")
        if cur in {"completed", "cancelled"}:
            return cur
        delegated = [t for t in group.get("tasks") or [] if not t.get("is_self_work")]
        has_blocker = any(t.get("status") in {"failed", "awaiting_user", "stopping"} for t in delegated)
        desired = "blocked" if has_blocker else "running"
        if cur != desired:
            self.store.update_group(group_id, status=desired)
        return desired

    @staticmethod
    def _effective_cap(group: dict[str, Any]) -> int:
        # effective_concurrency is a projection. Reusing it as a ceiling
        # would permanently clamp groups created under a lower setting.
        limit = configured_max_concurrency()
        requested = int(group.get("requested_concurrency") or 0)
        return min(requested, limit) if requested > 0 else limit

    def _refresh_cap_locked(self, group: dict[str, Any]) -> int:
        cap = self._effective_cap(group)
        if cap != group["effective_concurrency"]:
            self.store.update_group(group["group_id"], effective_concurrency=cap)
            group["effective_concurrency"] = cap
        return cap

    @_run_on_owner_loop
    async def settings_changed(self, namespace: str, changed: tuple[str, ...]) -> None:
        if namespace != "runtime" or "boost_max_concurrency" not in changed:
            return
        for group_id in self.store.active_group_ids():
            try:
                async with self._get_lock():
                    group = self.store.get_group(group_id)
                    if not group or group["status"] not in {"running", "blocked"}:
                        continue
                    previous = group["effective_concurrency"]
                    cap = self._refresh_cap_locked(group)
                    # Shrinking a pool never interrupts already admitted work.
                    if cap > previous:
                        await self._schedule_locked(group_id, effect_prefix=f"capacity_{group_id}")
                    if cap != previous:
                        await self._publish(group)
            except Exception:
                # The setting has already been saved. Reconciliation retries
                # scheduling even if a particular group is temporarily offline.
                logger.exception("Could not refresh Boost capacity for %s", group_id)

    def _append_waiting_input(self, task: dict[str, Any], message: str) -> None:
        # A queued retry can already have a session. Sending directly to it
        # would bypass slot allocation and the dependency check.
        usage = dict(task["usage"])
        prior = usage.get("pending_resume_message") or task["brief"] or task["goal"]
        usage["pending_resume_message"] = f"{prior}\n\n{message}".strip()
        self.store.update_task(task["group_id"], task["task_key"], usage=usage)

    @staticmethod
    def _active_delegated_count(tasks: list[dict[str, Any]], *, exclude_key: str = "") -> int:
        return sum(
            1
            for t in tasks
            if not t.get("is_self_work")
            and t.get("task_key") != exclude_key
            and t.get("status") in ACTIVE
        )

    @staticmethod
    def _live_run_id(host: Any, session_id: str) -> str:
        port_fn = getattr(host, "port", None)
        if not callable(port_fn):
            return ""
        try:
            rm = getattr(port_fn(), "run_manager", None)
            active_run = rm.get(session_id) if rm is not None and callable(getattr(rm, "get", None)) else None
            return str(getattr(active_run, "run_id", "") or "")
        except Exception:
            return ""

    def _resolve_highest_effort(self, owner_chat: dict[str, Any]) -> str:
        """Return the highest legal reasoning effort for the owner's selected model."""
        from cyrene.core.plugin import application_plugin_service
        from cyrene.plugins.model_router import highest_selectable_reasoning_effort

        model_service = (
            application_plugin_service("model_configuration")
            or application_plugin_service("model_catalog")
        )
        candidates = []
        if model_service is not None and callable(getattr(model_service, "selectable_model_candidates", None)):
            try:
                candidates = list(model_service.selectable_model_candidates() or [])
            except Exception:
                candidates = []
        sel_id = str(owner_chat.get("modelSelectionId") or "").strip()
        sel_model = str(owner_chat.get("model") or "").strip()
        match = None
        for cand in candidates:
            if sel_id and str(cand.get("id") or "") == sel_id:
                match = cand
                break
            if sel_model and str(cand.get("model") or cand.get("name") or "") == sel_model:
                match = cand
                break
        if match is not None:
            has_explicit = "supportedReasoningEfforts" in match or "supported_reasoning_efforts" in match
            explicit_raw = (
                match.get("supportedReasoningEfforts")
                if "supportedReasoningEfforts" in match
                else match.get("supported_reasoning_efforts")
            )
            if has_explicit and isinstance(explicit_raw, list) and len(explicit_raw) == 0:
                return ""
            highest = highest_selectable_reasoning_effort(match)
            if highest:
                return highest
        elif sel_model or sel_id:
            highest = highest_selectable_reasoning_effort({"id": sel_id, "model": sel_model})
            if highest:
                return highest
        existing = str(owner_chat.get("reasoningEffort") or "").strip().lower()
        return existing if existing in {"high", "xhigh", "max"} else ("high" if match is None else "")

    def _resolve_workspace(self, owner_chat: dict[str, Any], fallback_workspace: str) -> str:
        override = str(owner_chat.get("workspaceOverride") or "").strip()
        if override:
            return override
        project_id = str(owner_chat.get("projectId") or "").strip()
        if project_id:
            try:
                port = self._port()
                project = port.service.projects.get(project_id) if hasattr(port.service, "projects") else None
                if isinstance(project, dict) and project.get("workspacePath"):
                    return str(project["workspacePath"]).strip()
            except Exception:
                pass
        return str(fallback_workspace or "").strip()

    def _ensure_no_other_active_group(self, owner_session_id: str, *, exclude_group_id: str = "") -> None:
        active_groups = self.store.list_groups_for_owner(owner_session_id, active_only=True)
        conflict = next(
            (g for g in active_groups if str(g.get("group_id") or "") != str(exclude_group_id or "")),
            None,
        )
        if conflict is not None:
            raise ValueError(
                f"An unfinished Boost task group already exists in this conversation: "
                f"'{conflict['title']}' ({conflict['group_id']}, status={conflict['status']}). "
                "Only one active Boost task group is allowed at a time. "
                "Steer or finish the existing group via boost_steer / boost_control / boost_deliver first."
            )

    @_run_on_owner_loop
    async def dispatch(
        self,
        owner_session_id: str,
        args: dict[str, Any],
        *,
        effect: str,
        workspace: str,
        trigger_run_id: str = "",
    ) -> dict[str, Any]:
        async with self._get_lock():
            receipt_key = f"boost_dispatch:{owner_session_id}:{effect}"
            fingerprint = _digest(args)
            replayed = self.store.replay_receipt(receipt_key, fingerprint)
            if replayed is not None:
                return replayed

            self._ensure_no_other_active_group(owner_session_id)
            owner_chat = self._owner_chat(owner_session_id)
            owner_kind = str(owner_chat.get("kind") or "chat")
            owner_binding = normalize_agent_binding(owner_chat.get("agent") if isinstance(owner_chat.get("agent"), dict) else None)
            default_allow = (
                bool(owner_chat.get("boostAllowExternalAgents"))
                if "boostAllowExternalAgents" in owner_chat
                else configured_allow_external_agents_default()
            )
            allow_external_agents = bool(
                args.get("allow_external_agents")
                or default_allow
                or not owner_binding.is_builtin
            )
            commander_executor_id = "cyrene" if owner_binding.is_builtin else (owner_binding.agent_id or owner_binding.installation_id)
            title = str(args.get("title") or "").strip()
            if not title:
                raise ValueError("Boost group title is required")
            raw_tasks = list(args.get("tasks") or [])
            if not raw_tasks:
                raise ValueError("Provide at least one task to dispatch")

            user_limit = configured_max_concurrency()
            requested_conc = int(args.get("concurrency") or 0)
            if requested_conc < 0:
                raise ValueError("concurrency must be >= 0")
            effective_conc = min(requested_conc, user_limit) if requested_conc > 0 else user_limit

            group_id = "boost_" + _digest([owner_session_id, effect])[:16]
            resolved_workspace = str(args.get("workspace_path") or self._resolve_workspace(owner_chat, workspace)).strip()
            resolved_effort = self._resolve_highest_effort(owner_chat)
            permission_mode = (
                "auto"
                if owner_kind == "personal-assistant"
                else str(owner_chat.get("permissionMode") or "default")
            )

            task_rows: list[dict[str, Any]] = []
            seen_keys: set[str] = set()

            self_work = args.get("self_work")
            if isinstance(self_work, dict) and str(self_work.get("name") or "").strip():
                if owner_kind == "personal-assistant":
                    raise ValueError("Personal assistant must delegate execution work instead of declaring self_work")
                sw_key = _sanitize_key(self_work.get("key") or self_work.get("name"), "self_work")
                seen_keys.add(sw_key)
                task_rows.append(
                    {
                        "task_id": f"{group_id}:{sw_key}",
                        "task_key": sw_key,
                        "name": str(self_work["name"]).strip()[:60],
                        "role": str(self_work.get("role") or "api").strip().lower()
                        if str(self_work.get("role") or "api").strip().lower() in VALID_ROLES
                        else "general",
                        "is_self_work": True,
                        "goal": str(self_work.get("goal") or "").strip(),
                        "files": [str(f).strip() for f in (self_work.get("files") or []) if str(f).strip()],
                        "deliverable": str(self_work.get("deliverable") or "").strip(),
                        "criteria": str(self_work.get("criteria") or "").strip(),
                        "depends_on": [_sanitize_key(d, "") for d in (self_work.get("depends_on") or []) if str(d).strip()],
                        "brief": str(self_work.get("brief") or "").strip(),
                        "status": "running",
                    }
                )

            for idx, item in enumerate(raw_tasks):
                name = str(item.get("name") or "").strip()
                if not name:
                    raise ValueError(f"Task #{idx + 1} requires a nonempty name")
                key = _sanitize_key(item.get("key") or name, f"task_{idx + 1}")
                if key in seen_keys:
                    raise ValueError(f"Duplicate task key: '{key}'")
                seen_keys.add(key)
                role = str(item.get("role") or "general").strip().lower()
                if role not in VALID_ROLES:
                    role = "general"
                deps = [_sanitize_key(d, "") for d in (item.get("depends_on") or []) if str(d).strip()]
                raw_executor = str(item.get("executor_id") or item.get("agent") or "cyrene").strip()
                resolved_ex = resolve_executor(raw_executor, include_external=allow_external_agents)
                if resolved_ex is None:
                    if not allow_external_agents and resolve_executor(raw_executor, include_external=True) is not None:
                        raise ValueError(
                            f"External agent '{raw_executor}' is disabled for this Boost run. "
                            "Enable external agents in Boost settings or assign to 'cyrene'."
                        )
                    raise ValueError(f"Unknown or unavailable agent executor: '{raw_executor}'")
                inspect_of = _sanitize_key(item.get("inspect_worktree_of") or "", "")
                raw_policy = str(item.get("permission_policy") or "").strip()
                policy = (
                    normalize_permission_policy(raw_policy)
                    if raw_policy
                    else ("auto_read_only" if inspect_of else resolved_ex.default_permission_policy)
                )
                task_rows.append(
                    {
                        "task_id": f"{group_id}:{key}",
                        "task_key": key,
                        "name": name[:60],
                        "role": role,
                        "is_self_work": False,
                        "goal": str(item.get("goal") or "").strip(),
                        "files": [str(f).strip() for f in (item.get("files") or []) if str(f).strip()],
                        "deliverable": str(item.get("deliverable") or "").strip(),
                        "criteria": str(item.get("criteria") or "").strip(),
                        "depends_on": deps,
                        "brief": str(item.get("brief") or item.get("goal") or "").strip(),
                        "status": "waiting_deps" if deps else "queued",
                        "executor_id": resolved_ex.executor_id,
                        "executor_name": resolved_ex.display_name,
                        "agent_binding": executor_agent_binding(resolved_ex),
                        "inspect_worktree_of": inspect_of,
                        "permission_policy": policy,
                    }
                )

            _validate_dag(task_rows, seen_keys)

            group_data = {
                "group_id": group_id,
                "owner_session_id": owner_session_id,
                "trigger_run_id": trigger_run_id,
                "owner_kind": owner_kind,
                "project_id": str(owner_chat.get("projectId") or ""),
                "workspace_path": resolved_workspace,
                "work_device": owner_chat.get("workDevice") or {"device_id": "local"},
                "permission_mode": permission_mode,
                "reasoning_effort": resolved_effort,
                "title": title[:200],
                "contract": str(args.get("contract") or "").strip(),
                "self_work": self_work if isinstance(self_work, dict) else {},
                "status": "running",
                "requested_concurrency": requested_conc,
                "effective_concurrency": effective_conc,
                "allow_external_agents": allow_external_agents,
                "commander_executor_id": commander_executor_id,
            }
            self.store.create_group(group_data, task_rows)

            # Record concise commander dispatch turn in Command Group stream
            # (full technical contract lives on group.contract and renders collapsible in UI).
            by_key_local = {t["task_key"]: t for t in task_rows}
            delegated_rows = [t for t in task_rows if not t["is_self_work"]]
            dispatch_lines = []
            if group_data["self_work"]:
                dispatch_lines.append(f"我亲自实现 **{group_data['self_work'].get('name')}**，按约定契约并行推进：")
            else:
                dispatch_lines.append(f"拆分为 {len(delegated_rows)} 项任务并约定契约，并行推进：")
            for t in delegated_rows:
                dep_names = [by_key_local[d]["name"] if d in by_key_local else d for d in t["depends_on"]]
                dep_note = f"（等待：{' + '.join(dep_names)}）" if dep_names else ""
                dispatch_lines.append(f"@{t['name']} {t['goal'] or t['brief'][:80]}{dep_note}")
            self.store.append_message(
                group_id,
                message_id=f"boost_msg_{_digest([group_id, 'dispatch'])[:16]}",
                sender_kind="commander",
                sender_key="commander",
                sender_name=self._commander_label(owner_kind),
                msg_kind="dispatch",
                target_keys=[t["task_key"] for t in delegated_rows],
                content="\n".join(dispatch_lines),
                receipt_text="",
                metadata={"is_initial_dispatch": True},
            )

            try:
                started = await self._schedule_locked(group_id, effect_prefix=effect)
            except Exception:
                snap_err = self.store.get_group_snapshot(group_id, include_messages=False) or {}
                any_created = any(
                    not t.get("is_self_work") and bool(t.get("session_id"))
                    for t in snap_err.get("tasks") or []
                )
                if not any_created:
                    self.store.delete_group(group_id)
                else:
                    self._sync_group_status_locked(group_id)
                raise
            snapshot = self.store.get_group_snapshot(group_id) or {}
            response = {
                "group_id": group_id,
                "status": snapshot.get("status", "running"),
                "effective_concurrency": effective_conc,
                "user_max_concurrency": user_limit,
                "reasoning_effort": resolved_effort,
                "started_tasks": started,
                "tasks": [
                    {
                        "key": t["task_key"],
                        "name": t["name"],
                        "role": t["role"],
                        "executor_id": t.get("executor_id", "cyrene"),
                        "executor_name": t.get("executor_name", "Cyrene"),
                        "status": t["status"],
                        "is_self_work": t["is_self_work"],
                        "session_id": t["session_id"],
                    }
                    for t in snapshot.get("tasks", [])
                ],
            }
            self.store.save_receipt(receipt_key, fingerprint, response)
            await self._publish(snapshot)
            return response

    async def _schedule_locked(self, group_id: str, *, effect_prefix: str = "sched") -> list[str]:
        """Promote ready DAG tasks and start queued tasks up to effective_concurrency."""
        group = self.store.get_group_snapshot(group_id)
        if not group or group["status"] in {"cancelled", "completed"} or stopping_group(group):
            return []

        tasks = group["tasks"]
        by_key = {t["task_key"]: t for t in tasks}
        completed_keys = {t["task_key"] for t in tasks if t["status"] == "completed"}

        # 1. Promote waiting_deps -> queued when all upstream deps are completed
        newly_ready: list[dict[str, Any]] = []
        for t in tasks:
            if t["is_self_work"] or t["status"] != "waiting_deps":
                continue
            if all(dep in completed_keys for dep in t["depends_on"]):
                self.store.update_task(group_id, t["task_key"], status="queued")
                t["status"] = "queued"
                newly_ready.append(t)

        # 2. Count active non-self-work workers
        running_count = self._active_delegated_count(tasks)
        if running_count >= self._refresh_cap_locked(group):
            return []

        started_keys: list[str] = []
        active_constraint = group.get("active_constraint")
        constraint_ver = int(active_constraint["version"]) if active_constraint else 0
        sm = self._sm()

        for t in tasks:
            if t["is_self_work"] or t["status"] != "queued":
                continue
            if running_count >= self._refresh_cap_locked(group):
                break

            queued_resume_msg = str(t["usage"].get("pending_resume_message") or "").strip()

            # Assemble kickoff prompt with upstream summaries & latest @all constraint
            parts = [queued_resume_msg or t["brief"] or t["goal"]]
            if t["depends_on"]:
                upstream_notes = []
                for dep_key in t["depends_on"]:
                    dep = by_key.get(dep_key)
                    if dep and dep.get("latest_summary"):
                        upstream_notes.append(f"- {dep['name']} ({dep_key}): {dep['latest_summary']}")
                if upstream_notes:
                    parts.append("Upstream completed results:\n" + "\n".join(upstream_notes))
            if active_constraint:
                parts.append(f"Active shared constraint (@all v{constraint_ver}): {active_constraint['text']}")
            message = "\n\n".join(p for p in parts if p)

            if t["session_id"]:
                await self._record_resume_baseline(group_id, t["task_key"], t["session_id"])
                res = await sm.command(
                    group["owner_session_id"],
                    "session_send_message",
                    {
                        "session_id": t["session_id"],
                        "message": message,
                        "agent_message_kind": BOOST_WORKER_MESSAGE_KIND,
                    },
                    f"{effect_prefix}:resume:{t['task_key']}:{t['retry_count']}:{_digest(message)[:8]}",
                    group["workspace_path"],
                )
                try:
                    _assert_command_delivered(res, f"resume task '{t['name']}'")
                except ValueError as exc:
                    self.store.update_task(
                        group_id,
                        t["task_key"],
                        status="failed",
                        error=str(exc)[:1000],
                    )
                    self._sync_group_status_locked(group_id)
                    continue
                session_id = t["session_id"]
            else:
                task_workspace = group["workspace_path"]
                inspect_of = str(t.get("inspect_worktree_of") or "").strip()
                worktree_updates: dict[str, Any] = {}
                if inspect_of and inspect_of in by_key and by_key[inspect_of].get("worktree_path"):
                    task_workspace = by_key[inspect_of]["worktree_path"]
                elif t.get("worktree_path"):
                    task_workspace = t["worktree_path"]
                elif (
                    configured_worktree_isolation_enabled()
                    and t.get("role") in {"api", "ui", "general", "metrics"}
                    and group.get("workspace_path")
                    and (group.get("work_device") or {}).get("device_id", "local") == "local"
                ):
                    lease = await get_worktree_manager().create(
                        group["workspace_path"],
                        group_id,
                        t["task_key"],
                    )
                    if lease.is_isolated:
                        task_workspace = lease.worktree_path
                        worktree_updates = {
                            "worktree_path": lease.worktree_path,
                            "branch_name": lease.branch_name,
                            "base_commit": lease.base_commit,
                            "merge_status": "isolated",
                        }
                        self.store.update_task(group_id, t["task_key"], **worktree_updates)
                        t.update(worktree_updates)

                create_args: dict[str, Any] = {
                    "title": f"[{group['title']}] {t['name']}"[:80],
                    "workspace_path": task_workspace,
                    "message": message,
                    "permission_mode": group["permission_mode"],
                    "reasoning_effort": group["reasoning_effort"],
                    "boost_group_id": group_id,
                    "boost_task_key": t["task_key"],
                }
                if t.get("executor_id"):
                    create_args["executor_id"] = t["executor_id"]
                if isinstance(t.get("agent_binding"), dict) and t["agent_binding"]:
                    create_args["agent_binding"] = t["agent_binding"]
                if t.get("permission_policy"):
                    create_args["permission_policy"] = t["permission_policy"]

                res = await sm.command(
                    group["owner_session_id"],
                    "session_create",
                    create_args,
                    f"{effect_prefix}:start:{group_id}:{t['task_key']}:{t.get('executor_id', 'cyrene')}",
                    task_workspace,
                )
                _assert_command_delivered(res, f"start task '{t['name']}'")
                session_id = str((res or {}).get("session_id") or "")
                if not session_id:
                    raise ValueError(f"Failed creating worker session for task '{t['name']}'")

            task_updates: dict[str, Any] = {
                "session_id": session_id,
                "status": self._admission_status(res),
                "error": "",
                "constraint_version_applied": constraint_ver,
            }
            if queued_resume_msg:
                current = self.store.get_task(group_id, t["task_key"])
                usage = dict(current["usage"])
                usage.pop("pending_resume_message", None)
                task_updates["usage"] = usage
            self.store.update_task(group_id, t["task_key"], **task_updates)
            started_keys.append(t["task_key"])
            running_count += 1

            if t in newly_ready:
                self.store.append_message(
                    group_id,
                    message_id=f"boost_msg_{_digest([group_id, 'handoff', t['task_key'], utc_now_iso()])[:16]}",
                    sender_kind="commander",
                    sender_key="commander",
                    sender_name=self._commander_label(group["owner_kind"]),
                    msg_kind="handoff",
                    target_keys=[t["task_key"]],
                    content=f"上游依赖已就绪，启动 @{t['name']}。",
                    receipt_text=f"已唤醒「{t['name']}」",
                )

        self._sync_group_status_locked(group_id)
        return started_keys

    @_run_on_owner_loop
    async def steer(
        self,
        owner_session_id: str,
        args: dict[str, Any],
        *,
        effect: str,
        workspace: str,
    ) -> dict[str, Any]:
        async with self._get_lock():
            receipt_key = f"boost_steer:{owner_session_id}:{effect}"
            fingerprint = _digest(args)
            replayed = self.store.replay_receipt(receipt_key, fingerprint)
            if replayed is not None:
                return replayed

            group_id = str(args.get("group_id") or "").strip()
            group = self.store.get_group_snapshot(group_id)
            if not group or group["owner_session_id"] != owner_session_id:
                raise ValueError(f"Boost group not found: {group_id}")
            if stopping_group(group):
                raise ValueError("Group stop in progress")
            message = str(args.get("message") or "").strip()
            if not message:
                raise ValueError("Steer message cannot be empty")
            kind = str(args.get("kind") or "instruction").strip().lower()
            raw_targets = args.get("targets") or []
            if isinstance(raw_targets, str):
                raw_targets = [raw_targets]
            targets = [str(t).strip() for t in raw_targets if str(t).strip()]
            if not targets:
                raise ValueError("Specify at least one target task key or 'all'")

            by_key = {t["task_key"]: t for t in group["tasks"]}
            sm = self._sm()
            woken: list[str] = []

            if "all" in targets or kind == "constraint":
                constraint = self.store.add_constraint(group_id, message, updated_by="commander")
                ver = constraint["version"]
                blocked_targets: list[str] = []
                for t in group["tasks"]:
                    if t["is_self_work"]:
                        continue
                    if t["status"] in {"running", "starting", "awaiting_user"} and t["session_id"]:
                        res = await sm.command(
                            owner_session_id,
                            "session_send_message",
                            {
                                "session_id": t["session_id"],
                                "message": f"[Shared group constraint @all v{ver}]\n{message}",
                                "agent_message_kind": BOOST_WORKER_MESSAGE_KIND,
                            },
                            f"{effect}:all:{t['task_key']}:v{ver}",
                            group["workspace_path"] or workspace,
                        )
                        try:
                            _assert_command_delivered(res, f"notify '{t['name']}'")
                        except ValueError:
                            blocked_targets.append(t["name"])
                            continue
                        self.store.update_task(group_id, t["task_key"], constraint_version_applied=ver)
                        woken.append(t["task_key"])
                receipt_text = f"已更新置顶 @全体 约束（v{ver}），通知 {len(woken)} 项运行中任务"
                if blocked_targets:
                    receipt_text += f"（{len(blocked_targets)} 项设备不匹配未送达）"
                target_keys = ["all"]
            else:
                target_keys = []
                queued_keys: list[str] = []
                for key in dict.fromkeys(targets):
                    t = by_key.get(key)
                    if t is None:
                        raise ValueError(f"Unknown task key '{key}' in group '{group_id}'")
                    target_keys.append(key)
                    if t["is_self_work"]:
                        # Commander marking its own self_work progress/completion
                        if args.get("mark_self_completed"):
                            self.store.update_task(group_id, key, status="completed", latest_summary=message[:400])
                        continue
                    if t["session_id"]:
                        if t["status"] in {"cancelled", "stopping"}:
                            raise ValueError("Stopped tasks require an explicit retry")
                        if t["status"] in {"queued", "waiting_deps"}:
                            self._append_waiting_input(t, f"[Commander {kind}]\n{message}")
                            queued_keys.append(key)
                            continue
                        reopening = t["status"] in {"completed", "failed"}
                        if group["status"] in {"completed", "cancelled"} and reopening:
                            self._ensure_no_other_active_group(owner_session_id, exclude_group_id=group_id)

                        # Handle awaiting_user formally via port.answer for clarifications
                        if t["status"] == "awaiting_user":
                            pq = t.get("pending_question") or {}
                            if not pq:
                                live_chat = sm.host.chat(t["session_id"]) if hasattr(sm, "host") else None
                                pq = (live_chat or {}).get("pendingQuestion") or {}
                            pq_id = str(pq.get("id") or "").strip()
                            pq_kind = str(pq.get("kind") or "clarification").strip()
                            requires_human = bool(pq.get("requires_human") or pq.get("requiresHuman") or pq_kind != "clarification")
                            if pq_id and requires_human:
                                raise ValueError(
                                    f"Task '{t['name']}' is waiting for human permission approval; "
                                    "commander cannot approve it via boost_steer."
                                )
                            if pq_id:
                                await self._record_resume_baseline(group_id, key, t["session_id"])
                                await self._port().answer(
                                    t["session_id"],
                                    {
                                        "question_id": pq_id,
                                        "answer": message,
                                        "clientRequestId": f"boost_clarify_ans_{_digest([group_id, key, pq_id, effect])[:16]}",
                                        "background": True,
                                    },
                                )
                                self.store.update_task(group_id, key, status="running", pending_question={}, error="")
                                woken.append(key)
                                continue

                        # Enforce concurrency cap when reopening a non-active worker
                        if reopening:
                            fresh_group = self.store.get_group_snapshot(group_id, include_messages=False) or group
                            active_now = self._active_delegated_count(fresh_group["tasks"], exclude_key=key)
                            if active_now >= self._refresh_cap_locked(fresh_group):
                                usage = dict((self.store.get_task(group_id, key) or t).get("usage") or {})
                                usage["pending_resume_message"] = f"[Commander {kind}]\n{message}"
                                self.store.update_task(group_id, key, status="queued", error="", usage=usage)
                                if group["status"] in {"completed", "cancelled"}:
                                    self.store.update_group(group_id, status="running", ended_at="")
                                queued_keys.append(key)
                                continue
                            await self._record_resume_baseline(group_id, key, t["session_id"])

                        res = await sm.command(
                            owner_session_id,
                            "session_send_message",
                            {
                                "session_id": t["session_id"],
                                "message": f"[Commander {kind}]\n{message}",
                                "agent_message_kind": BOOST_WORKER_MESSAGE_KIND,
                            },
                            f"{effect}:steer:{key}",
                            group["workspace_path"] or workspace,
                        )
                        _assert_command_delivered(res, f"steer task '{t['name']}'")
                        if reopening:
                            self.store.update_task(group_id, key, status=self._admission_status(res), error="")
                            if group["status"] in {"completed", "cancelled"}:
                                self.store.update_group(group_id, status="running", ended_at="")
                        woken.append(key)
                    else:
                        # Append instruction to brief for queued / waiting task
                        updated_brief = (t["brief"] + f"\n\n[Additional instruction]\n{message}").strip()
                        self.store.update_task(group_id, key, brief=updated_brief)
                names = "、".join(by_key[k]["name"] for k in target_keys if k in by_key)
                receipt_text = f"已排队等待并发槽位「{names}」" if queued_keys and not woken else f"已送达「{names}」"
                self._sync_group_status_locked(group_id)

            self.store.append_message(
                group_id,
                message_id=f"boost_msg_{_digest([group_id, 'steer', effect])[:16]}",
                sender_kind="commander",
                sender_key="commander",
                sender_name=self._commander_label(group["owner_kind"]),
                msg_kind=kind,
                target_keys=target_keys,
                content=message,
                receipt_text=receipt_text,
            )

            # Re-run scheduler in case self_work completed and unlocked downstream tasks
            started_downstream = await self._schedule_locked(group_id, effect_prefix=f"{effect}:sched")
            response = {
                "group_id": group_id,
                "targets": target_keys,
                "woken_tasks": woken,
                "started_downstream": started_downstream,
                "receipt": receipt_text,
            }
            self.store.save_receipt(receipt_key, fingerprint, response)
            updated = self.store.get_group_snapshot(group_id) or group
            await self._publish(updated)
            return response

    @_run_on_owner_loop
    async def ask(
        self,
        worker_session_id: str,
        target: str,
        question: str,
        *,
        effect: str,
    ) -> dict[str, Any]:
        async with self._get_lock():
            receipt_key = f"boost_ask:{worker_session_id}:{effect}"
            fingerprint = _digest({"target": target, "question": question})
            replayed = self.store.replay_receipt(receipt_key, fingerprint)
            if replayed is not None:
                return replayed

            sender_task = self.store.find_task_by_session(worker_session_id)
            if not sender_task:
                raise ValueError("boost_ask can only be called from an active Boost task session")
            group_id = sender_task["group_id"]
            group = self.store.get_group_snapshot(group_id)
            if not group:
                raise ValueError("Boost group no longer exists")

            question_text = str(question or "").strip()
            if not question_text:
                raise ValueError("Question cannot be empty")

            if sender_task["status"] in {"cancelled", "stopping", "queued"} or group["status"] == "cancelled":
                raise ValueError("Stopped workers cannot send questions")
            ask_count = int(sender_task.get("ask_count") or 0) + 1
            sender_updates: dict[str, Any] = {"ask_count": ask_count}
            if sender_task.get("status") != "running":
                sender_updates["status"] = "running"
                sender_updates["error"] = ""
                sender_updates["pending_question"] = {}
                if group["status"] == "blocked":
                    self.store.update_group(group_id, status="running")
            self.store.update_task(group_id, sender_task["task_key"], **sender_updates)

            by_key = {t["task_key"]: t for t in group["tasks"]}
            norm_target = str(target or "commander").strip()
            if ask_count > MAX_ASKS_PER_TASK:
                norm_target = "commander"

            target_task = by_key.get(norm_target)
            route_to_commander = norm_target == "commander" or target_task is None or target_task.get("is_self_work")

            target_label = (
                target_task["name"]
                if target_task is not None
                else self._commander_label(group["owner_kind"])
            )
            msg = self.store.append_message(
                group_id,
                message_id=f"boost_msg_{_digest([group_id, 'ask', worker_session_id, effect])[:16]}",
                sender_kind="task",
                sender_key=sender_task["task_key"],
                sender_name=sender_task["name"],
                msg_kind="question",
                target_keys=["commander" if route_to_commander else target_task["task_key"]],
                content=question_text,
                receipt_text=f"定向提问 @{target_label}",
            )

            sm = self._sm()
            if route_to_commander:
                note = (
                    f"[Boost task question in group {group_id}]\n"
                    f"From task '{sender_task['name']}' (key={sender_task['task_key']}) targeting '{target_label}':\n"
                    f"{question_text}\n\n"
                    f"Answer via boost_steer(group_id='{group_id}', targets=['{sender_task['task_key']}'], "
                    f"kind='answer', message=...) so the task can continue."
                )
                await self._wake_owner(group, note, f"boost_ask_owner_{msg['message_id']}")
                routed = "commander"
            else:
                if not target_task["session_id"] or target_task["status"] not in {"running", "starting", "awaiting_user"}:
                    # Target hasn't started yet; escalate to commander instead of deadlocking
                    note = (
                        f"[Boost task question in group {group_id}]\n"
                        f"Task '{sender_task['name']}' asked '{target_task['name']}' (not yet running):\n"
                        f"{question_text}\n\n"
                        f"Please answer '{sender_task['task_key']}' via boost_steer."
                    )
                    await self._wake_owner(group, note, f"boost_ask_owner_{msg['message_id']}")
                    routed = "commander"
                else:
                    peer_prompt = (
                        f"[Boost peer question from '{sender_task['name']}' (key={sender_task['task_key']})]\n"
                        f"{question_text}\n\n"
                        "Reply concisely with the exact fields/contract/decision needed. "
                        "Your reply will be forwarded back to the asking task in the command group."
                    )
                    # If sender was already answering a pending ask from target, clear that pending entry to avoid ping-pong
                    self._clear_pending_peer_asker(group_id, sender_task["task_key"], target_task["task_key"])
                    self._add_pending_peer_asker(group_id, target_task["task_key"], sender_task["task_key"])
                    await sm.command(
                        group["owner_session_id"],
                        "session_send_message",
                        {
                            "session_id": target_task["session_id"],
                            "message": peer_prompt,
                            "agent_message_kind": BOOST_WORKER_MESSAGE_KIND,
                        },
                        f"boost_peer_ask:{msg['message_id']}",
                        group["workspace_path"],
                    )
                    routed = target_task["task_key"]

            response = {
                "group_id": group_id,
                "message_id": msg["message_id"],
                "routed_to": routed,
                "status": "sent",
            }
            self.store.save_receipt(receipt_key, fingerprint, response)
            updated = self.store.get_group_snapshot(group_id) or group
            await self._publish(updated)
            return response

    @_run_on_owner_loop
    async def inspect(self, owner_session_id: str, args: dict[str, Any]) -> dict[str, Any]:
        group_id = str(args.get("group_id") or "").strip()
        if not group_id:
            groups = self.store.list_groups_for_owner(owner_session_id)
            return {
                "groups": [
                    {
                        "group_id": g["group_id"],
                        "title": g["title"],
                        "status": g["status"],
                        "tasks": [
                            {"key": t["task_key"], "name": t["name"], "role": t["role"], "status": t["status"]}
                            for t in g["tasks"]
                        ],
                    }
                    for g in groups[:10]
                ]
            }
        group = self.store.get_group_snapshot(group_id)
        if not group or group["owner_session_id"] != owner_session_id:
            raise ValueError(f"Boost group not found: {group_id}")
        task_key = str(args.get("task_key") or "").strip()
        if task_key:
            task = next((t for t in group["tasks"] if t["task_key"] == task_key), None)
            if task is None:
                raise ValueError(f"Unknown task key '{task_key}'")
            result = {"group_id": group_id, "task": task}
            if task["session_id"] and args.get("view") in {"latest_result", "directory", "content"}:
                evidence = await self._sm().blocks(
                    owner_session_id,
                    {"session_id": task["session_id"], "view": args["view"]},
                )
                result["evidence"] = evidence
            return result
        return {
            "group_id": group["group_id"],
            "title": group["title"],
            "status": group["status"],
            "requested_concurrency": group["requested_concurrency"],
            "effective_concurrency": (
                self._effective_cap(group) if group["status"] in {"running", "blocked"}
                else group["effective_concurrency"]
            ),
            "active_constraint": group.get("active_constraint"),
            "tasks": group["tasks"],
            "recent_messages": group["messages"][-12:],
        }

    @_run_on_owner_loop
    async def control(
        self,
        owner_session_id: str,
        args: dict[str, Any],
        *,
        effect: str,
        workspace: str,
    ) -> dict[str, Any]:
        action = str(args.get("action") or "").strip().lower()
        group_id = str(args.get("group_id") or "").strip()
        task_key = str(args.get("task_key") or "").strip()
        receipt_key = f"boost_control:{owner_session_id}:{effect}"
        fingerprint = _digest(args)
        if action in {"stop_group", "stop_task"}:
            if group_id in self._stops:
                raise ValueError("A stop is already pending for this group")
            # The caller may itself be interrupted. Finish the bounded stop
            # independently so a cancelled commander cannot strand the worker.
            job = asyncio.create_task(stop_workers(
                self, owner_session_id, group_id, task_key if action == "stop_task" else None,
                effect=effect, workspace=workspace, receipt=receipt_key, fingerprint=fingerprint,
            ))
            self._stops[group_id] = job
            job.add_done_callback(lambda done: self._stop_finished(group_id, done))
            return await asyncio.shield(job)

        async with self._get_lock():
            replayed = self.store.replay_receipt(receipt_key, fingerprint)
            if replayed is not None:
                return replayed
            group = self.store.get_group_snapshot(group_id)
            if not group or group["owner_session_id"] != owner_session_id:
                raise ValueError(f"Boost group not found: {group_id}")
            if stopping_group(group):
                raise ValueError("Group stop in progress")
            if action == "retry":
                t = self.store.get_task(group_id, task_key)
                if not t:
                    raise ValueError(f"Unknown task key '{task_key}'")
                if t["is_self_work"]:
                    raise ValueError("Cannot retry commander self_work via worker retry")
                if group["status"] in {"completed", "cancelled"}:
                    self._ensure_no_other_active_group(owner_session_id, exclude_group_id=group_id)
                if t["status"] not in {"failed", "cancelled"}:
                    raise ValueError(
                        f"Task '{t['name']}' is currently '{t['status']}'; only failed or cancelled tasks can be retried."
                    )
                by_key_now = {x["task_key"]: x for x in group["tasks"]}
                unmet_deps = [d for d in t["depends_on"] if (by_key_now.get(d) or {}).get("status") != "completed"]
                blocked_deps = [d for d in unmet_deps if (by_key_now.get(d) or {}).get("status") in {"failed", "cancelled"}]
                if blocked_deps:
                    raise ValueError(
                        f"Cannot retry '{t['name']}' while upstream dependencies are failed/cancelled: {', '.join(blocked_deps)}"
                    )
                next_retry = int(t.get("retry_count") or 0) + 1
                extra = str(args.get("message") or "").strip()
                retry_brief = extra or f"Retry task '{t['name']}'. Previous error: {t.get('error') or 'execution interrupted'}. Preserve existing valid work and complete the remaining deliverable."
                next_status = "waiting_deps" if unmet_deps else "queued"
                self.store.update_task(
                    group_id,
                    task_key,
                    status=next_status,
                    error="",
                    pending_question={},
                    retry_count=next_retry,
                    brief=retry_brief,
                )
                if group["status"] in {"completed", "cancelled"}:
                    self.store.update_group(group_id, status="running", ended_at="")
                self.store.append_message(
                    group_id,
                    message_id=f"boost_msg_{_digest([group_id, 'retry', task_key, next_retry])[:16]}",
                    sender_kind="commander",
                    sender_key="commander",
                    sender_name=self._commander_label(group["owner_kind"]),
                    msg_kind="instruction",
                    target_keys=[task_key],
                    content=f"保留已完成产物，仅局部重试 @{t['name']}。",
                    receipt_text=f"已局部重试「{t['name']}」（第 {next_retry} 次）",
                )
                started = await self._schedule_locked(group_id, effect_prefix=f"{effect}:retry")
                after_retry = self.store.get_task(group_id, task_key)
                if after_retry and after_retry.get("status") == "failed" and after_retry.get("error"):
                    raise ValueError(str(after_retry["error"]))
                self._sync_group_status_locked(group_id)
                response = {"group_id": group_id, "task_key": task_key, "retry_count": next_retry, "started_tasks": started}

            elif action == "add_task":
                if group["status"] in {"completed", "cancelled"}:
                    self._ensure_no_other_active_group(owner_session_id, exclude_group_id=group_id)
                item = args.get("task") or {}
                name = str(item.get("name") or "").strip()
                if not name:
                    raise ValueError("task.name is required")
                key = _sanitize_key(item.get("key") or name, f"extra_{len(group['tasks']) + 1}")
                existing_keys = {t["task_key"] for t in group["tasks"]}
                if key in existing_keys:
                    raise ValueError(f"Duplicate task key: '{key}'")
                deps = [_sanitize_key(d, "") for d in (item.get("depends_on") or []) if str(d).strip()]
                role = str(item.get("role") or "general").strip().lower()
                if role not in VALID_ROLES:
                    role = "general"
                raw_executor = str(item.get("executor_id") or item.get("agent") or "cyrene").strip()
                allow_ext = bool(group.get("allow_external_agents"))
                resolved_ex = resolve_executor(raw_executor, include_external=allow_ext)
                if resolved_ex is None:
                    raise ValueError(f"Unknown or unavailable agent executor: '{raw_executor}'")
                inspect_of = _sanitize_key(item.get("inspect_worktree_of") or "", "")
                raw_policy = str(item.get("permission_policy") or "").strip()
                policy = (
                    normalize_permission_policy(raw_policy)
                    if raw_policy
                    else ("auto_read_only" if inspect_of else resolved_ex.default_permission_policy)
                )
                new_task = {
                    "task_id": f"{group_id}:{key}",
                    "task_key": key,
                    "name": name[:60],
                    "role": role,
                    "is_self_work": False,
                    "goal": str(item.get("goal") or "").strip(),
                    "files": [str(f).strip() for f in (item.get("files") or []) if str(f).strip()],
                    "deliverable": str(item.get("deliverable") or "").strip(),
                    "criteria": str(item.get("criteria") or "").strip(),
                    "depends_on": deps,
                    "brief": str(item.get("brief") or item.get("goal") or "").strip(),
                    "status": "waiting_deps" if deps else "queued",
                    "executor_id": resolved_ex.executor_id,
                    "executor_name": resolved_ex.display_name,
                    "agent_binding": executor_agent_binding(resolved_ex),
                    "inspect_worktree_of": inspect_of,
                    "permission_policy": policy,
                }
                _validate_dag([*group["tasks"], new_task], existing_keys | {key})
                self.store.add_task(group_id, new_task)
                if group["status"] in {"completed", "cancelled"}:
                    self.store.update_group(group_id, status="running", ended_at="")
                self.store.append_message(
                    group_id,
                    message_id=f"boost_msg_{_digest([group_id, 'add', key])[:16]}",
                    sender_kind="commander",
                    sender_key="commander",
                    sender_name=self._commander_label(group["owner_kind"]),
                    msg_kind="dispatch",
                    target_keys=[key],
                    content=f"补派任务 @{name}（{resolved_ex.display_name}）：{new_task['goal'] or new_task['brief'][:100]}",
                )
                started = await self._schedule_locked(group_id, effect_prefix=f"{effect}:add")
                self._sync_group_status_locked(group_id)
                response = {"group_id": group_id, "added_task": key, "started_tasks": started}

            elif action == "merge":
                t = self.store.get_task(group_id, task_key)
                if not t:
                    raise ValueError(f"Unknown task key '{task_key}'")
                wt_path = str(t.get("worktree_path") or "").strip()
                branch = str(t.get("branch_name") or "").strip()
                if not wt_path or not branch:
                    response = {"group_id": group_id, "task_key": task_key, "merge": {"status": "skipped_non_git"}}
                else:
                    repo_root = await asyncio.to_thread(find_git_repo_root, group["workspace_path"])
                    lease = WorktreeLease(
                        is_isolated=bool(repo_root),
                        workspace_path=group["workspace_path"],
                        worktree_path=wt_path,
                        repo_root=repo_root or "",
                        branch_name=branch,
                        base_commit=str(t.get("base_commit") or ""),
                        group_id=group_id,
                        task_key=task_key,
                    )
                    merge_res = await get_worktree_manager().merge(lease, commit_message=f"boost({task_key}): {t['name']}")
                    self.store.update_task(
                        group_id,
                        task_key,
                        merge_status=merge_res.status,
                        merge_commit=merge_res.merge_commit,
                    )
                    if merge_res.status in {"merged", "up_to_date"}:
                        await get_worktree_manager().cleanup(lease, delete_branch=True)
                    self.store.append_message(
                        group_id,
                        message_id=f"boost_msg_{_digest([group_id, 'merge', task_key, effect])[:16]}",
                        sender_kind="commander",
                        sender_key="commander",
                        sender_name=self._commander_label(group["owner_kind"]),
                        msg_kind="handoff",
                        target_keys=[task_key],
                        content=f"合并「{t['name']}」改动结果：{merge_res.status} — {merge_res.message}",
                    )
                    response = {"group_id": group_id, "task_key": task_key, "merge": merge_res.to_dict()}

            elif action == "reassign":
                t = self.store.get_task(group_id, task_key)
                if not t:
                    raise ValueError(f"Unknown task key '{task_key}'")
                if t["is_self_work"]:
                    raise ValueError("Cannot reassign commander self_work task")
                raw_executor = str(args.get("executor_id") or "").strip()
                resolved_ex = resolve_executor(raw_executor, include_external=True)
                if resolved_ex is None:
                    raise ValueError(f"Unknown or unavailable agent executor: '{raw_executor}'")
                if t.get("session_id") and t.get("status") in ACTIVE:
                    sm = self._sm()
                    try:
                        await sm.command(
                            owner_session_id,
                            "session_stop",
                            {"session_id": t["session_id"], "discard_pending": True},
                            f"{effect}:reassign_stop:{task_key}",
                            t.get("worktree_path") or group["workspace_path"],
                        )
                    except Exception:
                        logger.warning("Failed stopping old session before reassigning %s", task_key, exc_info=True)
                if not resolved_ex.is_builtin and not group.get("allow_external_agents"):
                    self.store.update_group(group_id, allow_external_agents=1)
                by_key_now = {x["task_key"]: x for x in group["tasks"]}
                unmet_deps = [d for d in t["depends_on"] if (by_key_now.get(d) or {}).get("status") != "completed"]
                next_status = "waiting_deps" if unmet_deps else "queued"
                extra_msg = str(args.get("message") or "").strip()
                next_brief = extra_msg or t["brief"] or t["goal"]
                if t.get("worktree_path"):
                    next_brief = (
                        f"{next_brief}\n\n"
                        f"[Handoff note] You are continuing task '{t['name']}' in its existing isolated workspace "
                        f"({t['worktree_path']}). Inspect existing files/commits and complete the deliverable."
                    )
                self.store.update_task(
                    group_id,
                    task_key,
                    session_id="",
                    executor_id=resolved_ex.executor_id,
                    executor_name=resolved_ex.display_name,
                    agent_binding=executor_agent_binding(resolved_ex),
                    permission_policy=t.get("permission_policy") or resolved_ex.default_permission_policy,
                    status=next_status,
                    error="",
                    pending_question={},
                    brief=next_brief,
                )
                if group["status"] in {"completed", "cancelled"}:
                    self.store.update_group(group_id, status="running", ended_at="")
                self.store.append_message(
                    group_id,
                    message_id=f"boost_msg_{_digest([group_id, 'reassign', task_key, resolved_ex.executor_id, effect])[:16]}",
                    sender_kind="commander",
                    sender_key="commander",
                    sender_name=self._commander_label(group["owner_kind"]),
                    msg_kind="instruction",
                    target_keys=[task_key],
                    content=f"已将 @{t['name']} 切换为 {resolved_ex.display_name} 执行。",
                    receipt_text=f"已切换 Agent：{resolved_ex.display_name}",
                )
                started = await self._schedule_locked(group_id, effect_prefix=f"{effect}:reassign")
                self._sync_group_status_locked(group_id)
                response = {
                    "group_id": group_id,
                    "task_key": task_key,
                    "executor_id": resolved_ex.executor_id,
                    "executor_name": resolved_ex.display_name,
                    "started_tasks": started,
                }

            elif action == "set_commander":
                raw_executor = str(args.get("executor_id") or "").strip()
                resolved_ex = resolve_executor(raw_executor, include_external=True)
                if resolved_ex is None:
                    raise ValueError(f"Unknown or unavailable agent executor: '{raw_executor}'")
                updates_g: dict[str, Any] = {"commander_executor_id": resolved_ex.executor_id}
                if not resolved_ex.is_builtin:
                    updates_g["allow_external_agents"] = 1
                self.store.update_group(group_id, **updates_g)
                self.store.append_message(
                    group_id,
                    message_id=f"boost_msg_{_digest([group_id, 'set_cmd', resolved_ex.executor_id, effect])[:16]}",
                    sender_kind="commander",
                    sender_key="commander",
                    sender_name=resolved_ex.display_name,
                    msg_kind="instruction",
                    content=f"指挥 Agent 已切换为 {resolved_ex.display_name}。",
                )
                response = {
                    "group_id": group_id,
                    "commander_executor_id": resolved_ex.executor_id,
                    "commander_name": resolved_ex.display_name,
                }

            else:
                raise ValueError(f"Unknown boost_control action: {action!r}")

            self.store.save_receipt(receipt_key, fingerprint, response)
            updated = self.store.get_group_snapshot(group_id) or group
            await self._publish(updated)
            return response

    @_run_on_owner_loop
    async def deliver(self, owner_session_id: str, args: dict[str, Any], *, effect: str) -> dict[str, Any]:
        async with self._get_lock():
            receipt_key = f"boost_deliver:{owner_session_id}:{effect}"
            fingerprint = _digest(args)
            replayed = self.store.replay_receipt(receipt_key, fingerprint)
            if replayed is not None:
                return replayed

            group_id = str(args.get("group_id") or "").strip()
            group = self.store.get_group_snapshot(group_id)
            if not group or group["owner_session_id"] != owner_session_id:
                raise ValueError(f"Boost group not found: {group_id}")

            unfinished_delegated = [
                f"{t['name']}({t['status']})"
                for t in group["tasks"]
                if not t["is_self_work"] and t["status"] in ACTIVE | {"queued", "waiting_deps", "failed"}
            ]
            if unfinished_delegated:
                raise ValueError(
                    "Cannot deliver Boost group while delegated tasks are still active or failed: "
                    + ", ".join(unfinished_delegated)
                    + ". Wait for completion, retry failed tasks, or stop unneeded tasks via boost_control first."
                )

            summary = str(args.get("summary") or "").strip()
            for t in group["tasks"]:
                if t["is_self_work"] and t["status"] == "running":
                    self.store.update_task(group_id, t["task_key"], status="completed")
            now_done = utc_now_iso()
            self.store.update_group(
                group_id,
                status="completed",
                delivery_summary=summary,
                delivered_at=now_done,
                ended_at=now_done,
            )
            self.store.append_message(
                group_id,
                message_id=f"boost_msg_{_digest([group_id, 'deliver', effect])[:16]}",
                sender_kind="commander",
                sender_key="commander",
                sender_name=self._commander_label(group["owner_kind"]),
                msg_kind="handoff",
                content=summary or "整组任务已按最新要求完成验收并交付。",
            )
            response = {"group_id": group_id, "status": "completed", "summary": summary}
            self.store.save_receipt(receipt_key, fingerprint, response)
            updated = self.store.get_group_snapshot(group_id) or group
            await self._publish(updated)
            return response

    @_run_on_owner_loop
    async def user_message(
        self,
        group_id: str,
        content: str,
        *,
        targets: list[str] | None = None,
        client_request_id: str = "",
    ) -> dict[str, Any]:
        async with self._get_lock():
            group = self.store.get_group_snapshot(group_id)
            if not group:
                raise ValueError(f"Boost group not found: {group_id}")
            if stopping_group(group):
                raise ValueError("Group stop in progress")
            text = str(content or "").strip()
            if not text:
                raise ValueError("Message cannot be empty")
            req_id = client_request_id or _digest([group_id, text, utc_now_iso()])[:18]
            receipt_key = f"boost_user_msg:{group_id}:{req_id}"
            fingerprint = _digest({"content": text, "targets": targets or []})
            replayed = self.store.replay_receipt(receipt_key, fingerprint)
            if replayed is not None:
                return replayed

            resolved_targets = list(targets or [])
            if not resolved_targets:
                resolved_targets = self._parse_mentions(text, group["tasks"])

            by_key = {t["task_key"]: t for t in group["tasks"]}
            sm = self._sm()
            owner_id = group["owner_session_id"]

            if "all" in resolved_targets:
                clean = re.sub(r"^@(?:全体|all)\s*[,，:：]?\s*", "", text, flags=re.IGNORECASE).strip() or text
                constraint = self.store.add_constraint(group_id, clean, updated_by="user")
                ver = constraint["version"]
                woken = []
                completed_affected = []
                for t in group["tasks"]:
                    if t["is_self_work"]:
                        continue
                    if t["status"] in {"running", "starting", "awaiting_user"} and t["session_id"]:
                        res = await sm.command(
                            owner_id,
                            "session_send_message",
                            {
                                "session_id": t["session_id"],
                                "message": f"[User shared constraint @all v{ver}]\n{clean}",
                                "agent_message_kind": BOOST_WORKER_MESSAGE_KIND,
                            },
                            f"user_all:{req_id}:{t['task_key']}",
                            group["workspace_path"],
                        )
                        try:
                            _assert_command_delivered(res, f"notify '{t['name']}'")
                        except ValueError:
                            continue
                        self.store.update_task(group_id, t["task_key"], constraint_version_applied=ver)
                        woken.append(t["name"])
                    elif t["status"] == "completed":
                        completed_affected.append(t["task_key"])
                receipt_text = f"已更新置顶 @全体 约束，通知 {len(woken)} 项运行中任务"
                msg = self.store.append_message(
                    group_id,
                    message_id=f"boost_umsg_{req_id}",
                    sender_kind="user",
                    sender_name="用户",
                    msg_kind="constraint",
                    target_keys=["all"],
                    content=text,
                    receipt_text=receipt_text,
                )
                if completed_affected:
                    await self._wake_owner(
                        group,
                        (
                            f"[Boost @all constraint v{ver} in group {group_id}]\n"
                            f"User updated shared constraint: {clean}\n"
                            f"Already-completed tasks ({', '.join(completed_affected)}) may need revision; "
                            f"use boost_steer on affected original tasks if their deliverables must be updated."
                        ),
                        f"boost_all_owner_{req_id}",
                    )
            elif resolved_targets:
                woken_names: list[str] = []
                queued_names: list[str] = []
                wake_commander = False
                for key in dict.fromkeys(resolved_targets):
                    t = by_key.get(key)
                    if t is None:
                        continue
                    woken_names.append(t["name"])
                    if t["is_self_work"]:
                        wake_commander = True
                    elif t["session_id"]:
                        if t["status"] in {"cancelled", "stopping"}:
                            raise ValueError("Stopped tasks require an explicit retry")
                        if t["status"] in {"queued", "waiting_deps"}:
                            self._append_waiting_input(t, f"[User command in Boost group]\n{text}")
                            queued_names.append(t["name"])
                            continue
                        reopening = t["status"] in {"completed", "failed"}
                        if group["status"] in {"completed", "cancelled"} and reopening:
                            self._ensure_no_other_active_group(owner_id, exclude_group_id=group_id)
                        if t["status"] == "awaiting_user":
                            pq = t.get("pending_question") or {}
                            pq_id = str(pq.get("id") or "").strip()
                            pq_kind = str(pq.get("kind") or "clarification").strip()
                            if pq_id and pq_kind == "clarification":
                                await self._record_resume_baseline(group_id, key, t["session_id"])
                                await self._port().answer(
                                    t["session_id"],
                                    {
                                        "question_id": pq_id,
                                        "answer": text,
                                        "clientRequestId": f"boost_uans_{req_id}_{key}",
                                        "background": True,
                                    },
                                )
                                self.store.update_task(group_id, key, status="running", pending_question={}, error="")
                                continue
                        if reopening:
                            fresh_group = self.store.get_group_snapshot(group_id, include_messages=False) or group
                            active_now = self._active_delegated_count(fresh_group["tasks"], exclude_key=key)
                            if active_now >= self._refresh_cap_locked(fresh_group):
                                usage = dict((self.store.get_task(group_id, key) or t).get("usage") or {})
                                usage["pending_resume_message"] = f"[User command in Boost group]\n{text}"
                                self.store.update_task(group_id, key, status="queued", error="", usage=usage)
                                if group["status"] in {"completed", "cancelled"}:
                                    self.store.update_group(group_id, status="running", ended_at="")
                                queued_names.append(t["name"])
                                continue
                            await self._record_resume_baseline(group_id, key, t["session_id"])
                        res = await sm.command(
                            owner_id,
                            "session_send_message",
                            {
                                "session_id": t["session_id"],
                                "message": f"[User command in Boost group]\n{text}",
                                "agent_message_kind": BOOST_WORKER_MESSAGE_KIND,
                            },
                            f"user_target:{req_id}:{key}",
                            group["workspace_path"],
                        )
                        _assert_command_delivered(res, f"send message to '{t['name']}'")
                        if reopening:
                            self.store.update_task(group_id, key, status=self._admission_status(res), error="")
                            if group["status"] in {"completed", "cancelled"}:
                                self.store.update_group(group_id, status="running", ended_at="")
                    else:
                        self.store.update_task(
                            group_id,
                            key,
                            brief=(t["brief"] + f"\n\n[User requirement]\n{text}").strip(),
                        )
                self._sync_group_status_locked(group_id)
                if queued_names and len(queued_names) == len(woken_names):
                    receipt_text = f"已排队等待并发槽位「{'、'.join(queued_names)}」"
                else:
                    receipt_text = f"已送达原「{'、'.join(woken_names)}」任务" if woken_names else "已送达发起者统筹"
                msg = self.store.append_message(
                    group_id,
                    message_id=f"boost_umsg_{req_id}",
                    sender_kind="user",
                    sender_name="用户",
                    msg_kind="instruction",
                    target_keys=resolved_targets,
                    content=text,
                    receipt_text=receipt_text,
                )
                if wake_commander:
                    await self._wake_owner(
                        group,
                        f"[Boost command-group message to your self-owned track in {group_id}]\n{text}",
                        f"boost_self_owner_{req_id}",
                    )
            else:
                receipt_text = "已送达发起者统筹"
                msg = self.store.append_message(
                    group_id,
                    message_id=f"boost_umsg_{req_id}",
                    sender_kind="user",
                    sender_name="用户",
                    msg_kind="instruction",
                    target_keys=["commander"],
                    content=text,
                    receipt_text=receipt_text,
                )
                await self._wake_owner(
                    group,
                    (
                        f"[Boost command-group user message in {group_id}]\n{text}\n\n"
                        "Adjust priorities or steer relevant subtasks via boost_steer / boost_control."
                    ),
                    f"boost_cmd_owner_{req_id}",
                )

            response = {"group_id": group_id, "message": msg, "snapshot": self.store.get_group_snapshot(group_id)}
            self.store.save_receipt(receipt_key, fingerprint, response)
            await self._publish(response["snapshot"] or group)
            return response

    @_run_on_owner_loop
    async def answer_approval(
        self,
        group_id: str,
        task_key: str,
        *,
        question_id: str,
        answer: str,
        client_request_id: str = "",
    ) -> dict[str, Any]:
        async with self._get_lock():
            group = self.store.get_group_snapshot(group_id)
            if not group:
                raise ValueError(f"Boost group not found: {group_id}")
            task = next((t for t in group["tasks"] if t["task_key"] == task_key), None)
            if not task or not task.get("session_id"):
                raise ValueError(f"Task '{task_key}' has no active session")
            if task.get("status") != "awaiting_user":
                raise ValueError(f"Task '{task['name']}' is not awaiting approval (status={task.get('status')})")
            pq = task.get("pending_question") or {}
            if pq.get("id") and question_id and str(pq.get("id")) != str(question_id):
                raise ValueError("This approval request is no longer active")
            resolved_answer = str(answer or "").strip()
            options = pq.get("options") if isinstance(pq.get("options"), list) else []
            option_ids = {str(opt.get("id") or "") for opt in options if isinstance(opt, dict) and opt.get("id")}
            if resolved_answer == "allow" and option_ids and "allow" not in option_ids:
                first_allow = next(
                    (str(opt.get("id")) for opt in options if isinstance(opt, dict) and opt.get("decision") == "allow" and opt.get("id")),
                    "",
                )
                if first_allow:
                    resolved_answer = first_allow
            port = self._port()
            await self._record_resume_baseline(group_id, task_key, task["session_id"])
            ext_req_id = str(pq.get("externalRequestId") or "").strip()
            if ext_req_id:
                from cyrene.agents.runtime_service import respond_to_external_agent_request

                res = await respond_to_external_agent_request(
                    task["session_id"],
                    ext_req_id,
                    {"type": "option", "optionId": resolved_answer},
                )
            else:
                res = await port.answer(
                    task["session_id"],
                    {
                        "question_id": question_id,
                        "answer": resolved_answer,
                        "clientRequestId": client_request_id or f"boost_ans_{_digest([group_id, task_key, question_id])[:16]}",
                        "background": True,
                    },
                )
            self.store.update_task(group_id, task_key, status="running", pending_question={})
            self._sync_group_status_locked(group_id)
            answer_label = next(
                (str(opt.get("label") or resolved_answer) for opt in options if isinstance(opt, dict) and str(opt.get("id") or "") == resolved_answer),
                resolved_answer,
            )
            self.store.append_message(
                group_id,
                message_id=f"boost_msg_{_digest([group_id, 'approval', task_key, question_id])[:16]}",
                sender_kind="user",
                sender_name="用户",
                msg_kind="answer",
                target_keys=[task_key],
                content=f"审批回复 @{task['name']}：{answer_label}",
                receipt_text=f"已送达「{task['name']}」继续执行",
            )
            updated = self.store.get_group_snapshot(group_id) or group
            await self._publish(updated)
            return {"ok": True, "result": res, "snapshot": updated}

    async def _apply_task_event_locked(
        self,
        owner_session_id: str,
        task: dict[str, Any],
        event: dict[str, Any],
        *,
        wake_owner: bool = True,
    ) -> dict[str, Any] | None:
        group_id = task["group_id"]
        group = self.store.get_group_snapshot(group_id)
        if not group:
            return None
        if group["status"] in {"completed", "cancelled"}:
            return group
        fresh_task = self.store.get_task(group_id, task["task_key"])
        if not fresh_task or fresh_task["status"] in {"cancelled", "stopping", "queued", "waiting_deps"}:
            return group
        task = fresh_task
        if event.get("phase") == "delivery":
            latest = latest_input(self._sm(), task["session_id"])
            if (task["status"] not in {"running", "starting"}
                    or (latest and latest["id"] != event["message_id"])
                    or self._live_run_id(self._sm().host, task["session_id"])):
                return group
            event = {**event, "node_id": "delivery:" + event["message_id"]}
        if event.get("status") == "cancelled" and event.get("recovery_action") == "resume_existing_task":
            event = {**event, "status": "failed", "error": "运行被系统中断，可在原会话重试并保留已有成果。"}
        status = str(event.get("status") or "")
        if status in {"completed", "failed", "awaiting_user", "cancelled"}:
            if self._is_stale_or_duplicate_event(task, event):
                return group
        reply = str(event.get("final_reply") or "").strip()

        if status == "completed":
            summary = reply[:500] if reply else f"任务「{task['name']}」已完成。"
            updates: dict[str, Any] = {"status": "completed", "latest_summary": summary, "error": "", "pending_question": {}}

            if task.get("role") == "ui":
                preview_found = _extract_preview_paths(reply)
                if preview_found:
                    prev = task.get("preview") or {}
                    versions = list(prev.get("versions") or [])
                    ver_label = f"v{len(versions) + 1}"
                    versions.append({"version": ver_label, **preview_found, "created_at": utc_now_iso()})
                    updates["preview"] = {"latest": ver_label, "versions": versions}

            self.store.update_task(group_id, task["task_key"], **updates)

            # Worktree auto-merge (pure commander-driven review gate):
            # Tasks with a downstream review task remain unmerged until the Commander
            # inspects the review and decides to merge, rework, or reassign.
            wt_path = str(task.get("worktree_path") or "").strip()
            branch = str(task.get("branch_name") or "").strip()
            if wt_path and branch and str(task.get("merge_status") or "") not in {"merged", "up_to_date"}:
                has_downstream_review = any(
                    not other.get("is_self_work")
                    and other["task_key"] != task["task_key"]
                    and (
                        str(other.get("inspect_worktree_of") or "") == task["task_key"]
                        or (other.get("role") == "verify" and task["task_key"] in (other.get("depends_on") or []))
                    )
                    for other in group["tasks"]
                )
                if has_downstream_review:
                    self.store.update_task(group_id, task["task_key"], merge_status="pending_review")
                else:
                    repo_root = await asyncio.to_thread(find_git_repo_root, group["workspace_path"])
                    if repo_root:
                        lease = WorktreeLease(
                            is_isolated=True,
                            workspace_path=group["workspace_path"],
                            worktree_path=wt_path,
                            repo_root=repo_root,
                            branch_name=branch,
                            base_commit=str(task.get("base_commit") or ""),
                            group_id=group_id,
                            task_key=task["task_key"],
                        )
                        merge_res = await get_worktree_manager().merge(
                            lease,
                            commit_message=f"boost({task['task_key']}): {task['name']}",
                        )
                        self.store.update_task(
                            group_id,
                            task["task_key"],
                            merge_status=merge_res.status,
                            merge_commit=merge_res.merge_commit,
                        )
                        if merge_res.status in {"merged", "up_to_date"}:
                            await get_worktree_manager().cleanup(lease, delete_branch=True)
                        elif merge_res.status in {"conflict", "dirty_conflict"}:
                            self.store.append_message(
                                group_id,
                                message_id=f"boost_msg_{_digest([group_id, 'merge_conflict', task['task_key'], utc_now_iso()])[:16]}",
                                sender_kind="task",
                                sender_key=task["task_key"],
                                sender_name=task["name"],
                                msg_kind="error",
                                content=f"改动暂未自动合并（{merge_res.status}）：{merge_res.message}",
                            )
                            if wake_owner:
                                await self._wake_owner(
                                    group,
                                    (
                                        f"[Boost merge attention needed in group {group_id}]\n"
                                        f"Task '{task['name']}' (key={task['task_key']}, branch={branch}) completed "
                                        f"but auto-merge returned '{merge_res.status}': {merge_res.message}\n"
                                        f"Conflict files: {', '.join(merge_res.conflict_files) or '(none)'}.\n"
                                        "Decide whether to resolve conflicts, steer the task, or ask the user."
                                    ),
                                    f"boost_merge_conflict_{group_id}_{task['task_key']}",
                                )

            # Forward answer if this task was answering a peer boost_ask (persisted across restarts)
            waiting_askers = self._pop_pending_peer_askers(group_id, task["task_key"])
            event_token = str(event.get("run_id") or event.get("node_id") or "")
            if waiting_askers and reply:
                self.store.append_message(
                    group_id,
                    message_id=f"boost_msg_{_digest([group_id, 'done', task['task_key'], event_token])[:16]}",
                    sender_kind="task",
                    sender_key=task["task_key"],
                    sender_name=task["name"],
                    msg_kind="answer",
                    target_keys=waiting_askers,
                    content=reply[:1200],
                    receipt_text="已答复并回传提问任务",
                )
                sm = self._sm()
                for asker_key in waiting_askers:
                    asker = self.store.get_task(group_id, asker_key)
                    if asker and asker.get("session_id") and asker["status"] not in {"cancelled", "stopping", "queued"}:
                        reopen_asker = asker.get("status") in {"completed", "failed"}
                        if reopen_asker:
                            snapshot = self.store.get_group_snapshot(group_id, include_messages=False)
                            if self._active_delegated_count(snapshot["tasks"]) >= self._effective_cap(snapshot):
                                usage = dict(asker["usage"])
                                usage["pending_resume_message"] = f"[Answer from '{task['name']}' ({task['task_key']})]\n{reply}"
                                self.store.update_task(group_id, asker_key, status="queued", error="", usage=usage)
                                continue
                            await self._record_resume_baseline(group_id, asker_key, asker["session_id"])
                        res = await sm.command(
                            owner_session_id,
                            "session_send_message",
                            {
                                "session_id": asker["session_id"],
                                "message": f"[Answer from '{task['name']}' ({task['task_key']})]\n{reply}",
                                "agent_message_kind": BOOST_WORKER_MESSAGE_KIND,
                            },
                            f"boost_peer_reply:{group_id}:{task['task_key']}:{asker_key}:{event_token}",
                            group["workspace_path"],
                        )
                        try:
                            _assert_command_delivered(res, f"forward answer to '{asker['name']}'")
                        except ValueError:
                            continue
                        if reopen_asker:
                            self.store.update_task(group_id, asker_key, status=self._admission_status(res), error="")
            else:
                msg_kind = "preview" if (task.get("role") == "ui" and updates.get("preview")) else "answer"
                self.store.append_message(
                    group_id,
                    message_id=f"boost_msg_{_digest([group_id, 'done', task['task_key'], event_token])[:16]}",
                    sender_kind="task",
                    sender_key=task["task_key"],
                    sender_name=task["name"],
                    msg_kind=msg_kind,
                    content=summary,
                    metadata={"preview": updates.get("preview") or task.get("preview") or {}},
                )

            # Advance DAG downstream automatically
            await self._schedule_locked(group_id, effect_prefix=f"done_{task['task_key']}")
            self._sync_group_status_locked(group_id)

            # Wake commander only when all delegated tasks have converged (anti-wakeup-storm)
            refreshed = self.store.get_group_snapshot(group_id) or group
            delegated = [t for t in refreshed["tasks"] if not t["is_self_work"]]
            still_active = any(t["status"] in ACTIVE | {"waiting_deps", "queued", "failed"} for t in delegated)
            if wake_owner and not still_active and refreshed["status"] == "running":
                summary_lines = [
                    f"- {t['name']} ({t['task_key']}): {t['status']} — {t['latest_summary'][:240]}"
                    for t in delegated
                ]
                await self._wake_owner(
                    refreshed,
                    (
                        f"[Boost task group {group_id} ready for review]\n"
                        "All delegated tasks have finished:\n"
                        + "\n".join(summary_lines)
                        + f"\n\nInspect evidence if needed, verify against latest constraints, "
                        f"call boost_deliver(group_id='{group_id}', summary=...) and deliver the final response to the user."
                    ),
                    f"boost_converged_{group_id}_{event.get('node_id') or event.get('run_id')}",
                )

        elif status == "failed":
            err = str(event.get("error") or "Task execution failed")
            self.store.update_task(group_id, task["task_key"], status="failed", error=err[:1000])
            await self._schedule_locked(group_id, effect_prefix=f"failed_{task['task_key']}")
            self._sync_group_status_locked(group_id)
            self.store.append_message(
                group_id,
                message_id=f"boost_msg_{_digest([group_id, 'fail', task['task_key'], event.get('node_id') or event.get('run_id')])[:16]}",
                sender_kind="task",
                sender_key=task["task_key"],
                sender_name=task["name"],
                msg_kind="error",
                content=f"执行失败：{err[:360]}（已完成的其他任务产物已保留，可局部重试）",
            )
            if wake_owner:
                await self._wake_owner(
                    group,
                    (
                        f"[Boost task failed in group {group_id}]\n"
                        f"Task '{task['name']}' (key={task['task_key']}) failed: {err[:500]}\n"
                        "Other completed tasks remain preserved. Use boost_control(action='retry', task_key=...) "
                        "to retry locally, adjust dependencies, or report the blocker."
                    ),
                    f"boost_failed_{group_id}_{task['task_key']}_{event.get('node_id') or event.get('run_id')}",
                )

        elif status == "awaiting_user":
            pq = event.get("pending_question") or {}
            self.store.update_task(group_id, task["task_key"], status="awaiting_user", pending_question=pq)
            self._sync_group_status_locked(group_id)
            pq_kind = str(pq.get("kind") or "clarification")
            prompt_text = str(
                pq.get("text") or pq.get("question") or pq.get("prompt") or pq.get("title") or "需要确认"
            )
            self.store.append_message(
                group_id,
                message_id=f"boost_msg_{_digest([group_id, 'ask_user', task['task_key'], pq.get('id')])[:16]}",
                sender_kind="task",
                sender_key=task["task_key"],
                sender_name=task["name"],
                msg_kind="question",
                content=prompt_text,
                metadata={"pending_question": pq, "needs_human_approval": pq_kind != "clarification"},
            )
            if wake_owner and pq_kind == "clarification":
                await self._wake_owner(
                    group,
                    (
                        f"[Boost task clarification in group {group_id}]\n"
                        f"Task '{task['name']}' (key={task['task_key']}) asks: {prompt_text}\n"
                        f"Answer via boost_steer(group_id='{group_id}', targets=['{task['task_key']}'], kind='answer', message=...) "
                        "if you know the answer, otherwise ask the user."
                    ),
                    f"boost_clarify_{group_id}_{task['task_key']}_{pq.get('id')}",
                )

        elif status == "cancelled":
            cancel_task(self, group_id, task)
            await self._schedule_locked(group_id, effect_prefix=f"cancel_{task['task_key']}")
            self._sync_group_status_locked(group_id)

        if status in {"completed", "failed", "awaiting_user", "cancelled"}:
            self._record_event_checkpoint(group_id, task["task_key"], event)

        updated = self.store.get_group_snapshot(group_id) or group
        await self._publish(updated)
        return updated

    @_run_on_owner_loop
    async def handle_task_event(
        self,
        owner_session_id: str,
        target_session_id: str,
        event: dict[str, Any],
        chat: dict[str, Any],
    ) -> bool:
        """Observer registered on SessionManagementService; handles Boost worker lifecycle events."""
        task = self.store.find_task_by_session(target_session_id)
        if task is None:
            return False

        async with self._get_lock():
            group = self.store.get_group(task["group_id"])
            if not group or group["owner_session_id"] != owner_session_id:
                return False
            run_id = event.get("run_id")
            if run_id:
                live_id = self._live_run_id(self._sm().host, target_session_id)
                if live_id and live_id != run_id:
                    return True
            await self._apply_task_event_locked(owner_session_id, task, event, wake_owner=True)
            return True

    @_run_on_owner_loop
    async def reconcile_group(self, group_id: str, *, include_messages: bool = True) -> dict[str, Any] | None:
        """Bidirectionally sync delegated tasks with live sessions and flush any pending commander wakeups."""
        group = self.store.get_group_snapshot(group_id, include_messages=include_messages)
        if not group or group["status"] in {"completed", "cancelled"}:
            return group
        try:
            sm = self._sm()
        except Exception:
            return group
        host = getattr(sm, "host", None)
        healed = False
        workers = group["tasks"] if callable(getattr(host, "checkpoint", None)) else ()
        for task in workers:
            sid = task.get("session_id")
            if not sid or task["is_self_work"] or task["status"] not in ACTIVE | {"failed", "queued"}:
                continue
            try:
                event = await asyncio.to_thread(worker_evidence, sm, task)
                if not event:
                    continue
                async with self._get_lock():
                    # An answer, retry, or terminal notification may have
                    # arrived while the worker's checkpoint was being read.
                    key = task["task_key"]
                    current = self.store.get_task(group_id, key)
                    if not current or current["updated_at"] != task["updated_at"]:
                        continue
                    status = event["status"]
                    if status == "stopped":
                        if group_id in self._stops:
                            continue
                        cancel_task(self, group_id, current)
                        if current["usage"].get("stop_group"):
                            after = self.store.get_group_snapshot(group_id, include_messages=False)
                            if not stopping_group(after):
                                self.store.update_group(group_id, status="cancelled", ended_at=utc_now_iso())
                        else:
                            await self._schedule_locked(group_id, effect_prefix=f"confirmed_stop_{key}")
                        healed = True
                    elif status in {"running", "resumed", "queued", "starting"}:
                        if current["status"] in {"failed", "queued", "starting"}:
                            live_id = self._live_run_id(host, sid)
                            if live_id and (live_id == current["usage"].get("last_event_run_id")
                                            or live_id in current["usage"].get("retired_runs", ())):
                                continue
                            if status in {"running", "resumed"}:
                                self.store.update_task(group_id, key, status="running", error="", pending_question={})
                                healed = True
                    else:
                        await self._apply_task_event_locked(group["owner_session_id"], current, event)
            except Exception:
                logger.warning("Boost reconcile failed for %s (%s)", task["task_key"], sid, exc_info=True)

        async with self._get_lock():
            current_group = self.store.get_group(group_id)
            if current_group and current_group["status"] in {"running", "blocked"}:
                previous = current_group["effective_concurrency"]
                if self._refresh_cap_locked(current_group) != previous:
                    healed = True
            if any(t["status"] == "queued" for t in group["tasks"]):
                if await self._schedule_locked(group_id, effect_prefix=f"reconcile_{group_id}"):
                    healed = True
            self._sync_group_status_locked(group_id)
            await self._flush_pending_wakeups_locked(group_id)
            updated = self.store.get_group_snapshot(group_id, include_messages=include_messages)
            if healed and updated:
                await self._publish(updated)
            return updated

    async def _flush_pending_wakeups_locked(self, group_id: str) -> None:
        group = self.store.get_group_snapshot(group_id, include_messages=False)
        if not group or group["status"] in {"completed", "cancelled"}:
            return
        pending = self.store.list_pending_wakeups(group_id)
        for item in pending:
            if int(item.get("attempts") or 0) >= 20:
                continue
            await self._wake_owner(group, item["message"], item["request_id"])

    async def _wake_owner(self, group: dict[str, Any], message: str, request_id: str) -> bool:
        port = self._port()
        owner_id = group["owner_session_id"]
        group_id = group["group_id"]
        chat = self._sm().host.chat(owner_id)
        if not chat:
            self.store.save_pending_wakeup(group_id, request_id, message, error="owner chat unavailable")
            return False
        if chat.get("pendingQuestion"):
            self.store.save_pending_wakeup(group_id, request_id, message, error="owner awaiting_user")
            return False
        try:
            await port.dispatch_agent_message(
                owner_id,
                message,
                origin_session_id=group_id,
                client_request_id=request_id,
                agent_message_kind="boost_group_event",
                expected_version=self._sm().host.version(chat),
            )
            self.store.delete_pending_wakeup(request_id)
            return True
        except Exception as exc:
            logger.exception("Failed waking Boost commander %s for %s", owner_id, group_id)
            self.store.save_pending_wakeup(group_id, request_id, message, error=str(exc))
            return False

    @staticmethod
    def _parse_mentions(text: str, tasks: list[dict[str, Any]]) -> list[str]:
        if re.search(r"@(?:全体|all)\b", text, flags=re.IGNORECASE):
            return ["all"]
        matched: list[str] = []
        for t in tasks:
            name = re.escape(t["name"])
            key = re.escape(t["task_key"])
            if re.search(rf"@{name}(?:\s|[,，:：]|$)", text) or re.search(rf"@{key}\b", text, flags=re.IGNORECASE):
                matched.append(t["task_key"])
        return matched
