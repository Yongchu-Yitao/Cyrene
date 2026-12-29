from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from cyrene.core.context.router import ContextStoreRouter
from cyrene.workbench.core_adapter.context_pruning import (
    prune_context_for_turns,
    truncate_context_before_user,
)
from cyrene.workbench.http.workbench.chat_routes.context import ChatRouteContext
from cyrene.workbench.http.workbench.chat_routes.message_routes import (
    expand_delete_indices,
    register_message_routes,
)


def _make_runtime_with_tree(tmp_path: Path, chat_id: str):
    state_root = tmp_path / "state"
    router = ContextStoreRouter(state_root / "context")
    tree = router.create_tree({"role": "system", "content": "sys"}, tree_id=chat_id)
    u1 = router.mount(tree.id, tree.root_id, {"role": "user", "content": "hello 1"})
    a1 = router.mount(tree.id, u1.id, {"role": "assistant", "content": "reply 1", "run_id": "run_1", "answer_complete": True})
    u2 = router.mount(tree.id, a1.id, {"role": "user", "content": "hello 2"})
    t2 = router.mount(tree.id, u2.id, {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "Read"}]})
    r2 = router.mount(tree.id, t2.id, {"role": "tool_results", "results": [{"call_id": "c1", "value": "ok"}]})
    a2 = router.mount(tree.id, r2.id, {"role": "assistant", "content": "reply 2", "run_id": "run_2", "answer_complete": True})
    u3 = router.mount(tree.id, a2.id, {"role": "user", "content": "hello 3"})
    a3 = router.mount(tree.id, u3.id, {"role": "assistant", "content": "reply 3", "run_id": "run_3", "answer_complete": True})
    router.commit_state(tree.id, a3.id, "run_3")
    router.close()

    runtime = SimpleNamespace(
        _state_root=lambda: state_root,
        _close_idle_bridge_sync=lambda _cid: None,
    )
    return runtime, state_root


def _read_roles_and_contents(state_root: Path, chat_id: str):
    router = ContextStoreRouter(state_root / "context")
    try:
        tree = router.get_tree(chat_id)
        nodes = router.get_subtree(tree.id, tree.root_id)
        if len(nodes) <= 1:
            return [("system", "sys")]
        committed, _ = router.committed_state(tree.id)
        from cyrene.core.context.paths import select_context_leaf
        leaf = select_context_leaf(nodes, committed)
        path = router.get_path(tree.id, leaf.id)
        return [(n.value.get("role"), n.value.get("content", "")) for n in path]
    finally:
        router.close()


def test_expand_delete_indices_cleans_associated_activity_cards():
    messages = [
        {"id": "u1", "role": "user", "content": "hi"},
        {"id": "act1", "role": "assistant", "activityCard": True, "trace": [{"tool": "Read"}]},
        {"id": "a1", "role": "assistant", "content": "done 1"},
        {"id": "u2", "role": "user", "content": "next"},
        {"id": "act2", "role": "assistant", "activityCard": True, "reasoning": "thinking"},
        {"id": "a2", "role": "assistant", "content": "done 2"},
    ]
    # Deleting assistant reply a1 also deletes its immediately preceding activity card act1
    assert expand_delete_indices(messages, ["a1"], "single") == {1, 2}
    # Deleting from a2 onward includes act2 and a2
    assert expand_delete_indices(messages, ["a2"], "from_here") == {4, 5}
    # Deleting from u2 onward deletes u2, act2, a2
    assert expand_delete_indices(messages, ["u2"], "from_here") == {3, 4, 5}


def test_truncate_context_before_user_rewinds_for_inplace_edit(tmp_path: Path):
    runtime, state_root = _make_runtime_with_tree(tmp_path, "chat_1")
    result = truncate_context_before_user(runtime, "chat_1", 2)
    assert result["updated"] is True
    assert _read_roles_and_contents(state_root, "chat_1") == [
        ("system", "sys"),
        ("user", "hello 1"),
        ("assistant", "reply 1"),
    ]


def test_prune_context_for_turns_removes_middle_turn_and_preserves_later_turns(tmp_path: Path):
    runtime, state_root = _make_runtime_with_tree(tmp_path, "chat_mid")
    result = prune_context_for_turns(
        runtime,
        "chat_mid",
        [
            {"keep_user": True, "keep_reply": True},
            {"keep_user": False, "keep_reply": False},
            {"keep_user": True, "keep_reply": True},
        ],
    )
    assert result["updated"] is True
    assert _read_roles_and_contents(state_root, "chat_mid") == [
        ("system", "sys"),
        ("user", "hello 1"),
        ("assistant", "reply 1"),
        ("user", "hello 3"),
        ("assistant", "reply 3"),
    ]


def test_message_delete_and_inplace_edit_http_routes(tmp_path: Path):
    runtime, state_root = _make_runtime_with_tree(tmp_path, "chat_http")
    store = {
        "chat_http": {
            "id": "chat_http",
            "projectId": "proj_1",
            "messages": [
                {"id": "u1", "role": "user", "content": "hello 1"},
                {"id": "a1", "role": "assistant", "content": "reply 1"},
                {"id": "u2", "role": "user", "content": "hello 2", "attachments": [{"name": "a.png"}]},
                {"id": "act2", "role": "assistant", "activityCard": True, "trace": [{"tool": "Read"}]},
                {"id": "a2", "role": "assistant", "content": "reply 2"},
                {"id": "u3", "role": "user", "content": "hello 3"},
                {"id": "a3", "role": "assistant", "content": "reply 3"},
            ],
        }
    }
    running_chats: set[str] = set()

    class Repo:
        def get(self, cid):
            return store.get(cid)

        def write_one(self, chat, base_chat=None):
            store[chat["id"]] = chat
            return chat

    service = SimpleNamespace(
        repository=Repo(),
        run_manager=SimpleNamespace(
            get=lambda cid: object() if cid in running_chats else None,
            conversation_runtime=runtime,
        ),
        utc_now_iso=lambda: "2026-12-29T12:00:00Z",
        completed_turn_count=lambda c: sum(1 for m in c.get("messages", []) if m.get("role") == "assistant" and not m.get("activityCard")),
        short_id=lambda prefix: f"{prefix}_edited",
        public_chat_full=lambda c: c,
    )

    app = FastAPI()
    register_message_routes(
        app,
        ChatRouteContext(
            service=service,
            bot=None,
            db_path=tmp_path / "db.sqlite",
            conversation_context=None,
            conversation_inbox=None,
        ),
    )
    client = TestClient(app)

    # Guard while running
    running_chats.add("chat_http")
    resp_busy = client.post("/api/workbench/chats/chat_http/messages/delete", json={"messageIds": ["a2"], "mode": "single"})
    assert resp_busy.status_code == 409
    running_chats.clear()

    # Delete middle turn (u2 + a2; act2 auto-cleaned)
    resp_del = client.post("/api/workbench/chats/chat_http/messages/delete", json={"messageIds": ["u2", "a2"], "mode": "batch"})
    assert resp_del.status_code == 200
    body_del = resp_del.json()
    assert body_del["deletedIds"] == ["u2", "act2", "a2"]
    assert [m["id"] for m in body_del["chat"]["messages"]] == ["u1", "a1", "u3", "a3"]
    assert _read_roles_and_contents(state_root, "chat_http") == [
        ("system", "sys"),
        ("user", "hello 1"),
        ("assistant", "reply 1"),
        ("user", "hello 3"),
        ("assistant", "reply 3"),
    ]

    # In-place edit on u3 truncates a3 and replaces u3 with edited message
    resp_edit = client.post("/api/workbench/chats/chat_http/messages/u3/edit", json={"content": "hello 3 revised"})
    assert resp_edit.status_code == 200
    body_edit = resp_edit.json()
    assert body_edit["removedCount"] == 1
    assert [(m["role"], m["content"]) for m in body_edit["chat"]["messages"]] == [
        ("user", "hello 1"),
        ("assistant", "reply 1"),
        ("user", "hello 3 revised"),
    ]
    # ContextTree was truncated right before u3 so forkReplay will cleanly append the revised u3
    assert _read_roles_and_contents(state_root, "chat_http") == [
        ("system", "sys"),
        ("user", "hello 1"),
        ("assistant", "reply 1"),
    ]


def test_personal_assistant_supports_delete_and_edit_but_rejects_fork(tmp_path):
    from cyrene.workbench.http.workbench.chat_routes.fork_routes import register_fork_routes
    from cyrene.workbench.projects.assistant import ASSISTANT_ID, ASSISTANT_SCOPE_ID

    runtime, state_root = _make_runtime_with_tree(tmp_path, ASSISTANT_ID)

    assistant_chat = {
        "id": ASSISTANT_ID,
        "projectId": ASSISTANT_SCOPE_ID,
        "title": "Cyrene",
        "messages": [
            {"id": "u1", "role": "user", "content": "hello 1"},
            {"id": "a1", "role": "assistant", "content": "reply 1"},
            {"id": "u2", "role": "user", "content": "hello 2"},
            {"id": "a2", "role": "assistant", "content": "reply 2"},
            {"id": "u3", "role": "user", "content": "hello 3"},
            {"id": "a3", "role": "assistant", "content": "reply 3"},
        ],
    }

    class FakeRepo:
        def get(self, cid):
            return assistant_chat if cid == ASSISTANT_ID else None

        def read(self):
            return {"chats": [assistant_chat]}

        def find(self, payload, cid):
            return next((c for c in payload.get("chats", []) if c.get("id") == cid), None)

        def write(self, store):
            pass

        def write_one(self, updated, base_chat=None):
            snapshot = dict(updated)
            assistant_chat.clear()
            assistant_chat.update(snapshot)

    class FakeRunManager:
        def __init__(self):
            self.conversation_runtime = runtime

        def get(self, _cid):
            return None

    class FakeService:
        def __init__(self):
            self.repository = FakeRepo()
            self.run_manager = FakeRunManager()

        def utc_now_iso(self):
            return "2026-12-29T12:00:00Z"

        def short_id(self, prefix):
            return f"{prefix}_edited"

        def completed_turn_count(self, chat):
            return sum(1 for m in chat.get("messages", []) if m.get("role") == "assistant")

        def public_chat_full(self, chat):
            return dict(chat)

    app = FastAPI()
    ctx = ChatRouteContext(
        service=FakeService(),
        bot=None,
        db_path=tmp_path / "db.sqlite",
        conversation_context=None,
        conversation_inbox=None,
    )
    register_message_routes(app, ctx)
    register_fork_routes(app, ctx)
    client = TestClient(app)

    # Forking assistant_global is rejected
    resp_fork = client.post(
        f"/api/workbench/chats/{ASSISTANT_ID}/fork",
        json={"messageId": "u1", "content": "branch", "preserveMessage": True},
    )
    assert resp_fork.status_code == 400
    assert resp_fork.json()["code"] == "fork_not_supported"

    # Deleting messages in assistant_global works
    resp_del = client.post(
        f"/api/workbench/chats/{ASSISTANT_ID}/messages/delete",
        json={"messageIds": ["a3"], "mode": "single"},
    )
    assert resp_del.status_code == 200
    assert [m["id"] for m in resp_del.json()["chat"]["messages"]] == ["u1", "a1", "u2", "a2", "u3"]

    # In-place editing in assistant_global works
    resp_edit = client.post(
        f"/api/workbench/chats/{ASSISTANT_ID}/messages/u3/edit",
        json={"content": "hello 3 revised"},
    )
    assert resp_edit.status_code == 200
    assert resp_edit.json()["chat"]["messages"][-1]["content"] == "hello 3 revised"
    assert _read_roles_and_contents(state_root, ASSISTANT_ID) == [
        ("system", "sys"),
        ("user", "hello 1"),
        ("assistant", "reply 1"),
        ("user", "hello 2"),
        ("assistant", ""),
        ("tool_results", ""),
        ("assistant", "reply 2"),
    ]
