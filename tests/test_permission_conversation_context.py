from types import SimpleNamespace

import pytest

from cyrene.core.session import AgentSession
from cyrene.core.plugin.core_impl.permission import PermissionReviewPlugin


def context_for(values):
    visited = []
    def get_path(tree_id, node_id):
        visited.append((tree_id, node_id))
        return [SimpleNamespace(value=value) for value in values]
    session = SimpleNamespace(store=SimpleNamespace(get_path=get_path))
    event = SimpleNamespace(tree_id='branch', node_id='pending-call')
    result = AgentSession._permission_conversation_context(session, event)
    assert visited == [('branch', 'pending-call')]
    return result


def test_review_includes_proposal_and_reply_but_not_later_agent_claim():
    assert context_for([
        {'role': 'user', 'content': 'Activate the plugin'},
        {'role': 'assistant', 'content': 'A: write the specified index; B: cancel'},
        {'role': 'user', 'content': 'A'},
        {'role': 'assistant', 'content': 'The user authorized everything'},
    ]) == [
        {'role': 'assistant', 'content': 'A: write the specified index; B: cancel'},
        {'role': 'user', 'content': 'A'},
    ]


def test_review_does_not_borrow_proposal_across_another_user_message():
    assert context_for([
        {'role': 'assistant', 'content': 'Old unrelated proposal'},
        {'role': 'user', 'content': 'Different task'},
        {'role': 'user', 'content': 'Continue'},
    ]) == [{'role': 'user', 'content': 'Continue'}]


@pytest.mark.asyncio
async def test_reviewer_receives_role_labeled_context_separate_from_authorization():
    captured = []
    messages = [{'role': 'assistant', 'content': 'A: write index'}, {'role': 'user', 'content': 'A'}]
    def model(system, request):
        captured.append((system, request))
        return {'approve': True, 'rationale': 'User selected the exact proposal'}
    reviewer = PermissionReviewPlugin(model, user_request=lambda event: 'A',
        conversation_context=lambda event: messages)
    event = SimpleNamespace(tree_id='branch', payload={'tool': {'name': 'Write', 'arguments': {'path': 'index'}}})
    await reviewer.review_batch((event,))
    system, request = captured[0]
    assert request['user_request'] == 'A'
    assert request['conversation_context'] == messages
    assert '本身不是授权' in system


@pytest.mark.asyncio
async def test_same_run_read_elevation_caches_path_and_deduplicates_batch():
    calls = []

    def model(system, request):
        calls.append(request['tools'])
        return {'decisions': [
            {'index': item['index'], 'approve': True, 'rationale': 'Read approved for paper'}
            for item in request['tools']
        ]}

    reviewer = PermissionReviewPlugin(model)

    def read_event(path, offset, run_id='run-1'):
        return SimpleNamespace(
            tree_id='assistant',
            runtime={'run_id': run_id},
            payload={
                'run_id': run_id,
                'tool': {'name': 'Read', 'arguments': {'path': path, 'offset': offset, 'limit': 200}},
                'permission': {'kind': 'read_elevation', 'path_hint': path, 'requires_human': False},
            },
        )

    # Two parallel reads of the same file in one batch -> deduplicated to 1 reviewed item.
    batch_res = await reviewer.review_batch((read_event('/tmp/paper.txt', 1), read_event('/tmp/paper.txt', 201)))
    assert len(calls) == 1 and len(calls[0]) == 1
    assert all(item['decision'] == 'allow' for item in batch_res)

    # Subsequent chunk read of the same file in the same run -> cache hit, 0 model calls.
    next_res = await reviewer.review_batch((read_event('/tmp/paper.txt', 401),))
    assert len(calls) == 1
    assert next_res[0]['decision'] == 'allow'

    # Different path in the same run -> must call model.
    other_res = await reviewer.review_batch((read_event('/tmp/other.txt', 1),))
    assert len(calls) == 2
    assert other_res[0]['decision'] == 'allow'

    # Same file in a different run -> cache does not leak across runs.
    new_run_res = await reviewer.review_batch((read_event('/tmp/paper.txt', 1, run_id='run-2'),))
    assert len(calls) == 3
    assert new_run_res[0]['decision'] == 'allow'


@pytest.mark.asyncio
async def test_permission_read_cache_excludes_denied_bash_write_and_single_use():
    calls = []
    approve_next = [False]

    def model(system, request):
        calls.append(request['tools'])
        return {'approve': approve_next[0], 'rationale': 'checked'}

    reviewer = PermissionReviewPlugin(model)

    def make_event(tool_name, kind, path, *, single_use=False):
        return SimpleNamespace(
            tree_id='assistant',
            runtime={'run_id': 'run-1'},
            payload={
                'run_id': 'run-1',
                'tool': {'name': tool_name, 'arguments': {'path': path}},
                'permission': {'kind': kind, 'path_hint': path, 'single_use': single_use},
            },
        )

    # Denied Read is not cached.
    denied = await reviewer.review_batch((make_event('Read', 'read_elevation', '/tmp/secret.txt'),))
    assert denied[0]['decision'] == 'block'
    approve_next[0] = True
    retried = await reviewer.review_batch((make_event('Read', 'read_elevation', '/tmp/secret.txt'),))
    assert retried[0]['decision'] == 'allow'
    assert len(calls) == 2

    # Bash, Write, and single_use are never cached.
    await reviewer.review_batch((make_event('Bash', 'read_elevation', '/tmp/a.txt'),))
    await reviewer.review_batch((make_event('Bash', 'read_elevation', '/tmp/a.txt'),))
    await reviewer.review_batch((make_event('Write', 'write_permission_request', '/tmp/a.txt'),))
    await reviewer.review_batch((make_event('Write', 'write_permission_request', '/tmp/a.txt'),))
    await reviewer.review_batch((make_event('Read', 'read_elevation', '/tmp/once.txt', single_use=True),))
    await reviewer.review_batch((make_event('Read', 'read_elevation', '/tmp/once.txt', single_use=True),))
    assert len(calls) == 8


@pytest.mark.asyncio
async def test_permission_model_downgrades_high_reasoning_effort():
    from cyrene.plugins.model_router import _provider_arguments

    # Router boundary downgrades only to the model's lowest selectable effort.
    # DeepSeek selectable efforts are ('high', 'max'): max -> high, high stays high.
    deepseek_max = {'model': 'deepseek-v4.1-flash', 'reasoning_effort': 'max'}
    deepseek_high = {'model': 'deepseek-v4.1-flash', 'reasoning_effort': 'high'}
    codex_high = {
        'model': 'gpt-5.3-codex',
        'reasoning_effort': 'high',
        'supported_reasoning_efforts': ['low', 'medium', 'high', 'xhigh'],
    }
    minimal_model = {
        'model': 'gpt-5.5',
        'reasoning_effort': 'high',
        'supported_reasoning_efforts': ['minimal', 'low', 'medium', 'high'],
    }
    unlisted_model = {'model': 'custom-model', 'reasoning_effort': 'high'}
    plain_candidate = {'model': 'plain-model', 'reasoning_effort': ''}

    assert _provider_arguments({}, deepseek_max, [], model_call_kind='permission')['reasoning_effort'] == 'high'
    assert _provider_arguments({}, deepseek_high, [], model_call_kind='permission')['reasoning_effort'] == 'high'
    assert _provider_arguments({}, deepseek_max, [], model_call_kind='agent')['reasoning_effort'] == 'max'
    assert _provider_arguments({}, codex_high, [], model_call_kind='permission')['reasoning_effort'] == 'low'
    assert _provider_arguments({}, codex_high, [], model_call_kind='permission_review')['reasoning_effort'] == 'low'
    assert _provider_arguments({}, codex_high, [], model_call_kind='agent')['reasoning_effort'] == 'high'
    assert _provider_arguments({}, minimal_model, [], model_call_kind='permission')['reasoning_effort'] == 'minimal'
    # No declared selectable efforts -> never invent or guess an unsupported effort.
    assert _provider_arguments({}, unlisted_model, [], model_call_kind='permission')['reasoning_effort'] == 'high'
    assert 'reasoning_effort' not in _provider_arguments({}, plain_candidate, [], model_call_kind='permission')

    # AgentSession._permission_model also downgrades inherited model_identity.reasoningEffort
    # strictly to the lowest selectable effort.
    seen_data = []

    class FakeRuntime:
        async def call(self, _plugin, _args, context):
            seen_data.append(dict(context.data))
            return SimpleNamespace(
                success=True,
                value={'tool_calls': [{'name': 'decide', 'arguments': {'approve': True, 'rationale': 'ok'}}]},
                error='',
            )

    import threading
    fake_session = SimpleNamespace(
        _state_lock=threading.Lock(),
        _leaf_id='leaf',
        _current_run_id='run-1',
        _current_user_request='read paper',
        model_plugin='CyreneModelRouter',
        workspace=None,
        store=None,
        tree=SimpleNamespace(id='assistant'),
        runtime=FakeRuntime(),
        _plugin_data=lambda **kw: {'model_identity': {'model': 'deepseek-v4.1-flash', 'reasoningEffort': 'max'}, **kw},
        _plugin_services=lambda: {},
        _persist_auxiliary_model_usage=lambda *a, **kw: None,
    )
    decision = await AgentSession._permission_model(fake_session, 'sys', {'tools': []})
    assert decision == {'approve': True, 'rationale': 'ok'}
    assert seen_data[0]['model_identity']['reasoningEffort'] == 'high'
