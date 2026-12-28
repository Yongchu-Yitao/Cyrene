"""External Agent proposals, installation records, and settings.

Cyrene validates ``cyrene.agent/v1`` manifests and persists declarative
proposal/installation state. The Agent Runtime consumes these records to start
ACP stdio processes; manifests still cannot load Python code or execute
arbitrary installer arguments.

Installation records live in the settings store (``extension_agent_installations``)
so any externally proposed, non-recommended Agent appears in the same
"installed" enumeration as recommended Agents.  Proposals live separately
(``extension_agent_proposals``) and must be explicitly confirmed before an
install task is created.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import re
import socket
import os
import platform
import urllib.parse
import uuid
import asyncio
from datetime import datetime, timezone
from typing import Any

import httpx

from cyrene.plugins.builtin.cyrene_extensions.extension_catalog import AGENT_MANIFEST_API, RECOMMENDED_AGENTS, RECOMMENDED_AGENT_ORDER
from cyrene.localization import localized
from cyrene.platform.settings_store import get as get_setting, set_ as set_setting

logger = logging.getLogger(__name__)

INSTALLATIONS_KEY = "extension_agent_installations"
PROPOSALS_KEY = "extension_agent_proposals"
ALLOWED_DRIVERS = frozenset({"acp_stdio"})
ALLOWED_MODEL_ACCESS = frozenset({"agent_managed"})
ALLOWED_PERMISSION_POLICIES = frozenset({"ask_user", "auto_read_only", "auto_in_worktree", "auto_all"})
ALLOWED_CAPABILITY_STATES = frozenset({"supported", "unsupported", "unknown", "degraded", "agent_defined"})
ALLOWED_CAPABILITY_GROUPS = frozenset({"session", "input", "output", "interaction", "model"})
_AUTH_ALLOWED_FIELDS = frozenset({"type", "method", "label", "description", "hint"})
_MAX_MANIFEST_BYTES = 1_048_576
_REDACT_MARKERS = ("token", "secret", "password", "authorization", "apikey", "cookie", "credential", "privatekey")

_AGENT_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]*")
_COMMAND_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_PROFILE_ID_PATTERN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")


def _agent_platform_key() -> str:
    machine = platform.machine().lower()
    arch = "arm64" if machine in {"arm64", "aarch64"} else "x64"
    system = "windows" if os.name == "nt" else "macos" if os.sys.platform == "darwin" else "linux"
    return f"{system}-{arch}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _redact(value: Any) -> Any:
    """Recursively drop credentials from stored manifests and metadata."""
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            normalized = re.sub(r"[^a-z0-9]+", "", str(key).casefold())
            if any(marker in normalized for marker in _REDACT_MARKERS):
                continue
            result[str(key)] = _redact(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _clean_text(value: Any, *, max_len: int = 200) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:max_len]


def _validate_https_url(value: str, message: str, *, allow_loopback_http: bool = False) -> None:
    parsed = urllib.parse.urlparse(value)
    local_http = allow_loopback_http and parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme != "https" and not local_http:
        raise ValueError(message)
    if parsed.username or parsed.password:
        raise ValueError("URL must not embed credentials")


async def _validate_manifest_fetch_url(value: str) -> str:
    """Reject redirect and DNS targets that can reach local/private services."""
    _validate_https_url(value, "proposal_source_invalid: manifest URL must use HTTPS")
    parsed = urllib.parse.urlparse(value)
    hostname = str(parsed.hostname or "").strip().rstrip(".")
    if not hostname:
        raise ValueError("proposal_source_invalid: manifest URL must include a host")
    try:
        literal = ipaddress.ip_address(hostname)
        addresses = [literal]
    except ValueError:
        try:
            rows = await asyncio.to_thread(socket.getaddrinfo, hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError("proposal_source_invalid: manifest host could not be resolved") from exc
        addresses = []
        for row in rows:
            try:
                addresses.append(ipaddress.ip_address(row[4][0]))
            except (ValueError, IndexError):
                continue
    if not addresses:
        raise ValueError("proposal_source_invalid: manifest host did not resolve to a usable address")
    if any(
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        for address in addresses
    ):
        raise ValueError("proposal_source_invalid: manifest URL must not target a private or local address")
    return value


def _sanitize_capabilities(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {}
    for group, entries in value.items():
        group = str(group).strip().casefold()
        if group not in ALLOWED_CAPABILITY_GROUPS or not isinstance(entries, dict):
            continue
        clean_entries: dict[str, Any] = {}
        for feature, state in entries.items():
            feature = str(feature).strip()
            if not feature or len(feature) > 40:
                continue
            if isinstance(state, list):
                if group == "model" and feature == "cyreneManaged":
                    tokens = [str(item).strip() for item in state if re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", str(item).strip())]
                    clean_entries[feature] = tokens[:20]
                else:
                    clean_entries[feature] = [item for item in state if isinstance(item, str) and item in ALLOWED_CAPABILITY_STATES][:20]
            elif isinstance(state, str) and state in ALLOWED_CAPABILITY_STATES:
                clean_entries[feature] = state
            elif isinstance(state, bool):
                clean_entries[feature] = "supported" if state else "unsupported"
        if clean_entries:
            result[group] = clean_entries
    return result


def _sanitize_auth(value: Any) -> dict[str, Any]:
    """Keep only declarative, credential-free auth metadata.

    A strict allowlist drops credential-shaped or unknown fields (key, bearer,
    accessKey, token, ...) so they can never persist in or leak from a stored
    or returned manifest.
    """
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {}
    for key, item in value.items():
        field = str(key).strip()
        if field not in _AUTH_ALLOWED_FIELDS or not isinstance(item, str):
            continue
        text = item.strip()[:200]
        if text:
            result[field] = text
    return result


def validate_agent_manifest(manifest: Any) -> dict[str, Any]:
    """Validate and normalize a ``cyrene.agent/v1`` manifest.

    Raises ``ValueError`` with a stable ``agent_manifest_invalid:`` prefix for
    every rejection.  The returned manifest only contains declarative,
    redacted fields safe to persist and render.
    """
    if not isinstance(manifest, dict):
        raise ValueError("agent_manifest_invalid: manifest must be a JSON object")
    if str(manifest.get("manifestApi") or manifest.get("apiVersion") or "") != AGENT_MANIFEST_API:
        raise ValueError(f"agent_manifest_invalid: manifestApi must be {AGENT_MANIFEST_API}")
    agent_id = _clean_text(manifest.get("agentId"), max_len=64)
    if not re.fullmatch(_AGENT_ID_PATTERN, agent_id):
        raise ValueError("agent_manifest_invalid: agentId must match [a-z0-9][a-z0-9._-]*")
    display_name = _clean_text(manifest.get("displayName"), max_len=80)
    if not display_name:
        raise ValueError("agent_manifest_invalid: displayName is required (max 80 chars)")
    version = _clean_text(manifest.get("version"), max_len=64)
    if not version or re.search(r"\s", version) or "/" in version or "\\" in version:
        raise ValueError("agent_manifest_invalid: version must be a compact version string")
    driver = _clean_text(manifest.get("driver"), max_len=32)
    if driver not in ALLOWED_DRIVERS:
        raise ValueError(f"agent_manifest_invalid: unsupported driver {driver!r}; supported drivers: {sorted(ALLOWED_DRIVERS)}")
    command = _clean_text(manifest.get("command"), max_len=64)
    if not re.fullmatch(_COMMAND_PATTERN, command):
        raise ValueError("agent_manifest_invalid: command must be a bare executable name (no path or arguments)")
    try:
        protocol_version = int(manifest.get("protocolVersion", 1))
    except (TypeError, ValueError):
        raise ValueError("agent_manifest_invalid: protocolVersion must be an integer")
    if protocol_version < 1:
        raise ValueError("agent_manifest_invalid: protocolVersion must be >= 1")
    for key in ("repository", "homepage"):
        value = _clean_text(manifest.get(key), max_len=512)
        if value:
            _validate_https_url(value, f"agent_manifest_invalid: {key} must be an HTTPS URL")
    # External ACP agents always run in native agent_managed mode using their own
    # authentication and ACP config options.
    normalized = {
        "manifestApi": AGENT_MANIFEST_API,
        "agentId": agent_id,
        "displayName": display_name,
        "version": version,
        "driver": driver,
        "command": command,
        "protocolVersion": protocol_version,
        "publisher": _clean_text(manifest.get("publisher"), max_len=80),
        "description": _clean_text(manifest.get("description"), max_len=500),
        "repository": _clean_text(manifest.get("repository"), max_len=512),
        "homepage": _clean_text(manifest.get("homepage"), max_len=512),
        "capabilities": _sanitize_capabilities(manifest.get("capabilities")),
        "modelAccess": {"mode": "agent_managed"},
        "auth": _sanitize_auth(manifest.get("auth")),
    }
    return normalized


def recommended_manifest(agent_id: str) -> dict[str, Any]:
    """Declarative manifest built from the Cyrene-recommended catalog profile."""
    profile = RECOMMENDED_AGENTS.get(agent_id)
    if not profile:
        raise ValueError(f"unknown recommended agent: {agent_id}")
    return validate_agent_manifest({
        "manifestApi": AGENT_MANIFEST_API,
        "agentId": profile["agentId"],
        "displayName": profile["displayName"],
        "version": profile["recommended_version"],
        "driver": profile["driver"],
        "command": profile["command"],
        "protocolVersion": profile.get("protocol_version", 1),
        "publisher": profile.get("publisher", "Cyrene"),
        "description": profile.get("description", ""),
        "repository": profile.get("repository", ""),
        "capabilities": profile.get("capabilities", {}),
        "modelAccess": {"mode": "agent_managed"},
    })


def validate_proposal_source(source: Any) -> dict[str, Any]:
    """Validate the proposal source and return a normalized, redacted copy."""
    if not isinstance(source, dict):
        raise ValueError("proposal_source_invalid: source must be an object")
    source_type = str(source.get("type") or "").strip()
    if source_type == "manifest_url":
        url = _clean_text(source.get("url"), max_len=1024)
        if not url:
            raise ValueError("proposal_source_invalid: manifest_url requires a url")
        _validate_https_url(url, "proposal_source_invalid: manifest URL must use HTTPS")
        return {"type": "manifest_url", "url": url}
    if source_type == "inline":
        if not isinstance(source.get("manifest"), dict):
            raise ValueError("proposal_source_invalid: inline source requires a manifest object")
        return {"type": "inline"}
    raise ValueError("proposal_source_invalid: source.type must be manifest_url or inline")


async def fetch_manifest_from_source(source: dict[str, Any], inline_manifest: Any = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fetch (for manifest_url) and normalize the proposal source payload.

    ``inline_manifest`` carries the raw manifest for ``inline`` sources after
    source normalization (which intentionally drops the payload from the
    persisted source descriptor).
    """
    if source.get("type") == "manifest_url":
        url = str(source.get("url") or "")
        from cyrene.platform.network_proxy import scoped_proxy_url

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10, read=30),
            follow_redirects=False,
            proxy=scoped_proxy_url("extensions") or None,
        ) as client:
            current_url = url
            content = bytearray()
            for _redirect in range(6):
                # Re-validate every hop (including redirect targets) so a
                # manifest source can never reach a private/local address.
                await _validate_manifest_fetch_url(current_url)
                async with client.stream("GET", current_url) as response:
                    if bool(getattr(response, "is_redirect", False)):
                        location = response.headers.get("location")
                        if not location:
                            raise ValueError("agent_manifest_invalid: manifest redirect omitted Location")
                        current_url = urllib.parse.urljoin(current_url, location)
                        continue
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes():
                        content.extend(chunk)
                        if len(content) > _MAX_MANIFEST_BYTES:
                            raise ValueError("agent_manifest_invalid: manifest exceeds the 1 MiB size limit")
                    break
            else:
                raise ValueError("agent_manifest_invalid: manifest URL redirected too many times")
        try:
            manifest = json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("agent_manifest_invalid: manifest URL did not return valid JSON") from exc
        return manifest, {"type": "manifest_url", "url": url}
    return inline_manifest, {"type": "inline"}


# ---------------------------------------------------------------------------
# Proposals
# ---------------------------------------------------------------------------


def list_agent_proposals() -> list[dict[str, Any]]:
    value = get_setting(PROPOSALS_KEY, [])
    return value if isinstance(value, list) else []


def _save_agent_proposals(proposals: list[dict[str, Any]]) -> None:
    set_setting(PROPOSALS_KEY, proposals)


def get_agent_proposal(proposal_id: str) -> dict[str, Any] | None:
    return next((proposal for proposal in list_agent_proposals() if str(proposal.get("proposalId")) == proposal_id), None)


async def create_agent_install_proposal(source: Any, requested_version: str = "", *, actor: str = "user") -> dict[str, Any]:
    """Validate a manifest source and create a pending install proposal.

    Idempotent for the same source/agent/version: a pending proposal is
    returned as-is, and an already installed Agent returns the existing
    installation instead of creating a duplicate proposal.
    """
    normalized_source = validate_proposal_source(source)
    inline_manifest = source.get("manifest") if normalized_source.get("type") == "inline" else None
    raw_manifest, persist_source = await fetch_manifest_from_source(normalized_source, inline_manifest=inline_manifest)
    manifest = validate_agent_manifest(raw_manifest)
    agent_id = manifest["agentId"]
    version = manifest["version"]
    if persist_source.get("type") == "manifest_url":
        source_key = f"url:{agent_id}:{version}:" + str(persist_source.get("url") or "")
    else:
        digest = hashlib.sha256(json.dumps(_redact(manifest), sort_keys=True).encode("utf-8")).hexdigest()
        source_key = f"inline:{agent_id}:{version}:{digest}"

    existing_install = find_installation_by_agent_id(agent_id)
    if existing_install and str(existing_install.get("version")) == version:
        return {
            "ok": True,
            "already_installed": True,
            "installation": agent_card(existing_install),
            "requiresConfirmation": False,
        }

    for proposal in list_agent_proposals():
        if proposal.get("sourceKey") == source_key:
            return proposal_response(proposal, already_pending=True)

    proposal = {
        "proposalId": "agent_prop_" + uuid.uuid4().hex[:12],
        "agentId": agent_id,
        "displayName": manifest["displayName"],
        "version": version,
        "source": persist_source,
        "sourceKey": source_key,
        # Only the catalog-controlled recommended install path may grant
        # cyrene_recommended trust. An external manifest never inherits trust
        # merely by claiming a recommended Agent id.
        "sourceTrust": "external_unverified",
        "requiresConfirmation": True,
        "manifest": manifest,
        "requestedVersion": _clean_text(requested_version, max_len=64),
        "status": "pending",
        "actor": actor,
        "createdAt": _now(),
        "updatedAt": _now(),
    }
    proposals = list_agent_proposals()
    proposals.append(proposal)
    _save_agent_proposals(proposals)
    audit(actor, "agent.proposal.create", f"agent:{agent_id}", {"proposalId": proposal["proposalId"], "sourceTrust": proposal["sourceTrust"]})
    return proposal_response(proposal)


def proposal_response(proposal: dict[str, Any], *, already_pending: bool = False) -> dict[str, Any]:
    manifest = proposal.get("manifest") or {}
    return {
        "ok": True,
        "proposalId": proposal["proposalId"],
        "agentId": proposal["agentId"],
        "displayName": proposal["displayName"],
        "version": proposal["version"],
        "sourceTrust": proposal["sourceTrust"],
        "requiresConfirmation": True,
        "status": proposal.get("status", "pending"),
        "alreadyPending": already_pending,
        "source": dict(proposal.get("source") or {}),
        "inspect": {
            "driver": manifest.get("driver", ""),
            "command": manifest.get("command", ""),
            "version": manifest.get("version", ""),
            "protocolVersion": manifest.get("protocolVersion", 1),
            "checksums": {},
            "publisher": manifest.get("publisher", ""),
            "capabilities": manifest.get("capabilities", {}),
        },
    }


def mark_proposal_confirmed(proposal_id: str) -> bool:
    proposals = list_agent_proposals()
    changed = False
    for proposal in proposals:
        if str(proposal.get("proposalId")) == proposal_id and proposal.get("status") == "pending":
            proposal["status"] = "confirmed"
            proposal["updatedAt"] = _now()
            changed = True
    if changed:
        _save_agent_proposals(proposals)
    return changed


# ---------------------------------------------------------------------------
# Installation records
# ---------------------------------------------------------------------------


def list_agent_installations() -> list[dict[str, Any]]:
    value = get_setting(INSTALLATIONS_KEY, [])
    if not isinstance(value, list):
        return []
    # ``pending_transport`` was written by the UI-only prototype before the
    # ACP stdio runtime landed.  Keeping it makes working installations look
    # permanently unavailable, so migrate old records on first read.
    changed = False
    for record in value:
        if not isinstance(record, dict):
            continue
        if record.get("runtime_state") in {None, "", "pending_transport"}:
            record["runtime_state"] = "not_started"
            changed = True
        if not isinstance(record.get("model_access"), dict) or record["model_access"].get("mode") != "agent_managed":
            record["model_access"] = {"mode": "agent_managed"}
            changed = True
        if str(record.get("default_permission_policy") or "") not in ALLOWED_PERMISSION_POLICIES:
            record["default_permission_policy"] = "auto_in_worktree"
            changed = True
        if "runtime_dependencies" not in record:
            profile = (
                RECOMMENDED_AGENTS.get(str(record.get("agent_id") or ""))
                if record.get("recommended")
                else None
            )
            dependency = (
                profile.get("dependency")
                if isinstance(profile, dict)
                and isinstance(profile.get("dependency"), dict)
                else {}
            )
            dependency_bin = str(dependency.get("bin") or "").strip()
            record["runtime_dependencies"] = [dependency_bin] if dependency_bin else []
            changed = True
    if changed:
        _save_agent_installations(value)
    return value


def _save_agent_installations(records: list[dict[str, Any]]) -> None:
    set_setting(INSTALLATIONS_KEY, records)


def get_agent_installation(installation_id: str) -> dict[str, Any] | None:
    return next((record for record in list_agent_installations() if str(record.get("installation_id")) == installation_id), None)


def find_installation_by_agent_id(agent_id: str) -> dict[str, Any] | None:
    return next((record for record in list_agent_installations() if str(record.get("agent_id")) == agent_id), None)


def update_installation_record(record: dict[str, Any]) -> None:
    records = list_agent_installations()
    for index, item in enumerate(records):
        if str(item.get("installation_id")) == record.get("installation_id"):
            records[index] = record
            break
    else:
        records.append(record)
    _save_agent_installations(records)


def register_agent_installation(
    *,
    agent_id: str,
    manifest: dict[str, Any],
    source: dict[str, Any],
    source_trust: str,
    recommended: bool,
    proposal_id: str = "",
    actor: str = "user",
) -> dict[str, Any]:
    """Persist or upgrade an installation record (idempotent by version)."""
    profile = RECOMMENDED_AGENTS.get(agent_id) if recommended else None
    dependency = (
        profile.get("dependency")
        if isinstance(profile, dict) and isinstance(profile.get("dependency"), dict)
        else {}
    )
    dependency_bin = str(dependency.get("bin") or "").strip()
    runtime_dependencies = [dependency_bin] if dependency_bin else []
    existing = find_installation_by_agent_id(agent_id)
    if existing:
        if str(existing.get("version") or "") == str(manifest.get("version") or ""):
            return existing
        existing.update({
            "display_name": manifest["displayName"],
            "version": manifest["version"],
            "driver": manifest["driver"],
            "protocol_version": manifest.get("protocolVersion", 1),
            "publisher": manifest.get("publisher", ""),
            "description": manifest.get("description", ""),
            "command": manifest["command"],
            "source": _redact(source),
            "source_trust": source_trust,
            "recommended": bool(recommended),
            "runtime_dependencies": runtime_dependencies,
            "manifest": manifest,
            "capabilities": manifest.get("capabilities", {}),
            "model_access": {"mode": "agent_managed"},
            "default_permission_policy": str(existing.get("default_permission_policy") or "auto_in_worktree"),
            "proposal_id": proposal_id or "",
            "updated_at": _now(),
            "install_state": "installed",
            "runtime_state": "not_started",
            "last_error": "",
        })
        update_installation_record(existing)
        audit(actor, "agent.upgrade", f"agent:{agent_id}", {"installation_id": existing["installation_id"], "version": existing["version"]})
        return existing
    record = {
        "installation_id": f"agent_{agent_id}_default",
        "agent_id": agent_id,
        "display_name": manifest["displayName"],
        "version": manifest["version"],
        "driver": manifest["driver"],
        "protocol_version": manifest.get("protocolVersion", 1),
        "publisher": manifest.get("publisher", ""),
        "description": manifest.get("description", ""),
        "command": manifest["command"],
        "source": _redact(source),
        "source_trust": source_trust,
        "recommended": bool(recommended),
        "runtime_dependencies": runtime_dependencies,
        "manifest": manifest,
        "capabilities": manifest.get("capabilities", {}),
        "model_access": {"mode": "agent_managed"},
        "default_permission_policy": "auto_in_worktree",
        "proposal_id": proposal_id or "",
        "installed_at": _now(),
        "updated_at": _now(),
        "install_state": "installed",
        "runtime_state": "not_started",
        "enabled": True,
        "auth_state": "not_configured",
        "health": "unknown",
        "last_error": "",
        "last_started_at": "",
    }
    records = list_agent_installations()
    records.append(record)
    _save_agent_installations(records)
    audit(actor, "agent.install", f"agent:{agent_id}", {"installation_id": record["installation_id"], "version": record["version"], "source_trust": source_trust})
    return record


def delete_agent_installation(installation_id: str) -> bool:
    records = list_agent_installations()
    remaining = [record for record in records if str(record.get("installation_id")) != installation_id]
    if len(remaining) == len(records):
        return False
    _save_agent_installations(remaining)
    return True


def _capability_summary(capabilities: dict[str, Any]) -> dict[str, Any]:
    supported = 0
    unknown = 0
    total = 0
    for entries in capabilities.values():
        if not isinstance(entries, dict):
            continue
        for state in entries.values():
            if isinstance(state, str) and state in ALLOWED_CAPABILITY_STATES:
                total += 1
                if state == "supported":
                    supported += 1
                elif state == "unknown":
                    unknown += 1
            elif isinstance(state, list):
                total += 1
                supported += 1
    return {"source": "declared_profile", "supported": supported, "unknown": unknown, "total": total}


def agent_card(record: dict[str, Any]) -> dict[str, Any]:
    source_trust = str(record.get("source_trust") or "external_unverified")
    return {
        "installationId": record.get("installation_id", ""),
        "agentId": record.get("agent_id", ""),
        "displayName": record.get("display_name", ""),
        "version": record.get("version", ""),
        "recommended": bool(record.get("recommended")),
        "sourceTrust": source_trust,
        "installState": "installed",
        "enabled": bool(record.get("enabled", True)),
        "runtimeState": record.get("runtime_state") or "not_started",
        "authState": record.get("auth_state", "not_configured"),
        "health": record.get("health", "unknown"),
        "driver": record.get("driver", "acp_stdio"),
        "protocolVersion": record.get("protocol_version", 1),
        "modelAccess": {"mode": "agent_managed"},
        "defaultPermissionPolicy": str(record.get("default_permission_policy") or "auto_in_worktree"),
        "capabilities": dict(record.get("capabilities") or {}),
        "capabilitiesRevision": int(record.get("capabilities_revision") or 1),
        "negotiatedCapabilities": dict(record.get("negotiated_capabilities") or {}),
        "publisher": record.get("publisher", ""),
        "repository": (record.get("manifest") or {}).get("repository", ""),
        "source": dict(record.get("source") or {}),
        "verified": source_trust in {"cyrene_recommended", "external_verified"},
        "checksums": {"sha256": record.get("checksum")} if record.get("checksum") else {},
        "capabilitySummary": _capability_summary(record.get("capabilities") or {}),
    }


def recommended_agent_cards() -> list[dict[str, Any]]:
    installed = {str(record.get("agent_id")): record for record in list_agent_installations()}
    cards = []
    for agent_id in RECOMMENDED_AGENT_ORDER:
        spec = RECOMMENDED_AGENTS.get(agent_id)
        if not spec:
            continue
        record = installed.get(agent_id)
        if record:
            install_state = "installed" if str(record.get("version")) == str(spec.get("recommended_version") or "") else "upgrade_available"
        else:
            install_state = "available"
        cards.append({
            "agentId": agent_id,
            "displayName": spec["displayName"],
            "description": localized(
                str(spec.get("description") or ""),
                str(spec.get("description_zh") or spec.get("description") or ""),
            ),
            "recommended": True,
            "driver": spec["driver"],
            "protocolVersion": spec.get("protocol_version", 1),
            "version": str(spec.get("recommended_version") or ""),
            "versionSource": spec.get("version_source", "declared_profile"),
            "publisher": spec.get("publisher", ""),
            "installState": install_state,
            "installationId": record.get("installation_id", "") if record else "",
            "enabled": bool(record.get("enabled", True)) if record else False,
            "runtimeState": record.get("runtime_state", "") if record else "",
            "authState": record.get("auth_state", "not_configured") if record else "",
            "capabilities": spec.get("capabilities", {}),
            "defaultModelAccess": "agent_managed",
            "checksums": {
                "sha256": ((spec.get("distribution") or {}).get("platforms") or {}).get(
                    _agent_platform_key(), {}
                ).get("sha256")
            } if str((spec.get("distribution") or {}).get("kind") or "") == "binary" else {},
            "verified": True,
        })
    return cards


def _login_command_for(record: dict[str, Any]) -> str:
    agent_id = str(record.get("agent_id") or "").strip()
    spec = RECOMMENDED_AGENTS.get(agent_id) or {}
    raw = str(
        spec.get("login_command")
        or (record.get("manifest") or {}).get("loginCommand")
        or ""
    ).strip()
    if raw:
        return raw
    cmd = str(record.get("command") or "").strip()
    return cmd


def _auth_methods_for(record: dict[str, Any]) -> list[dict[str, Any]]:
    raw = record.get("auth_methods")
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, dict) and item.get("id")]


def get_agent_detail(installation_id: str) -> dict[str, Any]:
    record = get_agent_installation(installation_id)
    if record is None:
        raise KeyError("agent_installation_not_found")
    return {
        **agent_card(record),
        "state": record.get("install_state", "installed"),
        "installedAt": record.get("installed_at", ""),
        "command": record.get("command", ""),
        "loginCommand": _login_command_for(record),
        "authMethods": _auth_methods_for(record),
        "capabilities": record.get("capabilities", {}),
        "negotiatedCapabilities": record.get("negotiated_capabilities", {}),
        "defaultModelAccess": {"mode": "agent_managed"},
        "defaultPermissionPolicy": str(record.get("default_permission_policy") or "auto_in_worktree"),
        "auth": {
            "state": record.get("auth_state", "not_configured"),
            "method": (record.get("manifest") or {}).get("auth", {}),
            "methods": _auth_methods_for(record),
            "loginCommand": _login_command_for(record),
        },
        "runtime": {
            "transport": record.get("driver", "acp_stdio"),
            "state": record.get("runtime_state") or "not_started",
            "started": False,
            "pid": None,
            "lastStartedAt": record.get("last_started_at", ""),
            "reason": "starts_on_demand",
        },
        "diagnostics": {
            "lastErrors": [record["last_error"]] if record.get("last_error") else [],
            "probe": None,
            "noteCode": "starts_on_demand",
        },
    }


def update_agent_settings(installation_id: str, changes: dict[str, Any], *, actor: str = "user") -> dict[str, Any]:
    record = get_agent_installation(installation_id)
    if record is None:
        raise KeyError("agent_installation_not_found")
    if "enabled" in changes:
        if not isinstance(changes["enabled"], bool):
            raise ValueError("agent_settings_invalid")
        record["enabled"] = changes["enabled"]
    if "modelAccess" in changes:
        model_access = changes["modelAccess"]
        if not isinstance(model_access, dict):
            raise ValueError("agent_settings_invalid")
        mode = str(model_access.get("mode") or "").strip()
        if mode != "agent_managed":
            raise ValueError("agent_settings_invalid")
        record["model_access"] = {"mode": "agent_managed"}
    if "defaultPermissionPolicy" in changes:
        policy = str(changes["defaultPermissionPolicy"] or "").strip()
        if policy not in ALLOWED_PERMISSION_POLICIES:
            raise ValueError("agent_settings_invalid")
        record["default_permission_policy"] = policy
    record["updated_at"] = _now()
    update_installation_record(record)
    audit(actor, "agent.settings", f"agent:{installation_id}", {
        "enabled": record.get("enabled"),
        "model_access": dict(record.get("model_access") or {"mode": "agent_managed"}),
        "default_permission_policy": record.get("default_permission_policy", "auto_in_worktree"),
    })
    return get_agent_detail(installation_id)


# ---------------------------------------------------------------------------
# Runtime-facing status helpers
# ---------------------------------------------------------------------------


def _require_installation(installation_id: str) -> dict[str, Any]:
    record = get_agent_installation(installation_id)
    if record is None:
        raise KeyError("agent_installation_not_found")
    return record


async def auth_agent(installation_id: str, action: str, *, method_id: str = "") -> dict[str, Any]:
    record = _require_installation(installation_id)
    from cyrene.agents import AgentStartRequest, get_acp_runtime_service
    from cyrene.agents.errors import AgentRuntimeError

    recovery_record = dict(record)
    recovery_record["auth_state"] = "not_configured"
    connection = await get_acp_runtime_service().driver().connect(AgentStartRequest(
        installation_id=installation_id,
        settings={"installation": recovery_record},
        model_access={"mode": "agent_managed"},
        session_key=f"auth:{installation_id}",
        keep_warm=False,
    ))
    try:
        if action == "logout":
            local_only = False
            try:
                await connection.logout()
            except AgentRuntimeError as exc:
                if exc.kind != "capability_missing":
                    raise
                local_only = True
            record["auth_state"] = "not_configured"
            record["updated_at"] = _now()
            update_installation_record(record)
            return {
                "ok": True,
                "agentId": record.get("agent_id", ""),
                "installationId": installation_id,
                "authState": "not_configured",
                "localOnly": local_only,
                "message": (
                    localized(
                        "Disconnected in Cyrene. Sign out in the assistant's terminal if you also want to clear local credentials.",
                        "已在 Cyrene 中断开连接；如需同时清除本地凭据，请在助手终端中退出账号。",
                    )
                    if local_only
                    else localized("Signed out.", "已退出登录。")
                ),
                "agent": get_agent_detail(installation_id),
            }

        auth_methods: list[dict[str, Any]] = []
        if hasattr(connection, "ensure_initialized"):
            handshake = await connection.ensure_initialized()
            raw_methods = handshake.get("authMethods") if isinstance(handshake, dict) else []
            if isinstance(raw_methods, list):
                auth_methods = [dict(m) for m in raw_methods if isinstance(m, dict) and m.get("id")]
                record["auth_methods"] = auth_methods
        try:
            await connection.authenticate({"methodId": method_id} if method_id else {})
        except AgentRuntimeError as exc:
            if exc.kind == "capability_missing":
                record["updated_at"] = _now()
                update_installation_record(record)
                return {
                    "ok": False,
                    "requiresTerminalLogin": True,
                    "code": "terminal_login_required",
                    "loginCommand": _login_command_for(record),
                    "authMethods": auth_methods,
                    "agentId": record.get("agent_id", ""),
                    "installationId": installation_id,
                    "message": localized(
                        "Complete sign-in in your terminal, then click Verify connection.",
                        "请在终端完成登录，然后点击「验证连接」。",
                    ),
                    "agent": get_agent_detail(installation_id),
                }
            raise
        record["auth_state"] = "connected"
        record["updated_at"] = _now()
        update_installation_record(record)
        return {
            "ok": True,
            "agentId": record.get("agent_id", ""),
            "installationId": installation_id,
            "authState": "connected",
            "authMethods": auth_methods,
            "message": localized("Signed in successfully.", "登录成功。"),
            "agent": get_agent_detail(installation_id),
        }
    finally:
        await connection.close()


async def probe_agent(installation_id: str) -> dict[str, Any]:
    record = _require_installation(installation_id)
    try:
        from cyrene.agents import AgentStartRequest, get_acp_runtime_service

        connection = await get_acp_runtime_service().driver().connect(AgentStartRequest(
            installation_id=installation_id,
            settings={"installation": record},
            model_access={"mode": "agent_managed"},
            session_key=f"probe:{installation_id}",
            keep_warm=False,
        ))
        try:
            handshake = await connection.transport.initialize()
        finally:
            await connection.close()
    except Exception as exc:
        from cyrene.agents.errors import failure_kind

        kind = failure_kind(getattr(exc, "kind", ""))
        if kind == "unknown":
            kind = "agent_crashed"
        safe_error = localized(
            "The agent health check failed.",
            "智能体健康检查失败。",
        )
        logger.warning(
            "Agent health check failed [installation=%s kind=%s]",
            installation_id,
            kind,
            exc_info=True,
        )
        record["health"] = "unhealthy"
        record["last_error"] = safe_error
        record["last_error_code"] = "agent_probe_failed"
        record["updated_at"] = _now()
        update_installation_record(record)
        return {
            "ok": False,
            "error": safe_error,
            "code": "agent_probe_failed",
            "failureKind": kind,
            "agentId": record.get("agent_id", ""),
            "installationId": installation_id,
            "probe": None,
            "runtimeState": record.get("runtime_state", "unknown"),
        }
    from cyrene.agents.capabilities import merge_capabilities

    raw_capabilities = handshake.get("agentCapabilities", {})
    session_capabilities = raw_capabilities.get("sessionCapabilities") if isinstance(raw_capabilities, dict) else {}
    prompt_capabilities = raw_capabilities.get("promptCapabilities") if isinstance(raw_capabilities, dict) else {}
    probed_capabilities = {
        "session": {
            "load": "supported" if raw_capabilities.get("loadSession") is True else "unsupported",
            "fork": "supported" if isinstance(session_capabilities, dict) and "fork" in session_capabilities else "unsupported",
            "close": "supported" if isinstance(session_capabilities, dict) and "close" in session_capabilities else "unsupported",
        },
        "input": {
            "text": "supported",
            "image": "supported" if isinstance(prompt_capabilities, dict) and prompt_capabilities.get("image") is True else "unsupported",
        },
    }
    raw_methods = handshake.get("authMethods") if isinstance(handshake, dict) else []
    if isinstance(raw_methods, list):
        record["auth_methods"] = [dict(m) for m in raw_methods if isinstance(m, dict) and m.get("id")]
    record["health"] = "healthy"
    record["runtime_state"] = "not_started"
    if record.get("auth_state") in {"failed", "expired"}:
        record["auth_state"] = "connected"
    record["negotiated_capabilities"] = raw_capabilities
    record["capabilities"] = merge_capabilities(record.get("capabilities"), raw_capabilities, probed_capabilities)
    record["capabilities_revision"] = int(record.get("capabilities_revision") or 0) + 1
    record["last_error"] = ""
    record["updated_at"] = _now()
    update_installation_record(record)
    return {
        "ok": True,
        "agentId": record.get("agent_id", ""),
        "installationId": installation_id,
        "probe": {"driver": record.get("driver", ""), "command": record.get("command", ""), "handshake": handshake},
        "runtimeState": record.get("runtime_state", "not_started"),
        "agent": get_agent_detail(installation_id),
    }


async def restart_agent(installation_id: str) -> dict[str, Any]:
    record = _require_installation(installation_id)
    from cyrene.agents import get_process_manager

    await get_process_manager().release(installation_id)
    record["runtime_state"] = "not_started"
    record["health"] = "unknown"
    record["updated_at"] = _now()
    update_installation_record(record)
    return {"ok": True, "agentId": record.get("agent_id", ""), "installationId": installation_id, "runtimeState": "not_started"}


def diagnostics_placeholder(installation_id: str) -> dict[str, Any]:
    detail = get_agent_detail(installation_id)
    return {
        "ok": True,
        "installationId": installation_id,
        "agentId": detail["agentId"],
        "runtimeState": detail["runtime"]["state"],
        "authState": detail["authState"],
        "lastErrors": detail["diagnostics"]["lastErrors"],
        "probe": None,
        "noteCode": "starts_on_demand",
    }


def audit(actor: str, action: str, target: str, detail: dict[str, Any]) -> None:
    from cyrene.plugins.builtin.cyrene_extensions.extension_service import audit_extension_event

    audit_extension_event(actor, action, target, detail)


__all__ = [
    "agent_card", "auth_agent", "create_agent_install_proposal", "delete_agent_installation",
    "diagnostics_placeholder", "find_installation_by_agent_id", "get_agent_detail",
    "get_agent_installation", "get_agent_proposal", "list_agent_installations",
    "list_agent_proposals", "probe_agent", "recommended_agent_cards",
    "recommended_manifest", "register_agent_installation", "restart_agent",
    "update_agent_settings", "update_installation_record", "validate_agent_manifest",
]
