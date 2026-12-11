"""Tests for the Agent package, kept outside the shipped source tree."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

from cyrene.core.context.graph_reads import graph_snapshot

from cyrene.core.context import (
    ContextError,
    ContextStoreRouter,
    ContextTreeStore,
    ContextValueError,
    NodeHasChildrenError,
    NodeNotFoundError,
    RootDeletionError,
    TreeNotFoundError,
)


class AdvancingClock:
    def __init__(self) -> None:
        self.current = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        value = self.current
        self.current += timedelta(microseconds=1)
        return value


def test_tree_structure_queries_and_time_ordering(tmp_path):
    store = ContextStoreRouter(tmp_path / "context", clock=AdvancingClock())
    tree = store.create_tree({"scope": "shared"}, tree_id="tree", root_id="root")
    second = store.mount(tree.id, tree.root_id, "second", node_id="node-b")
    first = store.mount(tree.id, tree.root_id, "first", node_id="node-a")
    leaf = store.mount(tree.id, first.id, {"leaf": True}, node_id="leaf")

    assert store.is_root(tree.id, tree.root_id) is True
    assert store.is_root(tree.id, first.id) is False
    assert store.has_child(tree.id, tree.root_id) is True
    assert store.has_child(tree.id, second.id) is False
    assert store.get_parent(tree.id, tree.root_id) is None
    assert store.get_parent(tree.id, leaf.id) == first
    assert [node.id for node in store.get_children(tree.id, tree.root_id)] == [second.id, first.id]
    assert [node.id for node in store.get_path(tree.id, leaf.id)] == [tree.root_id, first.id, leaf.id]
    assert [node.id for node in store.get_subtree(tree.id, tree.root_id)] == [
        tree.root_id,
        second.id,
        first.id,
        leaf.id,
    ]

    store.close()


def test_values_are_materialized_and_update_preserves_creation_time(tmp_path):
    clock = AdvancingClock()
    store = ContextStoreRouter(tmp_path / "context", clock=clock)
    changes = []
    unsubscribe = store.subscribe(changes.append)
    source = {"items": ["original"]}
    tree = store.create_tree(source, tree_id="tree", root_id="root")
    source["items"].append("mutated outside store")

    stored = store.get_node(tree.id, tree.root_id)
    assert stored.value == {"items": ["original"]}

    updated = store.update_node(tree.id, tree.root_id, {"items": ["updated"]})
    assert updated.created_at == stored.created_at
    assert updated.updated_at > stored.updated_at
    assert store.get_node(tree.id, tree.root_id).value == {"items": ["updated"]}
    assert [(change.action, change.node_id) for change in changes] == [
        ("mount", "root"),
        ("update", "root"),
    ]

    unsubscribe()
    store.update_node(tree.id, tree.root_id, "not delivered")
    assert len(changes) == 2
    store.close()


def test_listener_filter_and_failures_do_not_rollback_commits(tmp_path, caplog):
    store = ContextStoreRouter(tmp_path / "context")
    first = store.create_tree(tree_id="first", root_id="first-root")
    second = store.create_tree(tree_id="second", root_id="second-root")
    observed = []
    store.subscribe(observed.append, tree_id=first.id)

    def failing_listener(_change):
        raise RuntimeError("listener failed")

    store.subscribe(failing_listener, tree_id=first.id)
    node = store.mount(first.id, first.root_id, "visible", node_id="first-child")
    store.mount(second.id, second.root_id, "hidden", node_id="second-child")

    assert [(change.tree_id, change.node_id) for change in observed] == [(first.id, node.id)]
    assert store.get_node(first.id, node.id).value == "visible"
    assert "Context change listener failed" in caplog.text
    store.close()


def test_listener_can_delete_the_changed_tree_after_commit(tmp_path):
    store = ContextStoreRouter(tmp_path / "context")
    tree = store.create_tree(tree_id="tree", root_id="root")

    def delete_after_update(change):
        if change.action == "update":
            store.delete_tree(change.tree_id)

    store.subscribe(delete_after_update, tree_id=tree.id)
    store.update_node(tree.id, tree.root_id, "updated")

    with pytest.raises(TreeNotFoundError):
        store.get_tree(tree.id)
    store.close()


def test_delete_node_requires_explicit_recursive_delete(tmp_path):
    store = ContextStoreRouter(tmp_path / "context", clock=AdvancingClock())
    changes = []
    tree = store.create_tree(tree_id="tree", root_id="root")
    parent = store.mount(tree.id, tree.root_id, "parent", node_id="parent")
    child = store.mount(tree.id, parent.id, "child", node_id="child")
    store.subscribe(changes.append)

    with pytest.raises(RootDeletionError):
        store.delete_node(tree.id, tree.root_id)
    with pytest.raises(NodeHasChildrenError):
        store.delete_node(tree.id, parent.id)

    store.delete_node(tree.id, parent.id, recursive=True)

    with pytest.raises(NodeNotFoundError):
        store.get_node(tree.id, parent.id)
    with pytest.raises(NodeNotFoundError):
        store.get_node(tree.id, child.id)
    assert store.has_child(tree.id, tree.root_id) is False
    assert changes[-1].action == "delete"
    assert changes[-1].deleted_node_ids == (parent.id, child.id)
    store.close()


def test_replace_subtree_is_atomic_and_rejects_a_stale_source(tmp_path):
    store = ContextStoreRouter(tmp_path / "context", clock=AdvancingClock())
    tree = store.create_tree({"role": "system"}, tree_id="tree", root_id="root")
    user = store.mount(
        tree.id,
        tree.root_id,
        {"role": "user", "content": "original"},
        node_id="user",
    )
    assistant = store.mount(
        tree.id,
        user.id,
        {"role": "assistant", "content": "old approach"},
        node_id="assistant",
    )
    result = store.mount(
        tree.id,
        assistant.id,
        {"role": "tool_results", "results": [{"value": "evidence"}]},
        node_id="result",
    )
    expected = tuple(
        node.id for node in store.get_subtree(tree.id, user.id)
    )
    observed = []
    store.subscribe(observed.append, tree_id=tree.id)

    replacement, deleted = store.replace_subtree(
        tree.id,
        user.id,
        {"role": "context_reflection", "schema": "cyrene.reflect_pack.v1"},
        expected_node_ids=expected,
    )

    assert replacement.id == user.id
    assert deleted == (assistant.id, result.id)
    assert [node.id for node in store.get_subtree(tree.id, tree.root_id)] == [
        tree.root_id,
        user.id,
    ]
    assert replacement.value["role"] == "context_reflection"
    assert [(change.action, change.node_id) for change in observed] == [
        ("delete", assistant.id),
        ("update", user.id),
    ]

    child = store.mount(
        tree.id,
        user.id,
        {"role": "assistant", "content": "arrived while reflecting"},
        node_id="new-child",
    )
    with pytest.raises(ContextError, match="subtree changed"):
        store.replace_subtree(
            tree.id,
            user.id,
            {"role": "context_reflection", "schema": "stale"},
            expected_node_ids=(user.id,),
        )
    assert store.get_node(tree.id, child.id).value["content"] == (
        "arrived while reflecting"
    )
    assert store.get_node(tree.id, user.id).value["schema"] == (
        "cyrene.reflect_pack.v1"
    )
    store.close()


def test_delete_tree_and_persistence_across_reopen(tmp_path):
    directory = tmp_path / "context"
    with ContextStoreRouter(directory) as store:
        tree = store.create_tree({"root": True}, tree_id="tree", root_id="root")
        store.mount(tree.id, tree.root_id, "child", node_id="child")
        tree_database = store.tree_database_path(tree.id)

    with ContextStoreRouter(directory) as reopened:
        assert reopened.get_tree("tree") == tree
        assert [node.id for node in reopened.get_subtree("tree", "root")] == ["root", "child"]
        reopened.delete_tree("tree")
        assert not tree_database.exists()
        with pytest.raises(TreeNotFoundError):
            reopened.get_tree("tree")


def test_rejects_non_json_values(tmp_path):
    store = ContextStoreRouter(tmp_path / "context")
    with pytest.raises(ContextValueError):
        store.create_tree({"not-json": object()})
    assert not list((tmp_path / "context" / "trees").rglob("*.sqlite3"))
    store.close()


def test_each_tree_has_an_isolated_database(tmp_path):
    store = ContextStoreRouter(tmp_path / "context")
    first = store.create_tree(tree_id="first", root_id="first-root")
    second = store.create_tree(tree_id="second", root_id="second-root")

    first_database = store.tree_database_path(first.id)
    second_database = store.tree_database_path(second.id)

    assert first_database != second_database
    assert first_database.exists()
    assert second_database.exists()
    with sqlite3.connect(first_database) as connection:
        assert connection.execute(
            "SELECT tree_id FROM context_tree_metadata WHERE singleton = 1"
        ).fetchone() == (first.id,)
    with sqlite3.connect(second_database) as connection:
        assert connection.execute(
            "SELECT tree_id FROM context_tree_metadata WHERE singleton = 1"
        ).fetchone() == (second.id,)
    store.close()


def test_lru_reopens_evicted_tree_connections(tmp_path):
    store = ContextStoreRouter(tmp_path / "context", max_open_trees=1)
    first = store.create_tree(tree_id="first", root_id="first-root")
    second = store.create_tree(tree_id="second", root_id="second-root")

    first_child = store.mount(first.id, first.root_id, "first")
    second_child = store.mount(second.id, second.root_id, "second")

    assert store.get_node(first.id, first_child.id).value == "first"
    assert store.get_node(second.id, second_child.id).value == "second"
    store.close()


def test_different_tree_writes_do_not_share_a_router_lock(tmp_path, monkeypatch):
    store = ContextStoreRouter(tmp_path / "context")
    first = store.create_tree(tree_id="first", root_id="first-root")
    second = store.create_tree(tree_id="second", root_id="second-root")
    first_entered = threading.Event()
    release_first = threading.Event()
    second_finished = threading.Event()
    errors = []
    original_mount = ContextTreeStore.mount

    def blocking_mount(tree_store, parent_id, value, *, node_id=None):
        if tree_store.tree.id == first.id:
            first_entered.set()
            if not release_first.wait(2):
                raise TimeoutError("first tree was not released")
        return original_mount(tree_store, parent_id, value, node_id=node_id)

    monkeypatch.setattr(ContextTreeStore, "mount", blocking_mount)

    def write_first():
        try:
            store.mount(first.id, first.root_id, "first")
        except Exception as exc:
            errors.append(exc)

    def write_second():
        try:
            store.mount(second.id, second.root_id, "second")
        except Exception as exc:
            errors.append(exc)
        finally:
            second_finished.set()

    first_thread = threading.Thread(target=write_first)
    second_thread = threading.Thread(target=write_second)
    first_thread.start()
    try:
        assert first_entered.wait(1)
        second_thread.start()
        assert second_finished.wait(1)
    finally:
        release_first.set()
        first_thread.join(2)
        if second_thread.ident is not None:
            second_thread.join(2)

    assert not errors
    assert not first_thread.is_alive()
    assert not second_thread.is_alive()
    store.close()


def test_token_counts_are_incremental_and_propagate_only_integer_deltas(tmp_path):
    counted: list[object] = []

    def token_counter(value):
        counted.append(value)
        return len(str(value))

    store = ContextStoreRouter(
        tmp_path / "context",
        token_counter=token_counter,
        token_limit=100,
    )
    tree = store.create_tree("root", tree_id="tree", root_id="root")
    first = store.mount(tree.id, tree.root_id, "first", node_id="first")
    leaf = store.mount(tree.id, first.id, "leaf", node_id="leaf")

    assert counted == ["root", "first", "leaf"]
    store.update_node(tree.id, leaf.id, "longer-leaf")
    assert counted == ["root", "first", "leaf", "longer-leaf"]

    database = store.tree_database_path(tree.id)
    with sqlite3.connect(database) as connection:
        before = connection.execute(
            "SELECT self_token_count,path_token_count FROM context_nodes WHERE node_id='leaf'"
        ).fetchone()
    assert before == (len("longer-leaf"), len("root") + len("first") + len("longer-leaf"))

    store.update_node(tree.id, first.id, "longer-first")
    with sqlite3.connect(database) as connection:
        after_mid = connection.execute(
            "SELECT self_token_count,path_token_count FROM context_nodes WHERE node_id='leaf'"
        ).fetchone()
    assert after_mid == (
        len("longer-leaf"),
        len("root") + len("longer-first") + len("longer-leaf"),
    )

    store.update_node(tree.id, tree.root_id, "expanded-root")
    with sqlite3.connect(database) as connection:
        raw_leaf = connection.execute(
            "SELECT self_token_count,path_token_count FROM context_nodes WHERE node_id='leaf'"
        ).fetchone()
        effective_leaf = connection.execute(
            """SELECT n.self_token_count,
                      n.path_token_count + root.self_token_count - root.path_token_count
               FROM context_nodes n, context_nodes root
               WHERE n.node_id='leaf' AND root.parent_id IS NULL"""
        ).fetchone()
    # Root updates are O(1): descendant rows are not rewritten, while effective
    # path usage stays exact for existing and newly mounted descendants.
    assert raw_leaf == after_mid
    assert effective_leaf == (
        len("longer-leaf"),
        len("expanded-root") + len("longer-first") + len("longer-leaf"),
    )
    tail = store.mount(tree.id, leaf.id, "tail", node_id="tail")
    with store._lease(tree.id) as tree_store:
        assert tree_store._context_usage(
            leaf.id, tree_store._now(), include_node_tokens=False
        ).tokens == len("expanded-root") + len("longer-first") + len("longer-leaf")
        assert tree_store._context_usage(
            tail.id, tree_store._now(), include_node_tokens=False
        ).tokens == len("expanded-root") + len("longer-first") + len("longer-leaf") + len("tail")
    assert counted[-2:] == ["expanded-root", "tail"]
    store.close()


def test_inflight_effect_results_do_not_rewrite_assistant_nodes(tmp_path):
    store = ContextStoreRouter(tmp_path / "context")
    tree = store.create_tree({"role": "system"}, tree_id="tree", root_id="root")
    assistant = store.mount(
        tree.id,
        tree.root_id,
        {"role": "assistant", "content": "", "tool_calls": [{"id": "call-1"}]},
        node_id="assistant",
    )
    original = store.get_node(tree.id, assistant.id)

    result = {"call_id": "call-1", "name": "Read", "success": True, "value": "ok"}
    store.save_effect_result(tree.id, assistant.id, "call-1", result)

    assert store.get_node(tree.id, assistant.id) == original
    assert store.effect_results(tree.id, assistant.id) == {"call-1": result}
    store.close()

    reopened = ContextStoreRouter(tmp_path / "context")
    assert reopened.effect_results(tree.id, assistant.id) == {"call-1": result}
    assert reopened.clear_effect_results(tree.id, assistant.id) == 1
    assert reopened.effect_results(tree.id, assistant.id) == {}
    reopened.close()


def test_legacy_graph_counter_is_removed_without_changing_the_saved_branch(tmp_path):
    with ContextStoreRouter(tmp_path) as router:
        tree = router.create_tree({"role": "system"}, tree_id="tree")
        leaf = router.mount(tree.id, tree.root_id, {"role": "user", "run_id": "r"})
        router.commit_state(tree.id, leaf.id, "r")
        database = router.tree_database_path(tree.id)
    with sqlite3.connect(database) as db:
        db.execute("DROP TABLE task_body_position")
        db.execute("DROP TRIGGER task_body_position_update")
        db.execute("DROP TRIGGER task_body_position_delete")
        db.execute("CREATE TABLE context_graph_revision(singleton, incarnation, revision)")
        db.execute("INSERT INTO context_graph_revision VALUES (1,'old',9)")
        db.execute("CREATE TABLE task_body_sync(singleton, revision, depth, leaf)")
        db.execute("INSERT INTO task_body_sync VALUES (1,9,2,?)", (leaf.id,))
        db.execute("""CREATE TRIGGER graph_node_insert AFTER INSERT ON context_nodes BEGIN
            UPDATE context_graph_revision SET revision=revision+1; END""")
    with ContextStoreRouter(tmp_path) as router:
        nodes, committed = graph_snapshot(router, tree.id)
        assert committed == leaf.id and {n.id for n in nodes} == {tree.root_id, leaf.id}
        router.mount(tree.id, leaf.id, {"role": "assistant"})
        with sqlite3.connect(database) as db:
            assert db.execute("SELECT leaf FROM task_body_position").fetchone() == (leaf.id,)
            assert not db.execute("""SELECT name FROM sqlite_schema WHERE name IN (
                'context_graph_revision','task_body_sync','graph_node_insert','graph_commit_update')""").fetchall()


def test_graph_snapshot_keeps_nodes_and_commit_pointer_in_one_read(tmp_path, monkeypatch):
    with ContextStoreRouter(tmp_path) as reader, ContextStoreRouter(tmp_path) as writer:
        tree = reader.create_tree({}, tree_id='snapshot')
        first = writer.mount(tree.id, tree.root_id, {'run_id': 'a'})
        writer.commit_state(tree.id, first.id, 'a')
        original = ContextTreeStore.get_subtree
        def race(store, node_id):
            nodes = original(store, node_id)
            second = writer.mount(tree.id, first.id, {'run_id': 'b'})
            writer.commit_state(tree.id, second.id, 'b')
            return nodes
        monkeypatch.setattr(ContextTreeStore, 'get_subtree', race)
        nodes, leaf = graph_snapshot(reader, tree.id)
        assert leaf == first.id
        assert {n.id for n in nodes} == {tree.root_id, first.id}


def test_projection_path_refreshes_across_appends_branches_and_external_edits(tmp_path, monkeypatch):
    from cyrene.core.context.graph_reads import model_path, latest_path_value, model_read_scope

    with ContextStoreRouter(tmp_path) as router, ContextStoreRouter(tmp_path) as editor:
        tree = router.create_tree({"role": "system"}, tree_id="t", root_id="root")
        with model_read_scope(router, tree.id):
            a = router.mount(tree.id, "root", {"role": "context", "items": [1]}, node_id="a")
            first = model_path(router, tree.id, "a")
            reads = []
            original = ContextTreeStore.get_path
            def counted(store, leaf):
                reads.append(leaf)
                return original(store, leaf)
            monkeypatch.setattr(ContextTreeStore, 'get_path', counted)
            router.mount(tree.id, a.id, {"role": "user"}, node_id="b")
            assert model_path(router, tree.id, "b")[1] is first[1]
            latest_path_value(router, tree.id, 'b', role='context')['items'].append(9)
            router.update_node(tree.id, a.id, {"role": "context", "items": [2]})
            assert model_path(router, tree.id, "b")[1].value['items'] == [2]
            assert first[1].value['items'] == [1]
            router.mount(tree.id, 'root', {"role": "user"}, node_id="sibling")
            assert [n.id for n in model_path(router, tree.id, "sibling")] == ['root', 'sibling']
            assert not reads
            assert model_path(router, tree.id, "b")[1].value['items'] == [2]
            reads.clear()
            editor.update_node(tree.id, "a", {"role": "context", "items": [3]})
            assert model_path(router, tree.id, "b")[1].value['items'] == [3]
            assert reads == ['b']


def test_model_reads_release_history_after_nested_scopes_and_failures(tmp_path):
    from cyrene.core.context.graph_reads import model_path, model_read_scope

    with ContextStoreRouter(tmp_path) as router:
        tree = router.create_tree({"role": "system"})
        leaf = router.mount(tree.id, tree.root_id, {"content": "x" * 8192})
        with pytest.raises(RuntimeError, match="interrupted"):
            with model_read_scope(router, tree.id) as cache:
                with model_read_scope(router, tree.id):
                    model_path(router, tree.id, leaf.id)
                assert cache.nodes[-1].id == leaf.id
                raise RuntimeError("interrupted")
        assert not cache.nodes and not cache.positions and not cache.changed
        assert model_path(router, tree.id, leaf.id)[-1] == leaf
        assert not cache.nodes


def test_cold_branch_extension_uses_one_ancestry_read(tmp_path, monkeypatch):
    from cyrene.core.context import graph_reads
    from cyrene.core.context.graph_reads import model_read_scope, model_path

    with ContextStoreRouter(tmp_path) as router:
        tree = router.create_tree({"role": "system"})
        parent = tree.root_id
        for i in range(64):
            parent = router.mount(tree.id, parent, {"content": str(i)}).id
        other = router.mount(tree.id, tree.root_id, {"content": "sibling"})
        with model_read_scope(router, tree.id):
            model_path(router, tree.id, other.id)
            leaf = router.mount(tree.id, parent, {"content": "new"})
            expected = router.get_path(tree.id, leaf.id)
            reads = []
            path_nodes = graph_reads.path_nodes

            def read(store, node_id, *, cached_root=None):
                reads.append((node_id, cached_root.id))
                return path_nodes(store, node_id, cached_root=cached_root)

            monkeypatch.setattr(graph_reads, "path_nodes", read)
            monkeypatch.setattr(ContextTreeStore, "get_node", lambda *args: pytest.fail("per-ancestor read"))
            assert list(model_path(router, tree.id, leaf.id)) == expected
            assert reads == [(leaf.id, tree.root_id)]
