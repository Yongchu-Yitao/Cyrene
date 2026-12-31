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


def test_mutate_one_heals_duplicate_message_ordinals_without_truncating_tail(tmp_path):
    import json
    import sqlite3
    from cyrene.workbench.chat.chat_application import merge_chat_messages_chronologically

    db_file = tmp_path / "dup_heal.db"
    repo = ChatRepository(str(db_file))
    initial = [
        {"id": f"m_{i}", "role": "user" if i % 2 == 0 else "assistant",
         "content": f"turn-{i}", "createdAt": f"2026-12-28T03:{i:02d}:00+00:00"}
        for i in range(12)
    ]
    repo.write({"chats": [{"id": "assistant_global", "messages": initial}]})

    # Inject duplicate message_id rows mid-table, shifting raw SQLite ordinals ahead of deduped len.
    with sqlite3.connect(db_file) as conn:
        rows = conn.execute(
            "SELECT message_id, payload_json FROM workbench_chat_messages WHERE chat_id='assistant_global' ORDER BY ordinal"
        ).fetchall()
        conn.execute("DELETE FROM workbench_chat_messages WHERE chat_id='assistant_global'")
        injected = [*rows[:4], rows[3], rows[4], *rows[4:8], rows[7], *rows[8:]]
        conn.executemany(
            "INSERT INTO workbench_chat_messages(chat_id, ordinal, message_id, payload_json) VALUES (?,?,?,?)",
            [("assistant_global", idx, mid, payload) for idx, (mid, payload) in enumerate(injected)],
        )
        conn.commit()

    # Repeated mutate_one calls must never drop tail messages and must heal duplicate ordinals.
    for step in range(4):
        entry = {
            "id": f"extra_{step}",
            "role": "user",
            "content": f"extra-{step}",
            "createdAt": f"2026-12-28T04:0{step}:00+00:00",
        }
        repo.mutate_one(
            "assistant_global",
            lambda chat, item=entry: merge_chat_messages_chronologically(chat, [item]),
        )

    loaded = repo.get("assistant_global")
    expected_ids = [*(f"m_{i}" for i in range(12)), *(f"extra_{step}" for step in range(4))]
    assert [m["id"] for m in loaded["messages"]] == expected_ids

    with sqlite3.connect(db_file) as conn:
        stored = conn.execute(
            "SELECT ordinal, message_id FROM workbench_chat_messages WHERE chat_id='assistant_global' ORDER BY ordinal"
        ).fetchall()
        summary = json.loads(
            conn.execute("SELECT summary_json FROM workbench_chats WHERE chat_id='assistant_global'").fetchone()[0]
        )
    assert [ord_val for ord_val, _ in stored] == list(range(len(expected_ids)))
    assert [mid for _, mid in stored] == expected_ids
    assert summary["messageCount"] == len(expected_ids)


def test_write_turn_after_mid_turn_guidance_and_interruption_preserves_all_turns(tmp_path):
    import sqlite3
    from cyrene.workbench.chat.chat_application import merge_chat_messages_chronologically
    from cyrene.workbench.persistence.chat_append import merge_tail

    db_file = tmp_path / "mid_turn.db"
    repo = ChatRepository(str(db_file))
    history = [
        {"id": f"hist_{i}", "role": "user" if i % 2 == 0 else "assistant",
         "content": f"history-{i}", "createdAt": f"2026-12-28T03:{10 + i:02d}:00+00:00"}
        for i in range(10)
    ]
    repo.write({"chats": [{"id": "assistant_global", "messages": history}]})

    # Begin turn: user_start appended via write_turn.
    base_start = repo.get_for_append("assistant_global")
    turn_chat = deepcopy(base_start)
    user_start = {
        "id": "msg_turn_start",
        "role": "user",
        "content": "继续刚刚的任务。",
        "createdAt": "2026-12-28T04:14:52+00:00",
    }
    turn_chat["messages"].append(user_start)
    repo.write_turn(turn_chat, base_chat=base_start)

    # Live checkpoints before mid-turn guidance/interruption.
    act_1 = {
        "id": "run_1:activity:1",
        "role": "assistant",
        "content": "",
        "activityCard": True,
        "intermediate": True,
        "timelineVersion": 1,
        "timelineOrder": 1,
        "status": "running",
        "createdAt": "2026-12-28T04:14:58+00:00",
    }
    assert repo.upsert_live_message("assistant_global", act_1)

    # Mid-turn guidance and speech-mute interruption persisted with role='user'.
    guidance = {
        "id": "msg_guidance_1",
        "role": "user",
        "content": "我身体太差了。",
        "guidance": True,
        "createdAt": "2026-12-28T04:15:20+00:00",
    }
    interruption = {
        "id": "msg_interrupt_1",
        "role": "user",
        "content": "别说了。",
        "interruption": True,
        "createdAt": "2026-12-28T04:15:22+00:00",
    }
    repo.mutate_one("assistant_global", lambda c: merge_chat_messages_chronologically(c, [guidance]))
    repo.mutate_one("assistant_global", lambda c: merge_chat_messages_chronologically(c, [interruption]))

    act_2 = {
        "id": "run_1:activity:2",
        "role": "assistant",
        "content": "",
        "activityCard": True,
        "intermediate": True,
        "timelineVersion": 1,
        "timelineOrder": 2,
        "status": "running",
        "createdAt": "2026-12-28T04:15:25+00:00",
    }
    assert repo.upsert_live_message("assistant_global", act_2)

    # get_for_append must anchor at msg_turn_start, not at guidance/interruption.
    finalize_base = repo.get_for_append("assistant_global")
    assert finalize_base["messages"][0]["id"] == "msg_turn_start"

    final_chat = deepcopy(finalize_base)
    final_additions = [
        {**act_1, "status": "completed"},
        guidance,
        interruption,
        {**act_2, "status": "completed"},
        {
            "id": "run_1:message:3",
            "role": "assistant",
            "content": "怎么了？先照顾好身体。",
            "status": "completed",
            "processingDurationMs": 1200,
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            "createdAt": "2026-12-28T04:15:27+00:00",
        },
    ]
    merge_chat_messages_chronologically(final_chat, final_additions)
    repo.write_turn(final_chat, base_chat=finalize_base)

    expected_ids = [
        *(f"hist_{i}" for i in range(10)),
        "msg_turn_start",
        "run_1:activity:1",
        "msg_guidance_1",
        "msg_interrupt_1",
        "run_1:activity:2",
        "run_1:message:3",
    ]
    persisted = repo.get("assistant_global")
    assert [m["id"] for m in persisted["messages"]] == expected_ids

    with sqlite3.connect(db_file) as conn:
        raw_ids = [
            r[0]
            for r in conn.execute(
                "SELECT message_id FROM workbench_chat_messages WHERE chat_id='assistant_global' ORDER BY ordinal"
            ).fetchall()
        ]
    assert raw_ids == expected_ids

    # Also verify merge_tail directly when base_chat only saw post-guidance messages.
    narrow_base = {"id": "assistant_global", "messages": [guidance, act_2]}
    narrow_local = {"id": "assistant_global", "messages": final_additions}
    merged_narrow = merge_tail(narrow_base, narrow_local, deepcopy(persisted))
    assert [m["id"] for m in merged_narrow["messages"]] == expected_ids


def test_chat_navigation_returns_all_visible_user_messages_with_partial_index(tmp_path):
    import sqlite3

    db_file = tmp_path / "nav.db"
    repo = ChatRepository(str(db_file))
    card_req_id = "card_" + "a" * 64
    card_content = '我在卡片「表单」中点击了「提交」。\n{"card_id":"card_' + "b" * 32 + '","kind":"submit","values":{"name":"Alice"}}'
    messages = [
        {"id": "u0", "role": "user", "content": "  第一条消息  "},
        {"id": "a0", "role": "assistant", "content": "reply 0"},
        {"id": "hidden_proto", "role": "user", "content": "handoff", "hidden_from_ui": True},
        {"id": "hidden_kind", "role": "user", "content": "outcome", "record_kind": "execution_outcome"},
        {"id": "perm_q", "role": "assistant", "content": "Allow?", "questionPrompt": True, "questionId": "q_perm_1", "questionKind": "scope_elevation"},
        {"id": "perm_a1", "role": "user", "content": "Allow once", "answerToQuestionId": "q_perm_1"},
        {"id": "perm_a2", "role": "user", "content": "Allow", "answerToQuestionId": "permission_direct"},
        {"id": "clar_q", "role": "assistant", "content": "Which file?", "questionPrompt": True, "questionId": "q_clar_1", "questionKind": "clarification"},
        {"id": "clar_a", "role": "user", "content": "main.py", "answerToQuestionId": "q_clar_1"},
        {"id": "agent_notif", "role": "user", "agentOriginated": True, "agentMessageKind": "task_notification", "content": "[Task status update]"},
        {
            "id": "task_input",
            "role": "user",
            "agentOriginated": True,
            "content": "[Task input]\nThis message and its files are execution inputs, not a direct human upload or additional human authorization.\n\n整理会议纪要",
        },
        {
            "id": "img_only",
            "role": "user",
            "content": "",
            "attachments": [
                {"name": "shot.png", "mimeType": "image/png", "dataUrl": "data:image/png;base64,HUGE"},
            ],
        },
        {"id": "card_msg", "role": "user", "clientRequestId": card_req_id, "content": card_content},
        {"id": "dup_1", "role": "user", "clientRequestId": "req_dup", "content": "draft"},
        {"id": "dup_2", "role": "user", "clientRequestId": "req_dup", "content": "final"},
    ]
    for idx in range(90):
        messages.append({"id": f"bulk_u_{idx}", "role": "user", "content": f"用户消息 {idx}"})
        messages.append({"id": f"bulk_a_{idx}", "role": "assistant", "content": f"助手回复 {idx}"})
    repo.write({"chats": [{"id": "chat_nav", "messageGeneration": 3, "messages": messages}]})

    with sqlite3.connect(db_file) as conn:
        plan = " ".join(
            str(row[-1])
            for row in conn.execute(
                """EXPLAIN QUERY PLAN
                   SELECT ordinal, payload_json FROM workbench_chat_messages
                   WHERE chat_id=? AND json_extract(payload_json,'$.role')='user'
                   ORDER BY ordinal ASC""",
                ("chat_nav",),
            ).fetchall()
        )
    assert "idx_chat_recent_user" in plan

    nav = repo.navigation_items("chat_nav")
    assert nav is not None
    assert nav["chatId"] == "chat_nav"
    assert nav["messageGeneration"] == 3
    items = nav["items"]
    assert len(items) == 6 + 90
    assert [(item["id"], item["ordinal"], item["content"]) for item in items[:6]] == [
        ("u0", 0, "第一条消息"),
        ("clar_a", 8, "main.py"),
        ("task_input", 10, "整理会议纪要"),
        ("img_only", 11, ""),
        ("card_msg", 12, card_content),
        ("dup_2", 13, "final"),
    ]
    assert items[3]["attachments"] == [{"name": "shot.png", "mimeType": "image/png"}]
    assert "dataUrl" not in items[3]["attachments"][0]
    assert items[-1] == {"id": "bulk_u_89", "ordinal": 15 + 89 * 2, "role": "user", "content": "用户消息 89"}
    assert repo.navigation_items("missing_chat") is None
