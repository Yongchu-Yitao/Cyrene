from copy import deepcopy

from cyrene.workbench.chat.chat_repository import ChatRepository
from cyrene.workbench.persistence.store import _chat_message_summary


def test_window_home_and_append_preserve_historical_rows(tmp_path):
    repo = ChatRepository(str(tmp_path / "bench.db"))
    messages = [{"id": str(i), "role": "user" if i % 2 == 0 else "assistant",
                 "content": str(i), "createdAt": f"2026-01-01T00:{i//60:02}:{i%60:02}Z"}
                for i in range(96)]
    messages[2]["usage"] = {"prompt_tokens": 10}
    repo.write({"chats": [{"id": "chat", "messages": messages}]})
    page = repo.message_window("chat", 64)
    assert page["messages"] == messages[-64:]
    assert repo.message_window("chat", 64, page["historyBefore"])["messages"] == messages[:-64]
    assert len(repo.home_dialogue("chat")["messages"]) == 20
    base = repo.get_for_append("chat")
    assert base["messages"] == messages[-2:]
    update = deepcopy(base)
    entry = {"id": "96", "role": "assistant", "content":"answer", "usage":{"total_tokens":4}}
    update["messages"].append(entry)
    repo.write_turn(update, base_chat=base)
    assert repo.get("chat")["messages"] == [*messages, entry]
    assert repo.get_metadata("chat")["_messageProjection"] == _chat_message_summary(repo.get("chat"))


def test_stale_append_keeps_unkeyed_and_untimed_history_in_order(tmp_path):
    repo = ChatRepository(str(tmp_path / "bench.db"))
    prefix = [{"id":str(i), "role":"user","content":str(i)} for i in range(4)]
    repo.write({"chats":[{"id":"chat","messages":prefix}]})
    first = repo.get_for_append("chat")
    second = repo.get_for_append("chat")
    for base, key in [(first, "one"), (second, "two")]:
        updated = deepcopy(base)
        updated["messages"].append({"id":key, "role":"assistant","content":key})
        repo.write_turn(updated, base_chat=base)
    assert [m["id"] for m in repo.get("chat")["messages"]] == ["0","1","2","3","one","two"]


def test_inactive_bodies_round_trip_with_root_and_token_counts(tmp_path):
    import sqlite3
    from cyrene.core.context import ContextStoreRouter
    from cyrene.core.context.store import default_token_counter
    from cyrene.core.context.task_storage import working_node
    directory = tmp_path / "context"
    with ContextStoreRouter(directory) as router:
        tree = router.create_tree({"role": "system"}, tree_id="docs", root_id="root")
        body = [{"message": {"role":"user", "content":"归档" * 10000}}]
        root = {"role":"system","_task_contexts":{"active":"live", "documents":{
            "cold":{"body":body, "user_nodes":["past"]}, "live":{"body":[]}}}}
        router.update_node(tree.id, tree.root_id, root)
        assert router.get_node(tree.id, tree.root_id).value == root
        working = working_node(router, tree.id, tree.root_id)
        assert len(str(working.value)) < 500
        with sqlite3.connect(router.tree_database_path(tree.id)) as db:
            import json
            raw, own, path = db.execute("SELECT value_json,self_token_count,path_token_count FROM context_nodes").fetchone()
            assert json.loads(raw) == root
            assert own == path == default_token_counter(root)
    with ContextStoreRouter(directory) as router:
        assert router.get_subtree(tree.id, tree.root_id)[0].value == root
        root["_task_contexts"]["active"] = "cold"
        router.update_node(tree.id, tree.root_id, root)
        assert router.get_path(tree.id, tree.root_id)[0].value == root
        with sqlite3.connect(router.tree_database_path(tree.id)) as db:
            assert db.execute("SELECT count(*) FROM context_task_bodies").fetchone()[0] == 0


def test_working_root_update_with_both_new_and_referenced_archives(tmp_path):
    from cyrene.core.context import ContextStoreRouter
    from cyrene.core.context.task_storage import working_node

    with ContextStoreRouter(tmp_path / "context") as router:
        tree = router.create_tree({"role": "system"}, tree_id="mixed", root_id="root")
        old = {"body": [{"message": {"role": "user", "content": "first"}}]}
        new = {"body": [{"message": {"role": "user", "content": "second"}}]}
        state = {"active": "live", "documents": {"old": old, "live": {"body": []}}}
        router.update_node(tree.id, tree.root_id, {"_task_contexts": state})
        root = working_node(router, tree.id, tree.root_id).value
        docs = root["_task_contexts"]["documents"]
        ref = deepcopy(docs["old"])
        docs["new"] = new
        full = router.update_node(tree.id, tree.root_id, root)
        assert docs["old"] == ref and ref != old
        assert full.value["_task_contexts"]["documents"] == {**state["documents"], "new": new}
        assert router.get_node(tree.id, tree.root_id).value == full.value


def test_working_path_preserves_visible_input_and_keeps_archived_turns_out(tmp_path):
    from cyrene.core.context import ContextStoreRouter
    from cyrene.core.context.projection import project_model_messages
    from cyrene.core.context.task_storage import working_path
    with ContextStoreRouter(tmp_path / "context") as tree:
        root = tree.create_tree({"role":"system","_task_contexts":{"active":"live",
            "documents":{"live":{"body":[]}, "archive":{"body":[]}}, "shared":{"body":[]}}},
            tree_id="chat", root_id="root")
        parent = root.root_id
        for i in range(20):
            owner = "live" if i == 19 else "archive"
            user = tree.mount("chat", parent, {"role":"user","content":str(i),"run_id":str(i)})
            parent = tree.mount("chat", user.id, {"role":"assistant","content":str(i),
                "task_context_id":owner, "run_id":str(i)}).id
        path = working_path(tree, "chat", parent)
        full = tree.get_path("chat", parent)
        assert len(path) == 3
        assert project_model_messages(path) == project_model_messages(full)
        # A forked turn carrying the same owner cannot leak into this branch.
        fork = tree.mount("chat", "root", {"role":"user","content":"fork","run_id":"f"})
        leaf = tree.mount("chat", fork.id, {"role":"assistant","task_context_id":"live","content":"other"})
        assert project_model_messages(working_path(tree,"chat",leaf.id)) == project_model_messages(tree.get_path("chat",leaf.id))


def test_working_path_reuses_only_the_selected_leaf_and_revision(tmp_path):
    from cyrene.core.context import ContextStoreRouter
    from cyrene.core.context.graph_reads import model_read_scope
    from cyrene.core.context.task_storage import working_path

    directory = tmp_path / "context"
    with ContextStoreRouter(directory) as tree, ContextStoreRouter(directory) as writer:
        state = {"active": "live", "documents": {"live": {"body": []}}}
        tree.create_tree({"role": "system", "_task_contexts": state}, tree_id="chat", root_id="root")
        user = tree.mount("chat", "root", {"role": "user", "content": "question"})
        reply = {"role": "assistant", "content": "first", "task_context_id": "live"}
        first = tree.mount("chat", user.id, reply)
        retry = tree.mount("chat", user.id, dict(reply, content="retry"))
        with model_read_scope(tree, "chat") as cache:
            original = working_path(tree, "chat", first.id)
            assert working_path(tree, "chat", first.id) is original
            sibling = working_path(tree, "chat", retry.id)
            assert [n.id for n in sibling] == ["root", user.id, retry.id]
            writer.update_node("chat", user.id, {"role": "user", "content": "edited"})
            refreshed = working_path(tree, "chat", retry.id)
            assert refreshed[-2].value["content"] == "edited"
            assert sibling[-2].value["content"] == "question"
        assert cache.working_snapshot is None


def test_tool_heavy_latest_window_returns_user_anchor_without_changing_page_boundaries(tmp_path):
    repo = ChatRepository(str(tmp_path / "history.db"))
    messages = [{"id": "question", "role": "user", "content": "Run tools"}]
    messages.extend({"id": str(i), "role": "assistant", "content": str(i)} for i in range(80))
    repo.write({"chats": [{"id": "chat", "messages": messages}]})
    latest = repo.message_window("chat", 64)
    assert latest["_historyAnchor"] == messages[0]
    assert latest["messages"] == messages[-64:]
    older = repo.message_window("chat", 64, latest["historyBefore"])
    assert older["messages"] + latest["messages"] == messages
    assert "_historyAnchor" not in older


def test_task_context_execute_avoids_redundant_path_reads_and_inactive_expansions(tmp_path, monkeypatch):
    import asyncio
    from cyrene.core.context import ContextStoreRouter
    from cyrene.core.context import task_storage
    from cyrene.core.context.tasks import TaskContexts

    class _MiniSession:
        def __init__(self, store, tree):
            self.store = store
            self.tree = tree
            self._leaf_id = tree.root_id
            self.workspace = tmp_path

        def _configured_compaction_limit(self):
            return 0

        def _direct_model_tool_definitions(self):
            return []

        def _linearized_context_commit(self):
            from contextlib import nullcontext
            return nullcontext()

    with ContextStoreRouter(tmp_path / "context") as router:
        tree = router.create_tree({"role": "system"}, tree_id="perf", root_id="root")
        session = _MiniSession(router, tree)
        tasks = TaskContexts(session)
        tasks.initialize()

        cold_a_body = [{"message": {"role": "user", "content": "cold-a-" * 200}}]
        cold_b_body = [{"message": {"role": "user", "content": "cold-b-" * 200}}]
        live_body = [{"message": {"role": "user", "content": "live-note"}}]
        state = {
            "active": "live",
            "documents": {
                "cold_a": {"title": "Cold A", "summary": "summary a", "body": cold_a_body, "covered": []},
                "cold_b": {"title": "Cold B", "summary": "summary b", "body": cold_b_body, "covered": []},
                "live": {"title": "Live", "summary": "", "body": live_body, "covered": []},
            },
            "shared": {"body": []},
            "receipts": {},
            "shared_token_budget": 16000,
        }
        tasks.write(state)
        user = router.mount(tree.id, tree.root_id, {"role": "user", "content": "hi", "task_context_id": "live"})
        asst = router.mount(tree.id, user.id, {"role": "assistant", "content": "ok", "task_context_id": "live"})
        session._leaf_id = asst.id
        tasks.sync()

        expanded_digests = []
        original_expand = task_storage.expand

        def spy_expand(db, value):
            for doc in task_storage.documents(value).values():
                if isinstance(doc, dict) and task_storage.referenced(doc.get("body")):
                    expanded_digests.append(doc["body"][task_storage._REF])
            return original_expand(db, value)

        path_calls = []
        original_get_path = router.get_path

        def spy_get_path(tree_id, node_id):
            path_calls.append((tree_id, node_id))
            return original_get_path(tree_id, node_id)

        monkeypatch.setattr(task_storage, "expand", spy_expand)
        monkeypatch.setattr(router, "get_path", spy_get_path)

        # Catalog search and metadata update need neither full get_path nor inactive body expansion.
        found = asyncio.run(tasks.execute("edit_context_catalog", {"action": "search", "query": "Cold"}, "r-search"))
        assert [entry["id"] for entry in found["entries"]] == ["cold_a", "cold_b"]
        assert not expanded_digests and not path_calls

        asyncio.run(tasks.execute("edit_context_catalog", {"action": "update", "context_id": "cold_a", "title": "Cold A2"}, "r-upd"))
        assert not expanded_digests and not path_calls

        # Unload uses readonly path without calling store.get_path or expanding cold_a/cold_b.
        asyncio.run(tasks.execute("unload_context", {"summary": "paused live"}, "r-unload"))
        assert not expanded_digests and not path_calls

        # Loading cold_a expands only cold_a (1 digest), not cold_b or live.
        asyncio.run(tasks.execute("load_context", {"context_id": "cold_a"}, "r-load"))
        assert len(expanded_digests) == 1
        assert not path_calls

        # Full portable root in SQLite still contains every document intact.
        monkeypatch.setattr(task_storage, "expand", original_expand)
        full_root = router.get_node(tree.id, tree.root_id).value["_task_contexts"]
        assert full_root["active"] == "cold_a"
        assert full_root["documents"]["cold_a"]["title"] == "Cold A2"
        assert full_root["documents"]["cold_a"]["body"] == cold_a_body
        assert full_root["documents"]["cold_b"]["body"] == cold_b_body
        assert full_root["documents"]["live"]["summary"] == "paused live"
