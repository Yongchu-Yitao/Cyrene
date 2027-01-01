"""Cyrene unified Agent Runtime domain.

Provides the official Agent Client Protocol (ACP v1) runtime built on the
official ``agent-client-protocol`` Python SDK, multi-instance concurrent
process pooling, executor registry, permission policies, Git worktree
isolation, and orchestration MCP bridge.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

from cyrene.agents.builtin import (
    BUILTIN_AGENT_CAPABILITIES,
    BUILTIN_AGENT_ID,
    BUILTIN_AGENT_VERSION,
    BUILTIN_DISPLAY_NAME,
    BUILTIN_DRIVER,
    BUILTIN_INSTALLATION_ID,
    BUILTIN_PROTOCOL_VERSION,
    BuiltinAgentDriver,
    builtin_binding,
    builtin_descriptor,
    builtin_driver,
    chat_agent_fields,
    default_model_access,
    normalize_agent_binding,
    normalize_agent_fields,
    normalize_model_access,
)
from cyrene.agents.capabilities import (
    CAPABILITY_STATES,
    KNOWN_CAPABILITY_GROUPS,
    CapabilityState,
    capability_available,
    capability_state,
    is_capability_available,
    is_capability_supported,
    merge_capabilities,
    normalize_capabilities,
    normalize_capability_state,
    with_conservative_defaults,
)
from cyrene.agents.driver import (
    AgentConnection,
    AgentDriver,
    AgentStartRequest,
    DriverInfo,
    DriverRegistry,
    default_registry,
    driver_names,
    get_driver,
    register_driver,
)
from cyrene.agents.errors import (
    FAILURE_KINDS,
    FailureKind,
    AgentRuntimeError,
    failure_kind,
    is_failure_kind,
)
from cyrene.agents.events import (
    CORE_EVENT_TYPES,
    event_envelope,
    sanitize_event_payload,
)
from cyrene.agents.models import (
    AgentAuthState,
    AgentBinding,
    AgentDescriptor,
    AgentState,
    ModelAccess,
    ModelAccessMode,
)

# Heavy ACP/subprocess/worktree exports are resolved lazily on first access so
# importing lightweight submodules (e.g. cyrene.agents.events or builtin) does
# not eagerly load the official ``acp`` SDK and its Pydantic schema graph.
_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    # acp_events
    "AcpEventMapper": ("cyrene.agents.acp_events", "AcpEventMapper"),
    "is_terminal_run_event": ("cyrene.agents.acp_events", "is_terminal_run_event"),
    "redact_secrets": ("cyrene.agents.acp_events", "redact_secrets"),
    # acp_protocol
    "ACP_CLIENT_METHODS": ("cyrene.agents.acp_protocol", "ACP_CLIENT_METHODS"),
    "ACP_METHOD_AUTHENTICATE": ("cyrene.agents.acp_protocol", "ACP_METHOD_AUTHENTICATE"),
    "ACP_METHOD_INITIALIZE": ("cyrene.agents.acp_protocol", "ACP_METHOD_INITIALIZE"),
    "ACP_METHOD_LOGOUT": ("cyrene.agents.acp_protocol", "ACP_METHOD_LOGOUT"),
    "ACP_METHOD_REQUEST_PERMISSION": ("cyrene.agents.acp_protocol", "ACP_METHOD_REQUEST_PERMISSION"),
    "ACP_METHOD_SESSION_CANCEL": ("cyrene.agents.acp_protocol", "ACP_METHOD_SESSION_CANCEL"),
    "ACP_METHOD_SESSION_LOAD": ("cyrene.agents.acp_protocol", "ACP_METHOD_SESSION_LOAD"),
    "ACP_METHOD_SESSION_NEW": ("cyrene.agents.acp_protocol", "ACP_METHOD_SESSION_NEW"),
    "ACP_METHOD_SESSION_PROMPT": ("cyrene.agents.acp_protocol", "ACP_METHOD_SESSION_PROMPT"),
    "ACP_METHOD_SESSION_SET_CONFIG_OPTION": ("cyrene.agents.acp_protocol", "ACP_METHOD_SESSION_SET_CONFIG_OPTION"),
    "ACP_METHOD_SESSION_SET_MODE": ("cyrene.agents.acp_protocol", "ACP_METHOD_SESSION_SET_MODE"),
    "ACP_METHOD_SESSION_UPDATE": ("cyrene.agents.acp_protocol", "ACP_METHOD_SESSION_UPDATE"),
    "ACP_NOTIFICATIONS": ("cyrene.agents.acp_protocol", "ACP_NOTIFICATIONS"),
    "ACP_PROTOCOL_VERSION": ("cyrene.agents.acp_protocol", "ACP_PROTOCOL_VERSION"),
    "ACP_SERVER_METHODS": ("cyrene.agents.acp_protocol", "ACP_SERVER_METHODS"),
    "JsonRpcError": ("cyrene.agents.acp_protocol", "JsonRpcError"),
    # acp_transport
    "AcpStdioTransport": ("cyrene.agents.acp_transport", "AcpStdioTransport"),
    "AcpTransportError": ("cyrene.agents.acp_transport", "AcpTransportError"),
    "CyreneAcpClient": ("cyrene.agents.acp_transport", "CyreneAcpClient"),
    "PermissionEvaluator": ("cyrene.agents.acp_transport", "PermissionEvaluator"),
    "build_safe_env": ("cyrene.agents.acp_transport", "build_safe_env"),
    # process_manager
    "ACP_STDIO_DRIVER": ("cyrene.agents.process_manager", "ACP_STDIO_DRIVER"),
    "AcpProcessManager": ("cyrene.agents.process_manager", "AcpProcessManager"),
    "get_process_manager": ("cyrene.agents.process_manager", "get_process_manager"),
    # executor_pool
    "ExecutorDescriptor": ("cyrene.agents.executor_pool", "ExecutorDescriptor"),
    "MentionMatch": ("cyrene.agents.executor_pool", "MentionMatch"),
    "executor_agent_binding": ("cyrene.agents.executor_pool", "executor_agent_binding"),
    "list_executors": ("cyrene.agents.executor_pool", "list_executors"),
    "parse_agent_mentions": ("cyrene.agents.executor_pool", "parse_agent_mentions"),
    "resolve_executor": ("cyrene.agents.executor_pool", "resolve_executor"),
    # permission_policy
    "PermissionPolicyTier": ("cyrene.agents.permission_policy", "PermissionPolicyTier"),
    "VALID_PERMISSION_POLICIES": ("cyrene.agents.permission_policy", "VALID_PERMISSION_POLICIES"),
    "evaluate_permission_request": ("cyrene.agents.permission_policy", "evaluate_permission_request"),
    "make_permission_evaluator": ("cyrene.agents.permission_policy", "make_permission_evaluator"),
    "normalize_permission_policy": ("cyrene.agents.permission_policy", "normalize_permission_policy"),
    # worktree_manager
    "MergeResult": ("cyrene.agents.worktree_manager", "MergeResult"),
    "WorktreeLease": ("cyrene.agents.worktree_manager", "WorktreeLease"),
    "WorktreeManager": ("cyrene.agents.worktree_manager", "WorktreeManager"),
    "find_git_repo_root": ("cyrene.agents.worktree_manager", "find_git_repo_root"),
    "get_worktree_manager": ("cyrene.agents.worktree_manager", "get_worktree_manager"),
    # runtime_service
    "AcpConnection": ("cyrene.agents.runtime_service", "AcpConnection"),
    "AcpRuntimeService": ("cyrene.agents.runtime_service", "AcpRuntimeService"),
    "AcpStdioDriver": ("cyrene.agents.runtime_service", "AcpStdioDriver"),
    "build_official_mcp_servers": ("cyrene.agents.runtime_service", "build_official_mcp_servers"),
    "discover_external_agent_config_options": ("cyrene.agents.runtime_service", "discover_external_agent_config_options"),
    "get_acp_runtime_service": ("cyrene.agents.runtime_service", "get_acp_runtime_service"),
    "get_active_connection": ("cyrene.agents.runtime_service", "get_active_connection"),
    "respond_to_external_agent_request": ("cyrene.agents.runtime_service", "respond_to_external_agent_request"),
    "run_external_agent_turn": ("cyrene.agents.runtime_service", "run_external_agent_turn"),
    "steer_external_agent_turn": ("cyrene.agents.runtime_service", "steer_external_agent_turn"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def _lazy_acp_stdio_driver() -> Any:
    from cyrene.agents.runtime_service import AcpStdioDriver

    return AcpStdioDriver()


register_driver(
    BUILTIN_DRIVER,
    builtin_driver,
    protocol_version=BUILTIN_PROTOCOL_VERSION,
    description="Built-in Cyrene Agent running in-process through the Plugin runtime",
)

register_driver(
    "acp_stdio",
    _lazy_acp_stdio_driver,
    protocol_version=1,
    description="Official ACP v1 stdio subprocess driver for external agents "
    "(OpenCode, Codex ACP, Pi ACP, Gemini CLI)",
)

__all__ = [
    "ACP_CLIENT_METHODS",
    "ACP_METHOD_AUTHENTICATE",
    "ACP_METHOD_INITIALIZE",
    "ACP_METHOD_LOGOUT",
    "ACP_METHOD_REQUEST_PERMISSION",
    "ACP_METHOD_SESSION_CANCEL",
    "ACP_METHOD_SESSION_LOAD",
    "ACP_METHOD_SESSION_NEW",
    "ACP_METHOD_SESSION_PROMPT",
    "ACP_METHOD_SESSION_SET_CONFIG_OPTION",
    "ACP_METHOD_SESSION_SET_MODE",
    "ACP_METHOD_SESSION_UPDATE",
    "ACP_NOTIFICATIONS",
    "ACP_PROTOCOL_VERSION",
    "ACP_SERVER_METHODS",
    "ACP_STDIO_DRIVER",
    "AcpConnection",
    "AcpEventMapper",
    "AcpProcessManager",
    "AcpRuntimeService",
    "AcpStdioDriver",
    "AcpStdioTransport",
    "AcpTransportError",
    "AgentAuthState",
    "AgentBinding",
    "AgentConnection",
    "AgentDescriptor",
    "AgentDriver",
    "AgentRuntimeError",
    "AgentStartRequest",
    "AgentState",
    "BUILTIN_AGENT_CAPABILITIES",
    "BUILTIN_AGENT_ID",
    "BUILTIN_AGENT_VERSION",
    "BUILTIN_DISPLAY_NAME",
    "BUILTIN_DRIVER",
    "BUILTIN_INSTALLATION_ID",
    "BUILTIN_PROTOCOL_VERSION",
    "BuiltinAgentDriver",
    "CAPABILITY_STATES",
    "CORE_EVENT_TYPES",
    "CapabilityState",
    "CyreneAcpClient",
    "DriverInfo",
    "DriverRegistry",
    "ExecutorDescriptor",
    "FAILURE_KINDS",
    "FailureKind",
    "JsonRpcError",
    "KNOWN_CAPABILITY_GROUPS",
    "MentionMatch",
    "MergeResult",
    "ModelAccess",
    "ModelAccessMode",
    "PermissionEvaluator",
    "PermissionPolicyTier",
    "VALID_PERMISSION_POLICIES",
    "WorktreeLease",
    "WorktreeManager",
    "build_official_mcp_servers",
    "builtin_binding",
    "builtin_descriptor",
    "builtin_driver",
    "build_safe_env",
    "capability_available",
    "capability_state",
    "chat_agent_fields",
    "default_model_access",
    "default_registry",
    "discover_external_agent_config_options",
    "driver_names",
    "evaluate_permission_request",
    "event_envelope",
    "executor_agent_binding",
    "failure_kind",
    "find_git_repo_root",
    "get_acp_runtime_service",
    "get_active_connection",
    "get_driver",
    "get_process_manager",
    "get_worktree_manager",
    "is_capability_available",
    "is_capability_supported",
    "is_failure_kind",
    "is_terminal_run_event",
    "list_executors",
    "make_permission_evaluator",
    "merge_capabilities",
    "normalize_agent_binding",
    "normalize_agent_fields",
    "normalize_capabilities",
    "normalize_capability_state",
    "normalize_model_access",
    "normalize_permission_policy",
    "parse_agent_mentions",
    "redact_secrets",
    "register_driver",
    "resolve_executor",
    "respond_to_external_agent_request",
    "run_external_agent_turn",
    "sanitize_event_payload",
    "steer_external_agent_turn",
    "with_conservative_defaults",
]
