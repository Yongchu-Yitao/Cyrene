"""Shared projection rules for lifecycle-owned context nodes."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from .images import (
    extract_tool_image_observation,
    image_references,
    last_model_response_index,
    retire_historical_images,
    strip_tool_image_observation,
    tool_image_observation_message,
    user_content,
)
from .interrupted_tools import settle_interrupted_tool_calls
from .paths import current_request_start
from .serialization import clone_json_value

_JSON_ENCODE = json.JSONEncoder(ensure_ascii=False, default=str).encode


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


APPEND_ONLY_REFERENCE_KINDS = frozenset({
    "current_time",
    "assistant_cards",
    "assistant_work_device",
})
_APPEND_ONLY_REFERENCE_KINDS = APPEND_ONLY_REFERENCE_KINDS


def selected_context_node_ids(
    nodes: Sequence[Any],
    current_run_id: str,
) -> set[str]:
    """Select visible mounts, preserving append-only reference snapshots for cache stability."""

    current_stable_by_kind: dict[str, str] = {}
    turn_by_run_kind: dict[tuple[str, str], str] = {}
    references_by_kind: dict[str, str] = {}
    append_only_references: set[str] = set()
    for node in nodes:
        value = getattr(node, "value", None)
        if (type(value) is not dict and not isinstance(value, Mapping)) or value.get("role") != "context":
            continue
        node_id = str(getattr(node, "id", "") or "")
        run_id = str(value.get("run_id") or "")
        kind = str(value.get("context_kind") or node_id)
        if value.get("context_lifecycle") == "reference":
            if kind in _APPEND_ONLY_REFERENCE_KINDS:
                # Retain earlier snapshots at their historical positions so a new
                # status update appends at the tail without invalidating the prefix.
                append_only_references.add(node_id)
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
        *append_only_references,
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

    root_value = path[0].value if path else None
    policy = root_value.get("context_projection", {}) if (type(root_value) is dict or isinstance(root_value, Mapping)) else {}
    if not policy:
        return path
    sources = policy.get("sources")
    if sources is not None:
        path = [node for node in path if (type(node.value) is not dict and not isinstance(node.value, Mapping)) or node.value.get("role") != "context"
                or node.value.get("context_source") in sources]
    if policy.get("task_context") is False:
        root = path[0]
        path = [replace(root, value={k: v for k, v in root.value.items() if k != STATE_KEY}), *path[1:]]
    return path


def _apply_graph_overrides(path):
    # Branch-scoped overrides are applied after providers materialize their
    # snapshots and before either task or ordinary message projection.
    from dataclasses import replace
    root_value = path[0].value if path else None
    overrides = root_value.get("context_graph_overrides", {}) if (type(root_value) is dict or isinstance(root_value, Mapping)) else {}
    if overrides:
        adjusted = []
        current_user = next((n for n in reversed(path) if n.value.get("role") == "user"), None)
        current_run = str(current_user.value.get("run_id") or "") if current_user else ""
        templates, current_kinds = {}, set()
        for node in path:
            value = node.value if (type(node.value) is dict or isinstance(node.value, Mapping)) else {}
            kind = str(value.get("context_kind") or "context")
            override = overrides.get(kind) if value.get("role") == "context" else None
            if type(override) is dict or isinstance(override, Mapping):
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


def _project_prepared_messages(
    path: Sequence[Any],
    *,
    observation_services: Sequence[Any] = (),
) -> list[dict[str, Any]]:
    """Project messages from an already-settled, non-task-routed path."""

    messages: list[dict[str, Any]] = []
    current_run_id: str | None = None
    active_context_ids: set[str] | None = None
    root_val = path[0].value if path else None
    root_value = root_val if (type(root_val) is dict or isinstance(root_val, Mapping)) else {}
    base_system_content = str(root_value.get("content") or "")
    encode_json = _JSON_ENCODE
    obs_after = last_model_response_index(path) if observation_services else len(path)
    has_user_turn = any(
        (type(n.value) is dict or isinstance(n.value, Mapping))
        and n.value.get("role") == "user"
        for n in path
    )
    keep_reasoning_from = current_request_start(path) if has_user_turn else 0
    for index, node in enumerate(path):
        if getattr(node, "_store_readonly", False):
            proj_cache = node._proj_cache
            if proj_cache:
                entry = proj_cache[0]
                kind = entry[0]
                if kind == "user_str":
                    messages.append({"role": "user", "content": entry[1]})
                    continue
                if kind == "assistant":
                    msg: dict[str, Any] = {"role": "assistant", "content": entry[1]}
                    encoded_calls = entry[2]
                    if encoded_calls:
                        msg["tool_calls"] = [
                            {
                                "id": cid,
                                "type": "function",
                                "function": {"name": cname, "arguments": cargs},
                            }
                            for cid, cname, cargs in encoded_calls
                        ]
                        reasoning = entry[3]
                        if reasoning is not None and index >= keep_reasoning_from:
                            msg["reasoning_details"] = clone_json_value(reasoning)
                    messages.append(msg)
                    continue
                if kind == "tool_results" and index <= obs_after:
                    for cid, rname, content_str in entry[1]:
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": cid,
                                "name": rname,
                                "content": content_str,
                            }
                        )
                    continue
                if kind == "system":
                    messages.append({"role": "system", "content": entry[1]})
                    continue
        raw_value = node.value
        value = raw_value if (type(raw_value) is dict or isinstance(raw_value, Mapping)) else {}
        role = value.get("role")
        if type(role) is not str:
            role = str(role or "")
        if value.get("context_graph_checkpoint"):
            continue
        if role == "user":
            content = user_content(value)
            if type(content) is str and getattr(node, "_store_readonly", False) and not node._proj_cache:
                node._proj_cache.append(("user_str", content))
            messages.append({"role": "user", "content": content})
            continue
        if role == "assistant":
            content_str = str(value.get("content") or "")
            if value.get("partial") is True and value.get("interrupted") is True and content_str:
                content_str = f"{content_str}\n\n[Interrupted by user before completion]"
            calls = value.get("tool_calls")
            pre_tool_replies = value.get("pre_tool_replies")
            if calls and pre_tool_replies:
                message: dict[str, Any] = {"role": "assistant", "content": content_str}
                if message["content"]:
                    messages.append(dict(message))
                message["content"] = ""
                for receipt in pre_tool_replies:
                    messages.append({"role": "user", "content": receipt["prompt"]})
                    if receipt["content"]:
                        messages.append({"role": "assistant", "content": receipt["content"]})
                if type(calls) is list and calls:
                    message["tool_calls"] = [
                        {
                            "id": str(call.get("id") or ""),
                            "type": "function",
                            "function": {
                                "name": str(call.get("name") or ""),
                                "arguments": encode_json(call.get("arguments") or {}),
                            },
                        }
                        for call in calls
                        if type(call) is dict or isinstance(call, Mapping)
                    ]
                    reasoning_details = value.get("reasoning_details")
                    if (
                        index >= keep_reasoning_from
                        and isinstance(reasoning_details, list)
                        and reasoning_details
                    ):
                        message["reasoning_details"] = clone_json_value(reasoning_details)
                messages.append(message)
                continue
            message = {"role": "assistant", "content": content_str}
            encoded_calls_list: list[tuple[str, str, str]] = []
            reasoning_details = None
            if type(calls) is list and calls:
                tool_calls: list[dict[str, Any]] = []
                for call in calls:
                    if type(call) is not dict and not isinstance(call, Mapping):
                        continue
                    call_args = call.get("arguments")
                    cid = str(call.get("id") or "")
                    cname = str(call.get("name") or "")
                    cargs = encode_json(call_args if call_args else {})
                    encoded_calls_list.append((cid, cname, cargs))
                    tool_calls.append(
                        {
                            "id": cid,
                            "type": "function",
                            "function": {"name": cname, "arguments": cargs},
                        }
                    )
                message["tool_calls"] = tool_calls
                raw_reasoning = value.get("reasoning_details")
                if isinstance(raw_reasoning, list) and raw_reasoning:
                    reasoning_details = raw_reasoning
                    if index >= keep_reasoning_from:
                        message["reasoning_details"] = clone_json_value(raw_reasoning)
            if getattr(node, "_store_readonly", False) and not node._proj_cache:
                node._proj_cache.append(
                    ("assistant", content_str, tuple(encoded_calls_list), reasoning_details)
                )
            messages.append(message)
            continue
        if role == "tool_results":
            results = value.get("results")
            observations: list[dict[str, Any]] = []
            encoded_results_list: list[tuple[str, str, str]] | None = (
                [] if (index <= obs_after and getattr(node, "_store_readonly", False) and not node._proj_cache) else None
            )
            for result in results if isinstance(results, list) else ():
                if type(result) is not dict and not isinstance(result, Mapping):
                    continue
                raw_value = result.get("value")
                native_image = (
                    extract_tool_image_observation(raw_value)
                    if result.get("success")
                    else None
                )
                projected_value = (
                    strip_tool_image_observation(raw_value)
                    if native_image is not None
                    else raw_value
                )
                task_ref = result.get("task_reference")
                if task_ref:
                    payload: dict[str, Any] = {
                        "success": bool(result.get("success")),
                        "reference": task_ref,
                        "value": projected_value,
                        "error": str(result.get("error") or ""),
                    }
                else:
                    payload = {
                        "success": bool(result.get("success")),
                        "value": projected_value,
                        "error": str(result.get("error") or ""),
                    }
                failure = result.get("failure")
                if type(failure) is dict or isinstance(failure, Mapping):
                    payload["failure"] = failure
                cid = str(result.get("call_id") or "")
                rname = str(result.get("name") or "")
                content_str = encode_json(payload)
                if encoded_results_list is not None:
                    encoded_results_list.append((cid, rname, content_str))
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": cid,
                        "name": rname,
                        "content": content_str,
                    }
                )
                if native_image is not None:
                    effective_tool = rname
                    if (
                        rname == "toolbox"
                        and isinstance(raw_value, Mapping)
                        and raw_value.get("operation") == "invoke"
                        and raw_value.get("name")
                    ):
                        effective_tool = str(raw_value["name"])
                    observations.append(
                        tool_image_observation_message(
                            native_image,
                            tool_name=effective_tool,
                        )
                    )
                    encoded_results_list = None
                # Older tool results already carry their artifact references.
                # Do not re-materialize MCP images or live desktop frames.
                if index > obs_after:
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
                            tool_name=rname,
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
            if encoded_results_list is not None:
                node._proj_cache.append(("tool_results", tuple(encoded_results_list)))
            if observations:
                messages.extend(observations)
            continue
        if role == "context":
            if active_context_ids is None:
                if current_run_id is None:
                    current_run_id = ""
                    for candidate in reversed(path):
                        cval = candidate.value
                        if (type(cval) is dict or isinstance(cval, Mapping)) and cval.get("role") == "user":
                            current_run_id = str(cval.get("run_id") or "")
                            break
                active_context_ids = selected_context_node_ids(path, current_run_id)
            if node.id not in active_context_ids:
                continue
            content = str(value.get("content") or "").strip()
            if not content:
                continue
            project_context_message(messages, value)
            continue
        if role == "system":
            content_str = str(value.get("content") or "")
            if getattr(node, "_store_readonly", False) and not node._proj_cache:
                node._proj_cache.append(("system", content_str))
            messages.append({"role": "system", "content": content_str})
            continue
        if role == "context_body_message":
            messages.append(clone_json_value(value["message"]))
            continue
        if role == "context_compaction" or role == "context_reflection":
            compacted = value.get("messages")
            if isinstance(compacted, list) and all(
                type(message) is dict or isinstance(message, Mapping) for message in compacted
            ):
                if current_run_id is None:
                    current_run_id = ""
                    for candidate in reversed(path):
                        cval = candidate.value
                        if (type(cval) is dict or isinstance(cval, Mapping)) and cval.get("role") == "user":
                            current_run_id = str(cval.get("run_id") or "")
                            break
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
    return messages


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
    path = retire_historical_images(path, (task_state or {}).get("retired_image_nodes", ()))
    if task_state is not None:
        return project_tasks(
            path,
            task_state,
            observation_services=observation_services,
            _prepared=True,
        )
    return _project_prepared_messages(path, observation_services=observation_services)


__all__ = [
    "project_model_messages",
    "context_is_turn",
    "project_context_message",
    "selected_context_node_ids",
]
