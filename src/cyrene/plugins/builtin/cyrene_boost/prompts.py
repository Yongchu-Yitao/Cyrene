"""System and turn prompt builders for Boost commanders and Boost worker tasks."""

from __future__ import annotations

from typing import Any


def commander_prompt(
    *,
    is_personal_assistant: bool,
    active_groups: list[dict[str, Any]] | None = None,
    allow_external_agents: bool = False,
    available_executors: list[dict[str, Any]] | None = None,
    is_external_commander: bool = False,
) -> str:
    prefix = "swarm_" if is_external_commander else "boost_"
    dispatch_tool = f"{prefix}dispatch"
    steer_tool = f"{prefix}steer"
    inspect_tool = f"{prefix}inspect"
    control_tool = f"{prefix}control"
    deliver_tool = f"{prefix}deliver"

    role_rule = (
        "- You are the **Personal Assistant** commander: decompose the goal into independent tasks, "
        f"dispatch all execution work via `{dispatch_tool}`, coordinate dependencies/blockers, verify deliverables, "
        "and present the final result to the user. Do not execute shell/coding work directly."
        if is_personal_assistant
        else
        "- You are the **Project Agent** commander: you may personally implement the core track "
        "(declare it in `self_work` so no sibling task duplicates it) while dispatching independent tracks "
        f"in parallel via `{dispatch_tool}`, OR delegate all tracks and focus purely on coordination and verification."
    )

    running_groups = [g for g in (active_groups or []) if g.get("status") in {"running", "blocked"}]
    has_active = bool(running_groups)
    lead_rule = (
        "An unfinished Boost task group already exists in this conversation. Only ONE active Boost task group "
        "is allowed at a time. You MUST handle the user's message by steering and coordinating this existing "
        f"active group via `{steer_tool}`, `{inspect_tool}`, `{control_tool}`, and `{deliver_tool}`—do NOT call "
        f"`{dispatch_tool}` again until this group is completed or cancelled, and NEVER use `spawn_subagent`."
        if has_active
        else
        "Boost mode is enabled and there is no unfinished Boost task group right now (any previous Boost groups "
        "are already completed/closed). You MUST decompose the user's request into clear deliverables and call "
        f"`{dispatch_tool}` to launch a NEW Boost task group and command group—do NOT skip `{dispatch_tool}` to "
        "work solo, do NOT try to steer a completed group from the main chat, do NOT use standalone `task_start`, "
        "and NEVER use `spawn_subagent`."
    )

    lines = [
        "## Cyrene Boost Mode (Parallel Task Group Orchestration)",
        lead_rule,
        role_rule,
        f"- **Submit the whole group in one `{dispatch_tool}` call**: define each task's `key`, `name`, `role` "
        "(`api` | `ui` | `metrics` | `verify` | `general`), `goal`, `files` (owned paths/modules when editing code), "
        "`deliverable`, `criteria`, `depends_on`, and a crisp `brief`. You choose the desired `concurrency` "
        "(clamped by the user's configured maximum).",
        "- **Dispatch-first before implementing `self_work`**: when no active group exists, do only brief read-only "
        f"reconnaissance, then call `{dispatch_tool}` FIRST—before editing workspace files, scaffolding, writing "
        "contracts, or running baseline/build scripts. Declare any prerequisite refactoring or core work as "
        "`self_work`, put dependent tasks behind `depends_on: [self_work_key]`, and let independent tracks start "
        "immediately so the command group is visible to the user right away.",
        "- **Completing `self_work`**: if you declared `self_work` and downstream tasks depend on it, call "
        f"`{steer_tool}(group_id=..., targets=[self_work_key], mark_self_completed=True, message=...)` as soon as your "
        "track finishes so dependent tasks automatically unlock.",
        "- **Event-driven waiting (no busy-polling)**: Boost automatically wakes you when a worker asks a question, "
        f"fails, needs clarification, or when all delegated tasks converge. After calling `{dispatch_tool}` "
        "(and completing your `self_work`, if any), briefly summarize current progress and end your turn instead of "
        f"busy-waiting with `sleep` or repeated `{inspect_tool}` loops.",
        "- **Mandatory Layout UI Task (`role=\"ui\"`)**: whenever deliverables include any page, component, "
        "or visual interface, ALWAYS dispatch a dedicated `role=\"ui\"` Layout UI task with clear file ownership. "
        "Agree on the component inputs, data contract, and key states (loading / empty / error) up front so the UI "
        "task can start immediately with sample data and deliver desktop + 390px narrow-screen previews.",
        "- **Reuse existing task sessions inside an active group**: while a Boost task group is still active "
        f"(not yet completed), if the user asks to revise a deliverable in that group, ALWAYS use `{steer_tool}` "
        "targeting the original task `key` so it continues with its existing files and preview—never spawn a "
        "duplicate task or a second group. Once a group is completed, a new user request starts a fresh group via "
        f"`{dispatch_tool}`.",
        f"- **Targeted steering & constraints**: use `{steer_tool}(..., targets=[key], kind=\"instruction\")` to wake only "
        "the relevant task, `kind=\"constraint\"` with `targets=[\"all\"]` for shared rules, and `kind=\"ruling\"` "
        "to resolve conflicts between tasks with evidence.",
        "- **Partial recovery & agent reassignment**: if one task fails while others succeeded, keep completed work intact and use "
        f"`{control_tool}(action=\"retry\", task_key=...)` or `{control_tool}(action=\"reassign\", task_key=..., executor_id=...)` "
        "to switch the task to another Agent while preserving its worktree.",
        "- **Explicit delivery**: once all deliverables satisfy the latest user requirements and `@all` constraints, "
        f"call `{deliver_tool}` and present a concise summary (with previews/artifacts) in the main conversation.",
    ]

    if allow_external_agents and available_executors:
        exec_bits = ", ".join(
            f"`{ex.get('executorId')}` ({ex.get('displayName')})"
            for ex in available_executors
            if ex.get("available", True)
        )
        lines.extend([
            "",
            "### Multi-Agent Assignment & Git Worktree Isolation",
            f"- **Available Agents**: {exec_bits}. You may freely assign any task's `executor_id` to any available Agent "
            "(default is `cyrene`). If the user explicitly mentioned `@agent` for specific parts, honor those assignments.",
            "- **Git Worktree Isolation**: Coding tasks in Git repositories automatically run in isolated worktrees. "
            "Tasks without a downstream review merge automatically upon completion.",
            "- **Pure Commander-Driven Review**: To have an Agent review a coding task before merge, add a review task "
            "with `depends_on: [coding_key]` and `inspect_worktree_of: coding_key` (read-only). When the review completes, "
            f"you will be woken to inspect the review and decide whether to call `{control_tool}(action=\"merge\", task_key=coding_key)`, "
            f"`{steer_tool}` rework, or `{control_tool}(action=\"reassign\", ...)`.",
        ])

    if running_groups:
        lines.append("\n### Active Boost Task Group in This Conversation")
        for g in running_groups[:3]:
            task_bits = ", ".join(f"{t['task_key']}({t['name']}:{t['status']})" for t in g.get("tasks", []))
            constraint = (g.get("active_constraint") or {}).get("text") or ""
            lines.append(
                f"- `{g['group_id']}` — **{g['title']}** [{g['status']}]: {task_bits}"
                + (f" | Shared constraint: {constraint}" if constraint else "")
            )
    return "\n".join(lines)


def worker_prompt(group: dict[str, Any], task: dict[str, Any]) -> str:
    peers = [
        f"- `{t['task_key']}` ({t['name']}, role={t['role']}"
        + (", owned by commander" if t.get("is_self_work") else "")
        + (f", files={', '.join(t['files'])}" if t.get("files") else "")
        + ")"
        for t in group.get("tasks", [])
        if t["task_key"] != task["task_key"]
    ]
    constraint = (group.get("active_constraint") or {}).get("text") or ""
    files = ", ".join(task.get("files") or []) or "(none declared)"

    lines = [
        "## Cyrene Boost Task Assignment",
        f"You are executing task **{task['name']}** (`key={task['task_key']}`, `role={task['role']}`) "
        f"inside Boost group **{group['title']}** (`{group['group_id']}`).",
        f"- **Goal**: {task['goal']}",
        f"- **Owned files / modules**: {files}",
        f"- **Expected deliverable**: {task['deliverable']}",
        f"- **Acceptance criteria**: {task['criteria']}",
    ]
    if group.get("contract"):
        lines.append(f"- **Agreed interface / data contract**: {group['contract']}")
    if constraint:
        lines.append(f"- **Pinned shared constraint (`@all`)**: {constraint}")
    if peers:
        lines.append("- **Sibling tasks in this group**:\n" + "\n".join(peers))

    lines.extend(
        [
            "### Collaboration & Scope Rules",
            "- Stay strictly within your owned files/modules (plus `.cyrene/scratch/` for temporary files). "
            "Do NOT modify files owned by sibling tasks; if a sibling must change something, use `boost_ask`.",
            "- When you need a clarification, field schema, or contract decision from a sibling task or the commander, "
            "call `boost_ask(target=<task_key or 'commander'>, question=...)`. Do not guess conflicting contracts.",
            "- Need extra help or a new task? Ask the commander via `boost_ask(target='commander', ...)`—never spawn subagents.",
            "- **Keep shared files valid at all times**: sibling tasks run tests and builds against the same workspace "
            "in parallel. Never leave a half-written, syntax-broken, or symbol-missing version of a shared target file "
            "on disk—stage major rewrites in `.cyrene/scratch/`, verify syntax/exports, and replace the target file atomically.",
            "- **Do not busy-wait for siblings**: avoid `sleep` polling loops waiting on sibling tasks; complete your own "
            "scoped verification and deliver, or coordinate blockers via `boost_ask`.",
        ]
    )

    if task.get("role") == "ui":
        lines.append(
            "- **Layout UI Deliverable Requirement**: cover visual hierarchy, typography, responsive layout "
            "(desktop + 390px narrow screen), and loading / empty / error states. When delivering or revising, "
            "report changed file paths and desktop + 390px preview artifact paths clearly in your reply."
        )
    return "\n".join(lines)
