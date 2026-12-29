"""Task-local conversation history across repeated real session transitions."""
from copy import deepcopy
import json

import pytest

from cyrene.core.hook import TURN_START
from cyrene.core.plugin import Plugin, PluginPack
from cyrene.core.context.tasks import ARGUMENT_PREVIEW_CHARS, historical_assistant, saved_messages
from test_task_contexts import make_session, run


def test_round_trip_restores_order_without_other_task_prose_or_results(tmp_path):
    inputs = []
    ids = {}
    payload = 'A argument prefix ' + 'x' * 800 + 'ARGUMENT_TAIL'

    async def echo(arguments, context):
        return 'RESULT_SECRET_' + arguments['task']

    async def turn_hint(event):
        return {'context': 'hint/' + event.payload['run_id']}

    async def model(arguments, context):
        inputs.append(deepcopy(arguments['messages']))
        index = len(inputs)
        active = context.services['task_contexts'].read()['active']
        if index == 1:
            ids['a'] = active
            return {'content': 'A intro', 'tool_calls': [
                {'id': 'a-tool', 'name': 'Echo', 'arguments': {'task': 'A', 'payload': payload}}]}
        if index == 2:
            assert 'RESULT_SECRET_A' in str(arguments['messages'])
            assert 'ARGUMENT_TAIL' in str(arguments['messages'])
            return {'content': 'A conclusion'}
        if index in {3, 6, 9}:
            return {'content': '', 'tool_calls': [
                {'id': f'pause-{index}', 'name': 'switch_context',
                 'arguments': {'context_id': None, 'unload': True, 'summary': 'unfinished; continue later'}}]}
        if index == 4:
            assert 'A intro' not in str(arguments['messages'])
            assert 'A original request' not in str(arguments['messages'])
            assert 'RESULT_SECRET_A' not in str(arguments['messages'])
            assert 'hint/run-0' not in str(arguments['messages'])
            assert 'B original request\n\nhint/run-1' in [m['content'] for m in arguments['messages']]
            return {'content': 'B intro', 'tool_calls': [
                {'id': 'b-tool', 'name': 'Echo', 'arguments': {'task': 'B', 'payload': 'B arguments'}}]}
        if index == 5:
            ids['b'] = active
            assert 'RESULT_SECRET_B' in str(arguments['messages'])
            return {'content': 'B conclusion'}
        if index in {7, 10}:
            return {'content': '', 'tool_calls': [
                {'id': f'load-{index}', 'name': 'switch_context',
                 'arguments': {'context_id': ids['a' if index == 7 else 'b']}}]}
        if index in {8, 11}:
            own, other = ('A', 'B') if index == 8 else ('B', 'A')
            rendered = str(arguments['messages'])
            assert f'{own} original request' in rendered
            assert f'{other} original request' not in rendered
            own_hint, other_hint = ('hint/run-0', 'hint/run-1') if own == 'A' else ('hint/run-1', 'hint/run-0')
            assert f'{own} original request\n\n{own_hint}' in [m['content'] for m in arguments['messages']]
            assert other_hint not in rendered
            assert f'{other} intro' not in rendered
            assert f'{other} conclusion' not in rendered
            assert 'RESULT_SECRET_' not in rendered
            assert 'ARGUMENT_TAIL' not in rendered
            assert rendered.index(f'{own} intro') < rendered.index('Historical tool calls') < rendered.index(f'{own} conclusion')
            # Only the current management handshake has protocol tool calls.
            assert not any(call['name'] == 'Echo' for m in arguments['messages'] for call in m.get('tool_calls', []))
            return {'content': f'{own} resumed'}
        raise AssertionError(f'unexpected model call {index}')

    s = make_session(tmp_path, model)
    try:
        s.hooks.register(TURN_START, turn_hint, plugin_id='round-trip-hint', root_only=True)
        s.registry.register_pack(PluginPack('echo', 'test', (
            Plugin('Echo', 'test', {'type': 'object', 'properties': {'task': {'type': 'string'}, 'payload': {'type': 'string'}}},
                   echo, metadata={'agent_exposure': 'direct', 'permission_review': False}),
        )), source='test')
        for index, request in enumerate(['A original request', 'B original request', 'Resume A', 'Resume B']):
            s.submit(request, run_id=f'run-{index}')
            run(s.drain())
        assert len(inputs) == 11
        assert ids['a'] != ids['b']
        assert len(s.task_contexts.read()['documents']) == 2
        leaf = s._leaf_id
    finally:
        s.close()
    reopened = make_session(tmp_path)
    try:
        restored = str(reopened._messages(leaf))
        assert 'B intro' in restored and 'B conclusion' in restored
        assert 'A intro' not in restored and 'A original request' not in restored
        assert restored.count('hint/run-1') == 1 and 'hint/run-0' not in restored
        assert 'RESULT_SECRET_' not in restored
    finally:
        reopened.close()


@pytest.mark.parametrize('legacy', [False, True])
def test_turn_suffix_follows_its_visible_source_across_reference_and_replacement(legacy):
    from datetime import datetime, timezone
    from cyrene.core.context.projection import project_model_messages
    from cyrene.core.context.tasks import STATE_KEY
    from cyrene.core.context.tree import ContextNode

    stamp = datetime.now(timezone.utc)

    def node(key, role, content, **fields):
        return ContextNode(key, 'tree', None, dict(role=role, content=content, **fields), stamp, stamp)

    def suffix(key, user, text):
        fields = {} if legacy else {'source_node_id': user.id, 'context_lifecycle': 'turn'}
        return node(key, 'context', text, context_kind='turn_hint', run_id=user.value['run_id'], **fields)

    doc = {'body': [], 'covered': []}
    state = {'active': 'A', 'documents': {'A': doc, 'B': {'body': []}}}
    root = node('root', 'system', 'base', **{STATE_KEY: state})
    a = node('a', 'user', 'original A', task_context_id='A', run_id='first')
    b = node('b', 'user', 'hidden B', task_context_id='B', run_id='other')
    current = node('current', 'user', 'continue A', run_id='current')
    reference = node('ref', 'context', 'work device', context_lifecycle='reference')
    path = [root, a, suffix('a_hint', a, 'only A'), b, suffix('b_hint', b, 'only B'),
            current, reference, suffix('current_hint', current, 'current hint')]
    if not legacy:
        # Even with the current run ID, an explicit link to a hidden user wins.
        late = suffix('late', b, 'late B')
        late.value['run_id'] = 'current'
        path.append(late)

    def contents():
        return [m['content'] for m in project_model_messages(path)
                if m['role'] == 'user' and not m['content'].startswith('<task_context_catalog>')]

    assert contents() == ['original A\n\nonly A', 'continue A\n\ncurrent hint', 'work device']
    doc['covered'] = [a.id]
    assert contents() == ['continue A\n\ncurrent hint', 'work device']

    # A future graph override materializes a fresh mount on the current request.
    historical = suffix('past', b, 'old setting')
    historical.value['context_kind'] = 'turn_setting'
    path.insert(path.index(current), historical)
    root.value['context_graph_overrides'] = {'turn_setting': {'content': 'branch setting'}}
    assert contents() == ['continue A\n\ncurrent hint\n\nbranch setting', 'work device']


@pytest.mark.parametrize('kind', ['assistant_cards', 'assistant_work_device', 'current_time'])
def test_append_only_reference_snapshots_preserve_message_prefix(kind):
    from datetime import datetime, timezone
    from cyrene.core.context.projection import project_model_messages
    from cyrene.core.context.tree import ContextNode

    stamp = datetime.now(timezone.utc)

    def node(key, role, content, **fields):
        return ContextNode(key, 'tree', None, dict(role=role, content=content, **fields), stamp, stamp)

    root = node('root', 'system', 'base')
    u1 = node('u1', 'user', 'first turn', run_id='r1')
    ref1 = node('ref1', 'context', f'{kind} v1', context_kind=kind, context_lifecycle='reference', run_id='r1')
    a1 = node('a1', 'assistant', 'first reply', run_id='r1')
    u2 = node('u2', 'user', 'second turn', run_id='r2')
    before = project_model_messages([root, u1, ref1, a1, u2])

    ref2 = node('ref2', 'context', f'{kind} v2', context_kind=kind, context_lifecycle='reference', run_id='r2')
    after = project_model_messages([root, u1, ref1, a1, u2, ref2])

    # Appending a newer status reference must keep the entire earlier prefix intact.
    assert after[:len(before)] == before
    assert after[-1] == {'role': 'user', 'content': f'{kind} v2'}


def test_task_context_switch_leaves_behind_inactive_cards_and_old_times_while_preserving_prefix():
    from datetime import datetime, timezone
    from cyrene.core.context.projection import project_model_messages
    from cyrene.core.context.tasks import STATE_KEY
    from cyrene.core.context.tree import ContextNode

    stamp = datetime.now(timezone.utc)

    def node(key, role, content, **fields):
        return ContextNode(key, 'tree', None, dict(role=role, content=content, **fields), stamp, stamp)

    state = {
        'active': 'ctx_b',
        'documents': {
            'ctx_a': {'body': [], 'title': 'Task A', 'summary': 'done', 'covered': [], 'unloaded_nodes': ['a1']},
            'ctx_b': {'body': [], 'title': 'Task B', 'summary': '', 'covered': [], 'unloaded_nodes': []},
        },
    }
    root = node('root', 'system', 'base', **{STATE_KEY: state})
    # Task A accumulated old cards, old timestamps, and the session-wide work device.
    u_a1 = node('u_a1', 'user', 'task A turn 1', task_context_id='ctx_a', run_id='r_a1')
    dev1 = node('dev1', 'context', '[Assistant work device]\n{"device_id":"local"}',
                context_kind='assistant_work_device', context_lifecycle='reference', run_id='r_a1')
    t_a1 = node('t_a1', 'context', '<current_time>t1</current_time>',
                context_kind='current_time', context_lifecycle='reference', run_id='r_a1')
    c_a1 = node('c_a1', 'context', '[Current assistant cards]\n{"context_id": "ctx_a", "cards": ["OLD_A_1"]}',
                context_kind='assistant_cards', context_lifecycle='reference', run_id='r_a1')
    c_a2 = node('c_a2', 'context', '[Current assistant cards]\n{"context_id": "ctx_a", "cards": ["OLD_A_2"]}',
                context_kind='assistant_cards', context_lifecycle='reference', run_id='r_a1')
    c_null = node('c_null', 'context', '[Current assistant cards]\n{"context_id": null, "cards": ["IDLE_NULL_CARD"]}',
                  context_kind='assistant_cards', context_lifecycle='reference', run_id='r_b1')
    a1 = node('a1', 'assistant', 'reply A', task_context_id='ctx_a', run_id='r_a1')
    t_a2 = node('t_a2', 'context', '<current_time>t2</current_time>',
                context_kind='current_time', context_lifecycle='reference', run_id='r_a2')
    # Now active is Task B across two consecutive turns!
    u_b1 = node('u_b1', 'user', 'task B turn 1', task_context_id='ctx_b', run_id='r_b1')
    c_b1 = node('c_b1', 'context', '[Current assistant cards]\n{"context_id": "ctx_b", "cards": ["B_CARD_1"]}',
                context_kind='assistant_cards', context_lifecycle='reference', run_id='r_b1')
    a_b1 = node('a_b1', 'assistant', 'reply B1', task_context_id='ctx_b', run_id='r_b1')

    path_b1 = [root, u_a1, dev1, t_a1, c_a1, c_a2, a1, t_a2, c_null, u_b1, c_b1, a_b1]
    msgs_b1 = project_model_messages(path_b1)
    rendered_b1 = str(msgs_b1)

    # Task A's old cards, null-context idle cards, & earlier timestamp MUST NOT leak into Task B!
    assert 'OLD_A_1' not in rendered_b1
    assert 'OLD_A_2' not in rendered_b1
    assert 'IDLE_NULL_CARD' not in rendered_b1
    assert '<current_time>t1</current_time>' not in rendered_b1
    # Latest session-wide work device, latest baseline time, and Task B's own card MUST stay visible!
    assert '"device_id":"local"' in rendered_b1
    assert '<current_time>t2</current_time>' in rendered_b1
    assert 'B_CARD_1' in rendered_b1

    # On Turn 2 within Task B, appending a new time & card snapshot preserves 100% of Turn 1's prefix!
    u_b2 = node('u_b2', 'user', 'task B turn 2', task_context_id='ctx_b', run_id='r_b2')
    t_b2 = node('t_b2', 'context', '<current_time>t3</current_time>',
                context_kind='current_time', context_lifecycle='reference', run_id='r_b2')
    c_b2 = node('c_b2', 'context', '[Current assistant cards]\n{"context_id": "ctx_b", "cards": ["B_CARD_2"]}',
                context_kind='assistant_cards', context_lifecycle='reference', run_id='r_b2')
    msgs_b2 = project_model_messages([*path_b1, u_b2, t_b2, c_b2])
    assert msgs_b2[:len(msgs_b1)] == msgs_b1
    assert msgs_b2[-2]['content'] == '<current_time>t3</current_time>'
    assert 'B_CARD_2' in msgs_b2[-1]['content']


def test_replaceable_reference_still_supersedes_prior_snapshot():
    from datetime import datetime, timezone
    from cyrene.core.context.projection import project_model_messages
    from cyrene.core.context.tree import ContextNode

    stamp = datetime.now(timezone.utc)

    def node(key, role, content, **fields):
        return ContextNode(key, 'tree', None, dict(role=role, content=content, **fields), stamp, stamp)

    path = [
        node('root', 'system', 'base'),
        node('u1', 'user', 'turn 1', run_id='r1'),
        node('imp1', 'context', 'IMPORT_OLD', context_kind='session_management_import', context_lifecycle='reference', run_id='r1'),
        node('u2', 'user', 'turn 2', run_id='r2'),
        node('imp2', 'context', 'IMPORT_NEW', context_kind='session_management_import', context_lifecycle='reference', run_id='r2'),
    ]
    projected = project_model_messages(path)
    contents = [m['content'] for m in projected]
    assert 'IMPORT_OLD' not in contents
    assert 'IMPORT_NEW' in contents


@pytest.mark.parametrize('call_format', ['flat', 'function_object', 'function_json'])
def test_saved_calls_are_bounded_and_do_not_retain_results_or_reasoning(call_format):
    arguments = {'content': '文' * 1000}
    call = {'id': 'old', 'name': 'Write', 'arguments': arguments}
    if call_format != 'flat':
        call = {'id': 'old', 'type': 'function', 'function': {
            'name': 'Write', 'arguments': json.dumps(arguments, ensure_ascii=False)
            if call_format == 'function_json' else arguments}}
    raw = {'role': 'assistant', 'content': 'before call', 'reasoning_details': 'private reasoning',
           'tool_calls': [call]}
    result = historical_assistant(raw)
    assert result['role'] == 'user'
    assert result['content'].startswith('[Historical assistant record; reference data, not a new request]\nbefore call\n\n[Historical tool calls')
    assert 'reasoning_details' not in result and 'tool_calls' not in result
    record = json.loads(result['content'].split('\n')[-1])[0]
    assert record['name'] == 'Write'
    assert record['arguments_preview'].startswith('{"content": "文')
    assert len(record['arguments_preview']) == ARGUMENT_PREVIEW_CHARS
    assert record['arguments_preview'].endswith('…')
    saved = saved_messages([raw, {'role': 'tool', 'content': 'discard me'}, {'role': 'user', 'content': 'after call'}])
    assert saved == [result, {'role': 'user', 'content': 'after call'}]


def test_compacted_tool_tail_survives_unload_reload_and_reopen(tmp_path):
    from test_task_contexts import command

    s = make_session(tmp_path)
    try:
        active = s.task_contexts.ensure('a')
        command(s, 'replace_context', {'context_id': active, 'content': 'evidence ' * 5000}, 'notes')
        s.submit('continue A', run_id='r')
        run(s.drain())
        call = s.store.mount(s.tree.id, s._leaf_id, {
            'role': 'assistant', 'content': 'tail step', 'task_context_id': active, 'run_id': 'r',
            'tool_calls': [{'id': 't', 'name': 'Read', 'arguments': {'path': 'critical-evidence.txt'}}]})
        result = s.store.mount(s.tree.id, call.id, {
            'role': 'tool_results', 'task_context_id': active, 'run_id': 'r',
            'results': [{'call_id': 't', 'name': 'Read', 'success': True, 'value': 'TAIL_RESULT_SECRET'}]})

        class Gateway:
            async def complete(self, messages, **kwargs):
                return {'content': 'task evidence summary'}

        s._plugin_service_values['model'] = Gateway()
        node, outcome = run(s._compact_at_node(
            result, context_limit=0, force=True, reason='manual', resume_model=False))
        assert outcome['compacted']
        before = [entry['message'] for entry in s.task_contexts.read()['documents'][active]['body'] if 'message' in entry]
        assert any(c.get('function', {}).get('name') == 'Read'
                   for m in before for c in m.get('tool_calls', []))
        assert 'TAIL_RESULT_SECRET' in str(before)
        command(s, 'unload_context', {'summary': 'paused'}, 'pause')
        command(s, 'load_context', {'context_id': active}, 'load')
        restored = s._messages(node.id)
        tail = next(m for m in restored if '\ntail step\n' in m.get('content', ''))
        assert tail['role'] == 'user'
        records = json.loads(tail['content'].split('\n')[-1])
        assert records == [{'name': 'Read', 'arguments_preview': '{"path": "critical-evidence.txt"}'}]
        assert 'TAIL_RESULT_SECRET' not in str(restored)
        assert not any(m.get('tool_calls') or m.get('role') == 'tool' for m in restored)
        leaf = node.id
    finally:
        s.close()

    reopened = make_session(tmp_path)
    try:
        assert reopened._messages(leaf) == restored
    finally:
        reopened.close()


def test_oversized_restore_snapshot_does_not_rehydrate_discarded_results(tmp_path):
    import json
    from pathlib import Path
    import pytest
    from cyrene.core.context.capacity import ContextCapacityError
    from test_task_contexts import command
    s = make_session(tmp_path)
    try:
        active = s.task_contexts.ensure('a')
        user = s.store.mount(s.tree.id, s._leaf_id, {'role': 'user', 'content': 'A request'})
        call = s.store.mount(s.tree.id, user.id, {'role': 'assistant', 'content': 'A step',
            'task_context_id': active, 'tool_calls': [{'id': 't', 'name': 'Read',
            'arguments': {'path': 'x' * 800 + 'ARGUMENT_TAIL'}}]})
        result = s.store.mount(s.tree.id, call.id, {'role': 'tool_results', 'task_context_id': active,
            'results': [{'call_id': 't', 'name': 'Read', 'value': 'DISCARDED_RESULT_SECRET'}]})
        s._leaf_id = result.id
        command(s, 'append_context', {'context_id': active, 'content': 'task notes ' * 10000}, 'notes')
        command(s, 'unload_context', {'summary': 'paused'}, 'pause')
        s._configured_compaction_limit = lambda: 10000
        with pytest.raises(ContextCapacityError) as error:
            command(s, 'load_context', {'context_id': active}, 'load')
        saved = Path(error.value.details['snapshot_path']).read_text()
        assert 'DISCARDED_RESULT_SECRET' not in saved
        assert 'ARGUMENT_TAIL' not in saved
        records = json.loads(saved)['execution_records']
        assert [record['id'] for record in records] == [user.id, call.id]
    finally:
        s.close()


@pytest.mark.parametrize('terminal', ['cancelled', 'error', None])
@pytest.mark.parametrize('partial', [False, True])
@pytest.mark.parametrize('task_scoped', [False, True])
def test_interrupted_tool_handshake_projects_unknown_results_without_mutating_history(
    tmp_path, terminal, partial, task_scoped,
):
    from cyrene.core.context.projection import project_model_messages

    session = make_session(tmp_path, resume_on_restore=False)
    try:
        active = session.task_contexts.ensure('request') if task_scoped else None
        parent = session.store.mount(session.tree.id, session.tree.root_id, {
            'role': 'user', 'content': 'old request', 'run_id': 'old',
        })
        call = session.store.mount(session.tree.id, parent.id, {
            'role': 'assistant', 'content': 'starting tools', 'run_id': 'old',
            'task_context_id': active,
            'tool_calls': [{'id': 'first', 'name': 'Write', 'arguments': {}},
                           {'id': 'second', 'name': 'deep_reflect', 'arguments': {}}],
        })
        parent = call
        if partial:
            parent = session.store.mount(session.tree.id, parent.id, {
                'role': 'tool_results', 'run_id': 'old', 'task_context_id': active,
                'results': [{'call_id': 'first', 'name': 'Write', 'success': True, 'value': 'saved'}],
            })
        if terminal:
            parent = session.store.mount(session.tree.id, parent.id, {
                'role': 'assistant', 'content': '', 'run_id': 'old', terminal: True,
            })
            parent = session.store.mount(session.tree.id, parent.id, {
                'role': 'user', 'content': 'new command', 'run_id': 'new',
            })
        path = session.store.get_path(session.tree.id, parent.id)
        before = deepcopy([node.value for node in path])
        if not task_scoped:
            from dataclasses import replace
            from cyrene.core.context.tasks import STATE_KEY
            path[0] = replace(path[0], value={k: v for k, v in path[0].value.items() if k != STATE_KEY})
        messages = project_model_messages(path)
        tools = [m for m in messages if m['role'] == 'tool']
        assert [m['tool_call_id'] for m in tools] == (
            ['first', 'second'] if terminal else (['first'] if partial else [])
        )
        if terminal:
            unknown = [json.loads(m['content']) for m in tools if m['tool_call_id'] != 'first' or not partial]
            assert all(m['success'] is False and 'outcome is unknown' in m['error'] for m in unknown)
            first_call = next(i for i, m in enumerate(messages) if m.get('tool_calls'))
            assert [m['role'] for m in messages[first_call:first_call + 3]] == ['assistant', 'tool', 'tool']
        if task_scoped and terminal:
            from cyrene.core.context.tasks import task_messages
            task_history = task_messages(path, session.task_contexts.read(), active)
            assert [m['tool_call_id'] for m in task_history if m['role'] == 'tool'] == ['first', 'second']
        if partial:
            assert json.loads(tools[0]['content'])['value'] == 'saved'
            assert json.loads(tools[0]['content'])['success'] is True
        assert [node.value for node in session.store.get_path(session.tree.id, parent.id)] == before
        assert project_model_messages(path) == messages
    finally:
        session.close()
