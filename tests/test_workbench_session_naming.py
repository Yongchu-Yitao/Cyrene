
import pytest


@pytest.mark.asyncio
async def test_generate_session_title_uses_exact_candidate_without_truncation(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from cyrene.core import plugin as plugin_runtime
    from cyrene.workbench.sessions.session_naming import generate_session_title

    captured = {}

    async def fake_call(messages, **kwargs):
        captured["messages"] = messages
        captured["kwargs"] = kwargs
        return {"content": "  修复登录超时问题。  "}

    gateway = SimpleNamespace(complete=AsyncMock(side_effect=fake_call))
    monkeypatch.setattr(plugin_runtime, "application_plugin_service", lambda _name: gateway)

    message = "请帮我排查登录接口偶发超时" * 300
    candidate = {"id": "chosen", "model": "chosen-model"}
    title = await generate_session_title(message, limit=60, candidate=candidate)

    assert title == "修复登录超时问题"
    assert captured["messages"][-1]["content"] == message
    assert captured["kwargs"]["model_identity"] == candidate
    assert captured["kwargs"]["route"] == "secondary"
    assert captured["kwargs"]["caller"] == "workbench_session_namer"


def _make_send_operation(*, should_generate_title: bool, is_external_agent: bool = False):
    from types import SimpleNamespace
    from cyrene.workbench.http.workbench.chat_routes.run_send_routes import _SendOperation
    from cyrene.workbench.http.workbench.chat_routes.send_input import (
        PreparedUserTurn,
        SendInput,
    )

    naming_calls: list[dict[str, str]] = []

    async def generate_and_persist(*, chat_id: str, project_id: str, message: str) -> None:
        naming_calls.append(
            {"chat_id": chat_id, "project_id": project_id, "message": message}
        )

    async def capture_baseline(_workspace_dir: str, _run_id: str):
        return {"files": {}}

    async def finalize_workspace_changes(**_kwargs):
        return None

    service = SimpleNamespace(
        run_manager=SimpleNamespace(
            closed=False,
            conversation_runtime=SimpleNamespace(
                kick_commit_outbox=lambda _chat_id: None,
                release_idle_bridge=None,
            ),
        ),
        capture_workspace_changes_baseline=capture_baseline,
        finalize_workspace_changes=finalize_workspace_changes,
        settle_chat_running_status=lambda _chat_id: None,
        chat_run_error_message=lambda exc, _lang: str(exc),
        chat_error_metadata=lambda _exc: {},
    )
    controller = SimpleNamespace(
        context=SimpleNamespace(),
        service=service,
        session_naming=SimpleNamespace(generate_and_persist=generate_and_persist),
        _schedule_workspace_finalize=lambda **_kwargs: None,
        external_turn=None,
    )
    op = _SendOperation(controller, "wbchat_first", {"message": "你好"}, detached=False)
    op.project_id = "proj_1"
    op.is_external_agent = is_external_agent
    op.chat = {"id": "wbchat_first"}
    op.agent_message = "你好"
    op.external = SimpleNamespace()
    op.origin = SimpleNamespace(agent_message_kind="")
    op.options = SimpleNamespace(retry=False, lang="zh", boost=False, requested_effort="")
    op.environment = SimpleNamespace(workspace_dir="/tmp/ws")
    op.routes = SimpleNamespace(register_attachments_kb=lambda *_a, **_k: None)
    op.turn = PreparedUserTurn(
        SendInput("你好", "你好", "", [], []),
        {"id": "u1"},
        "2026-12-12T00:00:00+00:00",
        should_generate_title,
    )
    return op, naming_calls


@pytest.mark.asyncio
async def test_builtin_first_turn_naming_triggers_once_on_first_delta():
    import asyncio
    from types import SimpleNamespace
    from cyrene.workbench.chat.chat_runs import ChatRun

    op, naming_calls = _make_send_operation(should_generate_title=True)
    events_log: list[str] = []

    # Persisting the user turn must NOT launch title naming eagerly.
    await op._finalize_persisted_user_turn()
    await asyncio.sleep(0)
    assert naming_calls == []

    async def fake_run_turn(run: ChatRun):
        await run.publish({"type": "chat_timing", "stage": "provider_request_sent"})
        await run.publish({"type": "reasoning_start"})
        await asyncio.sleep(0)
        events_log.append(f"before_delta:{len(naming_calls)}")

        # First delta triggers naming once after first_delta is published.
        await run.publish({"type": "reasoning_delta", "delta": "想一下"})
        await asyncio.sleep(0)
        events_log.append(f"after_first_delta:{len(naming_calls)}")

        # Subsequent deltas must NOT re-trigger naming.
        await run.publish({"type": "reply_delta", "delta": "回答"})
        await asyncio.sleep(0)
        events_log.append(f"after_second_delta:{len(naming_calls)}")
        return SimpleNamespace(status="completed", run_id=run.run_id, text="回答")

    op._run_turn = fake_run_turn
    op._persist_builtin_result = lambda _res, _tl: {"ok": True}

    async def fake_publish_outcome(_run, _res, _payload, *, awaiting: bool):
        return None

    op._publish_builtin_outcome = fake_publish_outcome

    run = ChatRun("wbchat_first", {"type": "ack", "_timingEnabled": True})
    await op._run_builtin(run)
    await asyncio.sleep(0)

    assert events_log == [
        "before_delta:0",
        "after_first_delta:1",
        "after_second_delta:1",
    ]
    assert naming_calls == [
        {"chat_id": "wbchat_first", "project_id": "proj_1", "message": "你好"}
    ]
    stages = [e.get("stage") for e in run.events if e.get("type") == "chat_timing"]
    assert "first_delta" in stages


@pytest.mark.asyncio
async def test_builtin_first_turn_naming_falls_back_on_run_end_without_delta():
    import asyncio
    from types import SimpleNamespace
    from cyrene.workbench.chat.chat_runs import ChatRun

    op, naming_calls = _make_send_operation(should_generate_title=True)
    seen_during_turn = []

    async def fake_run_turn(run: ChatRun):
        await run.publish({"type": "chat_timing", "stage": "provider_request_sent"})
        await asyncio.sleep(0)
        seen_during_turn.append(len(naming_calls))
        return SimpleNamespace(status="completed", run_id=run.run_id, text="done")

    op._run_turn = fake_run_turn
    op._persist_builtin_result = lambda _res, _tl: {"ok": True}

    async def fake_publish_outcome(_run, _res, _payload, *, awaiting: bool):
        return None

    op._publish_builtin_outcome = fake_publish_outcome

    run = ChatRun("wbchat_first", {"type": "ack", "_timingEnabled": True})
    await op._run_builtin(run)
    await asyncio.sleep(0)

    assert seen_during_turn == [0]
    assert len(naming_calls) == 1


@pytest.mark.asyncio
async def test_external_agent_first_turn_naming_uses_first_delta_or_fallback():
    import asyncio
    from types import SimpleNamespace
    from cyrene.workbench.chat.chat_runs import ChatRun

    # Case 1: External agent streams delta (even with _timingEnabled=False) -> fires on first_delta, once.
    op1, calls1 = _make_send_operation(should_generate_title=True, is_external_agent=True)
    snapshots1: list[int] = []

    async def ext_stream_run(*, run: ChatRun, **_kwargs):
        snapshots1.append(len(calls1))
        await run.publish({"type": "reply_delta", "delta": "hi"})
        await asyncio.sleep(0)
        snapshots1.append(len(calls1))
        return "hi"

    op1.controller.external_turn = SimpleNamespace(run=ext_stream_run)
    run1 = ChatRun("wbchat_first", {"type": "ack"})
    await op1._run_turn(run1)
    await asyncio.sleep(0)
    assert snapshots1 == [0, 1]
    assert len(calls1) == 1

    # Case 2: External agent emits no delta -> falls back at run end.
    op2, calls2 = _make_send_operation(should_generate_title=True, is_external_agent=True)
    snapshots2: list[int] = []

    async def ext_silent_run(*, run: ChatRun, **_kwargs):
        snapshots2.append(len(calls2))
        return "hi"

    op2.controller.external_turn = SimpleNamespace(run=ext_silent_run)
    run2 = ChatRun("wbchat_first", {"type": "ack"})
    await op2._run_turn(run2)
    await asyncio.sleep(0)
    assert snapshots2 == [0]
    assert len(calls2) == 1

    # Case 3: should_generate_title=False -> never triggers.
    op3, calls3 = _make_send_operation(should_generate_title=False, is_external_agent=True)
    op3.controller.external_turn = SimpleNamespace(run=ext_stream_run)
    run3 = ChatRun("wbchat_first", {"type": "ack"})
    await op3._run_turn(run3)
    await asyncio.sleep(0)
    assert calls3 == []
