"""Loopback OpenAI-compatible model gateway routes for external Agents."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from typing import Any, AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from cyrene.agents.model_gateway import (
    _openai_response,
    authorize_model_gateway,
    call_model_gateway,
)
from cyrene.localization import localized

logger = logging.getLogger(__name__)


def _gateway_error(
    en: str,
    zh: str,
    code: str,
    status_code: int,
) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "message": localized(en, zh),
                "code": code,
            }
        },
        status_code=status_code,
    )


async def _gateway_request_body(
    request: Request,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    try:
        body = await request.json()
    except ValueError:
        return None, _gateway_error(
            "request body must be valid JSON",
            "请求体必须是有效的 JSON。",
            "invalid_json",
            400,
        )
    if not isinstance(body, dict):
        return None, _gateway_error(
            "request body must be an object",
            "请求体必须是对象。",
            "invalid_request",
            400,
        )
    return body, None


def _responses_content_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return str(value or "")
    parts: list[str] = []
    for part in value:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and str(part.get("type") or "") in {
            "input_text", "output_text", "text",
        }:
            parts.append(str(part.get("text") or ""))
    return "".join(parts)


def _responses_input_to_messages(value: Any) -> list[dict[str, Any]]:
    """Map OpenAI Responses input items to Cyrene's chat-shaped LLM API."""
    if isinstance(value, str):
        return [{"role": "user", "content": value}]
    if not isinstance(value, list):
        return [{"role": "user", "content": str(value or "")}]
    messages: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type") or "message")
        if item_type == "function_call_output":
            messages.append({
                "role": "tool",
                "tool_call_id": str(item.get("call_id") or item.get("id") or ""),
                "content": _responses_content_text(item.get("output")),
            })
        elif item_type == "function_call":
            messages.append({
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": str(item.get("call_id") or item.get("id") or ""),
                    "type": "function",
                    "function": {
                        "name": str(item.get("name") or ""),
                        "arguments": str(item.get("arguments") or "{}"),
                    },
                }],
            })
        else:
            messages.append({
                "role": str(item.get("role") or "user"),
                "content": _responses_content_text(item.get("content")),
            })
    return messages


def _responses_tools(value: Any) -> list[dict[str, Any]] | None:
    if not isinstance(value, list):
        return None
    tools: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict) or str(item.get("type") or "") != "function":
            continue
        function = item.get("function") if isinstance(item.get("function"), dict) else None
        if function is None:
            function = {
                "name": str(item.get("name") or ""),
                "description": str(item.get("description") or ""),
                "parameters": item.get("parameters") if isinstance(item.get("parameters"), dict) else {},
            }
        tools.append({"type": "function", "function": function})
    return tools or None


def _responses_output(message: dict[str, Any]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    text = str(message.get("content") or "")
    if text:
        output.append({
            "id": f"msg_{secrets.token_hex(8)}",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        })
    for call in message.get("tool_calls") if isinstance(message.get("tool_calls"), list) else []:
        if not isinstance(call, dict):
            continue
        function = call.get("function") if isinstance(call.get("function"), dict) else {}
        output.append({
            "type": "function_call",
            "id": str(call.get("id") or ""),
            "call_id": str(call.get("id") or ""),
            "name": str(function.get("name") or ""),
            "arguments": str(function.get("arguments") or "{}"),
            "status": "completed",
        })
    return output


def _responses_sse_event(event_type: str, payload: dict[str, Any]) -> str:
    return (
        f"event: {event_type}\n"
        f"data: {json.dumps({'type': event_type, **payload}, ensure_ascii=False)}\n\n"
    )


def _responses_function_call_events(
    item: dict[str, Any],
    output_index: int,
) -> list[str]:
    arguments = str(item.get("arguments") or "{}")
    added_item = {**item, "status": "in_progress", "arguments": ""}
    coordinates = {
        "item_id": str(item.get("id") or ""),
        "output_index": output_index,
    }
    events = [
        _responses_sse_event(
            "response.output_item.added",
            {"output_index": output_index, "item": added_item},
        ),
    ]
    if arguments:
        events.append(_responses_sse_event(
            "response.function_call_arguments.delta",
            {**coordinates, "delta": arguments},
        ))
    events.append(_responses_sse_event(
        "response.function_call_arguments.done",
        {**coordinates, "arguments": arguments},
    ))
    events.append(_responses_sse_event(
        "response.output_item.done",
        {"output_index": output_index, "item": item},
    ))
    return events


def _responses_stream_events(payload: dict[str, Any]) -> list[str]:
    """Build a complete Responses SSE lifecycle for text and tool calls.

    Pi's Responses consumer creates content blocks from output-item lifecycle
    events before applying deltas. Sending only a delta and response.completed
    makes it discard the content and can leave the Agent turn waiting forever.
    """
    events = [
        _responses_sse_event(
            "response.created",
            {"response": {**payload, "status": "in_progress", "output": []}},
        )
    ]
    for output_index, item in enumerate(payload.get("output") or []):
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type") or "")
        if item_type == "message":
            added_item = {**item, "status": "in_progress", "content": []}
            events.append(_responses_sse_event(
                "response.output_item.added",
                {"output_index": output_index, "item": added_item},
            ))
            for content_index, part in enumerate(item.get("content") or []):
                if not isinstance(part, dict) or str(part.get("type") or "") != "output_text":
                    continue
                text = str(part.get("text") or "")
                empty_part = {**part, "text": ""}
                coordinates = {
                    "item_id": str(item.get("id") or ""),
                    "output_index": output_index,
                    "content_index": content_index,
                }
                events.append(_responses_sse_event(
                    "response.content_part.added",
                    {**coordinates, "part": empty_part},
                ))
                if text:
                    events.append(_responses_sse_event(
                        "response.output_text.delta",
                        {**coordinates, "delta": text},
                    ))
                events.append(_responses_sse_event(
                    "response.output_text.done",
                    {**coordinates, "text": text},
                ))
                events.append(_responses_sse_event(
                    "response.content_part.done",
                    {**coordinates, "part": part},
                ))
            events.append(_responses_sse_event(
                "response.output_item.done",
                {"output_index": output_index, "item": item},
            ))
        elif item_type == "function_call":
            events.extend(_responses_function_call_events(item, output_index))
    events.append(_responses_sse_event("response.completed", {"response": payload}))
    events.append("data: [DONE]\n\n")
    return events


_CHAT_STREAM_EVENT_TYPES = frozenset({"reply_delta", "reasoning_delta"})
_RESPONSES_STREAM_EVENT_TYPES = frozenset({"reply_delta"})


async def _start_gateway_stream(
    body: dict[str, Any],
    scope: dict[str, Any],
    *,
    allowed_event_types: frozenset[str],
) -> tuple[
    asyncio.Task[None],
    asyncio.Queue[tuple[str, Any]],
    tuple[str, Any],
]:
    """Run ``call_model_gateway`` concurrently while forwarding live deltas.

    Awaiting the first queue item before returning ``StreamingResponse`` keeps
    pre-stream validation, auth, and upstream connection errors on standard
    JSON HTTP error responses while starting SSE immediately on token #1.
    """
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    async def on_stream_event(event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        if str(event.get("type") or "") in allowed_event_types and event.get("delta"):
            queue.put_nowait(("event", event))

    async def runner() -> None:
        try:
            result = await call_model_gateway(
                body,
                scope,
                model_stream=on_stream_event,
            )
        except BaseException as exc:
            queue.put_nowait(("error", exc))
        else:
            queue.put_nowait(("done", result))

    task = asyncio.create_task(runner())
    try:
        first = await queue.get()
    except BaseException:
        if not task.done():
            task.cancel()
            try:
                await task
            except BaseException:
                pass
        raise
    return task, queue, first


async def _cancel_gateway_task(task: asyncio.Task[None]) -> None:
    if not task.done():
        task.cancel()
        try:
            await task
        except BaseException:
            pass


def register_agent_model_gateway_routes(router: APIRouter) -> None:
    @router.post("/api/agent-model-gateway/v1/chat/completions", include_in_schema=False)
    async def api_agent_model_gateway_chat(request: Request):
        scope = authorize_model_gateway(str(request.headers.get("authorization") or ""))
        if scope is None:
            logger.info("gateway chat/completions rejected: missing or expired token")
            return _gateway_error(
                "invalid or expired gateway token",
                "模型网关令牌无效或已过期。",
                "invalid_gateway_token",
                401,
            )
        logger.info("gateway chat/completions authorized [chat=%s model=%s]", (scope or {}).get("chatId") or "?", (scope or {}).get("modelIdentity", {}).get("model") or "?")
        body, body_error = await _gateway_request_body(request)
        if body_error is not None:
            return body_error
        assert body is not None
        try:
            if not body.get("stream"):
                result = await call_model_gateway(body, scope)
                if result == "":
                    return _gateway_error(
                        "Cyrene model is not configured",
                        "尚未配置 Cyrene 模型。",
                        "model_gateway_unavailable",
                        503,
                    )
                message = result if isinstance(result, dict) else {"role": "assistant", "content": str(result or "")}
                return _openai_response(message, str(body.get("model") or ""))

            task, queue, first = await _start_gateway_stream(
                body,
                scope,
                allowed_event_types=_CHAT_STREAM_EVENT_TYPES,
            )
            if first[0] == "error":
                raise first[1]
            if first[0] == "done" and first[1] == "":
                return _gateway_error(
                    "Cyrene model is not configured",
                    "尚未配置 Cyrene 模型。",
                    "model_gateway_unavailable",
                    503,
                )

            requested_model = str(body.get("model") or "")
            completion_id = f"chatcmpl_{secrets.token_hex(8)}"
            created = int(time.time())
            default_model = str(
                (scope.get("modelIdentity") or {}).get("model")
                or requested_model
                or "cyrene-managed"
            )

            def _chunk(
                delta: dict[str, Any],
                *,
                finish_reason: str | None = None,
                model: str | None = None,
                usage: dict[str, Any] | None = None,
            ) -> str:
                frame: dict[str, Any] = {
                    "id": completion_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model or default_model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
                }
                if usage:
                    frame["usage"] = usage
                return "data: " + json.dumps(frame, ensure_ascii=False) + "\n\n"

            async def stream() -> AsyncIterator[str]:
                sent_role = False
                streamed_text: list[str] = []
                streamed_any = False
                current = first
                try:
                    while True:
                        kind, item = current
                        if kind == "event":
                            etype = str(item.get("type") or "")
                            delta_text = str(item.get("delta") or "")
                            if delta_text:
                                delta_payload: dict[str, Any] = {}
                                if not sent_role:
                                    delta_payload["role"] = "assistant"
                                    sent_role = True
                                if etype == "reply_delta":
                                    delta_payload["content"] = delta_text
                                    streamed_text.append(delta_text)
                                    streamed_any = True
                                    yield _chunk(delta_payload)
                                elif etype == "reasoning_delta":
                                    delta_payload["reasoning_content"] = delta_text
                                    streamed_any = True
                                    yield _chunk(delta_payload)
                        elif kind == "done":
                            message = (
                                item
                                if isinstance(item, dict)
                                else {"role": "assistant", "content": str(item or "")}
                            )
                            if not streamed_any:
                                payload = _openai_response(message, requested_model)
                                choice = payload["choices"][0]
                                yield "data: " + json.dumps({
                                    **payload,
                                    "object": "chat.completion.chunk",
                                    "choices": [{"index": 0, "delta": dict(choice["message"]), "finish_reason": choice["finish_reason"]}],
                                }, ensure_ascii=False) + "\n\n"
                                yield "data: [DONE]\n\n"
                                return
                            final_model = str(message.get("model") or default_model)
                            usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
                            already = "".join(streamed_text)
                            final_content = str(message.get("content") or "")
                            if final_content:
                                suffix = (
                                    final_content
                                    if not already
                                    else final_content[len(already):]
                                    if final_content.startswith(already)
                                    else ""
                                )
                                if suffix:
                                    tail_delta: dict[str, Any] = {"content": suffix}
                                    if not sent_role:
                                        tail_delta["role"] = "assistant"
                                        sent_role = True
                                    yield _chunk(tail_delta, model=final_model)
                            tool_calls = message.get("tool_calls") if isinstance(message.get("tool_calls"), list) else []
                            if tool_calls:
                                delta_tool_calls = [
                                    {"index": idx, **call}
                                    for idx, call in enumerate(tool_calls)
                                    if isinstance(call, dict)
                                ]
                                if delta_tool_calls:
                                    tc_delta: dict[str, Any] = {"tool_calls": delta_tool_calls}
                                    if not sent_role:
                                        tc_delta["role"] = "assistant"
                                        sent_role = True
                                    yield _chunk(tc_delta, model=final_model)
                            finish_reason = "tool_calls" if tool_calls else "stop"
                            yield _chunk({}, finish_reason=finish_reason, model=final_model, usage=usage)
                            yield "data: [DONE]\n\n"
                            return
                        elif kind == "error":
                            exc = item
                            err_kind = str(getattr(exc, "kind", "") or "model_request_failed")
                            logger.exception(
                                "External Agent chat-completions gateway stream failed [%s]",
                                err_kind,
                                exc_info=exc if isinstance(exc, BaseException) else None,
                            )
                            yield "data: " + json.dumps(
                                {
                                    "error": {
                                        "message": localized("Cyrene model request failed", "Cyrene 模型请求失败。"),
                                        "code": err_kind,
                                    }
                                },
                                ensure_ascii=False,
                            ) + "\n\n"
                            yield "data: [DONE]\n\n"
                            return
                        current = await queue.get()
                finally:
                    await _cancel_gateway_task(task)

            return StreamingResponse(stream(), media_type="text/event-stream")
        except ValueError:
            logger.info("Invalid external Agent chat-completions request", exc_info=True)
            return _gateway_error(
                "Invalid model gateway request.",
                "模型网关请求无效。",
                "invalid_model_gateway_request",
                400,
            )
        except Exception as exc:
            kind = str(getattr(exc, "kind", "") or "model_request_failed")
            logger.exception(
                "External Agent chat-completions gateway request failed [%s]",
                kind,
            )
            return _gateway_error(
                "Cyrene model request failed",
                "Cyrene 模型请求失败。",
                kind,
                502,
            )

    @router.post("/api/agent-model-gateway/v1/responses", include_in_schema=False)
    async def api_agent_model_gateway_responses(request: Request):
        scope = authorize_model_gateway(str(request.headers.get("authorization") or ""))
        if scope is None:
            logger.info("gateway /responses rejected: missing or expired token")
            return _gateway_error(
                "invalid or expired gateway token",
                "模型网关令牌无效或已过期。",
                "invalid_gateway_token",
                401,
            )
        logger.info("gateway /responses authorized [chat=%s model=%s]", (scope or {}).get("chatId") or "?", (scope or {}).get("modelIdentity", {}).get("model") or "?")
        body, body_error = await _gateway_request_body(request)
        if body_error is not None:
            return body_error
        assert body is not None
        try:
            if logger.isEnabledFor(logging.INFO):
                request_input = body.get("input")
                input_blocks = (
                    len(request_input)
                    if isinstance(request_input, (str, list))
                    else 0
                )
                logger.info("gateway /responses body received [model=%s input_blocks=%s]",
                            body.get("model"), input_blocks)
            messages = _responses_input_to_messages(body.get("input"))
            gateway_body = {
                **body,
                "messages": messages,
                "tools": _responses_tools(body.get("tools")),
                "max_tokens": body.get("max_output_tokens"),
            }
            if not body.get("stream"):
                result = await call_model_gateway(gateway_body, scope)
                if result == "":
                    return _gateway_error(
                        "Cyrene model is not configured",
                        "尚未配置 Cyrene 模型。",
                        "model_gateway_unavailable",
                        503,
                    )
                message = result if isinstance(result, dict) else {"role": "assistant", "content": str(result or "")}
                text = str(message.get("content") or "")
                return {
                    "id": f"resp_{secrets.token_hex(8)}",
                    "object": "response",
                    "created_at": int(time.time()),
                    "status": "completed",
                    "model": str(message.get("model") or body.get("model") or "cyrene-managed"),
                    "output": _responses_output(message),
                    "output_text": text,
                    "usage": message.get("usage") if isinstance(message.get("usage"), dict) else {},
                }

            task, queue, first = await _start_gateway_stream(
                gateway_body,
                scope,
                allowed_event_types=_RESPONSES_STREAM_EVENT_TYPES,
            )
            if first[0] == "error":
                raise first[1]
            if first[0] == "done" and first[1] == "":
                return _gateway_error(
                    "Cyrene model is not configured",
                    "尚未配置 Cyrene 模型。",
                    "model_gateway_unavailable",
                    503,
                )

            response_id = f"resp_{secrets.token_hex(8)}"
            created_at = int(time.time())
            default_model = str(
                (scope.get("modelIdentity") or {}).get("model")
                or body.get("model")
                or "cyrene-managed"
            )

            async def stream() -> AsyncIterator[str]:
                message_opened = False
                msg_id = ""
                streamed_text: list[str] = []
                in_progress_response = {
                    "id": response_id,
                    "object": "response",
                    "created_at": created_at,
                    "status": "in_progress",
                    "model": default_model,
                    "output": [],
                    "output_text": "",
                    "usage": {},
                }
                current = first
                try:
                    while True:
                        kind, item = current
                        if kind == "event":
                            delta_text = str(item.get("delta") or "")
                            if delta_text:
                                if not message_opened:
                                    message_opened = True
                                    msg_id = f"msg_{secrets.token_hex(8)}"
                                    yield _responses_sse_event(
                                        "response.created",
                                        {"response": in_progress_response},
                                    )
                                    yield _responses_sse_event(
                                        "response.output_item.added",
                                        {
                                            "output_index": 0,
                                            "item": {
                                                "id": msg_id,
                                                "type": "message",
                                                "role": "assistant",
                                                "status": "in_progress",
                                                "content": [],
                                            },
                                        },
                                    )
                                    yield _responses_sse_event(
                                        "response.content_part.added",
                                        {
                                            "item_id": msg_id,
                                            "output_index": 0,
                                            "content_index": 0,
                                            "part": {
                                                "type": "output_text",
                                                "text": "",
                                                "annotations": [],
                                            },
                                        },
                                    )
                                streamed_text.append(delta_text)
                                yield _responses_sse_event(
                                    "response.output_text.delta",
                                    {
                                        "item_id": msg_id,
                                        "output_index": 0,
                                        "content_index": 0,
                                        "delta": delta_text,
                                    },
                                )
                        elif kind == "done":
                            message = (
                                item
                                if isinstance(item, dict)
                                else {"role": "assistant", "content": str(item or "")}
                            )
                            final_model = str(message.get("model") or default_model)
                            usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
                            if not message_opened:
                                text = str(message.get("content") or "")
                                payload = {
                                    "id": response_id,
                                    "object": "response",
                                    "created_at": created_at,
                                    "status": "completed",
                                    "model": final_model,
                                    "output": _responses_output(message),
                                    "output_text": text,
                                    "usage": usage,
                                }
                                for event in _responses_stream_events(payload):
                                    yield event
                                return

                            already = "".join(streamed_text)
                            final_text = str(message.get("content") or "") or already
                            if final_text.startswith(already) and len(final_text) > len(already):
                                yield _responses_sse_event(
                                    "response.output_text.delta",
                                    {
                                        "item_id": msg_id,
                                        "output_index": 0,
                                        "content_index": 0,
                                        "delta": final_text[len(already):],
                                    },
                                )
                            completed_part = {
                                "type": "output_text",
                                "text": final_text,
                                "annotations": [],
                            }
                            completed_msg = {
                                "id": msg_id,
                                "type": "message",
                                "role": "assistant",
                                "status": "completed",
                                "content": [completed_part],
                            }
                            coords = {
                                "item_id": msg_id,
                                "output_index": 0,
                                "content_index": 0,
                            }
                            yield _responses_sse_event(
                                "response.output_text.done",
                                {**coords, "text": final_text},
                            )
                            yield _responses_sse_event(
                                "response.content_part.done",
                                {**coords, "part": completed_part},
                            )
                            yield _responses_sse_event(
                                "response.output_item.done",
                                {"output_index": 0, "item": completed_msg},
                            )
                            output: list[dict[str, Any]] = [completed_msg]
                            tool_items = _responses_output({
                                "content": "",
                                "tool_calls": message.get("tool_calls"),
                            })
                            for offset, tool_item in enumerate(tool_items, start=1):
                                output.append(tool_item)
                                for event in _responses_function_call_events(tool_item, offset):
                                    yield event
                            payload = {
                                "id": response_id,
                                "object": "response",
                                "created_at": created_at,
                                "status": "completed",
                                "model": final_model,
                                "output": output,
                                "output_text": final_text,
                                "usage": usage,
                            }
                            yield _responses_sse_event("response.completed", {"response": payload})
                            yield "data: [DONE]\n\n"
                            return
                        elif kind == "error":
                            exc = item
                            err_kind = str(getattr(exc, "kind", "") or "model_request_failed")
                            logger.exception(
                                "External Agent responses gateway stream failed [%s]",
                                err_kind,
                                exc_info=exc if isinstance(exc, BaseException) else None,
                            )
                            yield _responses_sse_event(
                                "response.failed",
                                {
                                    "response": {
                                        **in_progress_response,
                                        "status": "failed",
                                        "error": {
                                            "code": err_kind,
                                            "message": localized("Cyrene model request failed", "Cyrene 模型请求失败。"),
                                        },
                                    }
                                },
                            )
                            yield "data: [DONE]\n\n"
                            return
                        current = await queue.get()
                finally:
                    await _cancel_gateway_task(task)

            return StreamingResponse(stream(), media_type="text/event-stream")
        except ValueError:
            logger.info("Invalid external Agent Responses request", exc_info=True)
            return _gateway_error(
                "Invalid model gateway request.",
                "模型网关请求无效。",
                "invalid_model_gateway_request",
                400,
            )
        except Exception as exc:
            kind = str(getattr(exc, "kind", "") or "model_request_failed")
            logger.exception(
                "External Agent responses gateway request failed [%s]",
                kind,
            )
            return _gateway_error(
                "Cyrene model request failed",
                "Cyrene 模型请求失败。",
                kind,
                502,
            )


__all__ = ["register_agent_model_gateway_routes"]
