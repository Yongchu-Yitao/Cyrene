"""DeepSeek Chat Completions compatibility, owned entirely by the provider.

Contract: https://api-docs.deepseek.com/guides/thinking_mode/
Forced tool choices require non-thinking mode. Tools-enabled thinking requests
must replay original reasoning even for assistant turns without tool calls.
"""

from collections.abc import Mapping
import json
from typing import Any


def _reasoning(message):
    for key in ("reasoning_content", "reasoning"):
        value = message.get(key)
        if isinstance(value, str):
            return value
    details = message.get("reasoning_details")
    if isinstance(details, list) and details and all(
        isinstance(item, Mapping)
        and item.get("type") == "reasoning.text"
        and isinstance(item.get("text"), str)
        for item in details
    ):
        return "".join(item["text"] for item in details)
    return None


def _signature(message):
    content = message.get("content") or ""
    if not isinstance(content, str):
        return None
    calls = message.get("tool_calls") or []
    if calls:
        signature = []
        for call in calls:
            source = call.get("function") or call
            arguments = source.get("arguments", {})
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    return None
            if not call.get("id"):
                return None
            signature.append((call["id"], source.get("name"),
                              json.dumps(arguments, sort_keys=True, ensure_ascii=False)))
        return content, tuple(signature)
    # Empty or transformed assistant records cannot identify a stored response.
    return (content, ()) if content else None


def _last_user_index(messages) -> int:
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            return index
    return -1


def restore_reasoning(messages, context, model):
    """Recover only exact, unambiguous responses on this conversation's path.

    Nonempty tool reasoning travels through the core projection. Empty reasoning
    and plain assistant reasoning must also be replayed from the exact record
    within the active user turn. Prior completed user turns do not replay
    historical reasoning.
    Never fetch another branch or guess reasoning for summaries/foreign models.
    """
    last_user = _last_user_index(messages)
    missing = [i for i, message in enumerate(messages)
               if i > last_user and message.get("role") == "assistant" and _reasoning(message) is None]
    if not missing or context.tree is None or not context.tree_id or not context.node_id:
        return messages
    path = context.tree.get_path(context.tree_id, context.node_id)
    from cyrene.core.context.tasks import STATE_KEY

    needed_shapes: set[tuple[str, int]] = set()
    missing_signatures: dict[int, Any] = {}
    for i in missing:
        message = messages[i]
        sig = _signature(message)
        if sig is not None:
            missing_signatures[i] = sig
            needed_shapes.add((sig[0], len(sig[1])))
    if not needed_shapes:
        return messages

    task_state = path[0].value.get(STATE_KEY) if path and isinstance(path[0].value, Mapping) else None
    active_task = task_state.get("active") if task_state else None
    candidates: dict[Any, set[str | None]] = {}
    for node in path:
        value = node.value
        if not isinstance(value, Mapping) or value.get("role") != "assistant":
            continue
        content = value.get("content") or ""
        calls = value.get("tool_calls") or ()
        if not isinstance(content, str) or (content, len(calls)) not in needed_shapes:
            continue
        signature = _signature(value)
        if signature is None:
            continue
        eligible = value.get("model") == model and (
            not task_state or value.get("task_context_id") == active_task
        )
        reasoning = _reasoning(value) if eligible else None
        candidates.setdefault(signature, set()).add(reasoning)
    result = None
    for i, sig in missing_signatures.items():
        matches = candidates.get(sig)
        if matches and len(matches) == 1 and None not in matches:
            if result is None:
                result = list(messages)
            result[i] = {**messages[i], "reasoning_content": next(iter(matches))}
    return result if result is not None else messages


def normalize_reasoning_content(payload):
    """Project reasoning / reasoning_details into reasoning_content without toggling thinking."""
    result = dict(payload)
    missing = False
    raw_messages = payload.get("messages")
    if raw_messages:
        last_user = _last_user_index(raw_messages)
        new_messages = None
        for index, message in enumerate(raw_messages):
            if message.get("role") != "assistant":
                continue
            reasoning = _reasoning(message)
            if index > last_user and reasoning is None:
                missing = True
            needs_update = (
                (reasoning is not None and message.get("reasoning_content") != reasoning)
                or "reasoning" in message
                or "reasoning_details" in message
            )
            if needs_update:
                updated = dict(message)
                if reasoning is not None:
                    updated["reasoning_content"] = reasoning
                # These are Cyrene/OpenRouter representations, not Chat Completions reasoning_content.
                updated.pop("reasoning", None)
                updated.pop("reasoning_details", None)
                if new_messages is None:
                    new_messages = list(raw_messages)
                new_messages[index] = updated
        if new_messages is not None:
            result["messages"] = new_messages
    return result, missing


def adapt_payload(payload):
    result, missing = normalize_reasoning_content(payload)
    choice = result.get("tool_choice")
    forced = choice == "required" or isinstance(choice, Mapping)
    if forced or (result.get("tools") and missing):
        # Do not weaken forced permission decisions or fabricate lost reasoning.
        result["thinking"] = {"type": "disabled"}
        result.pop("reasoning_effort", None)
    return result


def adapt_provider_payload(payload, provider_id):
    return adapt_payload(payload) if provider_id == "deepseek" else payload
