"""Shared projection rules for lifecycle-owned context nodes."""

from __future__ import annotations

import json
from copy import deepcopy
from collections.abc import Mapping, Sequence
from typing import Any

from .interrupted_tools import settle_interrupted_tool_calls


def context_is_turn(value: Mapping[str, Any]) -> bool:
    """Return whether a context node belongs to one user-turn suffix."""

    lifecycle = str(value.get("context_lifecycle") or "").strip().lower()
    if lifecycle:
        return lifecycle in {"turn", "model"}
    source = str(value.get("context_source") or "")
    kind = str(value.get("context_kind") or "")
    return (
        source == "TurnStart"
        or kind.startswith("turn_")
    )


def scope_turn_suffixes(path, selected):
    """Keep TurnStart mounts with their source user when task history is filtered."""
    sources = {}
    preceding_user = None
    for node in path:
        value = node.value
        if value.get("role") == "user":
            preceding_user = node
        elif (value.get("role") == "context" and context_is_turn(value)
              and value.get("context_lifecycle") != "model"):
            source = value.get("source_node_id")
            # Resolve legacy mounts on the original path, before a different
            # task's user can become the nearest surviving user.
            if not source and preceding_user is not None:
                if not value.get("run_id") or value["run_id"] == preceding_user.value.get("run_id"):
                    source = preceding_user.id
            sources[node.id] = source

    if not sources:
        return selected
    # The regular projector attaches a suffix to the preceding user message.
    # Pair them here so a reference or tool observation cannot receive it.
    suffixes = {}
    for node in selected:
        if node.id in sources:
            suffixes.setdefault(sources[node.id], []).append(node)
    result = []
    for node in selected:
        if node.id not in sources:
            result.append(node)
            if node.value.get("role") == "user":
                result.extend(suffixes.get(node.id, ()))
    return result


def selected_context_node_ids(
    nodes: Sequence[Any],
    current_run_id: str,
) -> set[str]:
    """Select visible mounts, retaining time samples at their historical positions."""

    current_stable_by_kind: dict[str, str] = {}
    turn_by_run_kind: dict[tuple[str, str], str] = {}
    references_by_kind: dict[str, str] = {}
    time_samples: set[str] = set()
    for node in nodes:
        value = getattr(node, "value", None)
        if not isinstance(value, Mapping) or value.get("role") != "context":
            continue
        node_id = str(getattr(node, "id", "") or "")
        run_id = str(value.get("run_id") or "")
        kind = str(value.get("context_kind") or node_id)
        if value.get("context_lifecycle") == "reference":
            if kind == "current_time":
                # A refresh appends a new reading after the intervening dialogue.
                time_samples.add(node_id)
            else:
                references_by_kind[kind] = node_id
        elif context_is_turn(value):
            turn_by_run_kind[(run_id, kind)] = node_id
        elif run_id == str(current_run_id or ""):
            current_stable_by_kind[kind] = node_id
    return {
        *current_stable_by_kind.values(),
        *turn_by_run_kind.values(),
        *references_by_kind.values(),
        *time_samples,
    }


def project_context_message(
    messages: list[dict[str, Any]],
    value: Mapping[str, Any],
) -> None:
    """Project stable context to system and turn context to its preceding user."""

    content = str(value.get("content") or "").strip()
    if not content:
        return
    if value.get("context_lifecycle") in {"model", "reference"}:
        # Mid-turn plugin guidance appends to the request; it must not rewrite
        # the earlier user message and invalidate its cached tool-chain prefix.
        messages.append({"role": "user", "content": content})
        return
    target_role = "user" if context_is_turn(value) else "system"
    target = next(
        (
            message
            for message in reversed(messages)
            if str(message.get("role") or "") == target_role
        ),
        None,
    )
    if target is None:
        message = {"role": target_role, "content": content}
        if target_role == "system":
            messages.insert(0, message)
        else:
            messages.append(message)
        return
    if isinstance(target.get("content"), list):
        target["content"].append({"type": "text", "text": content})
        return
    current = str(target.get("content") or "").strip()
    target["content"] = "\n\n".join(
        part for part in (current, content) if part
    )


def apply_context_projection(path):
    """Restrict model-visible context while retaining the execution ledger."""
    from dataclasses import replace
    from .tasks import STATE_KEY

    policy = path[0].value.get("context_projection", {}) if path and isinstance(path[0].value, Mapping) else {}
    if not policy:
        return path
    sources = policy.get("sources")
    if sources is not None:
        path = [node for node in path if not isinstance(node.value, Mapping) or node.value.get("role") != "context"
                or node.value.get("context_source") in sources]
    if policy.get("task_context") is False:
        root = path[0]
        path = [replace(root, value={k: v for k, v in root.value.items() if k != STATE_KEY}), *path[1:]]
    return path


def _apply_graph_overrides(path):
    # Branch-scoped overrides are applied after providers materialize their
    # snapshots and before either task or ordinary message projection.
    from dataclasses import replace
    overrides = path[0].value.get("context_graph_overrides", {}) if path and isinstance(path[0].value, Mapping) else {}
    if overrides:
        adjusted = []
        current_user = next((n for n in reversed(path) if n.value.get("role") == "user"), None)
        current_run = str(current_user.value.get("run_id") or "") if current_user else ""
        templates, current_kinds = {}, set()
        for node in path:
            value = node.value if isinstance(node.value, Mapping) else {}
            kind = str(value.get("context_kind") or "context")
            override = overrides.get(kind) if value.get("role") == "context" else None
            if isinstance(override, Mapping):
                value = dict(value, content=str(override.get("content", "")), context_source="context_graph_override")
                node = replace(node, value=value)
                templates[kind] = node
                if str(value.get("run_id") or "") == current_run:
                    current_kinds.add(kind)
            adjusted.append(node)
        # Overrides remain effective even when a provider no longer emits its
        # mount. These projection-only nodes never execute hooks or mutate the
        # durable history. Task projection may call us again; current_kinds
        # makes the transformation idempotent.
        for kind, template in templates.items():
            if kind not in current_kinds:
                value = dict(template.value, run_id=current_run, source_node_id=current_user.id if current_user else "")
                adjusted.append(replace(template, id=template.id + "-graph-override-" + current_run, value=value))
        path = adjusted

    return path


def project_model_messages(
    path: Sequence[Any],
    *,
    observation_services: Sequence[Any] = (),
) -> list[dict[str, Any]]:
    """Project the effective model history, honoring every context replacement.

    Optional services materialize transient observations for the live model call;
    durable consumers share the same projection without storing binary content.
    """

    path = settle_interrupted_tool_calls(path)

    path = _apply_graph_overrides(path)

    from .tasks import STATE_KEY, project_tasks
    # A bounded worker can restrict model-visible context without disabling the
    # internal execution ledger. Persisted policy also applies on replay.
    path = apply_context_projection(path)
    task_state = path[0].value.get(STATE_KEY) if path and isinstance(path[0].value, dict) else None
    from .images import retire_historical_images
    path = retire_historical_images(path, (task_state or {}).get("retired_image_nodes", ()))
    if task_state is not None:
        return project_tasks(path, task_state, observation_services=observation_services)
    messages: list[dict[str, Any]] = []
    current_run_id = next(
        (
            str(node.value.get("run_id") or "")
            for node in reversed(path)
            if isinstance(node.value, Mapping)
            and node.value.get("role") == "user"
        ),
        "",
    )
    active_context_ids = selected_context_node_ids(path, current_run_id)
    root_value = (
        path[0].value
        if path and isinstance(path[0].value, Mapping)
        else {}
    )
    base_system_content = str(root_value.get("content") or "")
    for node in path:
        value = node.value if isinstance(node.value, Mapping) else {}
        role = str(value.get("role") or "")
        if value.get("context_graph_checkpoint"):
            continue
        if role in {"context_compaction", "context_reflection"}:
            compacted = value.get("messages")
            if isinstance(compacted, list) and all(
                isinstance(message, Mapping) for message in compacted
            ):
                from .images import image_references
                messages = [image_references(dict(message)) for message in compacted]
                if str(value.get("run_id") or "") != current_run_id:
                    system = next(
                        (
                            message
                            for message in messages
                            if str(message.get("role") or "") == "system"
                            and message.get("compacted_block") is not True
                        ),
                        None,
                    )
                    if system is None and base_system_content:
                        messages.insert(
                            0,
                            {
                                "role": "system",
                                "content": base_system_content,
                            },
                        )
                    elif system is not None:
                        system["content"] = base_system_content
            continue
        if role == "context_body_message":
            messages.append(deepcopy(value["message"]))
            continue
        if role in {"system", "user"}:
            from .images import user_content
            content = user_content(value) if role == "user" else str(value.get("content") or "")
            messages.append({"role": role, "content": content})
        elif role == "context":
            if node.id not in active_context_ids:
                continue
            content = str(value.get("content") or "").strip()
            if not content:
                continue
            project_context_message(messages, value)
        elif role == "assistant":
            message: dict[str, Any] = {
                "role": "assistant",
                "content": str(value.get("content") or ""),
            }
            calls = value.get("tool_calls")
            if calls and value.get("pre_tool_replies"):
                if message["content"]:
                    messages.append(dict(message))
                message["content"] = ""
                for receipt in value["pre_tool_replies"]:
                    messages.append({"role": "user", "content": receipt["prompt"]})
                    if receipt["content"]:
                        messages.append({"role": "assistant", "content": receipt["content"]})
            if isinstance(calls, list) and calls:
                message["tool_calls"] = [
                    {
                        "id": str(call.get("id") or ""),
                        "type": "function",
                        "function": {
                            "name": str(call.get("name") or ""),
                            "arguments": json.dumps(
                                call.get("arguments") or {},
                                ensure_ascii=False,
                                default=str,
                            ),
                        },
                    }
                    for call in calls
                    if isinstance(call, Mapping)
                ]
                reasoning_details = value.get("reasoning_details")
                if isinstance(reasoning_details, list) and reasoning_details:
                    message["reasoning_details"] = deepcopy(reasoning_details)
            messages.append(message)
        elif role == "tool_results":
            results = value.get("results")
            observations: list[dict[str, Any]] = []
            for result in results if isinstance(results, list) else ():
                if not isinstance(result, Mapping):
                    continue
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(result.get("call_id") or ""),
                        "name": str(result.get("name") or ""),
                        "content": json.dumps(
                            {
                                "success": bool(result.get("success")),
                                **({"reference": result["task_reference"]} if result.get("task_reference") else {}),
                                "value": result.get("value"),
                                "error": str(result.get("error") or ""),
                                **(
                                    {"failure": result.get("failure")}
                                    if isinstance(result.get("failure"), Mapping)
                                    else {}
                                ),
                            },
                            ensure_ascii=False,
                            default=str,
                        ),
                    }
                )
                observation = None
                # Application services may contribute a managed multimodal
                # result adapter. The first service that recognizes this
                # tool value owns materialization. This keeps binary pixels
                # out of the durable Plugin result while allowing MCP and
                # user-authorized live resources to share the model path.
                for observation_service in observation_services:
                    builder = getattr(
                        observation_service,
                        "build_observation_content",
                        None,
                    )
                    if not callable(builder):
                        continue
                    observation = builder(
                        result.get("value"),
                        tool_name=str(result.get("name") or ""),
                    )
                    if not observation:
                        continue
                    materialize = getattr(
                        observation_service,
                        "materialize_content_block",
                        None,
                    )
                    if callable(materialize):
                        observation = [materialize(block) for block in observation]
                    break
                if observation:
                    observations.append(
                        {
                            "role": "user",
                            "content": observation,
                            "ephemeral_model_observation": True,
                        }
                    )
            messages.extend(observations)
    return messages


__all__ = [
    "project_model_messages",
    "context_is_turn",
    "project_context_message",
    "selected_context_node_ids",
]
