"""End-to-end tests for heterogeneous Boost orchestration, Swarm MCP bridge, and zero-switch @ routing."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cyrene.agents.swarm_mcp import SwarmMcpBridge
from cyrene.plugins.builtin.cyrene_boost.service import BoostGroupService


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# Swarm Repo\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    return repo


class _FakeSMHost:
    def __init__(self, owner_chat: dict[str, Any]) -> None:
        self._chats: dict[str, dict[str, Any]] = {owner_chat["id"]: owner_chat}

    def chat(self, sid: str) -> dict[str, Any] | None:
        return self._chats.get(sid)

    def checkpoint(self, sid: str) -> dict[str, Any]:
        return {}

    def version(self, chat: dict[str, Any]) -> str:
        return "v1"

    def port(self):
        return SimpleNamespace(
            run_manager=SimpleNamespace(get=lambda _sid: None),
            dispatch_agent_message=self._dispatch_owner,
            answer=self._answer,
        )

    async def _dispatch_owner(self, *args, **kwargs):
        self.owner_wakeups.append((args, kwargs))

    async def _answer(self, *args, **kwargs):
        return {"ok": True}

    owner_wakeups: list[Any] = []


class _FakeSM:
    def __init__(self, owner_chat: dict[str, Any]) -> None:
        self.host = _FakeSMHost(owner_chat)
        self.host.owner_wakeups = []
        self.commands: list[tuple[str, str, dict[str, Any]]] = []
        self._counter = 0

    def add_task_event_observer(self, _obs) -> None:
        return None

    async def command(self, owner: str, operation: str, args: dict[str, Any], effect: str, workspace: str):
        self.commands.append((operation, workspace, dict(args)))
        if operation == "session_create":
            self._counter += 1
            sid = f"managed_task_{self._counter}"
            self.host._chats[sid] = {
                "id": sid,
                "kind": "assistant-task",
                "workspaceOverride": workspace,
                "executorId": args.get("executor_id", "cyrene"),
                "agent": args.get("agent_binding") or {},
            }
            return {"session_id": sid, "status": "running"}
        return {"status": "ok"}


def _installed_agents() -> list[dict[str, Any]]:
    return [
        {"installation_id": "agent_codex-acp_default", "agent_id": "codex-acp", "display_name": "Codex ACP", "enabled": True, "install_state": "installed", "driver": "acp_stdio"},
        {"installation_id": "agent_gemini_default", "agent_id": "gemini", "display_name": "Gemini CLI", "enabled": True, "install_state": "installed", "driver": "acp_stdio"},
        {"installation_id": "agent_opencode_default", "agent_id": "opencode", "display_name": "OpenCode", "enabled": True, "install_state": "installed", "driver": "acp_stdio"},
    ]


@pytest.mark.asyncio
async def test_boost_heterogeneous_dispatch_review_gate_merge_and_reassign(tmp_path: Path, monkeypatch) -> None:
    repo = _init_repo(tmp_path)
    monkeypatch.setattr("cyrene.agents.executor_pool._load_installed_external_agents", _installed_agents)

    owner_chat = {
        "id": "chat_owner",
        "kind": "chat",
        "projectId": "proj_1",
        "workspaceOverride": str(repo),
        "permissionMode": "auto",
        "boostActive": True,
        "boostAllowExternalAgents": False,
    }
    sm = _FakeSM(owner_chat)
    svc = BoostGroupService(tmp_path / "boost_db", lambda: sm)
    await svc.start()

    try:
        # 1. External agent rejected when allow_external_agents is False
        with pytest.raises(ValueError, match="External agent"):
            await svc.dispatch(
                "chat_owner",
                {
                    "title": "Blocked External",
                    "tasks": [{"key": "t1", "name": "Design", "goal": "Design", "executor_id": "gemini"}],
                },
                effect="eff_blocked",
                workspace=str(repo),
            )

        # 2. Enable external agents -> dispatch coding (codex) + review (opencode) + standalone coding (cyrene)
        owner_chat["boostAllowExternalAgents"] = True
        res = await svc.dispatch(
            "chat_owner",
            {
                "title": "TokenStore Swarm",
                "tasks": [
                    {"key": "impl", "name": "Implement TokenStore", "role": "api", "goal": "Write token_store.py", "executor_id": "codex"},
                    {"key": "review", "name": "Review TokenStore", "role": "verify", "goal": "Review diff", "executor_id": "opencode", "depends_on": ["impl"], "inspect_worktree_of": "impl"},
                    {"key": "docs", "name": "Update Docs", "role": "general", "goal": "Write DOCS.md", "executor_id": "cyrene"},
                ],
            },
            effect="eff_1",
            workspace=str(repo),
        )
        group_id = res["group_id"]
        snap = svc.store.get_group_snapshot(group_id)
        by_key = {t["task_key"]: t for t in snap["tasks"]}

        assert by_key["impl"]["executor_id"] == "codex-acp"
        assert by_key["review"]["executor_id"] == "opencode"
        assert by_key["docs"]["executor_id"] == "cyrene"
        assert by_key["impl"]["worktree_path"] != ""
        assert by_key["docs"]["worktree_path"] != ""
        assert by_key["impl"]["worktree_path"] != by_key["docs"]["worktree_path"]

        # Simulate worker file edits inside their isolated worktrees
        (Path(by_key["impl"]["worktree_path"]) / "token_store.py").write_text("TOKEN_OK = True\n", encoding="utf-8")
        (Path(by_key["docs"]["worktree_path"]) / "DOCS.md").write_text("# TokenStore\n", encoding="utf-8")

        # 3. Standalone task 'docs' (no downstream review) auto-merges on completion!
        await svc.handle_task_event(
            "chat_owner",
            by_key["docs"]["session_id"],
            {"status": "completed", "run_id": "r_docs", "node_id": "n_docs", "final_reply": "Docs ready"},
            {},
        )
        docs_after = svc.store.get_task(group_id, "docs")
        assert docs_after["merge_status"] == "merged"
        assert (repo / "DOCS.md").read_text(encoding="utf-8") == "# TokenStore\n"

        # 4. Coding task 'impl' (has downstream 'review') stays pending_review and unlocks 'review' on its worktree!
        await svc.handle_task_event(
            "chat_owner",
            by_key["impl"]["session_id"],
            {"status": "completed", "run_id": "r_impl", "node_id": "n_impl", "final_reply": "TokenStore done"},
            {},
        )
        impl_after = svc.store.get_task(group_id, "impl")
        review_after = svc.store.get_task(group_id, "review")
        assert impl_after["merge_status"] == "pending_review"
        assert not (repo / "token_store.py").exists()  # NOT merged yet!
        assert review_after["status"] == "running"
        # Review task session was created pointing at impl's worktree!
        review_cmd = [c for c in sm.commands if c[0] == "session_create" and c[2].get("boost_task_key") == "review"][0]
        assert review_cmd[1] == by_key["impl"]["worktree_path"]
        assert review_cmd[2]["permission_policy"] == "auto_read_only"

        # 5. Reassign review task to Gemini CLI (keeps worktree/task, switches executor)
        reassign_res = await svc.control(
            "chat_owner",
            {"group_id": group_id, "action": "reassign", "task_key": "review", "executor_id": "gemini"},
            effect="eff_reassign",
            workspace=str(repo),
        )
        assert reassign_res["executor_id"] == "gemini"
        review_reassigned = svc.store.get_task(group_id, "review")
        assert review_reassigned["executor_id"] == "gemini"
        assert review_reassigned["executor_name"] == "Gemini CLI"

        # 6. Commander approves & triggers explicit merge on 'impl'
        merge_res = await svc.control(
            "chat_owner",
            {"group_id": group_id, "action": "merge", "task_key": "impl"},
            effect="eff_merge",
            workspace=str(repo),
        )
        assert merge_res["merge"]["status"] == "merged"
        assert (repo / "token_store.py").read_text(encoding="utf-8") == "TOKEN_OK = True\n"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_swarm_mcp_bridge_role_scoping_and_stdio_server(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("cyrene.agents.executor_pool._load_installed_external_agents", _installed_agents)

    calls: list[tuple[str, Any]] = []

    class FakeBoost:
        async def dispatch(self, owner, args, **kwargs):
            calls.append(("dispatch", owner, args))
            return {"group_id": "boost_mcp_1", "status": "running"}

        async def ask(self, session_id, target, question, **kwargs):
            calls.append(("ask", session_id, target, question))
            return {"ok": True}

    bridge = SwarmMcpBridge(boost_service_provider=lambda: FakeBoost())
    cmd_scope = bridge.issue_scope(role="commander", owner_session_id="chat_cmd", workspace_path=str(tmp_path))
    wrk_scope = bridge.issue_scope(role="worker", owner_session_id="chat_cmd", session_id="task_1", workspace_path=str(tmp_path))

    try:
        # Commander can list executors and dispatch
        exec_res = await bridge.call_tool(cmd_scope.token, "swarm_list_executors", {})
        assert [e["executorId"] for e in exec_res["executors"]] == ["cyrene", "codex-acp", "gemini", "opencode"]

        disp_res = await bridge.call_tool(cmd_scope.token, "swarm_dispatch", {"title": "T", "tasks": []})
        assert disp_res["group_id"] == "boost_mcp_1"

        # Worker can ask, but CANNOT dispatch
        ask_res = await bridge.call_tool(wrk_scope.token, "swarm_ask", {"target": "commander", "question": "Schema?"})
        assert ask_res["ok"] is True
        with pytest.raises(PermissionError):
            await bridge.call_tool(wrk_scope.token, "swarm_dispatch", {"title": "Rogue", "tasks": []})

        # Verify real stdio MCP server handshake + tool call over loopback HTTP bridge!
        spec = await bridge.build_mcp_server_spec(cmd_scope)
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        env = {e["name"]: e["value"] for e in spec["env"]}
        params = StdioServerParameters(command=spec["command"], args=spec["args"], env=env)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools_resp = await session.list_tools()
                names = {t.name for t in tools_resp.tools}
                assert {"swarm_list_executors", "swarm_dispatch", "swarm_control", "swarm_deliver"} <= names
                call_resp = await session.call_tool("swarm_list_executors", {})
                parsed = json.loads(call_resp.content[0].text)
                assert len(parsed["executors"]) == 4

        # Revoked token rejected
        bridge.revoke_scope(cmd_scope.token)
        with pytest.raises(PermissionError):
            await bridge.call_tool(cmd_scope.token, "swarm_list_executors", {})
    finally:
        await bridge.close()


def test_zero_switch_at_mention_routing(monkeypatch) -> None:
    monkeypatch.setattr("cyrene.agents.executor_pool._load_installed_external_agents", _installed_agents)
    from cyrene.workbench.http.workbench.chat_routes.run_send_routes import _SendOperation

    def make_op(msg: str, *, is_external: bool = False):
        op = object.__new__(_SendOperation)
        op.origin = SimpleNamespace(agent_originated=False)
        op.turn = SimpleNamespace(input=SimpleNamespace(command="", public_message=msg))
        op.options = SimpleNamespace(
            boost=False,
            boost_explicit=False,
            boost_allow_external_agents=False,
            boost_allow_external_explicit=False,
        )
        op.chat = {"boostActive": False, "boostAllowExternalAgents": False}
        op.is_external_agent = is_external
        return op

    # 1. Zero-switch multi-agent orchestration led by external @codex
    op1 = make_op("@codex 你来指挥 @gemini 做方案设计、@Cyrene 实现 TokenStore 并补齐测试，最后让 @opencode 审查一遍。")
    op1._resolve_mention_routing()
    assert op1._mention_orchestration is True
    assert op1._effective_boost() is True
    assert op1._effective_allow_external_agents() is True
    assert op1._mention_agent_override["agentId"] == "codex-acp"
    assert op1._mention_targets == ["codex-acp", "gemini", "cyrene", "opencode"]

    # 2. Zero-switch single external @gemini direct call (Boost remains OFF)
    op2 = make_op("@gemini 帮我分析一下这个报错")
    op2._resolve_mention_routing()
    assert op2._mention_orchestration is False
    assert op2._effective_boost() is False
    assert op2._mention_agent_override["agentId"] == "gemini"

    # 3. Normal chat without @ mentions stays completely untouched
    op3 = make_op("帮我重构一下登录逻辑")
    op3._resolve_mention_routing()
    assert op3._mention_orchestration is False
    assert op3._effective_boost() is False
    assert op3._mention_agent_override is None


def test_external_agent_collaboration_default_settings(monkeypatch):
    from cyrene.platform import settings_store
    from cyrene.plugins.builtin.cyrene_boost.service import (
        configured_allow_external_agents_default,
        configured_worktree_isolation_enabled,
    )
    from cyrene.workbench.chat.chat_application import new_chat

    overrides: dict[str, object] = {}

    def fake_get(key, default=None):
        return overrides.get(key, default)

    monkeypatch.setattr(settings_store, "get", fake_get)

    # Defaults: allow_external=False, worktree_isolation=True
    assert configured_allow_external_agents_default() is False
    assert configured_worktree_isolation_enabled() is True
    chat_default = new_chat("proj_1", "Default", soul_active=False, workspace_active=False)
    assert chat_default["boostAllowExternalAgents"] is False

    # Toggled: allow_external=True, worktree_isolation=False
    overrides["boost_allow_external_agents_default"] = True
    overrides["boost_worktree_isolation_enabled"] = False
    assert configured_allow_external_agents_default() is True
    assert configured_worktree_isolation_enabled() is False
    chat_enabled = new_chat("proj_1", "Enabled", soul_active=False, workspace_active=False)
    assert chat_enabled["boostAllowExternalAgents"] is True
