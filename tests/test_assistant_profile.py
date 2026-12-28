from cyrene.plugins.builtin.cyrene_duplex import plugin_pack as duplex
from cyrene.core.plugin import PluginRegistry
from cyrene.core.plugin.core_impl.context import CONTEXT_PLUGINS
from cyrene.plugins.builtin.cyrene_knowledge import plugin_pack as knowledge
from cyrene.plugins.builtin import ask_user
from cyrene.plugins.builtin.cyrene_content import plugin_pack as content
from cyrene.plugins.builtin.cyrene_delivery import plugin_pack as delivery
from cyrene.plugins.builtin.session_management import TOOL_NAMES, plugin_pack as management
from cyrene.workbench.core_adapter.assistant_profile import assistant_task_config, personal_assistant_config, ASSISTANT_SCHEDULE_TOOL_NAMES
from cyrene.plugins.builtin.cyrene_schedule import plugin_pack as schedule
from cyrene.plugins.builtin.cyrene_cards import TOOL_NAMES as CARD_TOOL_NAMES, plugin_pack as cards
from cyrene.workbench.core_adapter.conversation_runtime import ConversationConfig


def test_assistant_profile_preserves_ordinary_config_and_resolves_real_tools():
    ordinary = ConversationConfig(session_id="assistant", workspace_dir="/tmp", db_path="/tmp/app.db")
    assistant = personal_assistant_config(ordinary)
    assert ordinary.extra_direct_tool_names == ()
    assert assistant == personal_assistant_config(assistant)
    assert set(assistant.extra_direct_tool_names) == {*TOOL_NAMES, *ASSISTANT_SCHEDULE_TOOL_NAMES, *CARD_TOOL_NAMES, "exit_voice_mode", "SearchKnowledge", "SearchLibrary", "ask_user", "send_message", "send_file", "WebSearch"}
    registry = PluginRegistry()
    for pack in (management, content, delivery, schedule, cards, knowledge, duplex):
        registry.register_pack(pack, source="test")
    assert ask_user.TOOL_NAME == "ask_user"
    from cyrene.core.plugin.tool_scope import ScopedPluginRegistry
    view = ScopedPluginRegistry(registry, assistant.tool_scope)
    for name in set(assistant.extra_direct_tool_names) - {"ask_user"}:
        assert view.resolve(name).name == name
    core_names = {d["function"]["name"] for d in registry.direct_tool_definitions()}
    assert {p.name for p in CONTEXT_PLUGINS} <= core_names
    assert not set(TOOL_NAMES) & core_names
    assert set(CARD_TOOL_NAMES) <= core_names


async def _mounted_prompt(personal, *, home=False, work=False, assistant_task=False):
    from types import SimpleNamespace
    from pathlib import Path
    from cyrene.plugins.builtin.cyrene_system_prompt.service import setup_system_prompt

    handlers = []
    hooks = SimpleNamespace(list=lambda: [], register=lambda event, handler, **kwargs: handlers.append(handler))
    setup_system_prompt(SimpleNamespace(services={"cards": object()}, data={"session_id": "work" if work else "", "personal_assistant": personal, "assistant_home_owner": "owner" if home else "", "assistant_owner_session_id": "assistant_global" if assistant_task else ""}, workspace=Path("/workspace"), hooks=hooks))
    handler = handlers[0]
    mounted = await handler(None)
    assert mounted["context_position"] == "system"
    assert handler.session_start_cache_fingerprint(None) == mounted["context"]
    return mounted["context"]


def test_personal_prompt_uses_existing_hook_and_changes_fingerprint():
    import asyncio
    from cyrene.plugins.builtin.cyrene_system_prompt.system_prompt import ASSISTANT_TASK_PROMPT, SYSTEM_PROMPT
    from cyrene.plugins.builtin.cyrene_system_prompt.assistant_prompt import ASSISTANT_SYSTEM_PROMPT

    ordinary = asyncio.run(_mounted_prompt(False))
    assistant = asyncio.run(_mounted_prompt(True))
    assert ordinary == SYSTEM_PROMPT.strip()
    assert assistant == ASSISTANT_SYSTEM_PROMPT.strip()
    assert "toolbox" not in assistant.lower()
    assert "update_plan_progress" not in assistant
    assert "do not have bash or shell access" in assistant.lower()
    assert "task router and coordinator" in assistant.lower()
    assert "task sessions perform the execution work" in assistant.lower()
    assert "file_checks" not in assistant
    assert "Bash sleep" not in assistant
    assert asyncio.run(_mounted_prompt(False)) == ordinary
    work = asyncio.run(_mounted_prompt(False, work=True))
    assert "::card[card_id]" in work and "Welcome cards are prepared" not in work
    task = asyncio.run(_mounted_prompt(False, work=True, assistant_task=True))
    assert task == (SYSTEM_PROMPT + "\n\n" + ASSISTANT_TASK_PROMPT).strip()
    assert "::card[card_id]" not in task
    assert "HTTP 403" in task
    assert ordinary != assistant


def test_home_prompt_is_separate_from_foreground_and_ordinary_agents():
    import asyncio
    from cyrene.plugins.builtin.cyrene_system_prompt.home_prompt import HOME_SYSTEM_PROMPT

    home = asyncio.run(_mounted_prompt(True, home=True))
    assistant = asyncio.run(_mounted_prompt(True))
    assert home == HOME_SYSTEM_PROMPT.strip()
    assert 'CONTINUE / NEW / RESUME' not in home
    assert 'task router and coordinator' not in home
    assert 'spec.home_kind' in home and 'spec.home_kind' not in assistant
    assert 'dedicated background assistant' in assistant
    assert 'actually continue the original work' in assistant


def test_assistant_two_turns_parse_and_execute_session_creation(tmp_path, monkeypatch):
    import asyncio
    import json
    from cyrene.core import AgentSession
    from cyrene.core.plugin import Plugin
    from cyrene.core.plugin.tool_scope import ScopedPluginRegistry
    from cyrene.plugins import ensure_model_router, model_router
    from cyrene.plugins.builtin.session_management.service import SessionManagementService
    from test_session_management import Host

    async def scenario():
        host = Host(tmp_path)
        service = SessionManagementService(tmp_path / 'management', host)
        await service.start()
        calls = []
        async def provider(args, context):
            calls.append(args)
            if len(calls) == 1:
                return {'content': '你好', 'tool_calls': []}
            if len(calls) == 2:
                names = {t['function']['name'] for t in args['tools']}
                assert 'task_start' in names
                assert not any(name.startswith('session_') for name in names)
                return {'content': '', 'tool_calls': [{'id': 'create-once', 'function': {
                    'name': 'task_start', 'arguments': json.dumps({
                        'title': '验证任务', 'workspace_path': str(tmp_path), 'message': '检查目录并汇报结果',
                    })}}]}
            result = next(m for m in reversed(args['messages']) if m['role'] == 'tool')
            assert result['tool_call_id'] == 'create-once'
            assert json.loads(result['content'])['success'] is True
            return {'content': '已创建对话', 'tool_calls': []}
        registry = PluginRegistry()
        for pack in (management, content, delivery, schedule, cards, knowledge, duplex):
            registry.register_pack(pack, source='test')
        registry.register_plugin(ask_user.plugin, source='test')
        registry.register_plugin(Plugin('TestProvider', 'test', {'type': 'object'}, provider, kind='model',
                                       metadata={'provider': {'id': 'test', 'name': 'test'}}), source='test')
        ensure_model_router(registry)
        monkeypatch.setattr(model_router, 'configured_model_candidates', lambda *a, **k: [
            {'id': 'test', 'model': 'test', 'provider': 'test', 'adapter': 'openai'}])
        async def ignore(*args, **kwargs):
            pass
        monkeypatch.setattr(model_router, '_publish_llm_event', ignore)
        profile = personal_assistant_config(ConversationConfig(session_id='a', workspace_dir=str(tmp_path), db_path=''))
        session = AgentSession(tmp_path / 'agent', tmp_path, tmp_path / 'plugins', tree_id='a',
            registry=ScopedPluginRegistry(registry, profile.tool_scope), load_plugins=False,
            model_plugin=model_router.MODEL_ROUTER_PLUGIN,
            extra_direct_tool_names=profile.extra_direct_tool_names,
            plugin_services={'session_management': service})
        session._configured_compaction_limit = lambda: 0
        try:
            session.submit('你好', run_id='hello')
            await asyncio.wait_for(session.drain(), 5)
            assert session.final_output('hello')['content'] == '你好'
            session.submit('你新建一个对话试试。', run_id='create')
            await asyncio.wait_for(session.drain(), 5)
            assert session.final_output('create')['content'] == '已创建对话'
            assert len(calls) == 3
            assert len((await service.list('a'))['sessions']) == 1
        finally:
            session.close()
            await service.stop()
    asyncio.run(scenario())


def test_assistant_blocks_bash_and_guides_task_dispatch(tmp_path, monkeypatch):
    import asyncio
    import json
    from cyrene.core import AgentSession
    from cyrene.core.plugin import Plugin, PluginContext, PluginRuntime
    from cyrene.core.plugin.tool_scope import ScopedPluginRegistry
    from cyrene.plugins import ensure_model_router, model_router
    from cyrene.plugins.builtin import edit as edit_plugin
    from cyrene.plugins.builtin import glob as glob_plugin
    from cyrene.plugins.builtin import grep as grep_plugin
    from cyrene.plugins.builtin.session_management.service import SessionManagementService
    from test_session_management import Host

    async def scenario():
        registry = PluginRegistry()
        for pack in (management, content, delivery, schedule, cards, knowledge, duplex):
            registry.register_pack(pack, source="test")
        for standalone in (ask_user.plugin, edit_plugin.plugin, glob_plugin.plugin, grep_plugin.plugin):
            registry.register_plugin(standalone, source="test")

        ordinary_direct = {d["function"]["name"] for d in registry.direct_tool_definitions()}
        assert {"Bash", "Edit", "Glob", "Grep"} <= ordinary_direct

        profile = personal_assistant_config(
            ConversationConfig(session_id="a", workspace_dir=str(tmp_path), db_path="")
        )
        view = ScopedPluginRegistry(registry, profile.tool_scope)
        assistant_direct = {d["function"]["name"] for d in view.direct_tool_definitions()}
        assert "Bash" not in assistant_direct
        assert not ({"Edit", "Glob", "Grep"} & assistant_direct)
        assert not view.plugin_accessible("Bash")

        runtime = PluginRuntime(view)
        en_result = await runtime.call(
            "Bash",
            {"command": "echo should_not_run"},
            PluginContext(workspace=tmp_path, data={"language": "en"}),
        )
        assert en_result.success is False
        assert en_result.failure is not None
        assert en_result.failure.error_code == "plugin_unavailable"
        assert en_result.failure.retryable is False
        assert "task_start" in en_result.failure.message
        assert "task_update" in en_result.failure.message

        zh_result = await runtime.call(
            "Bash",
            {"command": "echo should_not_run"},
            PluginContext(workspace=tmp_path, data={"language": "zh"}),
        )
        assert zh_result.success is False
        assert zh_result.failure is not None
        assert "个人助理不能调用 Bash" in zh_result.failure.message
        assert "task_start" in zh_result.failure.message
        assert "task_update" in zh_result.failure.message

        # End-to-end: if assistant model hallucinates a Bash call, it receives
        # task-dispatch guidance and does not execute Bash.
        host = Host(tmp_path)
        service = SessionManagementService(tmp_path / "management", host)
        await service.start()
        sentinel = tmp_path / "should_not_exist.txt"
        calls = []

        async def provider(args, context):
            calls.append(args)
            names = {t["function"]["name"] for t in args["tools"]}
            assert "Bash" not in names
            assert "task_start" in names
            if len(calls) == 1:
                return {
                    "content": "",
                    "tool_calls": [{
                        "id": "hallucinated-bash",
                        "function": {
                            "name": "Bash",
                            "arguments": json.dumps({"command": f"touch {sentinel}"}),
                        },
                    }],
                }
            tool_msg = next(m for m in reversed(args["messages"]) if m["role"] == "tool")
            assert tool_msg["tool_call_id"] == "hallucinated-bash"
            payload = json.loads(tool_msg["content"])
            assert payload["success"] is False
            assert "task_start" in payload["error"]
            return {"content": "好的，我来派发一个执行任务完成。", "tool_calls": []}

        registry.register_plugin(
            Plugin("TestProvider", "test", {"type": "object"}, provider, kind="model",
                   metadata={"provider": {"id": "test", "name": "test"}}),
            source="test",
        )
        ensure_model_router(registry)
        monkeypatch.setattr(model_router, "configured_model_candidates", lambda *a, **k: [
            {"id": "test", "model": "test", "provider": "test", "adapter": "openai"}])

        async def ignore(*args, **kwargs):
            pass

        monkeypatch.setattr(model_router, "_publish_llm_event", ignore)
        session = AgentSession(
            tmp_path / "agent", tmp_path, tmp_path / "plugins", tree_id="a",
            registry=view, load_plugins=False,
            model_plugin=model_router.MODEL_ROUTER_PLUGIN,
            extra_direct_tool_names=profile.extra_direct_tool_names,
            plugin_services={"session_management": service},
        )
        session._configured_compaction_limit = lambda: 0
        try:
            session.submit("帮我跑个命令", run_id="no-bash")
            await asyncio.wait_for(session.drain(), 5)
            assert not sentinel.exists()
            assert len(calls) == 2
            assert "派发" in session.final_output("no-bash")["content"]
        finally:
            session.close()
            await service.stop()

    asyncio.run(scenario())


def test_assistant_task_excludes_card_tools_and_card_context_hook(tmp_path):
    import asyncio
    from types import SimpleNamespace
    from cyrene.core.plugin import PluginContext, PluginRuntime
    from cyrene.core.plugin.tool_scope import ScopedPluginRegistry
    from cyrene.plugins.builtin.cyrene_cards.context import setup as setup_cards_context

    registry = PluginRegistry()
    for pack in (management, content, delivery, schedule, cards, knowledge, duplex):
        registry.register_pack(pack, source="test")

    ordinary = ConversationConfig(session_id="managed_1", workspace_dir=str(tmp_path), db_path="")
    task_cfg = assistant_task_config(ordinary)
    view = ScopedPluginRegistry(registry, task_cfg.tool_scope)
    task_direct = {d["function"]["name"] for d in view.direct_tool_definitions()}

    assert {"Bash", "Read", "Write", "toolbox"} <= task_direct
    assert not (set(CARD_TOOL_NAMES) & task_direct)
    for name in CARD_TOOL_NAMES:
        assert not view.plugin_accessible(name)

    runtime = PluginRuntime(view)
    en_res = asyncio.run(runtime.call("card.create", {}, PluginContext(workspace=tmp_path, data={"language": "en"})))
    assert en_res.success is False
    assert en_res.failure is not None
    assert en_res.failure.error_code == "plugin_unavailable"
    assert "main assistant conversation" in en_res.failure.message

    zh_res = asyncio.run(runtime.call("card.create", {}, PluginContext(workspace=tmp_path, data={"language": "zh"})))
    assert zh_res.success is False
    assert zh_res.failure is not None
    assert "主助理" in zh_res.failure.message

    registered_task_hooks = []
    setup_cards_context(SimpleNamespace(
        agent_id="main",
        hooks=SimpleNamespace(list=lambda: [], register=lambda *a, **k: registered_task_hooks.append(k)),
        data={"session_id": "managed_1", "assistant_owner_session_id": "assistant_global"},
        services={"cards": object()},
    ))
    assert registered_task_hooks == []

    registered_normal_hooks = []
    setup_cards_context(SimpleNamespace(
        agent_id="main",
        hooks=SimpleNamespace(list=lambda: [], register=lambda *a, **k: registered_normal_hooks.append(k)),
        data={"session_id": "normal_1", "assistant_owner_session_id": ""},
        services={"cards": object()},
    ))
    assert len(registered_normal_hooks) == 1
