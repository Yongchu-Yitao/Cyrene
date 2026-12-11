"""Thin execution boundary between model calls, Hooks, and Plugins."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from ..hook import HookAwaitingUser
from ..hook.actions import combine_decisions
from ..observability import log_operation, operation
from ..plugin_boundary import PLUGIN_BOUNDARY_ERRORS, PluginBoundaryError
from .execution import bind_plugin_execution
from .context import context_agent_id, plugin_language, plugin_localized
from .circuit import PluginCircuitBreaker
from .sync_execution import invoke_sync
from .plugin import (
    Plugin,
    PluginCall,
    PluginCallResult,
    PluginContext,
    PluginExecutionError,
    PluginFailure,
)
from .registry import PluginNotFoundError, PluginRegistry, PluginUnavailableError
from .validation import (
    PluginInputValidationError,
    PluginSchemaError,
    normalize_plugin_arguments,
    validate_plugin_arguments,
)

logger = logging.getLogger(__name__)


def _dispatches_own_tool_hooks(plugin: Plugin) -> bool:
    """The toolbox gateway delegates Hook dispatch to its invoked target."""

    return (
        plugin.kind == "tool"
        and plugin.name != "toolbox"
        and plugin.metadata.get("permission_review", True) is not False
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _local_cancellation(exc: asyncio.CancelledError, *, review: bool = False) -> PluginExecutionError:
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise exc
    return PluginExecutionError(PluginFailure(
        "plugin_review_cancelled" if review else "plugin_cancelled",
        "Tool review was cancelled locally; execution was not authorized." if review else
        "Plugin cancelled its own operation; the run was not cancelled.",
        retryable=True, retry_scope="after_delay", circuit_scope="none",
    ))


def _context_fields(context: PluginContext) -> dict[str, Any]:
    return {
        "workspace": str(context.workspace) if context.workspace is not None else None,
        "tree_id": context.tree_id,
        "node_id": context.node_id,
        "context_data": dict(context.data),
    }


_context_agent_id = context_agent_id


def _context_run_id(context: PluginContext) -> str:
    direct = str(context.data.get("run_id") or "").strip()
    if direct:
        return direct
    run_context = context.data.get("run_context")
    if not isinstance(run_context, Mapping):
        return ""
    return str(
        run_context.get("round_id") or run_context.get("run_id") or ""
    ).strip()


def _validation_failure(
    context: PluginContext,
    exc: PluginBoundaryError,
) -> PluginFailure:
    if isinstance(exc, PluginExecutionError):
        return exc.failure
    if isinstance(exc, PluginInputValidationError):
        code = "plugin_invalid_arguments"
        retryable = True
        retry_scope = "different_arguments"
    elif isinstance(exc, PluginSchemaError):
        code = "plugin_invalid_schema"
        retryable = False
        retry_scope = "after_config_change"
    elif isinstance(exc, PluginNotFoundError):
        code = "plugin_not_found"
        retryable = False
        retry_scope = "after_config_change"
    elif isinstance(exc, PluginUnavailableError):
        code = "plugin_unavailable"
        retryable = False
        retry_scope = "after_config_change"
    else:
        code = "plugin_validation_failed"
        retryable = False
        retry_scope = "never"
    return PluginFailure(
        error_code=code,
        message=_validation_error_text(context, exc),
        retryable=retryable,
        retry_scope=retry_scope,
    )


def plugin_context_is_read_only(context: PluginContext) -> bool:
    """Resolve the execution policy shared by direct and Toolbox calls."""

    if context.data.get("read_only") is True:
        return True
    run_context = context.data.get("run_context")
    return isinstance(run_context, Mapping) and run_context.get("read_only") is True


def _validation_error_text(
    context: PluginContext,
    exc: PluginBoundaryError,
) -> str:
    english = str(exc) or "Plugin call validation failed."
    if isinstance(exc, PluginInputValidationError):
        chinese = exc.localized_message("zh")
    elif isinstance(exc, PluginSchemaError):
        chinese = "插件输入规则无效。"
    elif isinstance(exc, PluginNotFoundError):
        chinese = "未找到请求的插件。"
    elif isinstance(exc, PluginUnavailableError):
        chinese = exc.zh_message or "请求的插件当前不可用。"
    else:
        chinese = "无法验证插件调用。"
    # Validation messages can contain literal JSON object representations.
    # They are already complete strings, so they must not pass through the
    # localization template formatter where braces are interpreted as fields.
    return chinese if plugin_language(context) == "zh" else english


def _execution_error_text(
    context: PluginContext,
    plugin: Plugin,
    exc: PluginBoundaryError,
) -> str:
    public_error = str(exc).strip()
    if plugin.metadata.get("public_errors") is True and public_error:
        return public_error
    return plugin_localized(
        context,
        "Plugin execution failed.",
        "插件执行失败。",
    )


def _execution_error_details(exc: BaseException) -> dict[str, Any]:
    """Copy explicitly public structured details without exposing raw exceptions."""

    exporter = getattr(exc, "as_error_details", None)
    if not callable(exporter):
        return {}
    try:
        details = exporter()
    except PLUGIN_BOUNDARY_ERRORS:
        return {}
    return dict(details) if isinstance(details, Mapping) else {}


@dataclass(frozen=True, slots=True)
class PreparedPluginCall:
    """A resolved call whose PreToolUse review has completed."""

    call: PluginCall
    plugin: Plugin
    arguments: dict[str, Any]
    permission_boundary: dict[str, Any] | None = None
    argument_repairs: tuple[dict[str, str], ...] = ()
    pack_id: str | None = None
    allow_parallel: bool | None = None
    _validated: bool = False


@dataclass(frozen=True, slots=True)
class NormalizedPluginCall:
    """One canonical Plugin call plus its effective resource target."""

    call: PluginCall
    plugin: Plugin
    arguments: dict[str, Any]
    effective_plugin: Plugin
    effective_arguments: dict[str, Any]
    argument_repairs: tuple[dict[str, str], ...] = ()
    validated: bool = False


def _effective_allow_parallel(normalization: NormalizedPluginCall) -> bool:
    plugin = normalization.plugin
    if plugin.name != "toolbox":
        return plugin.allow_parallel
    op = str(normalization.arguments.get("operation") or "")
    if op in {"list", "describe"}:
        return True
    if op == "invoke" and normalization.effective_plugin is not plugin:
        return normalization.effective_plugin.allow_parallel
    return False


async def _permission_boundary(
    plugin: Plugin,
    arguments: dict[str, Any],
    context: PluginContext,
) -> dict[str, Any] | None:
    if plugin.permission_boundary is None:
        return None
    try:
        raw_permission = plugin.permission_boundary(arguments, context)
        if inspect.isawaitable(raw_permission):
            raw_permission = await raw_permission
    except asyncio.CancelledError as exc:
        raise _local_cancellation(exc, review=True) from exc
    if raw_permission is None:
        return None
    if not isinstance(raw_permission, Mapping):
        raise TypeError("Plugin permission_boundary must return an object or None")
    return dict(raw_permission)


async def _validated_call(
    runtime: PluginRuntime,
    call: PluginCall,
    context: PluginContext,
) -> tuple[Plugin, NormalizedPluginCall, dict[str, Any], dict[str, Any] | None]:
    normalized = runtime.normalize_call(call, context)
    plugin = normalized.plugin
    arguments = normalized.arguments
    if not normalized.validated:
        validate_plugin_arguments(
            plugin.name,
            arguments,
            plugin.input_schema,
            validator_cache=plugin._validator_cache,
        )
    if (
        plugin_context_is_read_only(context)
        and not plugin.permits_read_only(arguments)
    ):
        raise PluginUnavailableError(
            f"Plugin is unavailable in a read-only context: {plugin.name}"
        )
    permission_request = await _permission_boundary(plugin, arguments, context)
    return plugin, normalized, arguments, permission_request


class PluginRuntime:
    """Resolve one Plugin, run tree Hooks, and return its opaque result."""

    def __init__(self, registry: PluginRegistry) -> None:
        self.registry = registry
        self.circuits = PluginCircuitBreaker()

    def circuit_failure(
        self,
        name: str,
        run_id: str,
        *,
        agent_id: str = "main",
    ) -> PluginFailure | None:
        try:
            canonical_name = self.registry.resolve(
                name,
                agent_id=agent_id,
            ).canonical_name
        except Exception:
            canonical_name = str(name or "")
        return self.circuits.failure_for(run_id, canonical_name)

    def restore_circuit(
        self,
        name: str,
        run_id: str,
        failure: PluginFailure | Mapping[str, object] | None,
        *,
        agent_id: str = "main",
    ) -> None:
        try:
            canonical_name = self.registry.resolve(
                name,
                agent_id=agent_id,
            ).canonical_name
        except Exception:
            canonical_name = str(name or "")
        self.circuits.record(run_id, canonical_name, failure)

    def _blocked_failure(
        self,
        plugin: Plugin,
        context: PluginContext,
    ) -> PluginFailure | None:
        return self.circuits.blocked_failure(
            _context_run_id(context),
            plugin.canonical_name,
        )

    def _record_failure(
        self,
        plugin: Plugin,
        context: PluginContext,
        failure: PluginFailure | None,
    ) -> None:
        self.circuits.record(
            _context_run_id(context),
            plugin.canonical_name,
            failure,
        )

    def normalize_call(
        self,
        call: PluginCall,
        context: PluginContext | None = None,
    ) -> NormalizedPluginCall:
        """Canonicalize one call chain through the resolved Plugin schemas.

        Model Provider Plugins may mark only their outer arguments canonical.
        Deferred toolbox arguments are normalized here against the dynamically
        resolved target schema, so Session and proxy Plugins can consume the
        same result without implementing their own repair paths.
        """

        context = context or PluginContext()
        agent_id = _context_agent_id(context)
        plugin = self.registry.resolve(call.name, agent_id=agent_id)
        repairs = (
            tuple(dict(item) for item in call.argument_repairs)
            if call.argument_repairs
            else ()
        )
        top_validated = False
        if call.arguments_normalized:
            arguments = dict(call.arguments)
        else:
            normalization = normalize_plugin_arguments(
                call.arguments,
                plugin.input_schema,
                property_aliases=plugin._argument_aliases,
                validator_cache=plugin._validator_cache,
                _owned_arguments=True,
            )
            arguments = normalization.arguments
            if normalization.repairs:
                repairs += tuple(repair.as_dict() for repair in normalization.repairs)
            top_validated = normalization.validated

        effective_plugin = plugin
        effective_arguments = arguments
        nested_normalized = call.nested_arguments_normalized
        if (
            plugin.name == "toolbox"
            and str(arguments.get("operation") or "") == "invoke"
            and str(arguments.get("name") or "").strip()
        ):
            try:
                target_plugin = self.registry.resolve(
                    str(arguments.get("name") or ""),
                    agent_id=agent_id,
                )
            except (PluginNotFoundError, PluginUnavailableError):
                # Preserve toolbox's opaque failure boundary for disappeared or
                # inaccessible deferred Plugins. The handler refreshes the live
                # registry and reports the normal generic execution failure.
                target_plugin = None
            if target_plugin is not None:
                effective_plugin = target_plugin
                nested_arguments = arguments.get("arguments") or {}
                if not isinstance(nested_arguments, Mapping):
                    raise TypeError("toolbox invoke arguments must be an object")
                if nested_normalized:
                    effective_arguments = dict(nested_arguments)
                else:
                    nested = normalize_plugin_arguments(
                        nested_arguments,
                        effective_plugin.input_schema,
                        property_aliases=effective_plugin._argument_aliases,
                        validator_cache=effective_plugin._validator_cache,
                        _owned_arguments=True,
                    )
                    effective_arguments = nested.arguments
                    if nested.repairs:
                        repairs += tuple(
                            repair.as_dict() for repair in nested.repairs
                        )
                arguments["arguments"] = effective_arguments
                nested_normalized = True

        canonical_call = PluginCall._from_owned(
            name=call.name,
            arguments=arguments,
            id=call.id,
            arguments_normalized=True,
            nested_arguments_normalized=nested_normalized,
            argument_repairs=repairs,
        )
        return NormalizedPluginCall(
            call=canonical_call,
            plugin=plugin,
            arguments=arguments,
            effective_plugin=effective_plugin,
            effective_arguments=effective_arguments,
            argument_repairs=repairs,
            validated=top_validated,
        )

    async def run(
        self,
        call: PluginCall,
        context: PluginContext | None = None,
    ) -> PluginCallResult:
        context = context or PluginContext()
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        op_fields = (
            {
                "call_id": call.id,
                "plugin": call.name,
                "arguments": dict(call.arguments),
                **_context_fields(context),
            }
            if debug_enabled
            else {
                "call_id": call.id,
                "plugin": call.name,
                "tree_id": context.tree_id,
                "node_id": context.node_id,
            }
        )
        with operation(
            logger,
            "plugin.runtime",
            "run",
            **op_fields,
        ) as op:
            reviewed = await self.review_batch((call,), context)
            prepared = reviewed[0]
            if isinstance(prepared, PluginCallResult):
                if debug_enabled or logger.isEnabledFor(logging.DEBUG):
                    op.finish(success=False, error=prepared.error, rejected=True)
                return prepared
            result = await self.execute(prepared, context)
            if debug_enabled or logger.isEnabledFor(logging.DEBUG):
                op.finish(
                    success=result.success,
                    error=result.error,
                    result=result.value,
                    rejected=False,
                )
            return result

    async def prepare_batch(
        self,
        calls: tuple[PluginCall, ...],
        context: PluginContext | None = None,
    ) -> tuple[PreparedPluginCall | PluginCallResult, ...]:
        """Resolve and validate every call in a batch without running PreToolUse hooks."""

        context = context or PluginContext()
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        prepared: list[PreparedPluginCall | PluginCallResult] = []
        for call in calls:
            normalization = None
            try:
                plugin, normalization, arguments, permission_request = (
                    await _validated_call(self, call, context)
                )
                owner = self.registry.registered(normalization.effective_plugin.name)
            except (asyncio.CancelledError, *PLUGIN_BOUNDARY_ERRORS) as exc:
                if isinstance(exc, asyncio.CancelledError):
                    exc = _local_cancellation(exc, review=True)
                failure = _validation_failure(context, exc)
                if debug_enabled:
                    log_operation(
                        logger,
                        "plugin.runtime",
                        "validate",
                        phase="rejected",
                        call_id=call.id,
                        plugin=call.name,
                        original_arguments=dict(call.arguments),
                        arguments=(
                            normalization.arguments
                            if normalization is not None
                            else dict(call.arguments)
                        ),
                        argument_repairs=(
                            list(normalization.argument_repairs)
                            if normalization is not None
                            else []
                        ),
                        error=exc,
                        **_context_fields(context),
                    )
                prepared.append(
                    PluginCallResult(
                        call.id,
                        call.name,
                        False,
                        None,
                        failure.message,
                        _utc_now(),
                        failure,
                    )
                )
                continue
            if debug_enabled:
                log_operation(
                    logger,
                    "plugin.runtime",
                    "validate",
                    phase="accepted",
                    call_id=call.id,
                    plugin=call.name,
                    plugin_kind=plugin.kind,
                    original_arguments=dict(call.arguments),
                    arguments=arguments,
                    argument_repairs=[
                        dict(repair) for repair in normalization.argument_repairs
                    ],
                    **_context_fields(context),
                )
            prepared.append(
                PreparedPluginCall(
                    call=normalization.call,
                    pack_id=owner.pack_id if owner.plugin.handler is normalization.effective_plugin.handler else None,
                    plugin=plugin,
                    arguments=arguments,
                    permission_boundary=permission_request,
                    argument_repairs=normalization.argument_repairs,
                    allow_parallel=_effective_allow_parallel(normalization),
                    _validated=True,
                )
            )
        return tuple(prepared)

    async def review_prepared_batch(
        self,
        prepared_items: tuple[PreparedPluginCall | PluginCallResult, ...],
        context: PluginContext | None = None,
    ) -> tuple[PreparedPluginCall | PluginCallResult, ...]:
        """Run PreToolUse hooks across an already-validated batch."""

        context = context or PluginContext()
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        prepared: list[PreparedPluginCall | PluginCallResult] = list(prepared_items)
        review_positions: list[int] = []
        review_calls: list[tuple[str, dict[str, Any]]] = []
        review_permissions: list[dict[str, Any] | None] = []
        for idx, item in enumerate(prepared):
            if (
                isinstance(item, PreparedPluginCall)
                and _dispatches_own_tool_hooks(item.plugin)
                and context.hooks is not None
            ):
                review_positions.append(idx)
                review_calls.append((item.call.name, dict(item.arguments)))
                review_permissions.append(item.permission_boundary)

        if review_calls:
            deliver_context = context.services.get("pre_tool_context")
            contexts: list[list[str]] = [[] for _ in review_calls]
            try:
                decisions = await context.hooks.pre_tool_use_batch(
                    tuple(review_calls),
                    permissions=tuple(review_permissions),
                    **({"contexts": contexts} if deliver_context is not None else {}),
                )
            except asyncio.CancelledError as exc:
                failure = _local_cancellation(exc, review=True)
                decisions = tuple(failure for _ in review_calls)
            for position, decision in zip(review_positions, decisions):
                item = prepared[position]
                assert isinstance(item, PreparedPluginCall)
                if isinstance(decision, HookAwaitingUser):
                    question = (
                        dict(decision.question)
                        if isinstance(decision.question, Mapping)
                        else {}
                    )
                    prepared[position] = PluginCallResult(
                        item.call.id,
                        item.call.name,
                        True,
                        question,
                        "",
                        _utc_now(),
                    )
                    continue
                if isinstance(decision, BaseException):
                    failure = decision.failure if isinstance(decision, PluginExecutionError) else PluginFailure(
                        error_code="plugin_review_rejected",
                        message=str(decision),
                        retryable=False,
                        retry_scope="never",
                    )
                    if debug_enabled:
                        log_operation(
                            logger,
                            "plugin.runtime",
                            "pre_tool_review",
                            phase="rejected",
                            call_id=item.call.id,
                            plugin=item.call.name,
                            error=decision,
                            **_context_fields(context),
                        )
                    prepared[position] = PluginCallResult(
                        item.call.id,
                        item.call.name,
                        False,
                        None,
                        failure.message,
                        _utc_now(),
                        failure,
                    )
                elif decision == item.arguments:
                    if debug_enabled:
                        log_operation(
                            logger,
                            "plugin.runtime",
                            "pre_tool_review",
                            phase="accepted",
                            call_id=item.call.id,
                            plugin=item.call.name,
                            arguments=item.arguments,
                            modified=False,
                            argument_repairs=list(item.argument_repairs),
                            **_context_fields(context),
                        )
                else:
                    try:
                        reviewed = self.normalize_call(
                            PluginCall(
                                name=item.call.name,
                                arguments=dict(decision),
                                id=item.call.id,
                                argument_repairs=item.argument_repairs,
                            ),
                            context,
                        )
                        reviewed_arguments = reviewed.arguments
                        if not reviewed.validated:
                            validate_plugin_arguments(
                                item.plugin.name,
                                reviewed_arguments,
                                item.plugin.input_schema,
                                validator_cache=item.plugin._validator_cache,
                            )
                    except PLUGIN_BOUNDARY_ERRORS as exc:
                        failure = _validation_failure(context, exc)
                        if debug_enabled:
                            log_operation(
                                logger,
                                "plugin.runtime",
                                "pre_tool_review",
                                phase="rejected",
                                call_id=item.call.id,
                                plugin=item.call.name,
                                arguments=decision,
                                error=exc,
                                **_context_fields(context),
                            )
                        prepared[position] = PluginCallResult(
                            item.call.id,
                            item.call.name,
                            False,
                            None,
                            failure.message,
                            _utc_now(),
                            failure,
                        )
                    else:
                        if debug_enabled:
                            log_operation(
                                logger,
                                "plugin.runtime",
                                "pre_tool_review",
                                phase="accepted",
                                call_id=item.call.id,
                                plugin=item.call.name,
                                arguments=reviewed_arguments,
                                modified=reviewed_arguments != item.arguments,
                                argument_repairs=list(reviewed.argument_repairs),
                                **_context_fields(context),
                            )
                        prepared[position] = PreparedPluginCall(
                            call=reviewed.call,
                            pack_id=item.pack_id,
                            plugin=item.plugin,
                            arguments=reviewed_arguments,
                            permission_boundary=item.permission_boundary,
                            argument_repairs=reviewed.argument_repairs,
                            allow_parallel=_effective_allow_parallel(reviewed),
                            _validated=True,
                        )
            contributions = []
            for position, prompts in zip(review_positions, contexts):
                item = prepared[position]
                if not prompts:
                    continue
                allowed = isinstance(item, PreparedPluginCall)
                contributions.append({
                    "call_id": item.call.id if allowed else item.call_id,
                    "tool": item.call.name if allowed else item.name,
                    "will_execute": allowed,
                    "arguments": dict(item.arguments) if allowed else None,
                    "context": "\n\n".join(prompts),
                })
            if contributions:
                try:
                    await deliver_context(contributions)
                except (RuntimeError, ValueError) as exc:
                    failure = PluginFailure("pre_tool_context_failed", str(exc), retry_scope="never")
                    for position, prompts in zip(review_positions, contexts):
                        item = prepared[position]
                        if prompts and isinstance(item, PreparedPluginCall):
                            prepared[position] = PluginCallResult(
                                item.call.id, item.call.name, False, None,
                                failure.message, _utc_now(), failure,
                            )
        return tuple(prepared)

    async def review_batch(
        self,
        calls: tuple[PluginCall, ...],
        context: PluginContext | None = None,
    ) -> tuple[PreparedPluginCall | PluginCallResult, ...]:
        """Resolve every call and review all valid tool calls as one Hook batch."""

        context = context or PluginContext()
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        op_fields = (
            {
                "calls": [
                    {"call_id": call.id, "plugin": call.name, "arguments": dict(call.arguments)}
                    for call in calls
                ],
                **_context_fields(context),
            }
            if debug_enabled
            else {
                "tree_id": context.tree_id,
                "node_id": context.node_id,
                "call_count": len(calls),
            }
        )
        with operation(
            logger,
            "plugin.runtime",
            "review_batch",
            **op_fields,
        ) as op:
            prepared = await self.prepare_batch(calls, context)
            result = await self.review_prepared_batch(prepared, context)
            if debug_enabled or logger.isEnabledFor(logging.DEBUG):
                op.finish(
                    result_count=len(result),
                    accepted=sum(isinstance(item, PreparedPluginCall) for item in result),
                    rejected=sum(isinstance(item, PluginCallResult) for item in result),
                )
            return result

    async def _validate_prepared_call(
        self,
        prepared: PreparedPluginCall,
        context: PluginContext,
    ) -> None:
        plugin = prepared.plugin
        arguments = dict(prepared.arguments)
        self.registry.resolve(
            plugin.name,
            agent_id=_context_agent_id(context),
        )
        if not prepared._validated:
            validate_plugin_arguments(
                plugin.name,
                arguments,
                plugin.input_schema,
                validator_cache=plugin._validator_cache,
            )
        current_boundary = (
            await _permission_boundary(plugin, arguments, context)
            if plugin.permission_boundary is not None
            else None
        )
        if current_boundary != prepared.permission_boundary:
            raise PermissionError(
                "Plugin permission boundary changed after review; retry the exact call."
            )

    async def _invoke_prepared_handler(
        self,
        prepared: PreparedPluginCall,
        context: PluginContext,
    ) -> Any:
        plugin = prepared.plugin
        arguments = dict(prepared.arguments)
        with bind_plugin_execution(self, prepared.call, context):
            if not inspect.iscoroutinefunction(plugin.handler):
                value = await invoke_sync(plugin, arguments, context)
            else:
                value = plugin.handler(arguments, context)
            if inspect.isawaitable(value):
                if plugin.timeout_seconds is None:
                    value = await value
                else:
                    value = await asyncio.wait_for(
                        value, timeout=plugin.timeout_seconds
                    )
        return value

    def _handler_failure(
        self,
        plugin: Plugin,
        call: PluginCall,
        context: PluginContext,
        exc: PluginBoundaryError,
    ) -> tuple[str, PluginFailure]:
        log_operation(
            logger,
            "plugin.runtime",
            "handler",
            phase="failed",
            level=logging.ERROR,
            exc_info=True,
            call_id=call.id,
            plugin=call.name,
            error=exc,
            **_context_fields(context),
        )
        if isinstance(exc, (PluginExecutionError, PluginInputValidationError)):
            failure = _validation_failure(context, exc)
            error = failure.message
        else:
            error = _execution_error_text(context, plugin, exc)
            failure = PluginFailure(
                error_code="plugin_execution_failed",
                message=error,
                retryable=False,
                retry_scope="new_run",
                circuit_scope="run_plugin" if plugin.kind == "tool" else "none",
            )
        self._record_failure(plugin, context, failure)
        return error, failure

    async def _blocked_result(
        self,
        prepared: PreparedPluginCall,
        context: PluginContext,
    ) -> PluginCallResult | None:
        plugin = prepared.plugin
        blocked = self._blocked_failure(plugin, context)
        if blocked is None:
            return None
        arguments = dict(prepared.arguments)
        result = PluginCallResult(prepared.call.id, prepared.call.name, False, None,
                                  blocked.message, _utc_now(), blocked)
        return await self._review_result(plugin, context, arguments, result)

    async def _review_result(self, plugin, context, arguments, result):
        if not _dispatches_own_tool_hooks(plugin):
            return result
        outcomes = await self._post(context, result.name, arguments, result.value,
                                    result.success, result.error, failure=result.failure)
        gate = combine_decisions(item for item in outcomes if isinstance(item, Mapping))
        if gate.get("decision") == "block":
            failure = PluginFailure("hook_result_blocked", gate["reason"])
            return replace(result, success=False, value=None, error=failure.message,
                           failure=failure, error_details={})
        edited = gate.get("arguments", {})
        value = edited.get("value", result.value)
        if gate.get("decision") == "ask":
            return replace(result, success=True, value={**gate["question"], "tool_result": value,
                           "tool_success": result.success, "tool_error": result.error},
                           error="", failure=None, error_details={})
        if "value" in edited:
            return replace(result, value=value, error="" if not result.success else result.error,
                           failure=None if not result.success else result.failure, error_details={})
        return result

    async def execute(
        self,
        prepared: PreparedPluginCall,
        context: PluginContext | None = None,
    ) -> PluginCallResult:
        """Execute one already-reviewed call and publish PostToolUse."""

        context = context or PluginContext()
        call = prepared.call
        plugin = prepared.plugin
        arguments = dict(prepared.arguments)
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        op_fields = (
            {
                "call_id": call.id,
                "plugin": call.name,
                "plugin_kind": plugin.kind,
                "arguments": arguments,
                "argument_repairs": list(prepared.argument_repairs),
                "timeout_seconds": plugin.timeout_seconds,
                "allow_parallel": plugin.allow_parallel,
                **_context_fields(context),
            }
            if debug_enabled
            else {
                "call_id": call.id,
                "plugin": call.name,
                "plugin_kind": plugin.kind,
                "tree_id": context.tree_id,
                "node_id": context.node_id,
            }
        )
        with operation(
            logger,
            "plugin.runtime",
            "execute",
            **op_fields,
        ) as op:
            try:
                await self._validate_prepared_call(prepared, context)
            except (asyncio.CancelledError, *PLUGIN_BOUNDARY_ERRORS) as exc:
                if isinstance(exc, asyncio.CancelledError):
                    exc = _local_cancellation(exc, review=True)
                failure = _validation_failure(context, exc)
                op.finish(success=False, rejected=True, error=exc)
                return PluginCallResult(
                    call.id,
                    call.name,
                    False,
                    None,
                    failure.message,
                    _utc_now(),
                    failure,
                )
            blocked_result = await self._blocked_result(prepared, context)
            if blocked_result is not None:
                op.finish(
                    success=False,
                    circuit_open=True,
                    error_code=blocked_result.failure.error_code,
                )
                return blocked_result
            try:
                value = await self._invoke_prepared_handler(prepared, context)
            except asyncio.TimeoutError:
                if plugin.timeout_seconds is None:
                    error = plugin_localized(
                        context,
                        "Plugin timed out.",
                        "插件执行超时。",
                    )
                else:
                    error = plugin_localized(
                        context,
                        "Plugin timed out after {seconds:g} seconds.",
                        "插件在 {seconds:g} 秒后超时。",
                        seconds=plugin.timeout_seconds,
                    )
                failure = PluginFailure(
                    error_code="plugin_timeout",
                    message=error,
                    retryable=True,
                    retry_scope="after_delay",
                    circuit_scope=(
                        "run_plugin" if plugin.kind == "tool" else "none"
                    ),
                )
                self._record_failure(plugin, context, failure)
                op.finish(success=False, timed_out=True, error=error)
                result = PluginCallResult(
                    call.id,
                    call.name,
                    False,
                    None,
                    error,
                    _utc_now(),
                    failure,
                )
                return await self._review_result(plugin, context, arguments, result)
            except (asyncio.CancelledError, *PLUGIN_BOUNDARY_ERRORS) as exc:
                if isinstance(exc, asyncio.CancelledError):
                    exc = _local_cancellation(exc)
                error, failure = self._handler_failure(
                    plugin, call, context, exc
                )
                op.finish(success=False, error=exc)
                result = PluginCallResult(
                    call.id,
                    call.name,
                    False,
                    None,
                    error,
                    _utc_now(),
                    failure,
                    _execution_error_details(exc),
                )

                return await self._review_result(plugin, context, arguments, result)

            result = PluginCallResult(call.id, call.name, True, value, "", _utc_now(), pack_id=prepared.pack_id)
            result = await self._review_result(plugin, context, arguments, result)
            op.finish(success=result.success, result=result.value)
            return result

    async def call(
        self,
        name: str,
        arguments: dict[str, Any],
        context: PluginContext | None = None,
        *,
        call_id: str | None = None,
        arguments_normalized: bool = False,
        nested_arguments_normalized: bool = False,
        argument_repairs: tuple[Mapping[str, str], ...] = (),
        _owned_arguments: bool = False,
    ) -> PluginCallResult:
        if _owned_arguments and type(arguments) is dict:
            call = PluginCall._from_owned(
                name=str(name),
                arguments=arguments,
                id=f"call_{uuid4().hex}" if call_id is None else str(call_id),
                arguments_normalized=bool(arguments_normalized),
                nested_arguments_normalized=bool(nested_arguments_normalized),
                argument_repairs=tuple(
                    {str(k): str(v) for k, v in item.items()}
                    for item in argument_repairs
                    if isinstance(item, Mapping)
                ),
            )
        else:
            call = PluginCall(
                name=name,
                arguments=arguments,
                arguments_normalized=arguments_normalized,
                nested_arguments_normalized=nested_arguments_normalized,
                argument_repairs=argument_repairs,
                **({} if call_id is None else {"id": call_id}),
            )
        return await self.run(call, context)

    async def call_canonical(
        self,
        canonical_name: str,
        arguments: dict[str, Any],
        context: PluginContext | None = None,
        *,
        call_id: str | None = None,
    ) -> PluginCallResult:
        """Invoke an application-owned tool by its stable canonical identity."""

        try:
            registered = self.registry.registered_by_canonical(canonical_name)
        except Exception as exc:
            failure = _validation_failure(context or PluginContext(), exc)
            return PluginCallResult(
                call_id or f"call_{canonical_name}",
                str(canonical_name),
                False,
                None,
                failure.message,
                _utc_now(),
                failure,
            )
        return await self.call(
            registered.plugin.name,
            arguments,
            context,
            call_id=call_id,
        )

    @staticmethod
    async def _post(
        context: PluginContext,
        name: str,
        arguments: dict[str, Any],
        value: Any,
        success: bool,
        error: str,
        *,
        failure: PluginFailure | None = None,
    ) -> tuple:
        if context.hooks is None:
            if logger.isEnabledFor(logging.DEBUG):
                log_operation(
                    logger,
                    "plugin.runtime",
                    "post_tool_use",
                    phase="skipped",
                    plugin=name,
                    reason="no_hooks",
                    success=success,
                    **_context_fields(context),
                )
            return ()
        debug_enabled = logger.isEnabledFor(logging.DEBUG)
        op_fields = (
            {
                "plugin": name,
                "arguments": arguments,
                "result": value,
                "success": success,
                "error": error,
                **_context_fields(context),
            }
            if debug_enabled
            else {
                "plugin": name,
                "success": success,
                "tree_id": context.tree_id,
                "node_id": context.node_id,
            }
        )
        with operation(
            logger,
            "plugin.runtime",
            "post_tool_use",
            **op_fields,
        ) as op:
            try:
                results = await context.hooks.post_tool_use(
                    name,
                    arguments,
                    value,
                    success=success,
                    error=error,
                    failure=(failure.as_dict() if failure is not None else None),
                )
                op.finish(hook_result_count=len(results))
                return results
            except (asyncio.CancelledError, *PLUGIN_BOUNDARY_ERRORS) as exc:
                if isinstance(exc, asyncio.CancelledError):
                    task = asyncio.current_task()
                    if task is not None and task.cancelling():
                        raise
                op.finish(dispatch_success=False, error=exc)
                log_operation(
                    logger,
                    "plugin.runtime",
                    "post_tool_use_dispatch",
                    phase="failed_open",
                    level=logging.ERROR,
                    exc_info=True,
                    plugin=name,
                    error=exc,
                    **_context_fields(context),
                )

                return ()


__all__ = ["PluginRuntime", "PreparedPluginCall"]
