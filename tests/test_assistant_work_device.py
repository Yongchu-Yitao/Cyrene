"""Work-device selection, pinned execution, local results and model routing."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from cyrene.plugins.builtin.cyrene_remote import task_execution as transport
from cyrene.plugins.builtin.session_management.remote_host import RemoteAwareHost, select_workspace
from cyrene.plugins.builtin.session_management.store import Store


@pytest.mark.parametrize('value,allowed', [('0.9.2.0', True), ('0.9.2.1', True), ('0.10.0', True),
    ('0.9.1.9', False), ('0.9.2.0rc1', False), ('', False), (None, False), ('unknown', False)])
def test_minimum_version(value, allowed):
    assert transport.compatible_version(value) is allowed


def device(identity='peer', root='/remote/work'):
    return {'device_id': identity, 'display_name': identity,
            'projects': [{'id': 'project', 'name': 'Work', 'workspace_path': root}]}


def test_workspace_paths_are_interpreted_on_the_execution_device():
    assert select_workspace(device(), '/remote/work/sub')['project_id'] == 'project'
    assert select_workspace(device(root=r'C:\Work'), r'C:\Work\sub')['workspace_path'] == r'C:\Work\sub'
    for path in ['/remote/other', '/remote/work-other', '/local/input', '/remote/work/../other']:
        with pytest.raises(ValueError):
            select_workspace(device(), path)


class Repository:
    def __init__(self):
        self.chats = {'assistant': {'id': 'assistant', 'kind': 'personal-assistant', 'projectId': 'assistant-scope',
                                   'model': 'controller-model', 'workDevice': device(), 'createdAt': 'now'}}
    def get(self, key):
        return deepcopy(self.chats.get(key))
    get_metadata = get

    def insert(self, chat):
        self.chats[chat['id']] = deepcopy(chat)
        return deepcopy(chat)
    def mutate_one(self, key, fn):
        if key not in self.chats:
            return None
        fn(self.chats[key])
        return self.get(key)


def host_at(tmp_path):
    repo = Repository()
    service = SimpleNamespace(repository=repo, utc_now_iso=lambda: '2026-11-14T00:00:00Z',
        create_chat=lambda project, title, model='', **kw: {'projectId': project, 'title': title, 'model': model,
                                                           'messages': [], 'createdAt': 'now'})
    port = SimpleNamespace(service=service, run_manager=SimpleNamespace(get=lambda target: None,
        conversation_runtime=SimpleNamespace(context_checkpoint=lambda target: {'status': 'idle'})))
    host = RemoteAwareHost(lambda: port)
    host.task_store = Store(tmp_path / 'tasks.sqlite3')
    return host, repo


def test_new_tasks_snapshot_selection_and_main_assistant_stays_local(tmp_path):
    host, repo = host_at(tmp_path)
    first = host.create('assistant', 'one', 'First', '/remote/work')
    repo.chats['assistant']['workDevice'] = device('second')
    second = host.create('assistant', 'two', 'Second', '/remote/work')
    assert first['workDevice']['device_id'] == 'peer'
    assert second['workDevice']['device_id'] == 'second'
    assert host.create('assistant', 'one', 'Retry', '/remote/work')['workDevice']['device_id'] == 'peer'
    assert host.remote('assistant') is None
    assert host.status('assistant') == 'idle'
    assert not first.get('remoteDeviceIds')


@pytest.mark.asyncio
async def test_remote_delivery_uses_original_device_and_never_local_send(tmp_path, monkeypatch):
    host, repo = host_at(tmp_path)
    chat = host.create('assistant', 'task', 'Task', '/remote/work')
    repo.chats['assistant']['workDevice'] = device('second')
    calls = []
    async def request(peer, command, payload, **kw):
        calls.append((peer, command, payload, kw))
        return {'ok': True, 'accepted': True}
    from cyrene.plugins.builtin.session_management import remote_host
    monkeypatch.setattr(remote_host, 'task_request', lambda: request)
    monkeypatch.setattr('cyrene.plugins.model_catalog.configured_context_limit', lambda owner: 12345)
    payload = {'version': host.version(chat), 'content': 'Execute objective', 'attachments': []}
    assert await host.deliver('assistant', 'task', 'message-1', payload)
    assert calls[0][0:2] == ('peer', 'tasks.deliver')
    assert calls[0][2]['model_context_limit'] == 12345
    assert repo.chats['task']['messages'][0]['content'] == 'Execute objective'
    assert host.status('task') == 'running'
    async def offline(*a, **kw):
        raise ConnectionError('device offline')
    monkeypatch.setattr(remote_host, 'task_request', lambda: offline)
    with pytest.raises(ConnectionError):
        await host.deliver('assistant', 'task', 'message-2', payload)
    assert host.remote('task')['device_id'] == 'peer'


@pytest.mark.asyncio
async def test_results_and_pinned_evidence_survive_device_disconnection(tmp_path, monkeypatch):
    host, repo = host_at(tmp_path)
    host.create('assistant', 'task', 'Task', '/remote/work')
    snapshot = {'ok': True, 'chat_id': 'remote-task', 'status': 'completed',
        'chat': {'messages': [{'id': 'reply', 'role': 'assistant', 'content': 'done'}], 'pendingQuestion': None},
        'checkpoint': {'status': 'completed', 'node_id': 'final'},
        'blocks': {'revision': '1', 'blocks': [{'block_id': 'task:one', 'kind': 'task', 'content': 'evidence'}]},
        'result': {'status': 'completed', 'content': 'done', 'revision': 'r', 'final_reply_node_id': 'reply'},
        'notification': {'status': 'completed', 'node_id': 'final', 'final_reply': 'done'}}
    host.remote_call = AsyncMock(return_value=snapshot)
    monkeypatch.setattr('cyrene.workbench.chat.chat_events.publish_chat_changed', AsyncMock())
    await host.refresh_task('task')
    host.remote_call = AsyncMock(side_effect=ConnectionError('offline'))
    assert repo.chats['task']['messages'][0]['content'] == 'done'
    assert host.latest_result('task', 'final')['content'] == 'done'
    assert host.blocks('task')['blocks'][0]['content'] == 'evidence'
    host.task_store.save_remote_snapshot('task', {'status': 'running'})
    assert host.latest_result('task', 'final')['content'] == 'done'
    assert host.latest_result('task')['status'] == 'running'


@pytest.mark.asyncio
async def test_selection_requires_live_version_feature_grants_and_workspace(monkeypatch):
    peer = {'display_name': 'Peer', 'received_capabilities': list(transport.TASK_GRANTS)}
    monkeypatch.setattr(transport, 'application_plugin_service', lambda name: SimpleNamespace(store=SimpleNamespace(get_peer=lambda _: peer)))
    request = AsyncMock(side_effect=[{'app_version': '0.9.2.0', 'features': {transport.TASK_FEATURE: True}},
                                     {'projects': device()['projects']}])
    monkeypatch.setattr(transport, 'request', request)
    assert (await transport.describe_device('peer'))['version'] == '0.9.2.0'
    request.side_effect = [{'app_version': '0.9.1.9', 'features': {transport.TASK_FEATURE: True}}]
    with pytest.raises(ValueError, match='0.9.2.0'):
        await transport.describe_device('peer')
    peer['received_capabilities'] = ['chat:read']
    request.side_effect = [{'app_version': '0.9.2.0'}]
    with pytest.raises(ValueError, match='授权'):
        await transport.describe_device('peer')


@pytest.mark.asyncio
async def test_model_request_is_bound_to_task_owner_and_uses_local_config(tmp_path, monkeypatch):
    from cyrene.core.plugin import PluginRegistry
    from cyrene.core.plugin.runtime import PluginRuntime
    host, _ = host_at(tmp_path)
    host.create('assistant', 'task', 'Task', '/remote/work')
    host.task_store.register('task', 'assistant')
    host.task_store.save_remote_snapshot('task', {'status': 'running'})
    management = SimpleNamespace(host=host, store=host.task_store)
    monkeypatch.setattr(transport, 'application_plugin_service', lambda _: management)
    monkeypatch.setattr(transport, 'application_plugin_scope', lambda: SimpleNamespace(registry=PluginRegistry(), active_services={}))
    call = AsyncMock(return_value=SimpleNamespace(success=True, value={'text': 'model response'}))
    monkeypatch.setattr(PluginRuntime, 'call', call)
    payload = {'task_id': 'task', 'arguments': {'messages': [{'role': 'user', 'content': 'work'}]}}
    assert (await transport.controller_model('peer', payload))['response']['text'] == 'model response'
    assert call.call_args.args[2].data['session_id'] == 'assistant'
    with pytest.raises(ValueError, match='bound'):
        await transport.controller_model('other-peer', payload)
    host.task_store.save_remote_snapshot('task', {'status': 'completed'})
    with pytest.raises(ValueError, match='active execution'):
        await transport.controller_model('peer', payload)
    host.task_store.pause('task')
    host.port().service.repository.mutate_one('task', lambda c: c.update(workDeviceStopped=True))
    with pytest.raises(ValueError, match='stopped'):
        await transport.controller_model('peer', payload)


@pytest.mark.asyncio
async def test_router_delegates_without_using_remote_model_configuration():
    from cyrene.plugins.model_router import route_model_call
    from cyrene.core.plugin import PluginContext
    delegate = AsyncMock(return_value={'text': 'controller result'})
    result = await route_model_call({'messages': [{'role': 'user', 'content': 'task'}]}, PluginContext(services={'model_delegate': delegate}))
    assert result == {'text': 'controller result'}
    delegate.assert_awaited_once()


@pytest.mark.asyncio
async def test_remote_executor_reuses_task_harness_and_rejects_outside_workspace(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.session_management.host import WorkbenchHost
    from cyrene.plugins.builtin.cyrene_remote import commands
    host, repo = host_at(tmp_path)
    root = tmp_path / 'remote-work'
    root.mkdir()
    port = host.port()
    port.agent_message_admitted = AsyncMock(return_value=False)
    executor = SimpleNamespace(chat=port,
        store=SimpleNamespace(get_peer=lambda _: {'granted_capabilities': list(transport.TASK_GRANTS)}),
        projects=SimpleNamespace(list_projects=AsyncMock(return_value=[{'id': 'project', 'workspacePath': str(root)}])))
    monkeypatch.setattr(commands, '_remote_project_workspace', lambda project: str(root))
    monkeypatch.setattr(transport, 'get_version', lambda: '0.9.2.0')
    delivered = AsyncMock(return_value=True)
    monkeypatch.setattr(WorkbenchHost, 'deliver', delivered)
    payload = {'task_id': 'local-task', 'message_id': 'input', 'content': 'objective', 'workspace_path': str(root),
               'model_context_limit': 64000}
    assert (await transport.execute(executor, 'controller', 'tasks.deliver', payload, 'project'))['accepted']
    target = transport.remote_target('controller', 'local-task')
    assert repo.chats[target]['remoteControllerDeviceId'] == 'controller'
    assert repo.chats[target]['remoteControllerTaskId'] == 'local-task'
    assert repo.chats[target]['remoteModelContextLimit'] == 64000
    assert repo.chats[target]['permissionMode'] == 'auto'
    assert delivered.call_args.args[1:3] == (target, 'input')
    port.agent_message_admitted.return_value = True
    await transport.execute(executor, 'controller', 'tasks.deliver', payload, 'project')
    assert delivered.await_count == 1
    with pytest.raises(ValueError, match='inside'):
        await transport.execute(executor, 'controller', 'tasks.deliver',
                                {**payload, 'task_id': 'outside', 'workspace_path': str(tmp_path)}, 'project')
    assert (await transport.execute(executor, 'stranger', 'tasks.snapshot', {'task_id': 'local-task'}, 'project'))['exists'] is False
    with pytest.raises(ValueError, match='belong'):
        await transport.execute(executor, 'controller', 'tasks.snapshot', {'task_id': 'local-task'}, 'other-project')


@pytest.mark.asyncio
async def test_task_transport_preserves_existing_directional_grants(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.cyrene_remote.control import RemoteControlStore, RemoteGateway, InMemoryRemoteRelay
    monkeypatch.setenv('CYRENE_REMOTE_KEYRING', '0')
    controller = RemoteControlStore(str(tmp_path / 'controller.db'))
    peer = RemoteControlStore(str(tmp_path / 'peer.db'))
    for store in (controller, peer):
        store.update_settings(enabled=True, relay_url='', device_name='test')
    invitation = peer.create_pairing_invitation(project_scopes=['project'])
    accepted = controller.accept_pairing_invitation(invitation['invitation'])
    peer.complete_pairing_response(accepted['response'])
    relay = InMemoryRemoteRelay()
    received = []
    async def handler(sender, command, payload, project_id):
        received.append((sender, command, project_id))
        return {'ok': True, 'accepted': True}
    a = RemoteGateway(controller, relay, handler)
    b = RemoteGateway(peer, relay, handler)
    await a.start()
    await b.start()
    try:
        response = await a.request(peer.identity.device_id, command='tasks.deliver', project_id='project', payload={'task_id': 'task'})
        assert response['accepted']
        assert received[-1][1:] == ('tasks.deliver', 'project')
        with pytest.raises(PermissionError):
            await a.request(peer.identity.device_id, command='tasks.deliver', project_id='unshared')
        # Model callbacks are device-bound in the handler, not a broad reverse project grant.
        assert (await b.request(controller.identity.device_id, command='tasks.model', payload={'task_id': 'task'}))['ok']
        peer.update_peer_grant(controller.identity.device_id, capabilities=[], project_scopes=[])
        denied = await a.request(peer.identity.device_id, command='tasks.deliver', project_id='project')
        assert denied['ok'] is False
    finally:
        await a.stop()
        await b.stop()


@pytest.mark.asyncio
async def test_connection_retries_three_times_then_pauses_input_and_asks_once(tmp_path, monkeypatch):
    import json
    from cyrene.plugins.builtin.session_management import remote_host
    from cyrene.plugins.builtin.session_management.service import SessionManagementService
    host, _ = host_at(tmp_path)
    service = SessionManagementService(tmp_path / 'service', host)
    chat = host.create('assistant', 'task', 'Task', '/remote/work')
    service.store.register('task', 'assistant')
    service.store.enqueue('assistant', 'task', 'input', {
        'version': host.version(chat), 'content': 'objective', 'attachments': []})
    request = AsyncMock(side_effect=ConnectionError('offline'))
    sleep = AsyncMock()
    monkeypatch.setattr(remote_host, 'task_request', lambda: request)
    monkeypatch.setattr(remote_host.asyncio, 'sleep', sleep)
    monkeypatch.setattr('cyrene.plugins.model_catalog.configured_context_limit', lambda _: 32768)
    row = service.store.pending()[0]
    await service._deliver_message(row)
    assert request.await_count == 4  # initial attempt + three retries
    assert sleep.await_count == 3
    assert all(call.args[0] == 'peer' for call in request.call_args_list)
    assert service.store.message('input')['status'] == 'queued'
    assert service.store.session('task')['paused'] == 1
    notifications = service.store.notifications()
    assert len(notifications) == 1
    payload = json.loads(notifications[0]['payload'])
    assert payload['event']['recovery_action'] == 'ask_user'
    assert payload['event']['work_device']['device_id'] == 'peer'
    assert payload['event']['execution_state'] == 'unknown'
    host.port().dispatch_agent_message = AsyncMock()
    assert await host.notify('assistant', 'task', notifications[0]['id'], payload)
    text = host.port().dispatch_agent_message.call_args.args[1]
    assert 'Promptly call ask_user' in text
    assert 'does not prove the remote task stopped' in text
    service.store.acknowledge(notifications[0]['id'])
    # An error string changing, or reopening the durable store, must not repeat the question.
    service.store = Store(service.store.path)
    service.work_device_unavailable('assistant', 'task', 'connection timed out')
    assert service.store.notifications() == []
    # Reconnection clears only outage deduplication, not the user's paused queue.
    request.side_effect = None
    request.return_value = {'ok': True}
    await host.remote_call('task', 'tasks.snapshot')
    assert host.cached('task', 'connection_notice')['active']
    host.recovered('task')  # Only a confirmed snapshot/operation establishes recovery.
    assert service.store.session('task')['paused'] == 1
    service.work_device_unavailable('assistant', 'task', 'new outage')
    assert len(service.store.notifications()) == 1
    assert service.store.notifications()[0]['id'] != notifications[0]['id']


@pytest.mark.asyncio
async def test_reconnection_during_retry_does_not_notify_user(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.session_management import remote_host
    host, _ = host_at(tmp_path)
    host.create('assistant', 'task', 'Task', '/remote/work')
    request = AsyncMock(side_effect=[ConnectionError('offline'), TimeoutError(),
                                    ConnectionError('offline'), {'ok': True, 'accepted': True}])
    monkeypatch.setattr(remote_host, 'task_request', lambda: request)
    monkeypatch.setattr(remote_host.asyncio, 'sleep', AsyncMock())
    result = await host.remote_call('task', 'tasks.deliver', {'message_id': 'same-input'}, key='same-key')
    assert result['accepted']
    assert request.await_count == 4
    assert all(call == request.call_args_list[0] for call in request.call_args_list)
    assert not host.task_store.notifications()
    request.reset_mock(side_effect=True)
    request.side_effect = ValueError('permission denied')
    with pytest.raises(ValueError, match='permission denied'):
        await host.remote_call('task', 'tasks.deliver')
    assert request.await_count == 1


@pytest.mark.asyncio
async def test_monitoring_disconnect_notifies_without_claiming_task_stopped(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.session_management import remote_host
    from cyrene.plugins.builtin.session_management.service import SessionManagementService
    now = 100
    monkeypatch.setattr(remote_host, "monotonic", lambda: now)
    host, _ = host_at(tmp_path)
    seen = {"peer": "old"}
    monkeypatch.setattr(host, "_peer_last_seen", seen.get)
    service = SessionManagementService(tmp_path / 'service', host)
    host.create('assistant', 'task', 'Task', '/remote/work')
    service.store.register('task', 'assistant')
    service.store.save_remote_snapshot('task', {'status': 'running', 'checkpoint': {'node_id': 'last'}})
    host.refresh_task = AsyncMock(side_effect=ConnectionError('three retries exhausted'))
    service.notify_tasks = AsyncMock()
    for count, delay in enumerate((5, 15, 60, 60), start=1):
        assert await host.refresh_remote(service)
        now += delay - 1
        assert await host.refresh_remote(service)
        assert host.refresh_task.await_count == service.notify_tasks.await_count == count
        now += 1
    assert host.status('task') == 'running'
    assert host.checkpoint('task')['node_id'] == 'last'
    assert len(service.store.notifications()) == 1
    # A newly seen peer bypasses the cooldown. Success restores normal polling.
    now -= 1
    seen["peer"] = "reconnected"
    host.refresh_task = AsyncMock()
    await host.refresh_remote(service)
    await host.refresh_remote(service)
    assert host.refresh_task.await_count == 2


@pytest.mark.asyncio
async def test_device_inventory_is_local_and_keeps_offline_registered_peers(monkeypatch):
    settings = {'enabled': True, 'device_name': 'Mac', 'peers': [
        {'device_id': 'offline', 'display_name': 'Windows'}, {'device_id': 'online', 'display_name': 'Ubuntu'}]}
    remote = SimpleNamespace(projection=SimpleNamespace(settings=AsyncMock(return_value=settings)))
    monkeypatch.setattr(transport, 'application_plugin_service', lambda _: remote)
    probe = AsyncMock(side_effect=AssertionError('Inventory must not contact peers'))
    monkeypatch.setattr(transport, 'describe_device', probe)
    result = await transport.task_devices()
    assert [peer['device_id'] for peer in result['peers']] == ['offline', 'online']
    probe.assert_not_awaited()
    assert all(peer['task_state'] == 'checking' for peer in result['peers'])


@pytest.mark.asyncio
async def test_device_probe_bounds_entire_transport_and_marks_timeout_offline(monkeypatch):
    import asyncio
    cancelled = asyncio.Event()
    async def stuck_request(*args, **kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    peer = {'display_name': 'Windows', 'received_capabilities': list(transport.TASK_GRANTS)}
    monkeypatch.setattr(transport, 'application_plugin_service', lambda _: SimpleNamespace(store=SimpleNamespace(get_peer=lambda _: peer)))
    monkeypatch.setattr(transport, 'DEVICE_CHECK_TIMEOUT', 0.02)
    monkeypatch.setattr(transport, 'request', stuck_request)
    result = await asyncio.wait_for(transport.check_task_device('offline'), timeout=0.5)
    assert result == {'device_id': 'offline', 'task_eligible': False, 'task_state': 'offline', 'task_error': '离线'}
    assert cancelled.is_set()


@pytest.mark.asyncio
async def test_offline_device_without_grants_is_still_shown_offline(monkeypatch):
    monkeypatch.setattr(transport, 'application_plugin_service', lambda _: SimpleNamespace(store=SimpleNamespace(get_peer=lambda _: {'display_name': 'Offline'})))
    monkeypatch.setattr(transport, 'request', AsyncMock(side_effect=ConnectionError('offline')))
    assert (await transport.check_task_device('peer'))['task_state'] == 'offline'

@pytest.mark.asyncio
async def test_model_start_reads_selected_device_from_chat_metadata():
    from cyrene.plugins.builtin.session_management.context import setup_work_device_context

    host = SimpleNamespace(chat_metadata=Mock(side_effect=[{}, {"workDevice": device()}]))
    hooks = Mock()
    hooks.list.return_value = []
    context = SimpleNamespace(
        data={"personal_assistant": True, "session_id": "assistant"}, tree_id="tree",
        tree=SimpleNamespace(get_path=lambda *_: []), hooks=hooks,
        services={"session_management": SimpleNamespace(host=host)},
    )
    setup_work_device_context(context)
    mount = hooks.register.call_args.args[1]
    event = SimpleNamespace(payload={"node_id": "leaf"})
    assert '"device_id": "local"' in (await mount(event))["context"]
    assert '"device_id": "peer"' in (await mount(event))["context"]
    assert [call.args for call in host.chat_metadata.call_args_list] == [("assistant",), ("assistant",)]


def test_remote_aware_host_create_matches_workbench_host_signature_and_forwards_boost_kwargs(tmp_path):
    import inspect
    from cyrene.plugins.builtin.session_management.host import WorkbenchHost

    base_params = set(inspect.signature(WorkbenchHost.create).parameters)
    sub_params = set(inspect.signature(RemoteAwareHost.create).parameters)
    assert base_params.issubset(sub_params)

    host, repo = host_at(tmp_path)
    workspace = tmp_path / "local-ws"
    workspace.mkdir()
    repo.chats["local_owner"] = {
        "id": "local_owner",
        "kind": "chat",
        "projectId": "proj_1",
        "model": "deepseek-v4.1-flash",
        "permissionMode": "auto",
        "reasoningEffort": "high",
        "modelSelectionId": "sel_1",
        "createdAt": "now",
    }

    # Local Boost worker with builtin executor (exact path triggered by boost_dispatch)
    builtin_binding = {
        "installationId": "agent_cyrene_builtin",
        "agentId": "cyrene",
        "displayName": "Cyrene",
        "version": "1.0.0",
        "driver": "cyrene_builtin",
        "protocolVersion": 1,
    }
    local_worker = host.create(
        "local_owner",
        "managed_local_builtin",
        "[Group] UI",
        str(workspace),
        permission_mode="auto",
        reasoning_effort="high",
        boost_group_id="boost_1",
        boost_task_key="ui",
        executor_id="cyrene",
        agent_binding=builtin_binding,
        permission_policy="auto_in_worktree",
    )
    assert local_worker["boostGroupId"] == "boost_1"
    assert local_worker["boostTaskKey"] == "ui"
    assert local_worker["executorId"] == "cyrene"
    assert local_worker["permissionPolicy"] == "auto_in_worktree"
    assert local_worker["modelSelectionId"] == "sel_1"

    # Local Boost worker with external ACP agent binding + config values
    external_binding = {
        "installationId": "agent_codex",
        "agentId": "codex-acp",
        "displayName": "Codex",
        "version": "1.0.0",
        "driver": "acp_stdio",
        "protocolVersion": 1,
    }
    ext_worker = host.create(
        "local_owner",
        "managed_local_ext",
        "[Group] Impl",
        str(workspace),
        boost_group_id="boost_1",
        boost_task_key="impl",
        executor_id="codex-acp",
        agent_binding=external_binding,
        acp_config_values={"model": "gpt-5"},
        permission_policy="auto_read_only",
    )
    assert ext_worker["executorId"] == "codex-acp"
    assert ext_worker["permissionPolicy"] == "auto_read_only"
    assert ext_worker["agent"]["agentId"] == "codex-acp"
    assert ext_worker["agentConfigValues"] == {"model": "gpt-5"}

    # Remote work device accepts builtin executor metadata and rejects external ACP binding
    remote_worker = host.create(
        "assistant",
        "managed_remote_builtin",
        "[Group] Remote",
        "/remote/work",
        boost_group_id="boost_2",
        boost_task_key="api",
        executor_id="cyrene",
        agent_binding=builtin_binding,
        permission_policy="auto_in_worktree",
    )
    assert remote_worker["workDevice"]["device_id"] == "peer"
    assert remote_worker["executorId"] == "cyrene"
    assert remote_worker["permissionPolicy"] == "auto_in_worktree"

    with pytest.raises(ValueError, match="外部 Agent"):
        host.create(
            "assistant",
            "managed_remote_ext",
            "[Group] Remote Ext",
            "/remote/work",
            executor_id="codex-acp",
            agent_binding=external_binding,
        )


@pytest.mark.asyncio
async def test_assistant_context_includes_cache_stable_paired_devices(monkeypatch):
    from cyrene.plugins.builtin.session_management.context import setup_work_device_context

    peers = [
        {
            "device_id": "dev_win",
            "display_name": "Desktop",
            "last_seen_at": "2027-01-01T12:00:00Z",
            "revoked_at": "",
            "signing_public_key": "SECRET_SHOULD_NOT_APPEAR",
            "received_capabilities": list(transport.TASK_GRANTS),
            "received_project_scopes": ["proj_win"],
        },
        {
            "device_id": "dev_revoked",
            "display_name": "OldPhone",
            "revoked_at": "2026-11-22T00:00:00Z",
            "received_capabilities": list(transport.TASK_GRANTS),
            "received_project_scopes": ["proj_old"],
        },
    ]
    remote_svc = SimpleNamespace(store=SimpleNamespace(list_peers=lambda: peers))
    monkeypatch.setattr("cyrene.core.plugin.application_plugin_service", lambda name: remote_svc if name == "remote" else None)

    host = SimpleNamespace(chat_metadata=Mock(return_value={}))
    hooks = Mock()
    hooks.list.return_value = []
    mounted_nodes = []

    def get_path(_tree_id, _node_id):
        return list(mounted_nodes)

    context = SimpleNamespace(
        data={"personal_assistant": True, "session_id": "assistant"},
        tree_id="tree",
        tree=SimpleNamespace(get_path=get_path),
        hooks=hooks,
        services={"session_management": SimpleNamespace(host=host)},
    )
    setup_work_device_context(context)
    mount = hooks.register.call_args.args[1]
    event = SimpleNamespace(payload={"node_id": "leaf"})

    first = await mount(event)
    assert "Desktop" in first["context"]
    assert "dev_win" in first["context"]
    assert "OldPhone" not in first["context"]
    assert "SECRET_SHOULD_NOT_APPEAR" not in first["context"]
    assert "12:00:00Z" not in first["context"]  # cache-stable: no ticking timestamp
    assert "remote_devices_status" in first["context"]
    assert "work_device_transfer" in first["context"]

    # Advancing last_seen_at must NOT bust the reference context cache.
    mounted_nodes.append(SimpleNamespace(value={"role": "context", "context_kind": "assistant_work_device", "content": first["context"]}))
    peers[0]["last_seen_at"] = "2027-01-01T12:05:00Z"
    assert await mount(event) == {}


@pytest.mark.asyncio
async def test_remote_devices_status_reports_live_online_and_offline_peers(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.cyrene_remote.services import RemoteControlApplicationService
    from cyrene.plugins.builtin.session_management.service import SessionManagementService

    host, repo = host_at(tmp_path)
    repo.chats["assistant"]["workDevice"] = None
    service = SessionManagementService(tmp_path / "svc", host)
    settings = {
        "enabled": True,
        "device_name": "MacBook",
        "peers": [
            {"device_id": "dev_win", "display_name": "Desktop", "lan_address": "100.100.8.4:37841", "last_seen_at": "now", "revoked_at": "", "received_project_scopes": ["p1"]},
            {"device_id": "dev_ubu", "display_name": "Desktop-Ubuntu", "lan_address": "100.100.8.2:37842", "last_seen_at": "old", "revoked_at": "", "received_project_scopes": ["p2"]},
        ],
    }
    remote_svc = RemoteControlApplicationService(None, SimpleNamespace(settings=AsyncMock(return_value=settings)))
    monkeypatch.setattr("cyrene.core.plugin.application_plugin_service", lambda name: remote_svc if name == "remote" else None)

    async def fake_check(device_id):
        if device_id == "dev_win":
            return {
                "device_id": "dev_win", "display_name": "Desktop", "version": "0.9.5.4",
                "projects": [{"id": "p1", "name": "Cyrene", "workspace_path": r"C:\Work"}],
                "file_transfer_capable": True, "task_eligible": True, "task_state": "online", "task_error": "",
            }
        return {"device_id": device_id, "task_eligible": False, "task_state": "offline", "task_error": "离线"}

    monkeypatch.setattr(transport, "check_task_device", fake_check)
    result = await service.remote_devices_status("assistant")
    assert result["remote_enabled"] is True
    assert result["selected_work_device"]["device_id"] == "local"
    by_id = {item["device_id"]: item for item in result["devices"]}
    assert by_id["dev_win"]["online"] is True
    assert by_id["dev_win"]["version"] == "0.9.5.4"
    assert by_id["dev_win"]["file_transfer_capable"] is True
    assert by_id["dev_ubu"]["online"] is False


@pytest.mark.asyncio
async def test_remote_work_device_chunked_large_file_transfer_and_task_files(tmp_path, monkeypatch):
    from cyrene.plugins.builtin.cyrene_remote.services import RemoteControlApplicationService
    import hashlib
    from cyrene.plugins.builtin.cyrene_remote.control import RemoteControlStore, RemoteGateway, InMemoryRemoteRelay
    from cyrene.plugins.builtin.cyrene_remote.commands import RemoteCommandExecutor
    from cyrene.plugins.builtin.session_management import remote_host, service as sm_service_mod
    from cyrene.plugins.builtin.session_management.service import SessionManagementService

    monkeypatch.setenv("CYRENE_REMOTE_KEYRING", "0")
    monkeypatch.setattr(transport, "TASK_TRANSFER_CHUNK_BYTES", 64 * 1024)

    controller_store = RemoteControlStore(str(tmp_path / "controller.db"))
    peer_store = RemoteControlStore(str(tmp_path / "peer.db"))
    for store, name in ((controller_store, "Mac"), (peer_store, "Desktop")):
        store.update_settings(enabled=True, relay_url="", device_name=name)

    # Grant ONLY TASK_GRANTS (no workspace_file:write!) to verify tasks.file.* works out of the box.
    invitation = peer_store.create_pairing_invitation(
        capabilities=sorted(transport.TASK_GRANTS),
        project_scopes=["proj_remote"],
    )
    accepted = controller_store.accept_pairing_invitation(invitation["invitation"])
    peer_store.complete_pairing_response(accepted["response"])

    remote_ws = tmp_path / "remote_workspace"
    remote_ws.mkdir()
    local_ws = tmp_path / "local_workspace"
    local_ws.mkdir()

    peer_executor = RemoteCommandExecutor(
        store=peer_store,
        projects=SimpleNamespace(list_projects=AsyncMock(return_value=[{"id": "proj_remote", "name": "Work", "workspacePath": str(remote_ws)}])),
    )
    relay = InMemoryRemoteRelay()
    ctrl_gw = RemoteGateway(controller_store, relay, AsyncMock(return_value={"ok": True}))
    peer_gw = RemoteGateway(peer_store, relay, peer_executor)
    await ctrl_gw.start()
    await peer_gw.start()

    try:
        remote_app = RemoteControlApplicationService(
            controller_store, None, SimpleNamespace(gateway=ctrl_gw)
        )
        monkeypatch.setattr("cyrene.core.plugin.application_plugin_service", lambda name: remote_app if name == "remote" else None)
        monkeypatch.setattr(transport, "application_plugin_service", lambda name: remote_app if name == "remote" else None)

        work_dev = {
            "device_id": peer_store.identity.device_id,
            "display_name": "Desktop",
            "version": "0.9.5.4",
            "features": {"assistant_tasks_v1": True, "task_file_transfer_v1": True},
            "projects": [{"id": "proj_remote", "name": "Work", "workspace_path": str(remote_ws)}],
        }
        host, repo = host_at(tmp_path)
        repo.chats["assistant"]["workDevice"] = work_dev
        service = SessionManagementService(tmp_path / "sm", host)

        # 1. Direct upload of a multi-chunk file (~180 KiB -> 3 chunks) via work_device_transfer.
        src_file = local_ws / "Cyrene-installer.exe"
        raw_bytes = (b"MZ-CYRENE-CHUNK-" * 12000)  # 192,000 bytes
        src_file.write_bytes(raw_bytes)
        expected_sha = hashlib.sha256(raw_bytes).hexdigest()

        up = await service.transfer_work_device_file(
            "assistant",
            {"direction": "upload", "local_path": str(src_file), "remote_path": "updates/Cyrene-installer.exe"},
            str(local_ws),
        )
        assert up["ok"] is True
        assert up["protocol"] == "tasks.file"
        assert up["size"] == len(raw_bytes)
        assert up["sha256"] == expected_sha
        remote_dest = remote_ws / "updates" / "Cyrene-installer.exe"
        assert remote_dest.read_bytes() == raw_bytes

        # Path traversal outside remote shared workspace must be rejected.
        with pytest.raises(ValueError):
            await service.transfer_work_device_file(
                "assistant",
                {"direction": "upload", "local_path": str(src_file), "remote_path": "../escape.exe"},
                str(local_ws),
            )

        # 2. Direct download back to local controller with SHA-256 verification.
        pulled = local_ws / "pulled-installer.exe"
        down = await service.transfer_work_device_file(
            "assistant",
            {"direction": "download", "remote_path": "updates/Cyrene-installer.exe", "local_path": str(pulled)},
            str(local_ws),
        )
        assert down["ok"] is True
        assert down["protocol"] == "tasks.file"
        assert down["sha256"] == expected_sha
        assert pulled.read_bytes() == raw_bytes

        # 3. Large file attached via task_start(files=[...]) streams automatically instead of failing 20 MiB limit.
        monkeypatch.setattr(sm_service_mod, "MAX_FILE_BYTES", 1024)
        monkeypatch.setattr("cyrene.plugins.model_catalog.configured_context_limit", lambda _: 32768)
        delivered_payloads = []

        async def intercept_task_request(device_id, command, payload=None, **kw):
            if command == "tasks.deliver":
                delivered_payloads.append(payload)
                return {"ok": True, "accepted": True}
            return await transport.request(device_id, command, payload, **kw)

        monkeypatch.setattr(remote_host, "task_request", lambda: intercept_task_request)
        host.create("assistant", "task_large", "Install", str(remote_ws))
        service.store.register("task_large", "assistant")
        enqueued = await service._enqueue(
            "assistant",
            "task_large",
            {"message": "Run installer", "files": [str(src_file)]},
            "k-large",
            str(local_ws),
        )
        assert enqueued["status"] == "queued"
        row = service.store.pending(target="task_large")[0]
        await service._deliver_message(row)
        assert len(delivered_payloads) == 1
        assert "[Transferred input files on this work device]" in delivered_payloads[0]["content"]
        assert expected_sha in delivered_payloads[0]["content"]
        incoming_files = list((remote_ws / ".cyrene" / "incoming").glob("*Cyrene-installer.exe"))
        assert len(incoming_files) == 1
        assert incoming_files[0].read_bytes() == raw_bytes

        # 4. Automatic fallback to legacy files.upload.* when talking to an un-upgraded 0.9.2.0 peer.
        fallback_calls = []

        async def legacy_peer_sender(device_id, command, payload=None, **kw):
            fallback_calls.append(command)
            if command.startswith("tasks.file."):
                raise ValueError("远程操作未获授权。")
            if command == "files.upload.begin":
                return {"ok": True, "transfer_id": payload["transfer_id"], "offset": 0, "chunk_bytes": 64 * 1024, "state": "active"}
            if command == "files.upload.chunk":
                return {"ok": True, "offset": payload["offset"], "next_offset": payload["offset"] + len(raw_bytes) if payload["offset"] + 64 * 1024 >= len(raw_bytes) else payload["offset"] + 64 * 1024}
            if command == "files.upload.commit":
                return {"ok": True, "path": "legacy/Cyrene-installer.exe", "size": len(raw_bytes), "sha256": expected_sha, "committed": True}
            raise AssertionError(f"Unexpected command {command}")

        legacy_dev = {**work_dev, "version": "0.9.2.0", "features": {"assistant_tasks_v1": True}}
        fb = await transport.upload_work_device_file(
            legacy_dev,
            src_file,
            "legacy/Cyrene-installer.exe",
            project_id="proj_remote",
            request_fn=legacy_peer_sender,
        )
        assert fb["ok"] is True
        assert fb["protocol"] == "files.upload"
        assert fallback_calls[0] == "tasks.file.begin"
        assert "files.upload.begin" in fallback_calls
        assert "files.upload.commit" in fallback_calls
    finally:
        await ctrl_gw.stop()
        await peer_gw.stop()
