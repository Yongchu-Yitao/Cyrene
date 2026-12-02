"""Measure foreground reads and a local-model turn on a disposable populated Cyrene store."""
import argparse
import asyncio
import json
import math
import sqlite3
import statistics
import sys
import time
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from cyrene.core.context import ContextStoreRouter
from cyrene.core.context.checkpoint_reads import durable_event_node_count
from cyrene.core.context.turn_reads import checkpoint_inputs, run_nodes
from cyrene.core.session import AgentSession
from cyrene.workbench.core_adapter.bridge import WorkbenchSessionBridge
from cyrene.workbench.core_adapter.checkpoint import context_checkpoint_from_nodes
from cyrene.workbench.persistence.chat_append import read_append_base, write_append
from cyrene.workbench.persistence.history_window import chat_window, home_dialogue
from cyrene.workbench.persistence.store import _chat_message_summary

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmark import registry


def measure(directory, iterations):
    if not (directory / 'seed.log').exists():
        raise ValueError("A dedicated synthetic fixture is required")
    manifest = directory / 'fixture.json'
    expected = json.loads(manifest.read_text()) if manifest.exists() else {'nodes':62800000,'messages':36770000}
    database = directory / 'workbench.db'
    samples = {}

    def timed(name, fn, *args, **kwargs):
        start = time.perf_counter()
        result = fn(*args, **kwargs)
        samples.setdefault(name, []).append((time.perf_counter() - start) * 1000)
        return result

    with sqlite3.connect(database) as db:
        count = db.execute("SELECT count(*) FROM workbench_chat_messages").fetchone()[0]
        assert count >= expected['messages']
        summary = _chat_message_summary({'messages': [{'role': 'user', 'content': 'x'}]})
        summary['messageCount'] = count
        db.execute("UPDATE workbench_chats SET summary_json=? WHERE chat_id='bench' AND summary_json='{}'", (json.dumps(summary),))
    with ContextStoreRouter(directory / 'context') as router:
        tree = router.get_tree('bench')
        with sqlite3.connect(router.tree_database_path('bench')) as db:
            nodes = db.execute("SELECT count(*) FROM context_nodes").fetchone()[0]
            assert nodes >= expected['nodes']
        root = router.get_node(tree.id, tree.root_id)
        for _ in range(iterations):
            paired = expected['nodes'] - 2
            assert timed('deep_turn_lookup', run_nodes, router, tree.id, f'r{paired//2}')[-1].id == f'{paired:08d}'
            assert timed('durable_event_count', durable_event_node_count, router, tree.id) >= expected['nodes'] - 1
        if 'scale_deep_fixture' not in root.value:
            checkpoint = context_checkpoint_from_nodes(*timed('deep_restore_checkpoint', checkpoint_inputs, router, tree.id))
            assert checkpoint['node_id'] == f"{expected['nodes']-1:08d}"
            # Continue the original 62.8-million-node branch. Keep a fixed shared
            # agreement and grow the active task normally over the measured turns.
            router.update_node(tree.id, root.id, {**root.value, 'scale_deep_fixture':True, '_task_contexts': {
                'active': None, 'documents': {}, 'receipts': {}, 'shared': {'body': [
                    {'message':{'role':'user','content':'scale fixture agreement'}}]},
                'shared_token_budget': 16000}})
            router.mount(tree.id, checkpoint['node_id'], {'role':'assistant','run_id':checkpoint['run_id'],
                'content':'ready','answer_complete':True,'session_end_complete':True}, node_id='deep-ready')

    for _ in range(iterations):
        page = timed('open_64_messages', chat_window, database, 'bench', 64)
        assert len(page['messages']) == 64
        earlier = timed('previous_64_messages', chat_window, database, 'bench', 64, page['historyBefore'])
        assert len(earlier['messages']) == 64 and not {m['id'] for m in earlier['messages']} & {m['id'] for m in page['messages']}
        forward = timed('next_64_messages', chat_window, database, 'bench', 64, None, earlier['historyAfter'])
        assert forward['messages'] == page['messages']
        assert len(timed('home_20_messages', home_dialogue, database, 'bench')['messages']) == 20
        timestamps = {}
        async def model(arguments, context):
            timestamps['model'] = time.perf_counter()
            assert 'scale fixture agreement' in str(arguments) and 'hello' in str(arguments)
            return {'content': 'ok', 'tool_calls': []}
        session = timed('session_open', AgentSession, directory, directory, directory / 'plugins',
                        tree_id='bench', registry=registry(model), load_plugins=False,
                        plugin_services={'model_context_limit': lambda *args, **kw: 128000},
                        inherit_application_scope=False)
        bridge = WorkbenchSessionBridge(session)
        try:
            run = uuid4().hex
            start = time.perf_counter()
            user = {'id':run+'-u','role':'user','content':'hello'}
            base = timed('append_base', read_append_base, database, 'bench')
            updated = deepcopy(base)
            updated['messages'].append(user)
            assert timed('save_user', write_append, database, updated, base, None)
            async def foreground():
                loop = asyncio.get_running_loop()
                gaps = []
                last_tick = loop.time()
                def tick():
                    nonlocal last_tick, handle
                    now = loop.time()
                    gaps.append(max(0, now - last_tick - .002) * 1000)
                    last_tick = now
                    handle = loop.call_later(.002, tick)
                handle = loop.call_later(.002, tick)
                try:
                    return await bridge.submit_result('hello', run_id=run)
                finally:
                    handle.cancel()
                    gaps.append(max(0, loop.time() - last_tick - .002) * 1000)
                    samples.setdefault('event_loop_max_lag_per_turn', []).append(max(gaps))
            outcome = asyncio.run(foreground())
            assert outcome.text == 'ok'
            assert 'model' in timestamps
            samples.setdefault('submit_to_model', []).append((timestamps['model'] - start) * 1000)
            result = timed('terminal_result', bridge.current_result, run)
            assert result.text == 'ok'
            base = timed('append_base', read_append_base, database, 'bench')
            updated = deepcopy(base)
            updated['messages'].append({'id':run+'-a','role':'assistant','content':result.text})
            event = {'type':'ConversationTurnCommitted','event_id':run,'chat_id':'bench',
                     'turn_id':user['id'],'run_id':run,'node_id':result.node_id}
            assert timed('save_reply_and_outbox', write_append, database, updated, base, event)
            samples.setdefault('model_reply_to_saved', []).append((time.perf_counter() - timestamps['model']) * 1000)
            timed('commit_public_branch', asyncio.run, bridge.commit_public_turn(run, result.node_id, event))
            assert session.store.committed_state('bench') == (result.node_id, run)
        finally:
            bridge.close()
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT count(*) FROM workbench_conversation_commit_outbox WHERE chat_id='bench'").fetchone()[0] >= iterations
    for name, values in samples.items():
        assert sorted(values)[math.ceil(.95*len(values))-1] < 500, f"{name} exceeded the 500 ms P95 budget"
    return {'initial_context_nodes':nodes, 'initial_chat_messages':count,
            'milliseconds': {key:{'n':len(values), 'median':round(statistics.median(values),3),
                             'p95':round(sorted(values)[math.ceil(.95*len(values))-1],3)}
                             for key,values in samples.items()}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--iterations', type=int, default=20)
    args = parser.parse_args()
    print(json.dumps(measure(args.directory, args.iterations), indent=2))
