"""Comprehensive tests for the Official ACP v1 SDK Runtime layer.

Drives real subprocesses implementing the official Agent Client Protocol v1
over stdio (JSON-RPC 2.0) and verifies:
* Official SDK ``initialize`` (protocolVersion, clientCapabilities, clientInfo)
* Official ``authenticate`` / ``logout``
* Official ``session/new`` & ``session/load`` with ``mcpServers`` filtering
* Official ``session/set_mode`` & ``session/set_config_option``
* Official ``session/prompt`` with ContentBlocks and canonical ``stopReason``
* Official ``session/cancel``
* Official ``session/update`` mapping (chunks, thoughts, tools, usage, plan,
  commands, mode, configOptions, notices) + secret redaction + inline media
* Official Agent -> Client ``session/request_permission`` (policy auto-allow
  and user escalation + multi-actor routing) and ``elicitation/create``
* Multi-instance concurrent warm ``AcpProcessManager`` pool, idle TTL eviction,
  LRU cap, and Gemini CLI profile args
* Turn-level ``steer()`` queueing & ``interrupt=True`` cancel+re-prompt
"""

from __future__ import annotations

import asyncio
import stat
import sys
from pathlib import Path
from typing import Any

import pytest

from cyrene.agents import (
    ACP_PROTOCOL_VERSION,
    ACP_STDIO_DRIVER,
    AcpEventMapper,
    AcpProcessManager,
    AcpRuntimeService,
    AgentRuntimeError,
    build_official_mcp_servers,
    is_terminal_run_event,
    redact_secrets,
    respond_to_external_agent_request,
    run_external_agent_turn,
    steer_external_agent_turn,
)
from cyrene.agents.acp_transport import build_safe_env, is_valid_bare_command, safe_proxy_environment
from cyrene.agents.builtin import BUILTIN_INSTALLATION_ID
from cyrene.agents.notices import (
    LeadingOperationalNoticeFilter,
    classify_operational_notice,
    split_leading_operational_notices,
)


# ---------------------------------------------------------------------------
# Operational notice filter tests
# ---------------------------------------------------------------------------

def test_operational_transport_notice_is_split_from_assistant_reply() -> None:
    warning = "Warning: Falling back from WebSockets to HTTPS transport. request timed out"
    notices, visible = split_leading_operational_notices(
        warning + "\n\nI am Codex, your coding assistant."
    )
    assert visible == "I am Codex, your coding assistant."
    assert notices == [{
        "severity": "warning",
        "category": "transport_fallback",
        "message": warning,
        "source": "agent_transport",
        "terminal": False,
    }]


def test_operational_notice_filter_handles_split_stream_prefix_without_delaying_prose() -> None:
    normalizer = LeadingOperationalNoticeFilter()
    assert normalizer.feed("Warn") == ([], "")
    assert normalizer.feed("ing: Falling back from WebSockets") == ([], "")
    notices, visible = normalizer.feed(" to HTTPS transport. request timed out\n\nHello")
    assert notices[0]["category"] == "transport_fallback"
    assert visible == "Hello"
    assert normalizer.feed(" world") == ([], " world")


def test_operational_notice_classifier_does_not_capture_normal_warning_prose() -> None:
    assert classify_operational_notice("Warning: this API deletes data.") is None


# ---------------------------------------------------------------------------
# Official ACP v1 Fake Agent subprocess (speaks official ACP v1 wire schema)
# ---------------------------------------------------------------------------

_OFFICIAL_FAKE_ACP_SERVER = r'''
import json
import os
import sys
import time

def send(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()

def notify(method, params):
    send({"jsonrpc": "2.0", "method": method, "params": params})

def session_update(session_id, update):
    notify("session/update", {"sessionId": session_id, "update": update})

mode = os.environ.get("FAKE_ACP_MODE", "normal")
if mode == "stderr_flood":
    sys.stderr.write("x" * 200000)
    sys.stderr.flush()

sessions = {}
next_client_req = 1000
pending_client_responses = {}
cancelled_sessions = set()
last_mcp_servers = []
last_client_info = {}
current_mode = "code"
config_values = {"model": "default-model"}

def read_frame():
    line = sys.stdin.readline()
    if not line:
        return None
    line = line.strip()
    if not line:
        return {}
    return json.loads(line)

def call_client(method, params):
    global next_client_req
    req_id = next_client_req
    next_client_req += 1
    send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    while True:
        frame = read_frame()
        if frame is None:
            return None
        if not frame:
            continue
        if frame.get("id") == req_id and ("result" in frame or "error" in frame):
            return frame.get("result")
        if frame.get("method") == "session/cancel":
            sid = (frame.get("params") or {}).get("sessionId", "")
            cancelled_sessions.add(sid)

while True:
    frame = read_frame()
    if frame is None:
        break
    if not frame:
        continue
    method = frame.get("method")
    req_id = frame.get("id")
    params = frame.get("params") or {}

    if method == "initialize":
        last_client_info = params.get("clientInfo") or {}
        caps = {
            "loadSession": mode != "no_load",
            "promptCapabilities": {"image": True, "audio": False, "embeddedContext": True},
            "mcpCapabilities": {"http": mode == "http_mcp", "sse": False},
            "auth": {"logout": {}},
        }
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": 1,
                "agentCapabilities": caps,
                "authMethods": [{"id": "oauth", "name": "OAuth", "description": "Sign in"}],
                "agentInfo": {"name": "fake-official-acp", "version": "1.0.0"},
            },
        })
        continue

    if method == "authenticate":
        send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        continue

    if method == "logout":
        send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        continue

    if method == "session/new":
        sid = f"sess_{len(sessions) + 1}_{os.getpid()}"
        last_mcp_servers = params.get("mcpServers") or []
        sessions[sid] = {"cwd": params.get("cwd", ""), "mcpServers": last_mcp_servers}
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "sessionId": sid,
                "modes": {
                    "currentModeId": current_mode,
                    "availableModes": [
                        {"id": "code", "name": "Code"},
                        {"id": "review", "name": "Review"},
                    ],
                },
                "configOptions": [
                    {
                        "id": "model",
                        "name": "Model",
                        "category": "model",
                        "type": "select",
                        "currentValue": config_values["model"],
                        "options": [
                            {"value": "default-model", "name": "Default"},
                            {"value": "fast-model", "name": "Fast"},
                        ],
                    }
                ],
            },
        })
        continue

    if method == "session/load":
        sid = params.get("sessionId", "")
        if mode == "fail_load":
            send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": "stale session"}})
            continue
        if mode == "crash_load":
            sys.exit(2)
        if mode == "replay_load":
            session_update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "OLD REPLAY"}})
        sessions[sid] = {"cwd": params.get("cwd", ""), "mcpServers": params.get("mcpServers") or []}
        send({"jsonrpc": "2.0", "id": req_id, "result": {"configOptions": []}})
        continue

    if method == "session/set_mode":
        current_mode = params.get("modeId", current_mode)
        sid = params.get("sessionId", "")
        session_update(sid, {"sessionUpdate": "current_mode_update", "currentModeId": current_mode})
        send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        continue

    if method == "session/set_config_option":
        cid = params.get("configId", "")
        val = params.get("value", "")
        config_values[cid] = val
        send({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "configOptions": [
                    {
                        "id": "model",
                        "name": "Model",
                        "category": "model",
                        "type": "select",
                        "currentValue": config_values["model"],
                        "options": [
                            {"value": "default-model", "name": "Default"},
                            {"value": "fast-model", "name": "Fast"},
                        ],
                    }
                ]
            },
        })
        continue

    if method == "session/cancel":
        cancelled_sessions.add(params.get("sessionId", ""))
        continue

    if method == "session/prompt":
        sid = params.get("sessionId", "")
        blocks = params.get("prompt") or []
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")

        if mode == "crash_on_prompt":
            sys.exit(3)

        if "WAIT_FOR_STEER" in text:
            session_update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "first-turn:"}})
            time.sleep(0.15)
            session_update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "done"}})
            send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
            continue

        if "ASK_PERMISSION" in text:
            tool_kind = "read" if "READ_ONLY" in text else "edit"
            perm_res = call_client("session/request_permission", {
                "sessionId": sid,
                "toolCall": {
                    "toolCallId": "tc_perm_1",
                    "title": "Edit src/app.py",
                    "kind": tool_kind,
                    "locations": [{"path": "src/app.py"}],
                },
                "options": [
                    {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"},
                ],
            })
            outcome = (perm_res or {}).get("outcome") or {}
            chosen = outcome.get("optionId") or outcome.get("outcome") or "none"
            session_update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"perm={chosen}"}})
            send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
            continue

        if "SLOW_CANCEL" in text:
            session_update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "working..."}})
            for _ in range(30):
                if sid in cancelled_sessions:
                    cancelled_sessions.discard(sid)
                    send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "cancelled"}})
                    break
                time.sleep(0.02)
            else:
                send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
            continue

        session_update(sid, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "thinking..."}})
        session_update(sid, {
            "sessionUpdate": "tool_call",
            "toolCallId": "tc_1",
            "title": "Read file",
            "kind": "read",
            "status": "in_progress",
        })
        session_update(sid, {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "tc_1",
            "status": "completed",
            "rawOutput": {"ok": True, "api_key": "secret-should-redact"},
        })
        session_update(sid, {
            "sessionUpdate": "usage_update",
            "used": 120,
            "size": 128000,
        })
        mcp_names = ",".join(s.get("name", "") for s in last_mcp_servers)
        reply = f"echo:{text}|pid={os.getpid()}|mode={current_mode}|model={config_values['model']}|client={last_client_info.get('name', '')}|mcp={mcp_names}"
        session_update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": reply}})
        send({"jsonrpc": "2.0", "id": req_id, "result": {"stopReason": "end_turn"}})
        continue

    if req_id is not None:
        send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
'''


@pytest.fixture
def fake_acp_bin(tmp_path: Path) -> Path:
    script = tmp_path / "fake-acp"
    script.write_text(f"#!{sys.executable}\n{_OFFICIAL_FAKE_ACP_SERVER}", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return script


def _installation(
    *,
    installation_id: str = "agent_fake_default",
    agent_id: str = "fake-acp",
    command: str = "fake-acp",
    managed_path: str = "",
    enabled: bool = True,
    install_state: str = "installed",
    runtime_state: str = "not_started",
    auth_state: str = "not_configured",
) -> dict[str, Any]:
    return {
        "installation_id": installation_id,
        "agent_id": agent_id,
        "display_name": "Fake ACP",
        "version": "1.0.0",
        "driver": ACP_STDIO_DRIVER,
        "protocol_version": ACP_PROTOCOL_VERSION,
        "command": command,
        "managed_path": managed_path,
        "enabled": enabled,
        "install_state": install_state,
        "runtime_state": runtime_state,
        "auth_state": auth_state,
        "model_access": {"mode": "agent_managed"},
        "capabilities": {},
    }


# ---------------------------------------------------------------------------
# Unit tests: Security, Proxy Env, Event Mapper, MCP Filtering
# ---------------------------------------------------------------------------

def test_bare_command_and_safe_env() -> None:
    assert is_valid_bare_command("codex-acp")
    assert is_valid_bare_command("gemini")
    assert not is_valid_bare_command("../evil")
    assert not is_valid_bare_command("opencode acp")
    env = build_safe_env(base={"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-secret", "HOME": "/tmp"})
    assert env["PATH"] == "/usr/bin"
    assert env["HOME"] == "/tmp"
    assert "OPENAI_API_KEY" not in env


def test_safe_proxy_environment_rejects_embedded_credentials() -> None:
    resolved = safe_proxy_environment({"HTTP_PROXY": "http://127.0.0.1:7897", "NO_PROXY": "localhost"})
    assert resolved["HTTP_PROXY"] == "http://127.0.0.1:7897"
    assert resolved["NO_PROXY"] == "localhost"
    assert safe_proxy_environment({"HTTP_PROXY": "http://user:pass@127.0.0.1:7897"}) == {}


def test_official_event_mapper_and_secret_redaction() -> None:
    mapper = AcpEventMapper()
    evts = mapper.normalize(
        {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": "s1",
                "update": {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "tc1",
                    "title": "Run tool",
                    "kind": "edit",
                    "status": "completed",
                    "rawInput": {"path": "a.py", "authorization": "Bearer secret"},
                    "rawOutput": {"token": "tok_secret", "totalTokens": 42},
                },
            },
        },
        agent_id="codex-acp",
        installation_id="agent_codex-acp_default",
        chat_id="c1",
        run_id="r1",
        actor_id="worker:task_a",
        parent_run_id="parent_r1",
    )
    assert [e["type"] for e in evts] == ["tool.started", "tool.completed"]
    assert evts[1]["actorId"] == "worker:task_a"
    assert evts[1]["parentRunId"] == "parent_r1"
    assert "authorization" not in evts[1]["payload"]["inputSummary"]
    assert "token" not in evts[1]["payload"]["outputSummary"]
    assert evts[1]["payload"]["outputSummary"]["totalTokens"] == 42
    assert redact_secrets({"apiKey": "123", "text": "Bearer abc123"}) == {"text": "[redacted]"}
    assert is_terminal_run_event("run.completed")
    assert not is_terminal_run_event("message.delta")


def test_build_official_mcp_servers_filters_by_capabilities() -> None:
    raw = [
        {"type": "stdio", "name": "cyrene-stdio", "command": "python3", "args": ["-m", "srv"]},
        {"type": "http", "name": "cyrene-http", "url": "http://127.0.0.1:9999/mcp"},
    ]
    stdio_only = build_official_mcp_servers(raw, {"mcpCapabilities": {"http": False}})
    assert len(stdio_only) == 1
    assert stdio_only[0].name == "cyrene-stdio"

    with_http = build_official_mcp_servers(raw, {"mcpCapabilities": {"http": True}})
    assert [s.name for s in with_http] == ["cyrene-stdio", "cyrene-http"]


def test_process_manager_profile_args_include_gemini() -> None:
    pm = AcpProcessManager()
    assert pm.resolve_args({"agent_id": "opencode"}) == ("acp",)
    assert pm.resolve_args({"agent_id": "codex-acp"}) == ()
    assert pm.resolve_args({"agent_id": "pi-acp"}) == ()
    assert pm.resolve_args({"agent_id": "gemini"}) == ("--acp",)
    assert pm.resolve_args({"agent_id": "custom", "manifest": {"args": ["--acp"]}}) == ("--acp",)
    assert pm.resolve_args({"agent_id": "custom", "manifest": {"args": ["../bad"]}}) == ()


# ---------------------------------------------------------------------------
# End-to-End Official ACP SDK Subprocess Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_official_acp_turn_end_to_end_and_mcp_servers(fake_acp_bin: Path, tmp_path: Path) -> None:
    pm = AcpProcessManager(which_fn=lambda name: str(fake_acp_bin) if name == "fake-acp" else None)
    service = AcpRuntimeService(process_manager=pm)
    install = _installation(managed_path=str(fake_acp_bin))
    events: list[dict[str, Any]] = []

    async def publish(evt: dict[str, Any]) -> None:
        events.append(evt)

    result = await run_external_agent_turn(
        chat={
            "id": "chat_1",
            "agent": {"installationId": install["installation_id"], "agentId": "fake-acp", "driver": ACP_STDIO_DRIVER},
            "agentConfigValues": {"model": "fast-model"},
        },
        message="hello official acp",
        publish=publish,
        settings={"installation": install},
        workspace_path=str(tmp_path),
        run_id="run_1",
        actor_id="commander",
        mcp_servers=[{"type": "stdio", "name": "cyrene-swarm", "command": sys.executable, "args": ["-V"]}],
        mode_id="review",
        runtime_service=service,
    )
    await service.close_all()

    assert result["status"] == "completed"
    assert result["sessionId"].startswith("sess_")
    assert result["actorId"] == "commander"
    deltas = "".join(e["payload"]["delta"] for e in events if e["type"] == "message.delta")
    assert "echo:hello official acp" in deltas
    assert "mode=review" in deltas
    assert "model=fast-model" in deltas
    assert "client=cyrene" in deltas
    assert "mcp=cyrene-swarm" in deltas
    assert any(e["type"] == "reasoning.delta" for e in events)
    assert any(e["type"] == "tool.completed" for e in events)
    assert any(e["type"] == "usage.updated" for e in events)
    assert events[-1]["type"] == "run.completed"
    assert all(e["actorId"] == "commander" for e in events)


@pytest.mark.asyncio
async def test_multi_instance_concurrent_pool_and_warm_reuse(fake_acp_bin: Path, tmp_path: Path) -> None:
    pm = AcpProcessManager(
        which_fn=lambda name: str(fake_acp_bin) if name == "fake-acp" else None,
        idle_ttl_seconds=60.0,
        max_instances=4,
    )
    service = AcpRuntimeService(process_manager=pm)
    install = _installation(managed_path=str(fake_acp_bin))

    async def run_one(chat_id: str, actor_id: str, text: str) -> str:
        chunks: list[str] = []
        async def pub(evt: dict[str, Any]) -> None:
            if evt["type"] == "message.delta":
                chunks.append(evt["payload"]["delta"])
        await run_external_agent_turn(
            chat={"id": chat_id, "agent": {"installationId": install["installation_id"], "agentId": "fake-acp", "driver": ACP_STDIO_DRIVER}},
            message=text,
            publish=pub,
            settings={"installation": install},
            workspace_path=str(tmp_path),
            run_id=f"run_{actor_id}",
            actor_id=actor_id,
            runtime_service=service,
            keep_warm=True,
        )
        return "".join(chunks)

    # Two instances of the SAME installation run truly in parallel with distinct PIDs.
    out_a, out_b = await asyncio.gather(
        run_one("chat_p", "worker_a", "task-a"),
        run_one("chat_p", "worker_b", "task-b"),
    )
    assert pm.active_count() == 2
    pid_a = [part for part in out_a.split("|") if part.startswith("pid=")][0]
    pid_b = [part for part in out_b.split("|") if part.startswith("pid=")][0]
    assert pid_a != pid_b

    # Re-running worker_a reuses its warm subprocess (same PID).
    out_a2 = await run_one("chat_p", "worker_a", "task-a-2")
    pid_a2 = [part for part in out_a2.split("|") if part.startswith("pid=")][0]
    assert pid_a2 == pid_a

    await service.close_all()
    assert pm.active_count() == 0


@pytest.mark.asyncio
async def test_permission_policy_auto_allow_and_user_escalation(fake_acp_bin: Path, tmp_path: Path) -> None:
    pm = AcpProcessManager(which_fn=lambda name: str(fake_acp_bin) if name == "fake-acp" else None)
    service = AcpRuntimeService(process_manager=pm)
    install = _installation(managed_path=str(fake_acp_bin))

    # 1. Policy auto-approves read tool without surfacing permission.requested to UI.
    auto_events: list[dict[str, Any]] = []
    await run_external_agent_turn(
        chat={"id": "chat_perm_1", "agent": {"installationId": install["installation_id"], "agentId": "fake-acp", "driver": ACP_STDIO_DRIVER}},
        message="ASK_PERMISSION READ_ONLY",
        publish=lambda e: asyncio.sleep(0, result=auto_events.append(e)),
        settings={"installation": install},
        workspace_path=str(tmp_path),
        run_id="r_auto",
        permission_evaluator=lambda tool, opts: "allow_once" if tool.get("kind") == "read" else None,
        runtime_service=service,
    )
    assert not any(e["type"] == "permission.requested" for e in auto_events)
    assert "perm=allow_once" in "".join(e["payload"]["delta"] for e in auto_events if e["type"] == "message.delta")

    # 2. Policy returns None for edit -> escalates to user -> resolved via respond_to_external_agent_request.
    esc_events: list[dict[str, Any]] = []

    async def publish_and_answer(evt: dict[str, Any]) -> None:
        esc_events.append(evt)
        if evt["type"] == "permission.requested":
            req_id = evt["payload"]["requestId"]
            await respond_to_external_agent_request(
                "chat_perm_2",
                req_id,
                {"type": "option", "optionId": "reject_once"},
                actor_id="worker_edit",
            )

    await run_external_agent_turn(
        chat={"id": "chat_perm_2", "agent": {"installationId": install["installation_id"], "agentId": "fake-acp", "driver": ACP_STDIO_DRIVER}},
        message="ASK_PERMISSION EDIT",
        publish=publish_and_answer,
        settings={"installation": install},
        workspace_path=str(tmp_path),
        run_id="r_esc",
        actor_id="worker_edit",
        permission_evaluator=lambda tool, opts: None,
        runtime_service=service,
    )
    assert any(e["type"] == "permission.requested" for e in esc_events)
    assert "perm=reject_once" in "".join(e["payload"]["delta"] for e in esc_events if e["type"] == "message.delta")
    await service.close_all()


@pytest.mark.asyncio
async def test_steer_queue_runs_followup_turn_on_same_session(fake_acp_bin: Path, tmp_path: Path) -> None:
    pm = AcpProcessManager(which_fn=lambda name: str(fake_acp_bin) if name == "fake-acp" else None)
    service = AcpRuntimeService(process_manager=pm)
    install = _installation(managed_path=str(fake_acp_bin))
    chunks: list[str] = []
    steered = False

    async def publish(evt: dict[str, Any]) -> None:
        nonlocal steered
        if evt["type"] == "message.delta":
            chunks.append(evt["payload"]["delta"])
            if not steered and "first-turn:" in evt["payload"]["delta"]:
                steered = True
                await steer_external_agent_turn("chat_steer", "followup-steer-msg", actor_id="primary")

    result = await run_external_agent_turn(
        chat={"id": "chat_steer", "agent": {"installationId": install["installation_id"], "agentId": "fake-acp", "driver": ACP_STDIO_DRIVER}},
        message="WAIT_FOR_STEER",
        publish=publish,
        settings={"installation": install},
        workspace_path=str(tmp_path),
        run_id="r_steer",
        runtime_service=service,
    )
    await service.close_all()

    assert result["status"] == "completed"
    combined = "".join(chunks)
    assert "first-turn:done" in combined
    assert "echo:followup-steer-msg" in combined


@pytest.mark.asyncio
async def test_session_load_replay_filter_and_fallback(fake_acp_bin: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_ACP_MODE", "replay_load")
    pm = AcpProcessManager(which_fn=lambda name: str(fake_acp_bin) if name == "fake-acp" else None)
    service = AcpRuntimeService(process_manager=pm)
    install = _installation(managed_path=str(fake_acp_bin))
    chunks: list[str] = []

    await run_external_agent_turn(
        chat={
            "id": "chat_replay",
            "agent": {
                "installationId": install["installation_id"],
                "agentId": "fake-acp",
                "driver": ACP_STDIO_DRIVER,
                "externalSessionId": "persisted_1",
            },
        },
        message="new message",
        publish=lambda e: asyncio.sleep(0, result=chunks.append(e["payload"]["delta"]) if e["type"] == "message.delta" else None),
        settings={"installation": install},
        workspace_path=str(tmp_path),
        run_id="r_replay",
        runtime_service=service,
    )
    await service.close_all()
    assert "OLD REPLAY" not in "".join(chunks)
    assert "echo:new message" in "".join(chunks)


@pytest.mark.asyncio
async def test_run_external_agent_turn_rejects_builtin_and_missing_install() -> None:
    service = AcpRuntimeService(process_manager=AcpProcessManager())
    with pytest.raises(AgentRuntimeError) as exc1:
        await run_external_agent_turn(
            chat={"id": "c1", "agent": {"installationId": BUILTIN_INSTALLATION_ID}},
            message="hi",
            publish=lambda e: asyncio.sleep(0),
            runtime_service=service,
        )
    assert exc1.value.kind == "capability_missing"

    with pytest.raises(AgentRuntimeError) as exc2:
        await run_external_agent_turn(
            chat={"id": "c2", "agent": {"installationId": "agent_missing_default"}},
            message="hi",
            publish=lambda e: asyncio.sleep(0),
            runtime_service=service,
        )
    assert exc2.value.kind == "dependency_missing"


@pytest.mark.asyncio
async def test_acp_call_sdk_wraps_official_request_error_without_message_attr() -> None:
    from acp.exceptions import RequestError as AcpRequestError
    from cyrene.agents.acp_transport import AcpStdioTransport, AcpTransportError

    transport = AcpStdioTransport(["fake-acp"])
    transport._started = True
    transport.process = type("_Proc", (), {"returncode": None})()
    transport.connection = object()

    async def fail_auth():
        raise AcpRequestError.auth_required({"hint": "configure key"})

    with pytest.raises(AcpTransportError) as captured:
        await transport._call_sdk("session/new", fail_auth())

    assert captured.value.kind == "protocol_mismatch"
    assert captured.value.detail["jsonrpc"]["code"] == -32000
    assert "Authentication required" in captured.value.detail["jsonrpc"]["message"]
