"""Exact and explicitly scoped grants serialized by the session state lock."""
from __future__ import annotations
import hashlib
import json
from collections.abc import Mapping
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

from ..permission import resumed_call_grants

class PermissionGrants:
    def __init__(self, lock: Any) -> None:
        self.lock = lock
        self.once: set[str] = set()
        self.session: set[str] = set()

    @staticmethod
    def fingerprint(
        tool_name: str,
        arguments: Mapping[str, Any],
        request: Mapping[str, Any],
    ) -> str:
        explicit = str(request.get("fingerprint") or "").strip()
        if explicit:
            return explicit
        payload = {
            "tool": str(tool_name or "").strip(),
            "arguments": dict(arguments),
            "kind": str(request.get("kind") or "scope_elevation"),
            "operation": str(request.get("operation") or ""),
            "path_hint": str(request.get("path_hint") or ""),
            "reason": str(request.get("reason") or "")[:500],
        }
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def session_fingerprint(tool_name: str, request: Mapping[str, Any]) -> str:
        """Only boundaries declaring a scope may authorize different arguments."""
        scope = request.get("session_scope")
        if bool(request.get("single_use")) or not isinstance(scope, Mapping) or not scope:
            return ""
        payload = {
            "tool": str(tool_name or "").strip(),
            "kind": str(request.get("kind") or "scope_elevation"),
            "scope": dict(scope),
        }
        encoded = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            default=str,
        ).encode("utf-8")
        return "scope:v1:" + hashlib.sha256(encoded).hexdigest()

    def has_session_grant(self, fingerprint: str) -> bool:
        """Check a scope without materializing the exact invocation payload."""
        if not fingerprint:
            return False
        with self.lock:
            return fingerprint in self.session

    def restore(self, root_value: Mapping[str, Any]) -> None:
        with self.lock:
            self.session = {
                str(item).strip()
                for item in root_value.get("permission_session_grants") or ()
                if str(item).strip()
            }

    @contextmanager
    def for_resumed_call(self, fingerprints):
        # Limit a one-shot decision to this execution, including nested toolbox calls.
        grants = set(fingerprints)
        token = resumed_call_grants.set((self, grants))
        try:
            yield
        finally:
            with self.lock:
                grants.clear()
            resumed_call_grants.reset(token)

    def consume(self, fingerprint: str, session_fingerprint: str = "") -> bool:
        normalized = str(fingerprint or "").strip()
        if not normalized:
            return False
        with self.lock:
            if normalized in self.session or (
                session_fingerprint and session_fingerprint in self.session
            ):
                return True
            resumed = resumed_call_grants.get()
            if resumed is not None and resumed[0] is self and normalized in resumed[1]:
                resumed[1].remove(normalized)
                return True
            if normalized in self.once:
                self.once.remove(normalized)
                return True
        return False

    def record_answer(self, pending, answer: str, store: Any, tree: Any, *, bound_to_call=False) -> bool:
        """Grant only an offered affirmative choice, under the state lock."""
        permission = pending["permission"]
        fingerprint = str(permission.get("fingerprint") or "").strip()
        choice = permission_choice(pending.get("options"), answer)
        if not fingerprint or choice is None or choice.get("decision") != "allow":
            return False
        scope = choice.get("scope")
        if scope not in {"once", "session"}:
            return False
        if scope == "session" and permission.get("single_use"):
            return False
        with self.lock:
            if scope == "session":
                grant = self.session_fingerprint(str(permission.get("tool_name") or ""), permission) or fingerprint
                self.session.add(grant)
                self.persist(grant, store, tree)
            elif not bound_to_call:
                self.once.add(fingerprint)
        return True

    def persist(self, fingerprint: str, store: Any, tree: Any) -> None:
        normalized = str(fingerprint or "").strip()
        if not normalized:
            return
        use_working = hasattr(store, "_lease")
        if use_working:
            from ..context.task_storage import working_node

            root = working_node(store, tree.id, tree.root_id)
        else:
            root = store.get_node(tree.id, tree.root_id)
        value = dict(root.value) if isinstance(root.value, Mapping) else {}
        grants = {
            str(item).strip()
            for item in value.get("permission_session_grants") or ()
            if str(item).strip()
        }
        grants.add(normalized)
        value["permission_session_grants"] = sorted(grants)
        if use_working:
            store.update_node(tree.id, root.id, value, _working=True)
        else:
            store.update_node(tree.id, root.id, value)



PERMISSION_QUESTION_KINDS: frozenset[str] = frozenset({
    "permission",
    "permission.requested",
    "scope_elevation",
    "broad_read_confirmation",
    "task_permission_request",
    "extension_change",
    "write_permission_request",
    "read_elevation",
    "subshell_elevation",
    "external_delivery_request",
    "external_upload_confirmation",
    "delete_confirmation",
    "destructive_confirmation",
    "self_configuration_confirmation",
    "host_lifecycle_confirmation",
    "git_commit",
})


def is_permission_question_kind(kind: Any, options: Any = None) -> bool:
    """Return whether a question kind or its typed options represent a permission prompt."""
    normalized = str(kind or "").strip()
    if normalized in PERMISSION_QUESTION_KINDS:
        return True
    if isinstance(options, (list, tuple)) and options:
        return all(
            isinstance(option, Mapping)
            and bool(option.get("id"))
            and (
                (option.get("decision") == "allow" and option.get("scope") in {"once", "session"})
                or (option.get("decision") == "deny" and option.get("scope") == "none")
            )
            for option in options
        )
    return False


def is_permission_question(pending: Any) -> bool:
    """Return whether a pending question payload is a permission approval request."""
    if not isinstance(pending, Mapping):
        return False
    if isinstance(pending.get("permission"), Mapping) and pending.get("permission"):
        return True
    if bool(pending.get("hideAnswerInChat") or pending.get("hide_answer_in_chat")):
        return True
    kind = pending.get("kind") or pending.get("questionKind")
    return is_permission_question_kind(kind, pending.get("options"))


def permission_choice(options, answer: str) -> Mapping[str, Any] | None:
    """Resolve an issued option ID without interpreting its display label."""
    matches = [item for item in options or () if isinstance(item, Mapping) and item.get("id") == answer]
    return matches[0] if len(matches) == 1 else None


def permission_options(once_label="允许这次", *, allow_session=False):
    options = [{"id": "allow_once", "label": once_label, "decision": "allow", "scope": "once"}]
    if allow_session:
        options.append({"id": "allow_session", "label": "本次会话内总是允许", "decision": "allow", "scope": "session"})
    options.append({"id": "deny", "label": "拒绝", "decision": "deny", "scope": "none"})
    return options


def _markdown_code_fence(text: str) -> str:
    longest = 0
    current = 0
    for char in text:
        if char == "`":
            current += 1
            if current > longest:
                longest = current
        else:
            current = 0
    return "`" * max(3, longest + 1)


def _markdown_code_block(body: str, lang: str = "") -> str:
    fence = _markdown_code_fence(body)
    return f"{fence}{lang}\n{body}\n{fence}"


def _markdown_inline_code(text: str) -> str:
    longest = 0
    current = 0
    for char in text:
        if char == "`":
            current += 1
            if current > longest:
                longest = current
        else:
            current = 0
    ticks = "`" * (longest + 1)
    padded = f" {text} " if text.startswith("`") or text.endswith("`") else text
    return f"{ticks}{padded}{ticks}"


def _format_permission_reason(reason: str, *, tool_name: str) -> str:
    """Keep shell commands and literal '$' safe from Markdown/KaTeX rendering."""
    main_body, sep, checks_tail = reason.partition("\nFile checks: ")
    formatted_main = main_body
    if "命令：" in main_body:
        prefix, command_body = main_body.split("命令：", 1)
        command_body = command_body.strip("\n")
        block = _markdown_code_block(command_body, "sh")
        prefix_clean = prefix.strip()
        if prefix_clean:
            formatted_main = f"{prefix_clean}\n命令：\n{block}"
        else:
            formatted_main = f"命令：\n{block}"
    elif (
        tool_name == "Bash"
        and main_body
        and not main_body.startswith("Explicit file postconditions")
    ):
        formatted_main = f"\n{_markdown_code_block(main_body, 'sh')}"
    elif "$" in main_body:
        formatted_main = main_body.replace("$", "\\$")
    if not sep:
        return formatted_main
    checks_text = _markdown_inline_code(checks_tail) if "$" in checks_tail else checks_tail
    return f"{formatted_main}\nFile checks: {checks_text}"


def permission_question(
    request, *, tool_name, operation, kind, requires_human, fingerprint,
    session_fingerprint, round_id, client_request_id,
):
    """Render the boundary's exact options and its explicitly declared scope."""
    path_hint = str(request.get("path_hint") or "").strip()
    reason = str(request.get("reason") or "").strip()
    rendered_path = _markdown_inline_code(path_hint) if "$" in path_hint else path_hint
    detail = f"\n目标：{rendered_path}" if path_hint else ""
    rendered_reason = _format_permission_reason(reason, tool_name=tool_name) if reason else ""
    why = f"\n原因：{rendered_reason}" if rendered_reason else ""
    options = permission_options(allow_session=bool(session_fingerprint))
    authored_options = request.get("options")
    if isinstance(authored_options, list) and authored_options:
        # Custom labels are display-only. Old untyped choices cannot grant access.
        options = [
            dict(item) for item in authored_options
            if isinstance(item, Mapping)
            and item.get("id")
            and ((item.get("decision") == "allow" and item.get("scope") in {"once", "session"})
                 or (item.get("decision") == "deny" and item.get("scope") == "none"))
        ]
        if not options:
            options = [{"id": "deny", "label": "拒绝", "decision": "deny", "scope": "none"}]
    if request.get("single_use") or not session_fingerprint:
        options = [item for item in options if item["scope"] != "session"]
    scope_hint = str(request.get("scope_hint") or "").strip()
    scope_prefix = f"{scope_hint} " if scope_hint and scope_hint[-1].isascii() else scope_hint
    action_label = f"{scope_prefix}{operation}".strip()
    lead_space = " " if action_label and action_label[0].isascii() else ""
    session_hint = (
        "\n选择本次会话允许后，同一工具的同类操作无需再次确认；远程授权仅适用于同一设备和项目。"
        if session_fingerprint else ""
    )
    return {
        "status": "awaiting_user",
        # A grant identifies an operation. A reply addresses one issued prompt.
        "question_id": f"permission_{uuid4().hex}",
        "kind": kind,
        "text": (
            f"Agent 尝试执行{lead_space}{action_label}\n\n"
            f"工具：{tool_name}{detail}{why}\n\n"
            f"请确认是否允许此精确操作。{session_hint}"
        ),
        "options": options,
        "allow_custom": False,
        "round_id": round_id,
        "client_request_id": client_request_id,
        "permission": {
            **request,
            "fingerprint": fingerprint,
            "tool_name": tool_name,
        },
    }
