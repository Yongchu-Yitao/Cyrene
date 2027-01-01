"""Tests for the Agent package, kept outside the shipped source tree."""

from __future__ import annotations

import asyncio
import json
import shutil
import threading
from pathlib import Path

import pytest

from cyrene.core import AgentSession
from cyrene.core.plugin import (
    Plugin,
    PluginActivationState,
    PluginContext,
    PluginInputValidationError,
    PluginPack,
    PluginRegistry,
    PluginRuntime,
    without_plugin_session_state,
)
from cyrene.workbench.core_adapter import WorkbenchSessionBridge
from cyrene.platform import inbox


CANONICAL_PLUGIN_DIRECTORY = (
    Path(__file__).parents[1] / "src" / "cyrene" / "plugins" / "builtin"
)


def run(coroutine):
    return asyncio.run(coroutine)


def copy_subagent_pack(plugin_directory: Path) -> None:
    plugin_directory.mkdir(parents=True)
    shutil.copytree(
        CANONICAL_PLUGIN_DIRECTORY / "cyrene_subagent",
        plugin_directory / "cyrene_subagent",
    )


def model_registry(handler) -> PluginRegistry:
    registry = PluginRegistry(activation=PluginActivationState())
    registry.register_pack(
        PluginPack(
            "model",
            "test model",
            (
                Plugin(
                    "MiniMax",
                    "fake model",
                    {"type": "object"},
                    handler,
                    kind="model",
                ),
            ),
        ),
        source="test",
    )
    return registry


def tool_call(call_id: str, arguments: dict) -> dict:
    return {
        "content": "",
        "reasoning": "",
        "tool_calls": [
            {
                "id": call_id,
                "name": "toolbox",
                "arguments": arguments,
            }
        ],
        "model": "fake",
    }


def answer(content: str) -> dict:
    return {
        "content": content,
        "reasoning": "",
        "tool_calls": [],
        "model": "fake",
    }


def allow() -> dict:
    return {
        "content": "",
        "reasoning": "",
        "tool_calls": [
            {
                "id": "allow",
                "name": "decide",
                "arguments": {"approve": True, "rationale": "allowed in test"},
            }
        ],
        "model": "fake",
    }


class StubSubagentManager:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def spawn(
        self,
        requester_id: str,
        agent_id: str,
        task: str,
        *,
        effect_key: str = "",
        **options,
    ) -> dict:
        self.calls.append(("spawn", requester_id, agent_id, task, effect_key, options))
        return {"agent_id": agent_id, "task": task, "status": "running"}

    async def send(
        self,
        sender: str,
        target: str,
        content: str,
        *,
        effect_key: str = "",
    ) -> dict:
        self.calls.append(("send", sender, target, content, effect_key))
        return {"from": sender, "to": target, "message_id": "msg_001"}

    async def broadcast(
        self,
        sender: str,
        content: str,
        *,
        effect_key: str = "",
    ) -> dict:
        self.calls.append(("broadcast", sender, content, effect_key))
        return {"from": sender, "delivered": ["one", "two"], "errors": {}}

    def query(self, round_id: str = "") -> dict:
        self.calls.append(("query", round_id))
        return {"round_id": round_id, "subagents": []}


def test_subagent_pack_follows_toolbox_list_describe_invoke(tmp_path, monkeypatch):
    async def scenario() -> None:
        from cyrene.platform import settings_store

        configured = {"spawn_policy": "conservative"}
        monkeypatch.setattr(
            settings_store,
            "get",
            lambda key, default=None: configured.get(key, default),
        )
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        registry = PluginRegistry(activation=PluginActivationState())
        assert registry.load_directory(plugin_directory) == ()
        runtime = PluginRuntime(registry)
        manager = StubSubagentManager()
        context = PluginContext(
            workspace=tmp_path,
            data={"agent_id": "main", "language": "en"},
            services={"subagents": manager},
        )

        listing = await runtime.call("toolbox", {"operation": "list"}, context)
        assert "cyrene_subagent" in listing.value["packs"]

        described = await runtime.call(
            "toolbox",
            {"operation": "describe", "name": "cyrene_subagent"},
            context,
        )
        assert {tool["name"] for tool in described.value["plugins"]} == {
            "spawn_subagent",
            "send_agent_message",
            "broadcast_agent_message",
            "query_round",
        }

        descriptions = {
            item["name"]: item for item in described.value["plugins"]
        }
        spawn_schema = descriptions["spawn_subagent"]["input_schema"]
        assert spawn_schema["required"] == ["agent_id", "task"]
        assert spawn_schema["additionalProperties"] is False
        assert spawn_schema["properties"]["mode"]["enum"] == [
            "execution", "discussion"
        ]
        assert spawn_schema["properties"]["role"]["enum"] == [
            "moderator", "participant"
        ]
        assert spawn_schema["properties"]["success_criteria"]["maxItems"] == 20
        assert spawn_schema["properties"]["max_messages"]["maximum"] == 50

        spawned = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "spawn_subagent",
                "arguments": {"agent_id": "worker", "task": "inspect this"},
            },
            context,
        )
        sent = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "send_agent_message",
                "arguments": {"to": "worker", "content": "hello"},
            },
            context,
        )
        broadcast = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "broadcast_agent_message",
                "arguments": {"content": "heads up"},
            },
            context,
        )

        assert spawned.value["result"].startswith("Sub-agent 'worker' started.")
        assert sent.value["result"] == "Message sent to worker."
        assert broadcast.value["result"] == "Broadcast sent to 2/2 peers."
        assert manager.calls[0][:4] == (
            "spawn",
            "main",
            "worker",
            "inspect this",
        )
        assert manager.calls[0][4]

        configured["spawn_policy"] = "off"
        blocked = await runtime.call(
            "toolbox",
            {
                "operation": "invoke",
                "name": "spawn_subagent",
                "arguments": {
                    "agent_id": "blocked-worker",
                    "task": "must not start",
                },
            },
            context,
        )
        assert "disabled by the current spawn policy" in blocked.value["result"]
        assert not any(
            call[0] == "spawn" and call[2] == "blocked-worker"
            for call in manager.calls
        )

    run(scenario())


def test_subagent_pack_mounts_dynamic_spawn_policy_for_main_only(
    tmp_path,
    monkeypatch,
):
    async def scenario() -> None:
        from cyrene.platform import settings_store

        configured = {"spawn_policy": "aggressive"}
        monkeypatch.setattr(
            settings_store,
            "get",
            lambda key, default=None: configured.get(key, default),
        )
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        registry = model_registry(lambda _arguments, _context: answer("unused"))
        assert registry.load_directory(plugin_directory) == ()

        main = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="spawn-policy-main",
            registry=registry,
            load_plugins=False,
        )
        child = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="spawn-policy-child",
            registry=registry,
            agent_id="worker",
            parent_agent_id="main",
            load_plugins=False,
        )
        try:
            aggressive = await main.build_model_context()
            assert "## Subagent Spawn Policy" in aggressive
            assert "Current policy: aggressive." in aggressive
            assert "spawn_subagent" in aggressive

            configured["spawn_policy"] = "off"
            disabled = await main.build_model_context()
            assert "Current policy: off." in disabled
            assert "Do not invoke `spawn_subagent`." in disabled

            assert await child.build_model_context() == ""
        finally:
            child.close()
            main.close()

    run(scenario())


def test_disabled_subagent_pack_does_not_attach_session_driver(tmp_path):
    plugin_directory = tmp_path / "plugin_impl"
    copy_subagent_pack(plugin_directory)
    registry = model_registry(lambda _arguments, _context: answer("unused"))
    assert registry.load_directory(plugin_directory) == ()
    registry.configure_activation(
        plugins={},
        packs={"cyrene_subagent": False},
    )

    session = AgentSession(
        tmp_path / "data",
        tmp_path / "workspace",
        plugin_directory,
        tree_id="subagent-disabled",
        registry=registry,
        load_plugins=False,
    )
    try:
        assert session.session_driver is None
        assert "subagents" not in session.plugin_services
        assert "session_driver" not in session.plugin_services
        assert run(session.build_session_context()) == ""
    finally:
        session.close()


def test_quit_is_direct_and_subagent_scoped(tmp_path):
    plugin_directory = tmp_path / "plugin_impl"
    copy_subagent_pack(plugin_directory)
    registry = model_registry(lambda _arguments, _context: answer("unused"))
    assert registry.load_directory(plugin_directory) == ()

    assert "quit" not in {
        item["function"]["name"]
        for item in registry.direct_tool_definitions(agent_id="main")
    }
    child_tools = {
        item["function"]["name"]: item
        for item in registry.direct_tool_definitions(agent_id="worker")
    }
    assert "quit" in child_tools
    quit_schema = child_tools["quit"]["function"]["parameters"]
    assert quit_schema["required"] == ["completion_status"]
    assert quit_schema["properties"]["completion_status"]["enum"] == [
        "completed", "partial", "blocked"
    ]


def test_plugin_native_modes_budgets_completion_and_inbox(tmp_path, monkeypatch):
    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)

        async def model(_arguments, context):
            if context.data.get("model_call_kind") == "permission":
                return allow()
            return answer("idle result")

        session = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="mode-chat",
            registry=model_registry(model),
            plugin_context_data={"session_id": "mode-chat"},
        )
        manager = session.plugin_services["subagents"]
        try:
            session.submit("seed", run_id="mode-round")
            await session.drain()
            await manager.spawn(
                "main",
                "moderator",
                "lead",
                mode="discussion",
                role="moderator",
                discussion_id="design",
                success_criteria=["publish synthesis"],
            )
            with pytest.raises(PluginInputValidationError, match="moderator"):
                await manager.spawn("main", "moderator", "duplicate")
            await manager.spawn(
                "main",
                "participant",
                "review",
                role="participant",
                discussion_id="design",
            )
            await manager.spawn("main", "executor", "build", mode="execution")

            first = await manager.send(
                "moderator",
                "participant",
                "Concrete finding",
                effect_key="discussion-message-1",
            )
            retried = await manager.send(
                "moderator",
                "participant",
                "Concrete finding",
                effect_key="discussion-message-1",
            )
            assert first["message_id"] == retried["message_id"]
            snapshot = manager.query("mode-round")
            discussion = snapshot["discussions"][0]
            assert discussion["messages_total"] == 1
            assert discussion["rounds"] == 1
            assert len(discussion["transcript"]) == 1
            assert inbox.get_unread_count(
                "participant", session_id="mode-chat"
            ) == 1

            try:
                await manager.send("executor", "participant", "not allowed")
            except ValueError as exc:
                assert "requires discussion mode" in str(exc)
            else:
                raise AssertionError("execution worker communication was allowed")

            missing = manager.request_finish(
                "moderator", "completed", []
            )
            assert missing["accepted"] is False
            assert missing["missing_criteria"] == ["publish synthesis"]
            completed = manager.request_finish(
                "moderator",
                "completed",
                [{
                    "criterion": "publish synthesis",
                    "evidence": "draft is in the final response",
                }],
            )
            assert completed["accepted"] is True

            records = {
                item["agent_id"]: item for item in manager.query()["subagents"]
            }
            assert records["moderator"]["mode"] == "discussion"
            assert records["participant"]["role"] == "participant"
            assert records["executor"]["mode"] == "execution"
            root = session.store.get_node(session.tree.id, session.tree.root_id)
            persisted = root.value["_plugin_session_state"]["cyrene_subagent"]
            assert persisted["discussions"]["design"]["messages_total"] == 1
        finally:
            session.close()

    run(scenario())


def test_agent_session_subagent_tree_inbox_and_workbench_output(tmp_path, monkeypatch):
    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        permission_requests: list[dict] = []
        callers: list[tuple[str, str]] = []

        async def model(arguments, context):
            if context.data.get("model_call_kind") == "permission":
                permission_requests.append(
                    json.loads(arguments["messages"][-1]["content"])
                )
                return allow()

            agent_id = str(context.data.get("agent_id") or "main")
            callers.append(
                (agent_id, str(context.data.get("caller") or "main_agent"))
            )
            last = arguments["messages"][-1]
            if last["role"] == "user":
                content = str(last["content"])
                if agent_id == "main" and content.split("\n\n", 1)[0] == "delegate":
                    return tool_call("main-list", {"operation": "list"})
                if (
                    agent_id == "researcher"
                    and content.split("\n\n", 1)[0] == "research this"
                ):
                    return tool_call("child-list", {"operation": "list"})
                if agent_id == "main" and "(message)" in content:
                    return answer("progress received")
                if agent_id == "main" and "(result)" in content:
                    return answer("integrated child result")
                raise AssertionError((agent_id, content))

            payload = json.loads(last["content"])
            value = payload["value"]
            operation = value["operation"]
            if operation == "list":
                target = "spawn_subagent" if agent_id == "main" else "send_agent_message"
                return tool_call(
                    f"{agent_id}-describe",
                    {"operation": "describe", "name": target},
                )
            if operation == "describe" and agent_id == "main":
                return tool_call(
                    "main-spawn",
                    {
                        "operation": "invoke",
                        "name": "spawn_subagent",
                        "arguments": {
                            "agent_id": "researcher",
                            "task": "research this",
                        },
                    },
                )
            if operation == "describe" and agent_id == "researcher":
                return answer("child result")
            if operation == "invoke" and agent_id == "main":
                return answer("waiting for child")
            raise AssertionError((agent_id, value))

        session = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="chat-1",
            registry=model_registry(model),
            plugin_context_data={"session_id": "chat-1"},
        )
        bridge = WorkbenchSessionBridge(session)
        published: list[dict] = []

        async def publish(event: dict) -> None:
            published.append(event)

        try:
            result = await bridge.submit_result(
                "delegate",
                run_id="round-1",
                publish=publish,
            )
            assert result.text == "integrated child result"
            assert [event["response"] for event in published if event["type"] == "reply_done"] == [
                "integrated child result"
            ]

            state = session.snapshot()
            record = state["subagents"]["subagents"][0]
            assert record["agent_id"] == "researcher"
            assert record["status"] == "done"
            child_tree = session.store.get_tree(record["tree_id"])
            child_root = session.store.get_node(child_tree.id, child_tree.root_id)
            assert (
                {key: value for key, value in without_plugin_session_state(child_root.value).items() if key != "_task_contexts"}
                == session.initial_root_value
            )
            assert child_root.value["_task_contexts"]["active"] != state["nodes"][0]["value"]["_task_contexts"]["active"]
            child_root_children = session.store.get_children(
                child_tree.id,
                child_tree.root_id,
            )
            assert len(child_root_children) == 1
            instruction = child_root_children[0].value
            assert instruction["content"] == "research this"
            assert instruction["authorization_request"] == "delegate"
            assert instruction["metadata"]["source"] == "main_agent_instruction"

            main_inbox_nodes = [
                node
                for node in session.snapshot()["nodes"]
                if node["value"].get("role") == "user"
                and node["value"].get("metadata", {}).get("source") == "agent_inbox"
            ]
            assert len(main_inbox_nodes) == 1
            assert {
                node["value"]["metadata"]["message_type"]
                for node in main_inbox_nodes
            } == {"result"}
            assert all(
                node["value"]["authorization_request"] == "delegate"
                for node in main_inbox_nodes
            )
            assert inbox.get_unread_count("main", session_id="chat-1") == 0
            await session.drain()
            assert len(
                [
                    node
                    for node in session.snapshot()["nodes"]
                    if node["value"].get("metadata", {}).get("source")
                    == "agent_inbox"
                ]
            ) == 1
            assert ("main", "main_agent") in callers
            assert ("researcher", "subagent_researcher") in callers
            assert all(
                item["user_request"] == "delegate"
                for item in permission_requests
            )
        finally:
            session.close()

    run(scenario())


def test_subagent_tree_recovers_without_repeating_instruction(tmp_path, monkeypatch):
    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        complete_child = False
        child_started = threading.Event()

        async def model(arguments, context):
            nonlocal complete_child
            if context.data.get("model_call_kind") == "permission":
                return allow()
            agent_id = str(context.data.get("agent_id") or "main")
            last = arguments["messages"][-1]
            if agent_id == "main":
                if last["role"] == "user" and last["content"] == "seed":
                    return answer("seeded")
                return answer("integrated recovered result")
            child_started.set()
            while not complete_child:
                await asyncio.sleep(60)
            return answer("recovered result")

        first = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="recover-chat",
            registry=model_registry(model),
            plugin_context_data={"session_id": "recover-chat"},
        )
        first.submit("seed", run_id="recover-run")
        await first.drain()
        await first.plugin_services["subagents"].spawn(
            "main", "worker", "resume this"
        )
        assert await asyncio.to_thread(child_started.wait, 2)
        child_tree_id = "recover-chat.subagent.worker"
        first.close()

        complete_child = True
        reopened = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="recover-chat",
            registry=model_registry(model),
            plugin_context_data={"session_id": "recover-chat"},
        )
        try:
            await reopened.drain()
            record = reopened.snapshot()["subagents"]["subagents"][0]
            assert record["status"] == "done"
            child = reopened.store.get_tree(child_tree_id)
            task_nodes = [
                node
                for node in reopened.store.get_children(child.id, child.root_id)
                if node.value.get("metadata", {}).get("source")
                == "main_agent_instruction"
            ]
            assert len(task_nodes) == 1
            assert task_nodes[0].value["content"] == "resume this"
            result_messages = [
                message
                for message in await inbox.read_messages(
                    "main",
                    mark_read=False,
                    session_id="recover-chat",
                )
                if message.get("type") == "result"
                and message.get("from") == "worker"
            ]
            assert len(result_messages) == 1
            assert reopened.final_output("recover-run")["content"] == (
                "integrated recovered result"
            )
        finally:
            reopened.close()

    run(scenario())


def test_parent_cancel_cascades_while_main_is_idle(tmp_path, monkeypatch):
    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        child_started = threading.Event()

        async def model(_arguments, context):
            if context.data.get("model_call_kind") == "permission":
                return allow()
            if str(context.data.get("agent_id") or "main") == "main":
                return answer("seeded")
            child_started.set()
            await asyncio.sleep(60)
            return answer("too late")

        session = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="cancel-chat",
            registry=model_registry(model),
            plugin_context_data={"session_id": "cancel-chat"},
        )
        try:
            session.submit("seed", run_id="cancel-run")
            await session.drain()
            await session.plugin_services["subagents"].spawn(
                "main", "worker", "wait"
            )
            assert await asyncio.to_thread(child_started.wait, 2)
            assert session.is_idle is True

            assert await session.cancel("user_stop", timeout=2) is True
            record = session.snapshot()["subagents"]["subagents"][0]
            assert record["status"] == "cancelled"
            child = session.store.get_tree(record["tree_id"])
            cancelled = [
                node.value
                for node in session.store.get_subtree(child.id, child.root_id)
                if node.value.get("cancelled") is True
            ]
            assert len(cancelled) == 1
            assert cancelled[0]["cancel_reason"] == "user_stop"
            assert session.final_output("cancel-run")["cancelled"] is True
            before = len(session.store.get_subtree(session.tree.id, session.tree.root_id))
            await inbox.send_message(
                "worker", "main", "result", "user_interrupted",
                round_id="cancel-run", session_id="cancel-chat",
            )
            assert await session.plugin_services["subagents"]._deliver_inbox(session, "main")
            assert inbox.get_unread_count("main", session_id="cancel-chat") == 0
            assert len(session.store.get_subtree(session.tree.id, session.tree.root_id)) == before
            assert session.final_output("cancel-run")["cancelled"] is True
        finally:
            session.close()

    run(scenario())


def test_parent_failure_stops_children_without_resuming_inbox(tmp_path, monkeypatch):
    from cyrene.model.error_details import ModelCallError, classify_model_error

    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        child_started = threading.Event()
        child_cancelled = threading.Event()
        main_calls = 0

        async def model(_arguments, context):
            nonlocal main_calls
            if context.data.get("model_call_kind") == "permission":
                return allow()
            if str(context.data.get("agent_id") or "main") != "main":
                child_started.set()
                try:
                    await asyncio.sleep(60)
                finally:
                    child_cancelled.set()
                return answer("too late")
            main_calls += 1
            if main_calls == 2:
                return answer("recovered")
            manager = context.services["subagents"]
            await manager.spawn("main", "worker", "wait")
            assert await asyncio.to_thread(child_started.wait, 2)
            await inbox.send_message("main", "worker", "message", "pending guidance", session_id="failed-chat")
            raise ModelCallError(classify_model_error("HTTP 500 Internal Server Error"))

        session = AgentSession(
            tmp_path / "data", tmp_path / "workspace", plugin_directory,
            tree_id="failed-chat", registry=model_registry(model),
            plugin_context_data={"session_id": "failed-chat"},
        )
        try:
            session.submit("work", run_id="failed-run")
            await asyncio.wait_for(session.drain(), 5)
            output = session.final_output("failed-run")
            assert output is not None and output["error"] is True
            assert output["failure_kind"] == "model_service_unavailable"
            assert output.get("intermediate") is not True
            assert output.get("waiting_for_subagents") is not True
            assert session.is_idle
            assert child_cancelled.is_set()
            record = session.snapshot()["subagents"]["subagents"][0]
            assert record["status"] == "cancelled"
            # A later drain must not revive the failed owner or its child,
            # even though a child inbox still has an unread message.
            await asyncio.wait_for(session.drain(), 2)
            assert main_calls == 1
            assert inbox.get_unread_count("worker", session_id="failed-chat") == 1
            assert session.snapshot()["status"] == "idle"
            session.close()

            session = AgentSession(
                tmp_path / "data", tmp_path / "workspace", plugin_directory,
                tree_id="failed-chat", registry=model_registry(model),
                plugin_context_data={"session_id": "failed-chat"},
            )
            assert session.snapshot()["status"] == "idle"
            session.submit("continue", run_id="next-run", metadata={"agent_originated": True})
            await asyncio.wait_for(session.drain(), 5)
            assert session.final_output("next-run")["content"] == "recovered"
            assert main_calls == 2
        finally:
            session.close()

    run(scenario())


def test_inbox_dedup_survives_unread_counter_failure(tmp_path, monkeypatch):
    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        original_write_unread = inbox._write_unread
        writes = 0

        def fail_second_counter_write(agent_name, count, session_id=""):
            nonlocal writes
            writes += 1
            if writes == 2:
                raise OSError("simulated counter write failure")
            return original_write_unread(agent_name, count, session_id)

        monkeypatch.setattr(inbox, "_write_unread", fail_second_counter_write)
        first = await inbox.send_message(
            "worker",
            "main",
            "result",
            "durable result",
            session_id="chat",
            dedup_key="result:worker:one",
        )
        assert first
        assert inbox.get_unread_count("main", session_id="chat") == 1

        retried = await inbox.send_message(
            "worker",
            "main",
            "result",
            "durable result",
            session_id="chat",
            dedup_key="result:worker:one",
        )
        assert retried == first
        assert inbox.get_unread_count("main", session_id="chat") == 1
        await inbox.mark_all_read("main", session_id="chat")
        assert inbox.get_unread_count("main", session_id="chat") == 0

        consumed_retry = await inbox.send_message(
            "worker",
            "main",
            "result",
            "durable result",
            session_id="chat",
            dedup_key="result:worker:one",
        )
        assert consumed_retry == first
        assert inbox.get_unread_count("main", session_id="chat") == 0

    run(scenario())


def test_multiple_subagents_wait_for_all_and_wake_main_once_without_summary_child(
    tmp_path,
    monkeypatch,
):
    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        main_inbox_wakeups: list[str] = []
        child_finish_delays = {"worker_a": 0.01, "worker_b": 0.06, "worker_c": 0.12}

        async def model(arguments, context):
            if context.data.get("model_call_kind") == "permission":
                return allow()
            agent_id = str(context.data.get("agent_id") or "main")
            last = arguments["messages"][-1]
            if agent_id != "main":
                await asyncio.sleep(child_finish_delays.get(agent_id, 0.01))
                return answer(f"evidence from {agent_id}")

            if last["role"] == "user":
                content = str(last["content"])
                if content.split("\n\n", 1)[0] == "research three tracks":
                    return {
                        "content": "",
                        "reasoning": "",
                        "tool_calls": [
                            {
                                "id": f"spawn-{wid}",
                                "name": "toolbox",
                                "arguments": {
                                    "operation": "invoke",
                                    "name": "spawn_subagent",
                                    "arguments": {"agent_id": wid, "task": f"task {wid}"},
                                },
                            }
                            for wid in ("worker_a", "worker_b", "worker_c")
                        ],
                        "model": "fake",
                    }
                if "(result)" in content:
                    main_inbox_wakeups.append(content)
                    return answer("single final integrated answer")
                raise AssertionError(content)

            return answer("waiting for subagents")

        session = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="multi-worker-chat",
            registry=model_registry(model),
            plugin_context_data={"session_id": "multi-worker-chat"},
        )
        bridge = WorkbenchSessionBridge(session)
        published: list[dict] = []

        async def publish(event: dict) -> None:
            published.append(event)

        try:
            result = await bridge.submit_result(
                "research three tracks",
                run_id="round-multi",
                publish=publish,
            )
            assert result.text == "single final integrated answer"
            assert [
                event["response"]
                for event in published
                if event["type"] == "reply_done"
            ] == ["single final integrated answer"]
            # Main must wake up exactly once with all 3 worker results together,
            # and no redundant summary_* child may be spawned.
            assert len(main_inbox_wakeups) == 1
            for wid in ("worker_a", "worker_b", "worker_c"):
                assert f"evidence from {wid}" in main_inbox_wakeups[0]

            subagents = session.snapshot()["subagents"]["subagents"]
            assert [item["agent_id"] for item in subagents] == [
                "worker_a",
                "worker_b",
                "worker_c",
            ]
            assert all(item["status"] == "done" for item in subagents)
            assert inbox.get_unread_count("main", session_id="multi-worker-chat") == 0
        finally:
            session.close()

    run(scenario())


def test_query_round_exposes_ready_for_delivery_and_waiting_note(tmp_path, monkeypatch):
    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        fast_done = threading.Event()
        release_slow = threading.Event()

        async def model(arguments, context):
            if context.data.get("model_call_kind") == "permission":
                return allow()
            agent_id = str(context.data.get("agent_id") or "main")
            if agent_id == "main":
                return answer("main reply")
            if agent_id == "fast":
                fast_done.set()
                return answer("fast output")
            await asyncio.to_thread(release_slow.wait, 5)
            return answer("slow output")

        session = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="query-live-chat",
            registry=model_registry(model),
            plugin_context_data={"session_id": "query-live-chat"},
        )
        manager = session.plugin_services["subagents"]
        runtime = PluginRuntime(session.registry)
        try:
            session.submit("seed", run_id="live-round")
            await session.drain()
            await manager.spawn("main", "fast", "quick task")
            await manager.spawn("main", "slow", "slow task")
            assert await asyncio.to_thread(fast_done.wait, 2)
            # Wait briefly for the fast child session to transition to idle.
            deadline = asyncio.get_running_loop().time() + 2.0
            while not manager._sessions["fast"].is_idle and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.01)

            tool_ctx = PluginContext(
                workspace=tmp_path / "workspace",
                data={"agent_id": "main", "language": "en"},
                services={"subagents": manager},
            )
            queried = await runtime.call(
                "toolbox",
                {"operation": "invoke", "name": "query_round", "arguments": {}},
                tool_ctx,
            )
            payload = json.loads(queried.value["result"])
            by_id = {item["agent_id"]: item for item in payload["subagents"]}
            assert by_id["fast"].get("ready_for_delivery") is True
            assert by_id["slow"].get("ready_for_delivery") is not True
            assert "Stop polling" in payload.get("waiting_note", "")
        finally:
            release_slow.set()
            await session.drain()
            session.close()

    run(scenario())


def test_chat_run_forwards_subagent_events_to_global_sse_bus():
    from cyrene.observability import debug
    from cyrene.workbench.chat.chat_runs import ChatRun

    async def scenario() -> None:
        received: list[dict] = []
        stream = debug.subscribe(session_id="chat-sse-1")

        async def collect() -> None:
            async for item in stream:
                if item.get("type") == "heartbeat":
                    continue
                received.append(item)
                if len(received) >= 2:
                    break

        task = asyncio.create_task(collect())
        await asyncio.sleep(0)
        try:
            chat_run = ChatRun(
                "chat-sse-1",
                {"type": "ack", "runId": "run-sse-1", "chatId": "chat-sse-1"},
            )
            await chat_run.publish({
                "type": "subagent_update",
                "agent_id": "worker_a",
                "status": "running",
                "task": "check docs",
            })
            await chat_run.publish({
                "type": "agent_comm",
                "from": "worker_a",
                "to": "worker_b",
                "content": "found issue",
            })
            await asyncio.wait_for(task, timeout=2.0)
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await stream.aclose()

        types = [(item.get("type"), item.get("session_id")) for item in received]
        assert ("subagent_update", "chat-sse-1") in types
        assert ("agent_comm", "chat-sse-1") in types

    run(scenario())


def test_discussion_idle_wait_does_not_exhaust_wall_time_and_batches_peer_messages(
    tmp_path,
    monkeypatch,
):
    from datetime import datetime, timedelta, timezone

    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        peer_inbox_batches: dict[str, list[str]] = {"rt_host": [], "p1": [], "p2": []}
        main_wakeups: list[str] = []

        async def model(arguments, context):
            if context.data.get("model_call_kind") == "permission":
                return allow()
            agent_id = str(context.data.get("agent_id") or "main")
            last = arguments["messages"][-1]
            if agent_id == "main":
                content = str(last.get("content") or "")
                if last["role"] == "user" and "(result)" in content:
                    main_wakeups.append(content)
                    return answer("discussion synthesis complete")
                return answer("seeded")

            if last["role"] == "user":
                content = str(last.get("content") or "")
                if "Message received through the agent inbox:" in content:
                    peer_inbox_batches[agent_id].append(content)
                    return answer(f"{agent_id} responded to batch")
                return answer(f"{agent_id} opening")
            return answer(f"{agent_id} done")

        session = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="disc-idle-chat",
            registry=model_registry(model),
            plugin_context_data={"session_id": "disc-idle-chat"},
        )
        manager = session.plugin_services["subagents"]
        try:
            session.submit("seed", run_id="disc-round")
            await session.drain()
            await manager.spawn(
                "main",
                "rt_host",
                "lead discussion",
                mode="discussion",
                role="moderator",
                discussion_id="table-1",
            )
            await manager.spawn(
                "main",
                "p1",
                "join discussion",
                mode="discussion",
                role="participant",
                discussion_id="table-1",
            )
            await manager.spawn(
                "main",
                "p2",
                "join discussion",
                mode="discussion",
                role="participant",
                discussion_id="table-1",
            )
            # Wait for all three children to finish turn 1 and go idle.
            for aid in ("rt_host", "p1", "p2"):
                child = manager._sessions[aid]
                deadline = asyncio.get_running_loop().time() + 5.0
                while not child.is_idle and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.01)

            # Simulate 20 minutes of main-agent delay (well past 600s discussion wall limit)
            # while children sat idle with two peer messages queued for rt_host.
            twenty_min_ago = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
            twenty_min_ago_ts = (datetime.now(timezone.utc) - timedelta(minutes=20)).timestamp()
            with manager._lock:
                for aid in ("rt_host", "p1", "p2"):
                    manager._records[aid].lease_started_at = twenty_min_ago
                    manager._idle_since[aid] = twenty_min_ago_ts
            await manager.send("p1", "rt_host", "point from p1", effect_key="k1")
            await manager.send("p2", "rt_host", "point from p2", effect_key="k2")

            await asyncio.wait_for(session.drain(), timeout=10.0)

            # rt_host must receive BOTH peer messages in ONE batch without timing out.
            assert len(peer_inbox_batches["rt_host"]) == 1
            assert "point from p1" in peer_inbox_batches["rt_host"][0]
            assert "point from p2" in peer_inbox_batches["rt_host"][0]

            records = {item["agent_id"]: item for item in manager.query()["subagents"]}
            assert records["rt_host"]["status"] == "done"
            assert records["p1"]["status"] == "done"
            assert records["p2"]["status"] == "done"
            # Main must be woken up exactly once with all 3 discussion results.
            assert len(main_wakeups) == 1
            for expected in ("rt_host responded to batch", "p1 opening", "p2 opening"):
                assert expected in main_wakeups[0]
        finally:
            session.close()

    run(scenario())


def test_send_user_discussion_message_records_transcript_and_wakes_peers(tmp_path, monkeypatch):
    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        received_by: dict[str, list[str]] = {"rt_host": [], "rt_p1": []}
        events: list[dict] = []

        async def model(arguments, context):
            if context.data.get("model_call_kind") == "permission":
                return allow()
            agent_id = str(context.data.get("agent_id") or "main")
            last = arguments["messages"][-1]
            text = str(last.get("content") or "")
            if agent_id == "main":
                return answer("main ok")
            if "[from user]" in text:
                received_by[agent_id].append(text)
                return answer(f"{agent_id} replied to user")
            return answer(f"{agent_id} opening")

        session = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="disc-user-join",
            registry=model_registry(model),
            plugin_context_data={
                "session_id": "disc-user-join",
                "runtime_event_writer": lambda payload: events.append(dict(payload)),
            },
        )
        manager = session.plugin_services["subagents"]
        try:
            session.submit("seed", run_id="disc-join-round")
            await session.drain()
            await manager.spawn(
                "main",
                "rt_host",
                "Host prompt",
                mode="discussion",
                role="moderator",
                discussion_id="topic_live",
            )
            await manager.spawn(
                "main",
                "rt_p1",
                "Participant prompt",
                mode="discussion",
                role="participant",
                discussion_id="topic_live",
            )
            await session.drain()

            # User posts directly into the discussion (to all participants).
            sent = await manager.send_user_discussion_message(
                "What about long-term trade impact?",
                to="all",
                discussion_id="topic_live",
            )
            assert sent["message"]["from"] == "user"
            assert sent["message"]["to"] == "all"
            assert sent["message"]["type"] == "user"
            assert set(sent["delivered"]) == {"rt_host", "rt_p1"}

            # Follow-up background drive wakes both participants cleanly.
            deadline = asyncio.get_running_loop().time() + 5.0
            while (
                (not received_by["rt_host"] or not received_by["rt_p1"])
                and asyncio.get_running_loop().time() < deadline
            ):
                await asyncio.sleep(0.02)

            assert any("long-term trade impact" in item for item in received_by["rt_host"])
            assert any("long-term trade impact" in item for item in received_by["rt_p1"])

            snapshot = manager.query()
            transcript = snapshot["discussions"][0]["transcript"]
            user_entries = [m for m in transcript if m.get("from") == "user"]
            assert len(user_entries) == 1
            assert user_entries[0]["to"] == "all"
            assert user_entries[0]["type"] == "user"
            assert any(
                e.get("type") == "agent_comm" and e.get("from") == "user" and e.get("to") == "all"
                for e in events
            )
        finally:
            session.close()

    run(scenario())


def test_conversation_context_subagents_collapses_broadcasts_and_projects_metadata():
    from cyrene.workbench.chat.conversation_context_service import (
        ConversationContextQueryService,
    )

    async def scenario() -> None:
        service = object.__new__(ConversationContextQueryService)

        async def _chat(chat_id: str):
            return {"id": chat_id}

        async def _agent_state(chat_id: str):
            return {
                "subagents": {
                    "rt_host": {
                        "task": "Moderate the discussion cleanly.",
                        "status": "running",
                        "mode": "discussion",
                        "role": "moderator",
                        "discussion_id": "maga_live",
                        "round_id": "r1",
                        "metrics": {"model_turns": 3, "tool_calls": 4, "messages": 2},
                        "result": "",
                    },
                    "rt_p1": {
                        "task": "Represent viewpoint 1.",
                        "status": "waiting",
                        "mode": "discussion",
                        "role": "participant",
                        "discussion_id": "maga_live",
                        "round_id": "r1",
                        "metrics": {"model_turns": 2, "tool_calls": 1, "messages": 1},
                        "result": "summary",
                    },
                },
                "subagentHistory": [],
                "subagentDiscussions": {
                    "maga_live": {
                        "discussion_id": "maga_live",
                        "round_id": "r1",
                        "transcript": [
                            {
                                "id": "m1",
                                "effect_key": "eff1:rt_p1",
                                "from": "rt_host",
                                "to": "rt_p1",
                                "content": "Opening question to everyone",
                                "type": "message",
                                "round_id": "r1",
                                "discussion_id": "maga_live",
                                "created_at": "2026-12-31T14:00:00Z",
                            },
                            {
                                "id": "m2",
                                "effect_key": "eff1:rt_p2",
                                "from": "rt_host",
                                "to": "rt_p2",
                                "content": "Opening question to everyone",
                                "type": "message",
                                "round_id": "r1",
                                "discussion_id": "maga_live",
                                "created_at": "2026-12-31T14:00:00Z",
                            },
                            {
                                "id": "m3",
                                "from": "user",
                                "to": "all",
                                "content": "Can I jump in?",
                                "type": "user",
                                "round_id": "r1",
                                "discussion_id": "maga_live",
                                "created_at": "2026-12-31T14:01:00Z",
                            },
                        ],
                    }
                },
            }

        service._chat = _chat
        service._agent_state = _agent_state

        payload = await service.subagents("chat-disc-proj", "")
        assert payload["mode"] == "discussion"
        assert payload["discussionId"] == "maga_live"
        by_id = {agent["id"]: agent for agent in payload["agents"]}
        assert by_id["rt_host"]["role"] == "moderator"
        assert by_id["rt_host"]["metrics"]["turns"] == 3
        assert by_id["rt_host"]["metrics"]["toolCalls"] == 4
        # Broadcast copies m1/m2 collapsed into a single broadcast bubble!
        assert len(payload["messages"]) == 2
        assert payload["messages"][0]["type"] == "broadcast"
        assert payload["messages"][0]["to"] == "all"
        assert payload["messages"][0]["timestamp"] == "2026-12-31T14:00:00Z"
        assert payload["messages"][1]["from"] == "user"
        assert payload["messages"][1]["type"] == "user"

    run(scenario())


def test_broadcast_records_all_target_platform_registry_and_guidance_routing(tmp_path, monkeypatch):
    from cyrene.platform.subagent_registry import active_subagent_manager

    async def scenario() -> None:
        monkeypatch.setattr(inbox, "INBOX_DIR", tmp_path / "inbox")
        plugin_directory = tmp_path / "plugin_impl"
        copy_subagent_pack(plugin_directory)
        events: list[dict] = []

        async def model(arguments, context):
            if context.data.get("model_call_kind") == "permission":
                return allow()
            return answer("ok")

        session = AgentSession(
            tmp_path / "data",
            tmp_path / "workspace",
            plugin_directory,
            tree_id="disc-reg-broadcast",
            registry=model_registry(model),
            plugin_context_data={
                "session_id": "disc-reg-broadcast",
                "runtime_event_writer": lambda payload: events.append(dict(payload)),
            },
        )
        manager = session.plugin_services["subagents"]
        try:
            # Even when loaded from plugin_impl via spec_from_file_location,
            # core platform registry resolves the exact live manager instance!
            assert active_subagent_manager("disc-reg-broadcast") is manager

            session.submit("seed", run_id="r-bcast")
            await session.drain()
            await manager.spawn(
                "main", "p_alpha", "Alpha prompt", mode="discussion", role="participant", discussion_id="open_room"
            )
            await manager.spawn(
                "main", "p_beta", "Beta prompt", mode="discussion", role="participant", discussion_id="open_room"
            )
            await manager.spawn(
                "main", "p_gamma", "Gamma prompt", mode="discussion", role="participant", discussion_id="open_room"
            )
            assert manager.has_live_discussion("open_room") is True

            # Broadcast must record to="all" and type="broadcast" (never p_beta)
            # and emit ONE agent_comm broadcast event.
            await manager.broadcast("p_alpha", "Public claim to the whole room", effect_key="bc1")
            transcript = manager.query()["discussions"][0]["transcript"]
            bcast_entries = [m for m in transcript if m.get("from") == "p_alpha"]
            assert len(bcast_entries) == 1
            assert bcast_entries[0]["to"] == "all"
            assert bcast_entries[0]["type"] == "broadcast"
            bcast_events = [e for e in events if e.get("type") == "agent_comm" and e.get("from") == "p_alpha"]
            assert len(bcast_events) == 1
            assert bcast_events[0]["to"] == "all"
            assert bcast_events[0]["msg_type"] == "broadcast"

            # Main-chat guidance during active discussion forwards as a single
            # user message to the discussion room.
            # Fail after one successful delivery, then replay both the partial
            # and the complete operation with the same effect key.
            send = inbox.send_message

            async def fail_second(sender, target, *args, **kwargs):
                if sender == "user" and target == "p_beta":
                    raise RuntimeError("transient delivery failure")
                return await send(sender, target, *args, **kwargs)

            prompt = "Please discuss trade policy next"
            with monkeypatch.context() as patch:
                patch.setattr(inbox, "send_message", fail_second)
                partial = await manager.broadcast_user_guidance(prompt, effect_key="g1")
                assert "open_room" in partial["errors"]
            first = await manager.broadcast_user_guidance(prompt, effect_key="g1")
            retried = await manager.broadcast_user_guidance(prompt, effect_key="g1")
            assert first == retried
            assert set(first["delivered"]) == {"p_alpha", "p_beta", "p_gamma"}
            for agent_id in first["delivered"]:
                messages = await inbox.read_messages(agent_id, mark_read=False, session_id="disc-reg-broadcast")
                assert len([m for m in messages if m["from"] == "user" and prompt in m["content"]]) == 1
            assert len([e for e in events if e.get("type") == "agent_comm" and e.get("from") == "user"]) == 1
            transcript_after = manager.query()["discussions"][0]["transcript"]
            user_entries = [m for m in transcript_after if m.get("from") == "user"]
            assert len(user_entries) == 1
            assert user_entries[0]["to"] == "all"
            assert user_entries[0]["type"] == "user"
            assert "trade policy" in user_entries[0]["content"]

            await manager.spawn(
                "main", "other_peer", "Other prompt", mode="discussion", discussion_id="second_room"
            )
            for key in ("owner-effect", "owner-effect", ""):
                result = await manager.broadcast("main", "New evidence", effect_key=key)
                assert set(result["delivered"]) == {"p_alpha", "p_beta", "p_gamma", "other_peer"}
            rooms = manager.query()["discussions"]
            assert len(rooms) == 2
            for room in rooms:
                entries = [entry for entry in room["transcript"] if entry["from"] == "main"]
                assert len(entries) == 2
                assert all(entry["to"] == "all" and entry["type"] == "broadcast" for entry in entries)
        finally:
            session.close()
        assert active_subagent_manager("disc-reg-broadcast") is None

    run(scenario())


def test_discussion_defaults_match_plugin_remote_and_workbench(monkeypatch):
    from types import SimpleNamespace
    from cyrene.plugins.builtin import cyrene_subagent
    from cyrene.plugins.builtin.cyrene_remote.commands import _REMOTE_SETTING_FIELDS
    from cyrene.plugins.builtin.cyrene_subagent import contracts

    monkeypatch.setattr(contracts.settings_store, "get", lambda key, default=None: default)
    limits = contracts.DiscussionLimits.current()
    services = {}
    cyrene_subagent.application_setup(SimpleNamespace(expose_frontend=lambda _: None, provide=services.__setitem__))
    plugin = {spec.key: spec.default for spec in services["subagent_settings"].specs}
    remote = {field["key"]: field["default"] for field in _REMOTE_SETTING_FIELDS}
    frontend = CANONICAL_PLUGIN_DIRECTORY.parents[1] / "workbench/webui/frontend/settings-overlay.jsx"
    overlay = frontend.read_text(encoding="utf-8")
    for field, expected in (("max_rounds", 12), ("max_messages_per_agent", 10), ("max_total_messages", 60)):
        key = f"subagent_discussion_{field}"
        assert getattr(limits, field) == plugin[key] == remote[key] == expected
        assert f"{key}: {expected}," in overlay
