"""Unified Executor Registry & natural ``@Agent`` mention parser.

Maintains the flat list of runnable executors available to Cyrene Boost and
direct ``@`` collaboration: the built-in Cyrene Agent plus every installed
external ACP Agent (e.g., OpenCode, Codex ACP, Pi ACP, Gemini CLI).  There
are no rigid role templates — any executor can act as Commander or Worker.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from cyrene.agents.builtin import BUILTIN_AGENT_ID, BUILTIN_DISPLAY_NAME, BUILTIN_DRIVER, BUILTIN_INSTALLATION_ID
from cyrene.agents.permission_policy import PermissionPolicyTier, normalize_permission_policy

# Canonical user-friendly @ aliases for known ACP agent IDs.
_BUILTIN_ALIASES: dict[str, tuple[str, ...]] = {
    "cyrene": ("cyrene",),
    "codex-acp": ("codex-acp", "codex"),
    "opencode": ("opencode",),
    "pi-acp": ("pi-acp", "pi"),
    "gemini": ("gemini", "gemini-cli"),
}

# Matches @token preceded by start-of-string, whitespace, or CJK/punctuation
# (never preceded by an email local-part character such as letter/digit/dot/underscore).
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9._+-])@([A-Za-z0-9][A-Za-z0-9._-]{0,47})")


@dataclass(frozen=True)
class ExecutorDescriptor:
    """Normalized description of one runnable executor (built-in or ACP)."""

    executor_id: str
    installation_id: str
    agent_id: str
    display_name: str
    driver: str
    is_builtin: bool
    enabled: bool = True
    available: bool = True
    aliases: tuple[str, ...] = ()
    default_permission_policy: PermissionPolicyTier = "auto_in_worktree"
    acp_config_values: dict[str, Any] = field(default_factory=dict)
    version: str = ""
    auth_state: str = "connected"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "executorId": self.executor_id,
            "installationId": self.installation_id,
            "agentId": self.agent_id,
            "displayName": self.display_name,
            "driver": self.driver,
            "isBuiltin": self.is_builtin,
            "enabled": self.enabled,
            "available": self.available,
            "aliases": list(self.aliases),
            "defaultPermissionPolicy": self.default_permission_policy,
            "version": self.version,
            "authState": self.auth_state,
        }


@dataclass(frozen=True)
class MentionMatch:
    """One resolved ``@Agent`` reference found in a user prompt."""

    raw_token: str
    start: int
    end: int
    executor: ExecutorDescriptor


def _load_installed_external_agents() -> list[dict[str, Any]]:
    try:
        from cyrene.core.plugin import application_plugin_service

        service = application_plugin_service("extensions")
        if service is not None:
            lister = getattr(service, "list_agent_installations", None)
            if callable(lister):
                records = lister()
                if isinstance(records, list):
                    return records
    except Exception:
        pass
    try:
        from cyrene.platform.settings_store import get as get_setting

        records = get_setting("extension_agent_installations", [])
        return records if isinstance(records, list) else []
    except Exception:
        return []


def _aliases_for(agent_id: str, display_name: str, installation_id: str) -> tuple[str, ...]:
    seen: list[str] = []
    for candidate in (
        *_BUILTIN_ALIASES.get(agent_id.lower(), ()),
        agent_id,
        display_name.lower().replace(" ", "-"),
        display_name.lower().split()[0] if display_name.strip() else "",
        installation_id,
    ):
        token = str(candidate or "").strip().lower()
        if token and token not in seen:
            seen.append(token)
    return tuple(seen)


def list_executors(
    *,
    include_external: bool = True,
    include_disabled: bool = False,
    installed_records: list[dict[str, Any]] | None = None,
) -> list[ExecutorDescriptor]:
    """Return Cyrene built-in plus installed external ACP executors."""
    executors: list[ExecutorDescriptor] = [
        ExecutorDescriptor(
            executor_id="cyrene",
            installation_id=BUILTIN_INSTALLATION_ID,
            agent_id=BUILTIN_AGENT_ID,
            display_name=BUILTIN_DISPLAY_NAME,
            driver=BUILTIN_DRIVER,
            is_builtin=True,
            enabled=True,
            available=True,
            aliases=_BUILTIN_ALIASES["cyrene"],
            default_permission_policy="auto_in_worktree",
            version="1.0.0",
            auth_state="connected",
        )
    ]
    if not include_external:
        return executors

    records = installed_records if installed_records is not None else _load_installed_external_agents()
    for record in records:
        if not isinstance(record, dict):
            continue
        installation_id = str(record.get("installation_id") or "").strip()
        agent_id = str(record.get("agent_id") or "").strip()
        if not installation_id or not agent_id:
            continue
        enabled = record.get("enabled") is not False
        if not enabled and not include_disabled:
            continue
        install_state = str(record.get("install_state") or "installed")
        display_name = str(record.get("display_name") or agent_id).strip() or agent_id
        policy = normalize_permission_policy(
            record.get("default_permission_policy"),
            default="auto_in_worktree",
        )
        executors.append(
            ExecutorDescriptor(
                executor_id=agent_id,
                installation_id=installation_id,
                agent_id=agent_id,
                display_name=display_name,
                driver=str(record.get("driver") or "acp_stdio"),
                is_builtin=False,
                enabled=enabled,
                available=enabled and install_state == "installed",
                aliases=_aliases_for(agent_id, display_name, installation_id),
                default_permission_policy=policy,
                version=str(record.get("version") or ""),
                auth_state=str(record.get("auth_state") or "not_configured"),
            )
        )
    return executors


def resolve_executor(
    ref: str | None,
    *,
    include_external: bool = True,
    include_disabled: bool = False,
    installed_records: list[dict[str, Any]] | None = None,
) -> ExecutorDescriptor | None:
    """Resolve an executor by id, installation_id, alias, or display name."""
    raw = str(ref or "").strip().lstrip("@").strip()
    if not raw:
        return list_executors(include_external=False)[0]
    lower = raw.lower()
    candidates = list_executors(
        include_external=include_external,
        include_disabled=include_disabled,
        installed_records=installed_records,
    )
    # 1. Exact id / installation_id / agent_id match.
    for ex in candidates:
        if lower in {ex.executor_id.lower(), ex.installation_id.lower(), ex.agent_id.lower()}:
            return ex
    # 2. Alias or display name match.
    for ex in candidates:
        if lower in ex.aliases or lower == ex.display_name.lower():
            return ex
    return None


def parse_agent_mentions(
    text: str,
    *,
    include_external: bool = True,
    installed_records: list[dict[str, Any]] | None = None,
) -> list[MentionMatch]:
    """Parse ``@Agent`` mentions from user input in order of appearance.

    Ignores email addresses and unknown ``@tokens`` (such as file paths or
    decorators like ``@pytest.mark``).
    """
    source = str(text or "")
    if "@" not in source:
        return []
    executors = list_executors(
        include_external=include_external,
        installed_records=installed_records,
    )
    alias_index: dict[str, ExecutorDescriptor] = {}
    for ex in executors:
        for key in (ex.executor_id.lower(), ex.agent_id.lower(), ex.installation_id.lower(), *ex.aliases):
            alias_index.setdefault(key, ex)
    matches: list[MentionMatch] = []
    for match in _MENTION_RE.finditer(source):
        token = match.group(1)
        ex = alias_index.get(token.lower())
        if ex is not None:
            matches.append(
                MentionMatch(
                    raw_token=token,
                    start=match.start(),
                    end=match.end(),
                    executor=ex,
                )
            )
    return matches


def executor_agent_binding(executor: ExecutorDescriptor) -> dict[str, Any]:
    """Build a chat-compatible ``agent`` binding dict for an executor."""
    return {
        "installationId": executor.installation_id,
        "agentId": executor.agent_id,
        "displayName": executor.display_name,
        "version": executor.version,
        "driver": executor.driver,
        "protocolVersion": 1,
    }


__all__ = [
    "ExecutorDescriptor",
    "MentionMatch",
    "executor_agent_binding",
    "list_executors",
    "parse_agent_mentions",
    "resolve_executor",
]
