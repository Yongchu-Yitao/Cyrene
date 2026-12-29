from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cyrene.core.plugin.plugin import Plugin, PluginContext
from cyrene.core.plugin.registry import PluginRegistry
from cyrene.core.plugin.runtime import PluginRuntime
from cyrene.plugins.model_router import (
    MODEL_ROUTER_PLUGIN,
    _provider_arguments,
    create_model_router_plugin,
)


def test_personal_assistant_uses_lowest_selectable_effort_including_none():
    deepseek = {
        "id": "ds",
        "model": "deepseek-v4.1-flash",
        "adapter": "openai_compatible",
        "provider": "deepseek",
        "reasoning_effort": "max",
    }
    deepseek_unset = {
        "id": "ds",
        "model": "deepseek-v4.1-flash",
        "adapter": "openai_compatible",
        "provider": "deepseek",
        "reasoning_effort": "",
    }
    gpt_opencode = {
        "id": "go_gpt",
        "model": "gpt-5.4",
        "adapter": "openai_responses",
        "provider_preset": "opencode_go",
        "reasoning_effort": "high",
    }
    hy4_opencode = {
        "id": "go_hy4",
        "model": "hy4",
        "adapter": "openai",
        "provider_preset": "opencode_go",
        "reasoning_effort": "high",
    }
    muse_opencode = {
        "id": "go_muse",
        "model": "muse-1",
        "adapter": "openai_responses",
        "provider_preset": "opencode_go",
        "reasoning_effort": "xhigh",
    }
    deepseek_v4_pro = {
        "id": "go_ds_pro",
        "model": "deepseek-v4-pro",
        "adapter": "openai",
        "provider_preset": "opencode_go",
        "reasoning_effort": "max",
    }
    plain_model = {
        "id": "plain",
        "model": "custom-chat",
        "adapter": "openai_compatible",
        "reasoning_effort": "",
    }

    assert _provider_arguments({}, deepseek, [], model_call_kind="agent", personal_assistant=True)["reasoning_effort"] == "low"
    assert _provider_arguments({}, deepseek_unset, [], model_call_kind="agent", personal_assistant=True)["reasoning_effort"] == "low"
    assert _provider_arguments({}, gpt_opencode, [], model_call_kind="agent", personal_assistant=True)["reasoning_effort"] == "none"
    assert _provider_arguments({}, hy4_opencode, [], model_call_kind="agent", personal_assistant=True)["reasoning_effort"] == "none"
    assert _provider_arguments({}, muse_opencode, [], model_call_kind="agent", personal_assistant=True)["reasoning_effort"] == "minimal"
    assert _provider_arguments({}, deepseek_v4_pro, [], model_call_kind="agent", personal_assistant=True)["reasoning_effort"] == "high"
    assert "reasoning_effort" not in _provider_arguments({}, plain_model, [], model_call_kind="agent", personal_assistant=True)

    # Auxiliary calls on personal assistant also stay at lowest even when candidate effort was unset.
    assert _provider_arguments({}, deepseek_unset, [], model_call_kind="permission", personal_assistant=True)["reasoning_effort"] == "low"

    # Duplex arbitration & side responder calls always use lowest effort even when caller is outside assistant turn or Boost is active.
    for duplex_kind in ("cyrene_duplex_talk_arbiter", "cyrene_duplex_arbitrator", "cyrene_duplex_side_responder"):
        assert _provider_arguments({}, deepseek, [], model_call_kind=duplex_kind, personal_assistant=False)["reasoning_effort"] == "low"
        assert _provider_arguments({}, gpt_opencode, [], model_call_kind=duplex_kind, personal_assistant=True, boost_active=True)["reasoning_effort"] == "none"

    # Normal project chat and assistant subtasks (personal_assistant=False) keep their configured effort.
    assert _provider_arguments({}, deepseek, [], model_call_kind="agent", personal_assistant=False)["reasoning_effort"] == "max"
    assert _provider_arguments({}, gpt_opencode, [], model_call_kind="agent", personal_assistant=False)["reasoning_effort"] == "high"


def test_personal_assistant_boost_keeps_highest_effort_while_aux_stays_lowest():
    deepseek_low = {
        "id": "ds",
        "model": "deepseek-v4.1-flash",
        "adapter": "openai_compatible",
        "provider": "deepseek",
        "reasoning_effort": "low",
    }
    codex_low = {
        "id": "codex",
        "model": "gpt-5.4",
        "adapter": "codex_oauth",
        "supported_reasoning_efforts": ["none", "low", "medium", "high", "xhigh"],
        "reasoning_effort": "none",
    }

    assert _provider_arguments(
        {}, deepseek_low, [], model_call_kind="agent", personal_assistant=True, boost_active=True
    )["reasoning_effort"] == "max"
    assert _provider_arguments(
        {}, codex_low, [], model_call_kind="agent", personal_assistant=True, boost_active=True
    )["reasoning_effort"] == "xhigh"

    # Auxiliary calls during Boost still downgrade to lowest instead of spending max reasoning.
    assert _provider_arguments(
        {}, {**deepseek_low, "reasoning_effort": "max"}, [],
        model_call_kind="permission", personal_assistant=True, boost_active=True,
    )["reasoning_effort"] == "low"


def test_reasoning_effort_override_respects_supported_efforts():
    deepseek = {
        "id": "ds",
        "model": "deepseek-v4.1-flash",
        "adapter": "openai_compatible",
        "provider": "deepseek",
        "reasoning_effort": "low",
    }
    assert _provider_arguments(
        {}, deepseek, [], model_call_kind="agent", reasoning_effort_override="max"
    )["reasoning_effort"] == "max"
    # Unsupported override (e.g., xhigh on DeepSeek) safely keeps candidate effort.
    assert _provider_arguments(
        {}, deepseek, [], model_call_kind="agent", reasoning_effort_override="xhigh"
    )["reasoning_effort"] == "low"


@pytest.mark.asyncio
async def test_route_model_call_applies_effective_effort_to_provider_and_model_identity(monkeypatch):
    from cyrene.plugins import model_router

    seen_calls: list[tuple[dict, dict]] = []

    async def fake_provider(arguments, context):
        seen_calls.append((dict(arguments), dict(context.data.get("model_candidate") or {})))
        return {
            "content": "ok",
            "finish_reason": "stop",
            "model": arguments["model"],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }

    from cyrene.plugins.tool_call_parsers import GENERIC_TOOL_CALL_PARSER_PLUGIN

    registry = PluginRegistry(include_core=False)
    registry.register_plugin(create_model_router_plugin(), source="test")
    registry.register_plugin(GENERIC_TOOL_CALL_PARSER_PLUGIN, source="test")
    registry.register_plugin(
        Plugin(
            name="TestOpenCodeGoProvider",
            description="test provider",
            input_schema={"type": "object"},
            kind="model",
            handler=fake_provider,
            metadata={"provider": {"id": "opencode_go"}},
        ),
        source="test",
    )
    runtime = PluginRuntime(registry)

    candidate = {
        "id": "go_gpt",
        "profile_id": "go_gpt",
        "model": "gpt-5.4",
        "adapter": "openai_responses",
        "provider_preset": "opencode_go",
        "reasoning_effort": "max",
    }
    monkeypatch.setattr(model_router, "configured_model_candidates", lambda _sid, route="primary": [dict(candidate)])
    monkeypatch.setattr(model_router, "remember_model_success", lambda *a, **kw: None)

    # 1. Personal assistant (non-Boost): sends 'none' and records 'none' in model_identity
    res_assistant = await runtime.call(
        MODEL_ROUTER_PLUGIN,
        {"messages": [{"role": "user", "content": "hi"}]},
        PluginContext(
            tree_id="assistant_global",
            data={
                "session_id": "assistant_global",
                "model_call_kind": "agent",
                "personal_assistant": True,
                "boost_active": False,
            },
        ),
    )
    assert res_assistant.success
    assert seen_calls[-1][0]["reasoning_effort"] == "none"
    assert seen_calls[-1][1]["reasoning_effort"] == "none"
    assert res_assistant.value["model_identity"]["reasoningEffort"] == "none"

    # 2. Personal assistant (Boost active): sends 'max' and records 'max' in model_identity
    res_boost = await runtime.call(
        MODEL_ROUTER_PLUGIN,
        {"messages": [{"role": "user", "content": "hi"}]},
        PluginContext(
            tree_id="assistant_global",
            data={
                "session_id": "assistant_global",
                "model_call_kind": "agent",
                "personal_assistant": True,
                "boost_active": True,
            },
        ),
    )
    assert res_boost.success
    assert seen_calls[-1][0]["reasoning_effort"] == "max"
    assert seen_calls[-1][1]["reasoning_effort"] == "max"
    assert res_boost.value["model_identity"]["reasoningEffort"] == "max"

    # 3. Dispatched subtask (personal_assistant=False): keeps slider effort ('max')
    res_subtask = await runtime.call(
        MODEL_ROUTER_PLUGIN,
        {"messages": [{"role": "user", "content": "work"}]},
        PluginContext(
            tree_id="managed_subtask_1",
            data={
                "session_id": "managed_subtask_1",
                "model_call_kind": "agent",
                "personal_assistant": False,
                "boost_active": False,
            },
        ),
    )
    assert res_subtask.success
    assert seen_calls[-1][0]["reasoning_effort"] == "max"
    assert res_subtask.value["model_identity"]["reasoningEffort"] == "max"


def _make_host(tmp_path):
    from copy import deepcopy
    from cyrene.plugins.builtin.session_management.remote_host import RemoteAwareHost
    from cyrene.plugins.builtin.session_management.store import Store

    class _Repo:
        def __init__(self):
            self.chats = {
                "assistant": {
                    "id": "assistant",
                    "kind": "personal-assistant",
                    "projectId": "__personal_assistant__",
                    "model": "deepseek-v4.1-flash",
                    "modelSelectionId": "ds_profile",
                    "permissionMode": "auto",
                    "reasoningEffort": "max",
                    "workDevice": {
                        "device_id": "peer",
                        "display_name": "peer",
                        "projects": [{"id": "project", "name": "Work", "workspace_path": "/remote/work"}],
                    },
                    "createdAt": "now",
                }
            }

        def get(self, key):
            return deepcopy(self.chats.get(key))

        get_metadata = get

        def insert(self, chat):
            self.chats[chat["id"]] = deepcopy(chat)
            return deepcopy(chat)

        def mutate_one(self, key, fn):
            if key not in self.chats:
                return None
            fn(self.chats[key])
            return self.get(key)

    def _create_chat(project, title, model="", **kw):
        chat = {
            "projectId": project,
            "title": title,
            "model": model,
            "messages": [],
            "createdAt": "now",
        }
        if kw.get("reasoning_effort"):
            chat["reasoningEffort"] = str(kw["reasoning_effort"])
        return chat

    repo = _Repo()
    service = SimpleNamespace(
        repository=repo,
        utc_now_iso=lambda: "2026-12-29T00:00:00Z",
        create_chat=_create_chat,
    )
    port = SimpleNamespace(
        service=service,
        run_manager=SimpleNamespace(
            get=lambda _target: None,
            conversation_runtime=SimpleNamespace(
                context_checkpoint=lambda _target: {"status": "idle"}
            ),
        ),
    )
    host = RemoteAwareHost(lambda: port)
    host.task_store = Store(tmp_path / "tasks.sqlite3")
    return host, repo


def test_subtask_inherits_assistant_slider_on_start_and_existing_task_keeps_original_effort(tmp_path):
    host, repo = _make_host(tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    repo.chats["assistant_global"] = {
        "id": "assistant_global",
        "kind": "personal-assistant",
        "projectId": "__personal_assistant__",
        "model": "deepseek-v4.1-flash",
        "modelSelectionId": "ds_profile",
        "permissionMode": "auto",
        "reasoningEffort": "max",
        "createdAt": "now",
    }

    first_task = host.create("assistant_global", "managed_task_1", "Task 1", str(workspace))
    assert first_task["reasoningEffort"] == "max"
    assert first_task["modelSelectionId"] == "ds_profile"

    # User lowers slider on assistant; already-created task keeps 'max', new task gets 'low'.
    repo.chats["assistant_global"]["reasoningEffort"] = "low"
    second_task = host.create("assistant_global", "managed_task_2", "Task 2", str(workspace))
    assert repo.chats["managed_task_1"]["reasoningEffort"] == "max"
    assert second_task["reasoningEffort"] == "low"


@pytest.mark.asyncio
async def test_remote_controller_model_forwards_task_reasoning_effort_without_personal_assistant_flag(
    tmp_path, monkeypatch
):
    from cyrene.plugins.builtin.cyrene_remote import task_execution as transport

    host, repo = _make_host(tmp_path)
    repo.chats["assistant"]["reasoningEffort"] = "max"
    host.create("assistant", "remote_task_1", "Remote Task", "/remote/work")
    host.task_store.register("remote_task_1", "assistant")
    host.task_store.save_remote_snapshot("remote_task_1", {"status": "running"})

    # Even after assistant slider changes, remote task keeps its creation-time effort.
    repo.chats["assistant"]["reasoningEffort"] = "low"

    management = SimpleNamespace(host=host, store=host.task_store)
    monkeypatch.setattr(transport, "application_plugin_service", lambda _: management)
    monkeypatch.setattr(
        transport,
        "application_plugin_scope",
        lambda: SimpleNamespace(registry=PluginRegistry(), active_services={}),
    )
    call = AsyncMock(return_value=SimpleNamespace(success=True, value={"text": "ok"}))
    monkeypatch.setattr(PluginRuntime, "call", call)

    payload = {"task_id": "remote_task_1", "arguments": {"messages": [{"role": "user", "content": "work"}]}}
    res = await transport.controller_model("peer", payload)
    assert res["response"]["text"] == "ok"
    ctx_data = call.call_args.args[2].data
    assert ctx_data["session_id"] == "assistant"
    assert ctx_data["reasoning_effort_override"] == "max"
    assert ctx_data.get("personal_assistant") is not True
