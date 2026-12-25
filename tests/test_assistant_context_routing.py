"""Regression tests for context switching proactivity, routing, unload-to-idle, batch archive and card ID validation."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace

import pytest

from cyrene.core.context.tasks import fork_task_state
from cyrene.plugins.builtin.cyrene_cards.schemas import CardError
from cyrene.plugins.builtin.cyrene_cards.service import CardService
from cyrene.plugins.builtin.session_management import context as sm_context
from cyrene.plugins.builtin.session_management.host import WorkbenchHost
from cyrene.plugins.builtin.session_management.store import Store
from test_task_contexts import command, make_session, run


def test_switch_context_unload_stays_idle_without_ghost_context(tmp_path):
    calls = 0

    async def model(arguments, context):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"content": "Working on reimbursement."}
        if calls == 2:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "u1",
                        "name": "switch_context",
                        "arguments": {
                            "context_id": None,
                            "unload": True,
                            "summary": "User closed reimbursement topic; no pending work.",
                        },
                    }
                ],
            }
        if calls == 3:
            return {"content": "Got it, closing this topic. Let me know what you need next."}
        return {"content": "Starting fresh."}

    s = make_session(tmp_path, model)
    try:
        s.submit("Check travel reimbursement rules", run_id="r1")
        run(s.drain())
        first_ctx = s.task_contexts.read()["active"]
        assert first_ctx is not None
        command(s, "edit_context_catalog", {"action": "update", "context_id": first_ctx, "title": "Reimbursement"}, "name1")

        s.submit("Never mind, drop this topic", run_id="r2")
        run(s.drain())
        state = s.task_contexts.read()
        assert state["active"] is None
        assert list(state["documents"].keys()) == [first_ctx]
        assert "closed reimbursement" in state["documents"][first_ctx]["summary"]

        # Replay via fork_task_state must keep active=None and never insert None into documents.
        path = s.store.get_path(s.tree.id, s._leaf_id)
        replayed = fork_task_state(path)
        assert replayed["active"] is None
        assert None not in replayed["documents"]
        assert list(replayed["documents"].keys()) == [first_ctx]
    finally:
        s.close()


def test_switch_context_unload_validation_errors(tmp_path):
    s = make_session(tmp_path)
    try:
        with pytest.raises(ValueError, match="No active context"):
            command(s, "switch_context", {"context_id": None, "unload": True, "summary": "done"}, "err-none")
        a = s.task_contexts.ensure("a")
        with pytest.raises(ValueError, match="context_id=null"):
            command(s, "switch_context", {"context_id": a, "unload": True, "summary": "done"}, "err-id")
        with pytest.raises(ValueError, match="cannot be combined with title"):
            command(s, "switch_context", {"context_id": None, "unload": True, "title": "Oops", "summary": "done"}, "err-title")
        assert s.task_contexts.read()["active"] == a
    finally:
        s.close()


def test_batch_archive_and_restore_catalog_and_count_trigger(tmp_path):
    s = make_session(tmp_path)
    try:
        created = []
        for idx in range(12):
            receipt = command(
                s,
                "switch_context",
                {
                    "context_id": None,
                    "title": f"Task {idx}",
                    **({"summary": f"Paused {idx - 1}"} if idx > 0 else {}),
                },
                f"new-{idx}",
            )
            created.append(receipt["active_context_id"])

        active = created[-1]
        inactive = created[:-1]

        # Count-based reminder fires when >= 12 unarchived contexts exist, even well under 30% token usage.
        s._configured_compaction_limit = lambda: 200_000
        seen = []

        async def model(arguments, context):
            seen.append(deepcopy(arguments["messages"]))
            return {"content": "ok"}

        s._plugin_service_values["model"] = None
        s.registry.register_plugin(
            s.registry.registered("Read").plugin,
            source="noop-check",
        ) if False else None

        # Reject batch containing active context without mutating any entries.
        with pytest.raises(ValueError, match="active context"):
            command(s, "edit_context_catalog", {"action": "archive", "context_ids": [inactive[0], active]}, "bad-batch")
        assert not s.task_contexts.read()["documents"][inactive[0]].get("archived")

        # Batch archive inactive contexts atomically.
        archived_res = command(
            s,
            "edit_context_catalog",
            {"action": "archive", "context_ids": inactive[:5]},
            "batch-archive",
        )
        assert archived_res["context_ids"] == inactive[:5]
        docs = s.task_contexts.read()["documents"]
        assert all(docs[cid].get("archived") is True for cid in inactive[:5])
        assert not docs[active].get("archived")

        # Batch restore atomically.
        restored_res = command(
            s,
            "edit_context_catalog",
            {"action": "restore", "context_ids": inactive[:2]},
            "batch-restore",
        )
        assert restored_res["context_ids"] == inactive[:2]
        docs = s.task_contexts.read()["documents"]
        assert all(docs[cid].get("archived") is False for cid in inactive[:2])
        assert all(docs[cid].get("archived") is True for cid in inactive[2:5])
    finally:
        s.close()


def test_catalog_count_threshold_triggers_below_token_threshold(tmp_path):
    seen = []

    async def model(arguments, context):
        seen.append(str(arguments["messages"]))
        return {"content": "noted"}

    s = make_session(tmp_path, model)
    try:
        s._configured_compaction_limit = lambda: 500_000
        for idx in range(12):
            command(
                s,
                "switch_context",
                {
                    "context_id": None,
                    "title": f"Work {idx}",
                    **({"summary": f"Done {idx - 1}"} if idx > 0 else {}),
                },
                f"mk-{idx}",
            )
        s.submit("Quick question", run_id="r1")
        run(s.drain())
        assert "[Task catalog cleanup: 12 unarchived contexts in catalog]" in seen[-1]
        assert "context_ids" in seen[-1]
    finally:
        s.close()


def test_store_migrates_legacy_sessions_and_tracks_origin_context_id(tmp_path):
    db_path = tmp_path / "sessions.sqlite3"
    # Create a legacy sessions table without origin_context_id.
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE remote_task_snapshots (target TEXT NOT NULL, node TEXT NOT NULL, document TEXT NOT NULL, PRIMARY KEY(target,node));
        CREATE TABLE sessions (id TEXT PRIMARY KEY, owner TEXT NOT NULL, paused INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE task_presentation (task_id TEXT PRIMARY KEY, document TEXT NOT NULL);
        CREATE TABLE effects (key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, result TEXT NOT NULL);
        CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, owner TEXT NOT NULL, target TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued', error TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0);
        CREATE TABLE assistant_wakes (id TEXT PRIMARY KEY, context TEXT NOT NULL, kind TEXT NOT NULL, due REAL NOT NULL, prompt TEXT NOT NULL, version TEXT NOT NULL, state TEXT NOT NULL);
        CREATE TABLE notifications (id TEXT PRIMARY KEY, owner TEXT NOT NULL, target TEXT NOT NULL, payload TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0);
        INSERT INTO sessions(id, owner, paused) VALUES ('managed_legacy', 'assistant_global', 0);
        """
    )
    conn.commit()
    conn.close()

    store = Store(db_path)
    assert store.origin_context_id("managed_legacy") == ""
    store.register("managed_new", "assistant_global", origin_context_id="ctx_visa")
    assert store.origin_context_id("managed_new") == "ctx_visa"

    # Re-registering does not overwrite origin_context_id.
    store.register("managed_new", "assistant_global", origin_context_id="ctx_other")
    assert store.origin_context_id("managed_new") == "ctx_visa"


def test_host_notify_includes_origin_context_id(tmp_path):
    store = Store(tmp_path / "sessions.sqlite3")
    store.register("managed_1", "assistant_global", origin_context_id="ctx_jitrl")
    dispatched = []

    class FakePort:
        async def dispatch_agent_message(self, owner, text, **kwargs):
            dispatched.append((owner, text, kwargs))

    host = WorkbenchHost(lambda: FakePort())
    host.task_store = store
    host.chat = lambda sid: {"createdAt": "2026-12-25T00:00:00Z", "messageGeneration": 0}
    host.status = lambda sid: "idle"

    ok = run(
        host.notify(
            "assistant_global",
            "managed_1",
            "evt_1",
            {
                "owner_version": host.version(host.chat("assistant_global")),
                "event": {"status": "completed", "title": "JitRL", "final_reply": "Done"},
            },
        )
    )
    assert ok is True
    assert len(dispatched) == 1
    assert '"origin_context_id": "ctx_jitrl"' in dispatched[0][1]


def test_assistant_turn_start_anchor_and_routing_only_for_personal_assistant(tmp_path):
    store = Store(tmp_path / "sessions.sqlite3")
    store.register("managed_jitrl", "assistant_global", origin_context_id="ctx_jitrl")
    with store.connect() as db:
        db.execute(
            "INSERT INTO assistant_wakes VALUES (?,?,?,?,?,?,?)",
            ("wake_1", "ctx_visa", "timer", 0, "Check visa", "v1", "pending"),
        )
        db.execute(
            "INSERT INTO assistant_wakes VALUES (?,?,?,?,?,?,?)",
            ("wake_gone", "ctx_deleted", "timer", 0, "Old check", "v1", "pending"),
        )

    docs = {
        "ctx_travel": {"title": "差旅报销", "last_active_at": "2026-12-24T00:00:00+00:00"},
        "ctx_jitrl": {"title": "jitRL 介绍", "last_active_at": "2026-12-23T00:00:00+00:00"},
        "ctx_visa": {"title": "澳洲签证", "last_active_at": "2026-12-22T00:00:00+00:00"},
        "ctx_arch": {"title": "已归档", "last_active_at": "2026-12-21T00:00:00+00:00", "archived": True},
    }
    state = {"active": "ctx_travel", "documents": docs}

    class FakeHooks:
        def __init__(self):
            self.registered = []

        def list(self):
            return []

        def register(self, event, fn, **kwargs):
            self.registered.append((event, fn, kwargs))

    # Ordinary chat (personal_assistant=False) must NOT register the anchor hook.
    ordinary_hooks = FakeHooks()
    sm_context.setup_assistant_context_anchor(
        SimpleNamespace(
            services={"task_contexts": SimpleNamespace(_stored_readonly=lambda: state), "session_management": SimpleNamespace(store=store)},
            data={"personal_assistant": False},
            hooks=ordinary_hooks,
            tree=None,
            tree_id="chat_1",
        )
    )
    assert ordinary_hooks.registered == []

    # Personal assistant registers TURN_START anchor hook.
    pa_hooks = FakeHooks()
    sm_context.setup_assistant_context_anchor(
        SimpleNamespace(
            services={"task_contexts": SimpleNamespace(_stored_readonly=lambda: state), "session_management": SimpleNamespace(store=store)},
            data={"personal_assistant": True},
            hooks=pa_hooks,
            tree=None,
            tree_id="assistant_global",
        )
    )
    assert len(pa_hooks.registered) == 1
    mount = pa_hooks.registered[0][1]
    now = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)

    # 1. Normal user turn: active + idle + recent unarchived index (excluding archived & active).
    res = run(mount(SimpleNamespace(time=now, payload={"metadata": {}, "user_request": "办签证网址"})))
    assert "[Task context check]" in res["context"]
    assert 'ctx_travel ("差旅报销", idle 1d)' in res["context"]
    assert 'ctx_jitrl ("jitRL 介绍")' in res["context"]
    assert 'ctx_visa ("澳洲签证")' in res["context"]
    assert "ctx_arch" not in res["context"]

    # 2. Task notification mismatch: routes to origin_context_id, does NOT emit generic user anchor.
    res_notif = run(
        mount(
            SimpleNamespace(
                time=now,
                payload={
                    "metadata": {"agent_message_kind": "task_notification", "origin_session_id": "managed_jitrl"},
                    "user_request": '[Task status update]\n{"origin_context_id":"ctx_jitrl"}',
                },
            )
        )
    )
    assert "[Context routing]" in res_notif["context"]
    assert "[Task context check]" not in res_notif["context"]
    assert 'ctx_jitrl ("jitRL 介绍")' in res_notif["context"]
    assert 'ctx_travel ("差旅报销")' in res_notif["context"]

    # 3. Task notification already in origin context: silent (no duplicate noise).
    state["active"] = "ctx_jitrl"
    res_same = run(
        mount(
            SimpleNamespace(
                time=now,
                payload={
                    "metadata": {"agent_message_kind": "task_notification", "origin_session_id": "managed_jitrl"},
                    "user_request": "",
                },
            )
        )
    )
    assert res_same == {}

    # 4. Private wakeup mismatch & obsolete target.
    res_wake = run(
        mount(
            SimpleNamespace(
                time=now,
                payload={"metadata": {"agent_message_kind": "assistant_wakeup", "client_request_id": "wake_1"}},
            )
        )
    )
    assert "[Context routing]" in res_wake["context"]
    assert 'ctx_visa ("澳洲签证")' in res_wake["context"]

    res_gone = run(
        mount(
            SimpleNamespace(
                time=now,
                payload={"metadata": {"agent_message_kind": "assistant_wakeup", "client_request_id": "wake_gone"}},
            )
        )
    )
    assert "no longer exists" in res_gone["context"]


def test_welcome_card_validates_target_context_id(tmp_path):
    valid_ids = {"ctx_valid"}
    service = CardService(tmp_path / "cards", valid_context_ids=lambda owner: valid_ids)

    def home_spec(target_id):
        action = {
            "action_id": "go",
            "label": "继续",
            "kind": "submit",
            "fields": [],
            "intent": "继续原任务",
        }
        if target_id is not None:
            action["target_context_id"] = target_id
        return {
            "title": "欢迎回来",
            "home_kind": "overview",
            "blocks": [
                {
                    "block_id": "pending",
                    "type": "action_list",
                    "title": "待你确认",
                    "collapsed": True,
                    "items": [{"item_id": "i1", "label": "某任务", "action_ids": ["go"]}],
                }
            ],
            "actions": [action],
        }

    # Unknown target_context_id rejected on create.
    with pytest.raises(CardError) as exc_info:
        run(
            service.command(
                "assistant_global",
                None,
                "card.create",
                {"template": "content", "spec": home_spec("ctx_nonexistent")},
                effect="e1",
            )
        )
    assert exc_info.value.code == "invalid_target_context"

    # Valid target_context_id accepted on create.
    created = run(
        service.command(
            "assistant_global",
            None,
            "card.create",
            {"template": "content", "spec": home_spec("ctx_valid")},
            effect="e2",
        )
    )
    card_id = created["card_id"]

    # Unknown target_context_id rejected on update too.
    with pytest.raises(CardError) as exc_info2:
        run(
            service.command(
                "assistant_global",
                None,
                "card.update",
                {
                    "card_id": card_id,
                    "expected_revision": 1,
                    "changes": {"actions": home_spec("ctx_stale")["actions"]},
                },
                effect="e3",
            )
        )
    assert exc_info2.value.code == "invalid_target_context"

    # Omitting target_context_id succeeds.
    updated = run(
        service.command(
            "assistant_global",
            None,
            "card.update",
            {
                "card_id": card_id,
                "expected_revision": 1,
                "changes": {"actions": home_spec(None)["actions"]},
            },
            effect="e4",
        )
    )
    assert updated["revision"] == 2
