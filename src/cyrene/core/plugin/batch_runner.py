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


def _item_allow_parallel(item) -> bool:
    return (
        item.plugin.allow_parallel
        if getattr(item, "allow_parallel", None) is None
        else bool(item.allow_parallel)
    )


def _split_leading_fast_parallel(prepared: tuple) -> tuple[list, list, list]:
    """Separate leading parallel no-boundary calls so they execute during LLM review."""

    rejected: list = []
    fast: list = []
    deferred: list = []
    for idx, item in enumerate(prepared):
        if isinstance(item, PluginCallResult):
            rejected.append(item)
            continue
        if not _item_allow_parallel(item):
            deferred.extend(prepared[idx:])
            break
        if getattr(item, "permission_boundary", None) is None:
            fast.append(item)
        else:
            deferred.append(item)
    return rejected, fast, deferred


class PluginBatchRunner:
    MAX_PARALLEL_TOOLS = 8

    def __init__(self, runtime: PluginRuntime, *, max_parallel_tools: int = 8) -> None:
        if not 1 <= int(max_parallel_tools) <= self.MAX_PARALLEL_TOOLS:
            raise ValueError("max_parallel_tools must be between 1 and 8")
        self.runtime = runtime
        self.max_parallel_tools = int(max_parallel_tools)

    async def _review_and_start_fast(
        self,
        pending: tuple[PluginCall, ...],
        context: PluginContext | None,
        catcher: PluginBatchCatcher,
        start_fast: Callable[[list], list[asyncio.Task]],
    ) -> tuple[tuple, list[asyncio.Task]]:
        prepare_batch = getattr(self.runtime, "prepare_batch", None)
        review_prepared = getattr(self.runtime, "review_prepared_batch", None)
        if len(pending) <= 1 or not (callable(prepare_batch) and callable(review_prepared)):
            return await self.runtime.review_batch(pending, context), []
        prepared = await prepare_batch(pending, context)
        rejected, fast, deferred = _split_leading_fast_parallel(prepared)
        for item in rejected:
            catcher.catch(item)
        if not fast or not deferred:
            remaining = tuple(fast) + tuple(deferred)
            if not remaining:
                return (), []
            return await review_prepared(remaining, context), []
        fast_reviewed = await review_prepared(tuple(fast), context)
        fast_allowed = []
        for item in fast_reviewed:
            if isinstance(item, PluginCallResult):
                catcher.catch(item)
            elif _item_allow_parallel(item):
                fast_allowed.append(item)
            else:
                deferred.insert(0, item)
        fast_tasks = start_fast(fast_allowed)
        try:
            deferred_reviewed = await review_prepared(tuple(deferred), context)
        except BaseException:
            for task in fast_tasks:
                task.cancel()
            await asyncio.gather(*fast_tasks, return_exceptions=True)
            raise
        return deferred_reviewed, fast_tasks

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

            semaphore = asyncio.Semaphore(self.max_parallel_tools)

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

            async def run_limited(item) -> None:
                async with semaphore:
                    if guidance_pending():
                        skip(item)
                        return
                    await execute(item)

            fast_tasks: list[asyncio.Task] = []
            if guidance_pending():
                for call in pending:
                    skip(call)
                reviewed = ()
            else:
                reviewed, fast_tasks = await self._review_and_start_fast(
                    pending,
                    context,
                    catcher,
                    lambda items: [asyncio.create_task(run_limited(item)) for item in items],
                )

            allowed = []
            for item in reviewed:
                if isinstance(item, PluginCallResult):
                    catcher.catch(item)
                else:
                    allowed.append(item)

            parallel: list = []

            async def drain_fast() -> None:
                nonlocal fast_tasks
                if not fast_tasks:
                    return
                tasks = fast_tasks
                fast_tasks = []
                await asyncio.gather(*tasks)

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
                await asyncio.gather(*(run_limited(item) for item in items))

            try:
                for item in allowed:
                    if _item_allow_parallel(item):
                        parallel.append(item)
                        continue
                    await drain_fast()
                    await flush_parallel()
                    if guidance_pending():
                        skip(item)
                    else:
                        await execute(item)
                await flush_parallel()
                await drain_fast()
            finally:
                if fast_tasks:
                    for task in fast_tasks:
                        task.cancel()
                    await asyncio.gather(*fast_tasks, return_exceptions=True)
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
