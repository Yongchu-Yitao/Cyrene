"""Explicit input selection for new sends and history-based retries.

These helpers preserve command resolution and mutation order. The input record
is shallowly immutable; attachment and descriptor identity is intentionally kept.
"""
from dataclasses import dataclass, field
from typing import Any
from cyrene.workbench.http.errors import localized_error_response


@dataclass(frozen=True, slots=True)
class SendInput:
    message: str
    public_message: str
    command: str
    normalized: list[Any]
    public_attachments: list[Any]
    dynamic_command: dict[str, Any] | None = None
    dynamic_command_prompt: str = ""
    viewer_selections: list[Any] = field(default_factory=list)
    public_viewer_selections: list[Any] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class PreparedUserTurn:
    input: SendInput
    user_entry: dict[str, Any]
    now: str
    should_generate_title: bool = False
    truncate_after_id: str = ""
    retry_replaced_message_ids: set[str] = field(default_factory=set)


async def resolve_send_command(source: SendInput, chat, is_external_agent, language):
    message, public_message, command = source.message, source.public_message, source.command
    from cyrene.workbench.application.commands import parse_slash_command

    dynamic_command = None
    dynamic_command_prompt = ""

    if is_external_agent:
        declared_commands = [
            str(item.get("id") or item.get("name") or item.get("command") or "")
            if isinstance(item, dict) else str(item or "")
            for item in (chat.get("agentCommands") or [])
        ]
        if not command and declared_commands:
            parsed = parse_slash_command(
                message,
                allowed_commands=declared_commands,
            )
            if parsed.get("matched"):
                command = str(parsed.get("command") or "")
                message = str(parsed.get("arguments") or "")
        if command and declared_commands and command not in declared_commands:
            return None, localized_error_response(
                "This Agent command is not available.",
                "此 Agent 命令不可用。",
                400,
                "agent_command_unavailable",
                language=language,
            )
    else:
        message, command, dynamic_command, dynamic_command_prompt, error = await _builtin_command(message, command, chat, language)
        if error is not None:
            return None, error
    if command and not public_message:
        public_message = "/" + command

    return SendInput(message, public_message, command, source.normalized,
                     source.public_attachments, dynamic_command, dynamic_command_prompt,
                     source.viewer_selections, source.public_viewer_selections), None


async def retry_send_input(source: SendInput, user_entry, chat, is_external_agent, normalize_attachments):
    dynamic_command = source.dynamic_command
    dynamic_command_prompt = source.dynamic_command_prompt
    message = str(user_entry.get("content") or "").strip()
    public_message = message
    command = str(user_entry.get("command") or "").strip()
    from cyrene.workbench.application.commands import parse_slash_invocation

    parsed_retry_command = parse_slash_invocation(message)
    if parsed_retry_command.get("matched") and (
        not command
        or command == str(parsed_retry_command.get("command") or "")
    ):
        command = str(parsed_retry_command.get("command") or "")
        message = str(parsed_retry_command.get("arguments") or "")
    if not is_external_agent and command:
        from cyrene.workbench.chat.slash_commands import resolve_slash_command

        descriptor = await resolve_slash_command(
            command,
            str(chat.get("projectId") or ""),
        )
        if descriptor is None:
            command = ""
        elif descriptor.get("source") != "builtin":
            dynamic_command = descriptor
            dynamic_command_prompt = str(
                descriptor.get("system_prompt") or ""
            ).strip()
    normalized = normalize_attachments(user_entry.get("agentAttachments") or [])
    public_attachments = user_entry.get("attachments") if isinstance(user_entry.get("attachments"), list) else []
    viewer_selections = user_entry.get("agentViewerSelections") if isinstance(user_entry.get("agentViewerSelections"), list) else []
    public_viewer_selections = user_entry.get("viewerSelections") if isinstance(user_entry.get("viewerSelections"), list) else []
    if not viewer_selections and public_viewer_selections:
        viewer_selections = list(public_viewer_selections)
    return SendInput(message, public_message, command, normalized, public_attachments,
                     dynamic_command, dynamic_command_prompt,
                     viewer_selections, public_viewer_selections)


def append_user_message(chat, messages, source: SendInput, origin, now, short_id):
    # A process can die after saving the public turn but before Agent admission.
    # Replaying that input must retain its identity rather than append a second turn.
    if (origin.agent_originated or origin.conversation_source == "card_submission") and origin.client_request_id:
        existing = next((item for item in messages
                         if item.get("clientRequestId") == origin.client_request_id), None)
        if existing is not None:
            if (bool(existing.get("agentOriginated")) != origin.agent_originated
                    or existing.get("originSessionId", "") != origin.origin_session_id
                    or existing.get("agentMessageKind", "") != origin.agent_message_kind
                    or existing.get("content") != source.public_message):
                raise ValueError("Message request ID conflicts with an existing turn")
            return PreparedUserTurn(source, existing, now)
    if origin.agent_originated and origin.agent_message_kind in {"assistant_wakeup", "duplex_voice_wakeup"}:
        # The run needs an internal turn ID but has no public user input to project.
        return PreparedUserTurn(source, {"id": origin.client_request_id, "createdAt": now}, now)
    should_generate_title = False
    user_entry = {
        "id": short_id("msg"),
        "role": "user",
        "content": source.public_message,
        "createdAt": now,
    }
    if source.command:
        user_entry["command"] = source.command
    if origin.client_request_id:
        user_entry["clientRequestId"] = origin.client_request_id
    if origin.agent_originated:
        user_entry["agentOriginated"] = True
        if origin.agent_message_kind:
            user_entry["agentMessageKind"] = origin.agent_message_kind
    if origin.origin_session_id:
        user_entry["originSessionId"] = origin.origin_session_id
    if source.public_attachments:
        user_entry["attachments"] = source.public_attachments
    if source.normalized:
        user_entry["agentAttachments"] = source.normalized
    if source.public_viewer_selections:
        user_entry["viewerSelections"] = source.public_viewer_selections
    if source.viewer_selections:
        user_entry["agentViewerSelections"] = source.viewer_selections
    is_first_message = not any(item.get("role") == "user" for item in messages)
    messages.append(user_entry)
    if is_first_message:
        locked_agent = dict(chat.get("agent") or {})
        locked_agent["bindingLocked"] = True
        chat["agent"] = locked_agent
    title_seed = source.public_message
    if not title_seed and source.public_viewer_selections:
        from cyrene.workbench.chat.viewer_selections import viewer_selections_fallback_title

        title_seed = viewer_selections_fallback_title(source.public_viewer_selections)
    if is_first_message and chat.get("title") in ("", "New chat", "新对话", None) and title_seed:
        chat["title"] = title_seed.replace("\n", " ")[:24]
    if is_first_message and bool(title_seed) and not bool(chat.get("titleLocked")) and not chat.get("titleNamingStatus"):
        should_generate_title = True
        chat["titleNamingStatus"] = "pending"
        chat["titleNamingStartedAt"] = now

    return PreparedUserTurn(source, user_entry, now, should_generate_title)


async def _builtin_command(message, command, chat, language):
    from cyrene.workbench.application.commands import parse_slash_invocation
    dynamic_command = None
    dynamic_command_prompt = ""
    from cyrene.workbench.chat.slash_commands import resolve_slash_command

    parsed = parse_slash_invocation(message) if not command else None
    candidate = command or str((parsed or {}).get("command") or "")
    descriptor = await resolve_slash_command(
        candidate,
        str(chat.get("projectId") or ""),
    ) if candidate else None
    if descriptor is not None:
        if descriptor.get("execution") == "client":
            return message, command, dynamic_command, dynamic_command_prompt, localized_error_response(
                "This command opens a Workbench action and cannot be sent as a message.",
                "此命令用于调出工作台交互，不能直接作为消息发送。",
                400,
                "client_command_unsupported_in_turn",
                language=language,
            )
        command = str(descriptor.get("id") or "")
        dynamic_command = (
            descriptor if descriptor.get("source") != "builtin" else None
        )
        if parsed and parsed.get("matched"):
            message = str(parsed.get("arguments") or "")
        if dynamic_command:
            dynamic_command_prompt = str(
                dynamic_command.get("system_prompt") or ""
            ).strip()
    elif command:
        return message, command, dynamic_command, dynamic_command_prompt, localized_error_response(
            "Unknown Cyrene command.",
            "未知的 Cyrene 命令。",
            400,
            "unknown_command",
            language=language,
        )
    return message, command, dynamic_command, dynamic_command_prompt, None
