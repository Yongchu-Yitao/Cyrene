"""Value objects and protocols for tree-local Hooks."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
import functools
import inspect
from typing import Any, Literal, TypeAlias

CONTEXT_CHANGE = "ContextChange"
CONTEXT_USED = "ContextUsed"
PRE_TOOL_USE = "PreToolUse"
POST_TOOL_USE = "PostToolUse"
SESSION_START = "SessionStart"
TURN_START = "TurnStart"
MODEL_START = "ModelStart"
SESSION_END = "SessionEnd"
CONVERSATION_TURN_COMMITTED = "ConversationTurnCommitted"
STOP = "Stop"

HOOK_EVENTS = frozenset(
    {
        CONTEXT_CHANGE,
        CONTEXT_USED,
        PRE_TOOL_USE,
        POST_TOOL_USE,
        SESSION_START,
        TURN_START,
        MODEL_START,
        SESSION_END,
        CONVERSATION_TURN_COMMITTED,
        STOP,
    }
)


@dataclass(frozen=True, slots=True)
class ContextUsed:
    """Token usage contributed by one context-tree path to a model call."""

    tree_id: str
    node_id: str
    tokens: int
    token_limit: int
    usage_ratio: float
    node_tokens: Mapping[str, int]
    time: datetime


@dataclass(frozen=True, slots=True)
class HookEvent:
    """One invocation delivered to a Hook Plugin.

    ``payload`` stays opaque to the Hook system. Context events carry a
    ``ContextChange`` or ``ContextUsed`` instance; lifecycle events carry
    small dictionaries defined by the current Agent session protocol.
    """

    name: str
    tree_id: str
    time: datetime
    payload: Any = None
    node_id: str | None = None
    is_root: bool = False
    runtime: Any = field(default=None, repr=False, compare=False)


HookPlugin: TypeAlias = Callable[[HookEvent], Any | Awaitable[Any]]
SessionStartCacheFingerprint: TypeAlias = Callable[
    [HookEvent], Any | Awaitable[Any]
]
HookMatcher: TypeAlias = Callable[[HookEvent], bool]
HookPrefilter: TypeAlias = Callable[[HookEvent], bool]
FailurePolicy: TypeAlias = Literal["open", "block", "closed"]


def with_session_start_cache_fingerprint(
    plugin: HookPlugin,
    provider: SessionStartCacheFingerprint,
) -> HookPlugin:
    """Attach an opaque stable-dependency provider to a SessionStart Hook."""

    if not callable(plugin) or not callable(provider):
        raise TypeError("plugin and fingerprint provider must be callable")
    setattr(plugin, "session_start_cache_fingerprint", provider)
    return plugin


def with_hook_prefilter(
    plugin: HookPlugin,
    predicate: HookPrefilter,
) -> HookPlugin:
    """Attach a fast read-only predicate so inactive Hooks skip queueing/checkpoints."""

    if not callable(plugin) or not callable(predicate):
        raise TypeError("plugin and prefilter predicate must be callable")
    if not inspect.ismethod(plugin):
        try:
            setattr(plugin, "_cyrene_hook_prefilter", predicate)
            return plugin
        except (AttributeError, TypeError):
            pass

    if inspect.iscoroutinefunction(plugin):
        @functools.wraps(plugin)
        async def _wrapped(*args: Any, **kwargs: Any) -> Any:
            return await plugin(*args, **kwargs)
    else:
        @functools.wraps(plugin)
        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            return plugin(*args, **kwargs)

    if hasattr(plugin, "session_start_cache_fingerprint"):
        setattr(
            _wrapped,
            "session_start_cache_fingerprint",
            getattr(plugin, "session_start_cache_fingerprint"),
        )
    setattr(_wrapped, "_cyrene_hook_prefilter", predicate)
    return _wrapped


@dataclass(frozen=True, slots=True)
class Hook:
    """A persistent tree-local binding to a Plugin implementation."""

    id: str
    event: str
    plugin_id: str
    root_only: bool = False
    matcher: str | None = None
    failure_policy: FailurePolicy = "open"
    config: Mapping[str, Any] = field(default_factory=dict)
    enabled: bool = True
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class HookRegistration:
    """A Hook supplied while a tree is created, before its root event is queued."""

    event: str
    plugin_id: str
    plugin: HookPlugin = field(repr=False, compare=False)
    hook_id: str | None = None
    root_only: bool = False
    matcher: str | None = None
    failure_policy: FailurePolicy = "open"
    config: Mapping[str, Any] = field(default_factory=dict)
    enabled: bool = True
