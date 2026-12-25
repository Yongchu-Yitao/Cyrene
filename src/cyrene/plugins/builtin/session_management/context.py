"""Assistant-scoped context mounts through the normal ContextTree Hook path."""
from datetime import datetime, timezone
import json

from cyrene.core.context.graph_reads import latest_path_value
from cyrene.core.context.tasks import task_state_field
from cyrene.core.hook import MODEL_START, TURN_START

_RECENT_INDEX_LIMIT = 8


def _context_label(docs, context_id):
    if not context_id or context_id not in docs:
        return "none"
    title = str(docs[context_id].get("title") or "").strip() or "untitled"
    return f'{context_id} ("{title}")'


def _parse_iso(stamp):
    if not stamp:
        return None
    if isinstance(stamp, datetime):
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _format_idle(now_dt, previous_dt):
    if not now_dt or not previous_dt:
        return ""
    seconds = int((now_dt - previous_dt).total_seconds())
    if seconds < 120:
        return ""
    if seconds < 3600:
        return f", idle {seconds // 60}m"
    if seconds < 86400:
        return f", idle {seconds // 3600}h"
    return f", idle {seconds // 86400}d"


def _previous_turn_time(tree, tree_id, user_node_id, fallback_iso):
    if user_node_id:
        try:
            user_node = tree.get_node(tree_id, user_node_id)
            parent_id = getattr(user_node, "parent_id", None)
            if parent_id:
                parent = tree.get_node(tree_id, parent_id)
                if getattr(parent, "parent_id", None) is not None:
                    dt = _parse_iso(getattr(parent, "created_at", None))
                    if dt is not None:
                        return dt
        except Exception:
            pass
    return _parse_iso(fallback_iso)


def _extract_notification_origin_context(user_request):
    text = str(user_request or "")
    idx = text.rfind("{")
    if idx < 0:
        return ""
    try:
        payload = json.loads(text[idx:])
    except (ValueError, TypeError):
        return ""
    return str(payload.get("origin_context_id") or "").strip() if isinstance(payload, dict) else ""


def _build_routing_notice(kind_label, target_ctx, active, docs):
    target_label = _context_label(docs, target_ctx)
    active_label = _context_label(docs, active)
    summary_hint = ', summary="..."' if active else ""
    extra = f" Do not run checks or reply inside {active_label}." if kind_label == "private wakeup" and active else ""
    return (
        "[Context routing]\n"
        f"This {kind_label} belongs to context {target_label}, while the active context is {active_label}. "
        f'Call switch_context(context_id="{target_ctx}"{summary_hint}) alone BEFORE inspecting state, '
        f"reporting results, or taking follow-up actions.{extra}"
    )


def setup_import_context(context):
    setup_work_device_context(context)
    setup_assistant_context_anchor(context)
    tasks = context.services.get("task_contexts")
    if tasks is None or not context.data.get("personal_assistant"):
        return

    async def mount(event):
        imported = task_state_field(tasks, "session_management_import")
        if not imported:
            return {}
        previous = latest_path_value(context.tree, context.tree_id, event.payload["node_id"],
                                     role="context", context_kind="session_management_import")
        if previous and previous.get("content") == imported["content"] and previous.get("context_lifecycle") == "reference":
            return {}
        return {"context": imported["content"], "context_kind": "session_management_import",
                "context_source": "session_management.import", "context_lifecycle": "reference"}

    hook_id = "session-management-import"
    plugin_id = "session_management.import"
    if hook_id in {hook.id for hook in context.hooks.list()}:
        context.hooks.bind_plugin(plugin_id, mount, replace=True)
    else:
        context.hooks.register(MODEL_START, mount, hook_id=hook_id,
                              plugin_id=plugin_id, root_only=True, failure_policy="closed")


def setup_assistant_context_anchor(context):
    tasks = context.services.get("task_contexts")
    if tasks is None or not context.data.get("personal_assistant"):
        return

    async def mount(event):
        payload = event.payload if isinstance(event.payload, dict) else {}
        metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
        stored = tasks._stored_readonly() if hasattr(tasks, "_stored_readonly") else tasks.read()
        active = stored.get("active")
        docs = stored.get("documents") or {}
        message_kind = str(metadata.get("agent_message_kind") or "").strip()
        service = context.services.get("session_management")

        if message_kind == "task_notification":
            origin_session_id = str(metadata.get("origin_session_id") or "").strip()
            origin_ctx = ""
            if service is not None and origin_session_id and hasattr(service.store, "origin_context_id"):
                origin_ctx = service.store.origin_context_id(origin_session_id)
            if not origin_ctx:
                origin_ctx = _extract_notification_origin_context(payload.get("user_request"))
            if origin_ctx and origin_ctx in docs:
                if active == origin_ctx:
                    return {}
                content = _build_routing_notice("task notification", origin_ctx, active, docs)
            elif active and active in docs:
                content = (
                    "[Context routing]\n"
                    f"Active context at turn start: {_context_label(docs, active)}. "
                    "Verify in <task_context_catalog> which context owns this task; if it belongs to "
                    "another context, call switch_context alone before handling the update."
                )
            else:
                return {}
            return {
                "context": content,
                "context_kind": "assistant_context_anchor",
                "context_source": "session_management.context_anchor",
                "context_lifecycle": "turn",
            }

        if message_kind == "assistant_wakeup":
            wake_id = str(metadata.get("client_request_id") or "").strip()
            target_ctx = ""
            if service is not None and wake_id and hasattr(service.store, "wake_context"):
                target_ctx = service.store.wake_context(wake_id)
            if not target_ctx:
                return {}
            if target_ctx not in docs:
                content = (
                    "[Context routing]\n"
                    f"This private wakeup references context {target_ctx}, which no longer exists in "
                    "the catalog. Treat it as obsolete and do not act or notify the user."
                )
            elif active == target_ctx:
                return {}
            else:
                content = _build_routing_notice("private wakeup", target_ctx, active, docs)
            return {
                "context": content,
                "context_kind": "assistant_context_anchor",
                "context_source": "session_management.context_anchor",
                "context_lifecycle": "turn",
            }

        now_dt = _parse_iso(getattr(event, "time", None)) or datetime.now(timezone.utc)
        lines = ["[Task context check]"]
        if active and active in docs:
            prev_dt = _previous_turn_time(
                context.tree,
                context.tree_id,
                payload.get("user_node_id"),
                docs[active].get("last_active_at"),
            )
            idle = _format_idle(now_dt, prev_dt)
            title = str(docs[active].get("title") or "").strip() or "untitled"
            lines.append(f'Active context at turn start: {active} ("{title}"{idle}).')
        else:
            lines.append("Active context at turn start: none.")

        other_unarchived = [
            (cid, doc)
            for cid, doc in docs.items()
            if cid != active and not doc.get("archived")
        ]
        other_unarchived.sort(key=lambda item: str(item[1].get("last_active_at") or ""), reverse=True)
        if other_unarchived:
            shown = other_unarchived[:_RECENT_INDEX_LIMIT]
            entries = " | ".join(
                f'{cid} ("{str(doc.get("title") or "").strip() or "untitled"}")'
                for cid, doc in shown
            )
            remaining = len(other_unarchived) - len(shown)
            suffix = f" (+{remaining} more in <task_context_catalog>)" if remaining > 0 else ""
            lines.append(f"Recent unarchived contexts: {entries}{suffix}")

        if active and active in docs:
            lines.append(
                "Before replying or calling any tool, verify whether this request belongs to the active "
                "context above, matches another context in the catalog, or starts a new independent goal. "
                "If it does not belong to the active context, call switch_context alone first."
            )
        else:
            lines.append(
                "Before replying or calling any tool, resume a matching context from the catalog or "
                "call switch_context(context_id=null, title=...) for a new independent goal."
            )
        return {
            "context": "\n".join(lines),
            "context_kind": "assistant_context_anchor",
            "context_source": "session_management.context_anchor",
            "context_lifecycle": "turn",
        }

    hook_id = "assistant-context-anchor"
    plugin_id = "session_management.context_anchor"
    if hook_id in {hook.id for hook in context.hooks.list()}:
        context.hooks.bind_plugin(plugin_id, mount, replace=True)
    else:
        context.hooks.register(TURN_START, mount, hook_id=hook_id, plugin_id=plugin_id,
                              root_only=True, failure_policy="open")


def setup_work_device_context(context):
    service = context.services.get("session_management")
    if service is None or not context.data.get("personal_assistant"):
        return

    async def mount(event):
        owner = str(context.data.get("session_id") or context.tree_id)
        device = (service.host.chat_metadata(owner) or {}).get("workDevice")
        content = ("[Assistant work device]\nYou run on the controller (local) device. "
                   "New task_start tasks run on the selected work device below, using your controller model configuration. "
                   "Use workspace_path from that device's shared workspaces; local paths do not exist there. "
                   "Existing tasks stay on their original device after selection changes. "
                   "If task_update or task_answer_question returns work_device_mismatch, the operation was not accepted. "
                   "Use task_start to create a new task on the currently selected device, with a workspace path on that device. "
                   "Do not reuse the mismatched task or ask the user to select the device again. "
                   "You may inspect old evidence for context; check running or unknown old execution before arranging duplicate work. "
                   "Task conversation and returned results are saved locally; workspace files remain on the execution device. "
                   "If the transport reports an unavailable device after three retries, promptly use ask_user to ask what to do. Do not silently switch devices or retry execution before the user decides. Disconnection does not confirm that the remote task stopped.\n" +
                   json.dumps(device or {"device_id": "local"}, ensure_ascii=False))
        previous = latest_path_value(context.tree, context.tree_id, event.payload["node_id"],
                                     role="context", context_kind="assistant_work_device") or {}
        if previous.get("content") == content:
            return {}
        return {"context": content, "context_kind": "assistant_work_device",
                "context_source": "session_management.work_device", "context_lifecycle": "reference"}

    hook_id = "assistant-work-device"
    plugin_id = "session_management.work_device"
    if hook_id in {hook.id for hook in context.hooks.list()}:
        context.hooks.bind_plugin(plugin_id, mount, replace=True)
    else:
        context.hooks.register(MODEL_START, mount, hook_id=hook_id, plugin_id=plugin_id,
                              root_only=True, failure_policy="closed")
