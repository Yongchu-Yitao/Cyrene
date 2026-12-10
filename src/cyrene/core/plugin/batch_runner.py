"""Concurrent execution of one model-produced Plugin batch."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone

from ..localization import localized
from ..observability import operation
from .batch_catcher import PluginBatchCatcher
from .plugin import PluginCall, PluginCallResult, PluginContext, PluginFailure
from .runtime import PluginRuntime

logger = logging.getLogger(__name__)


class PluginBatchRunner:
    MAX_PARALLEL_TOOLS = 8

    def __init__(self, runtime: PluginRuntime, *, max_parallel_tools: int = 8) -> None:
        if not 1 <= int(max_parallel_tools) <= self.MAX_PARALLEL_TOOLS:
            raise ValueError("max_parallel_tools must be between 1 and 8")
        self.runtime = runtime
        self.max_parallel_tools = int(max_parallel_tools)

    async def run(
        self,
        calls: Iterable[PluginCall],
        context: PluginContext | None = None,
        *,
        completed: Mapping[str, PluginCallResult] | None = None,
        on_result: Callable[[PluginCallResult], None] | None = None,
        before_execute: Callable[[PluginCall], PluginCallResult | None] | None = None,
    ) -> tuple[PluginCallResult, ...]:
        batch = tuple(calls)
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        op_fields = (
            {
                "calls": [
                    {"call_id": call.id, "plugin": call.name, "arguments": dict(call.arguments)}
                    for call in batch
                ],
                "restored_call_ids": tuple((completed or {}).keys()),
                "max_parallel_tools": self.max_parallel_tools,
                "tree_id": context.tree_id if context is not None else None,
                "node_id": context.node_id if context is not None else None,
                "context_data": dict(context.data) if context is not None else {},
            }
            if debug_enabled
            else {
                "tree_id": context.tree_id if context is not None else None,
                "node_id": context.node_id if context is not None else None,
                "call_count": len(batch),
            }
        )
        with operation(
            logger,
            "plugin.batch",
            "run",
            **op_fields,
        ) as op:
            catcher = PluginBatchCatcher(batch, on_result=on_result)
            completed = dict(completed or {})
            for call in batch:
                if call.id in completed:
                    catcher.catch(completed[call.id], notify=False)
            pending = tuple(call for call in batch if call.id not in completed)
            guidance = (
                context.services.get("guidance")
                if context is not None
                else None
            )

            def guidance_pending() -> bool:
                return bool(
                    guidance is not None
                    and getattr(guidance, "enabled", False)
                    and getattr(guidance, "has_pending", False)
                )

            def skip(item) -> None:
                call = getattr(item, "call", item)
                catcher.catch(
                    PluginCallResult(
                        call.id,
                        call.name,
                        True,
                        {
                            "status": "skipped",
                            "reason": "user_guidance",
                            "message": localized(
                                "Skipped because new user guidance arrived before execution.",
                                "因执行前收到新的用户引导，已跳过。",
                            ),
                        },
                        "",
                        datetime.now(timezone.utc),
                    )
                )

            if guidance_pending():
                for call in pending:
                    skip(call)
                reviewed = ()
            else:
                reviewed = await self.runtime.review_batch(pending, context)

            allowed = []
            for item in reviewed:
                if isinstance(item, PluginCallResult):
                    catcher.catch(item)
                else:
                    allowed.append(item)

            async def execute(item) -> None:
                if before_execute is not None:
                    try:
                        blocked = before_execute(item.call)
                    except Exception:
                        failure = PluginFailure("tool_execution_not_started",
                            "Execution fence could not be saved; tool was not executed.",
                            retryable=True, retry_scope="after_delay", circuit_scope="none")
                        blocked = PluginCallResult(item.call.id, item.call.name, False, None,
                            failure.message, datetime.now(timezone.utc), failure)
                    if blocked is not None:
                        catcher.catch(blocked, notify=False)
                        return
                catcher.catch(await self.runtime.execute(item, context))

            parallel: list = []

            async def flush_parallel() -> None:
                nonlocal parallel
                if not parallel:
                    return
                items = parallel
                parallel = []
                if len(items) == 1:
                    if guidance_pending():
                        skip(items[0])
                    else:
                        await execute(items[0])
                    return
                semaphore = asyncio.Semaphore(self.max_parallel_tools)

                async def run_limited(item) -> None:
                    async with semaphore:
                        if guidance_pending():
                            skip(item)
                            return
                        await execute(item)

                await asyncio.gather(*(run_limited(item) for item in items))

            for item in allowed:
                is_parallel = (
                    item.plugin.allow_parallel
                    if getattr(item, "allow_parallel", None) is None
                    else bool(item.allow_parallel)
                )
                if is_parallel:
                    parallel.append(item)
                    continue
                await flush_parallel()
                if guidance_pending():
                    skip(item)
                else:
                    await execute(item)
            await flush_parallel()
            results = catcher.results()
            if debug_enabled or logger.isEnabledFor(logging.DEBUG):
                op.finish(
                    result_count=len(results),
                    succeeded=sum(item.success for item in results),
                    failed=sum(not item.success for item in results),
                    results=[
                        {
                            "call_id": item.call_id,
                            "plugin": item.name,
                            "success": item.success,
                            "value": item.value,
                            "error": item.error,
                        }
                        for item in results
                    ],
                )
            return results


__all__ = ["PluginBatchRunner"]
