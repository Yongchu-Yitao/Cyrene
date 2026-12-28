"""10 canonical concurrency & race scenarios for the deterministic duplex simulator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cyrene.plugins.builtin.cyrene_duplex.arbitrator import ParallelArbitrator
from cyrene.plugins.builtin.cyrene_duplex.barrier import SideEffectBarrier
from cyrene.plugins.builtin.cyrene_duplex.coordinator import DuplexCoordinator
from cyrene.plugins.builtin.cyrene_duplex.deliver import DeliverArbiter
from cyrene.plugins.builtin.cyrene_duplex.models import DuplexInput
from cyrene.plugins.builtin.cyrene_duplex.side_responder import SideResponder
from cyrene.plugins.builtin.cyrene_duplex.store import DuplexStore

from .clock import VirtualClock
from .doubles import FakeAudioClient, SimAuditLog, SimDuplexHostPort
from .invariants import check_invariants

ASSISTANT_ID = "assistant_global"


def make_sim_harness(
    tmp_path: Path,
    *,
    tier1_classifier=None,
    complete_window_ms: int = 120,
    fragment_window_ms: int = 650,
    coalesce_window_ms: int = 1200,
) -> tuple[VirtualClock, DuplexStore, SimAuditLog, SimDuplexHostPort, DuplexCoordinator, FakeAudioClient]:
    clock = VirtualClock(0)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    barrier = SideEffectBarrier(max_wait_s=0.35, wait_fn=clock.wait_event)
    deliver = DeliverArbiter(
        store,
        text_quiet_gap_ms=200,
        voice_quiet_gap_ms=400,
        coalesce_window_ms=coalesce_window_ms,
    )
    arbitrator = ParallelArbitrator(tier1_classifier=tier1_classifier)
    side_responder = SideResponder(
        schedule_reader=lambda: _fake_schedules(),
    )
    coordinator = DuplexCoordinator(
        store,
        host,
        arbitrator=arbitrator,
        barrier=barrier,
        deliver=deliver,
        side_responder=side_responder,
        now_ms_fn=lambda: clock.now_ms,
        schedule_fn=clock.schedule,
        complete_window_ms=complete_window_ms,
        fragment_window_ms=fragment_window_ms,
    )
    host.bind(coordinator)
    audio_client = FakeAudioClient(clock, chars_per_sec=4.5)
    coordinator.add_trace_listener(audio_client.on_frame)
    return clock, store, audit, host, coordinator, audio_client


async def _fake_schedules() -> list[dict[str, Any]]:
    return [{"title": "架构评审会", "time": "15:00"}]


async def run_s01_backchannel_no_cancel(tmp_path: Path) -> None:
    """S01: Backchannel ('嗯好/继续') during main streaming causes zero cancellations."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path)
    host.status_by_session[ASSISTANT_ID] = "running"
    coord.on_main_stream_started(ASSISTANT_ID, utterance_id="u1", run_id="run1")
    coord.on_main_stream_delta(ASSISTANT_ID, "正在为你整理周报的核心指标...")

    clock.schedule_at(300, lambda: coord.admit_input(DuplexInput("r1", ASSISTANT_ID, "嗯好", received_at_ms=clock.now_ms)))
    clock.schedule_at(700, lambda: coord.admit_input(DuplexInput("r2", ASSISTANT_ID, "继续", received_at_ms=clock.now_ms)))
    await clock.run_until(2000)

    violations = check_invariants(store=store, audit=audit, expect_no_backchannel_cancel=True)
    assert violations == [], violations
    decided = [e for e in audit.events if e["type"] == "arbitration.decided"]
    assert len(decided) == 2
    assert all(e["decision"] == "IGNORE" for e in decided)


async def run_s02_non_conflicting_followup_boundary(tmp_path: Path) -> None:
    """S02: Non-conflicting addition queues cleanly at boundary without cancelling active stream."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path)
    host.status_by_session[ASSISTANT_ID] = "running"
    coord.on_main_stream_started(ASSISTANT_ID, utterance_id="u1", run_id="run1")
    coord.on_main_stream_delta(ASSISTANT_ID, "我已经拿到三家航空公司的数据，正在汇总。")

    clock.schedule_at(
        200,
        lambda: coord.admit_input(
            DuplexInput("r1", ASSISTANT_ID, "顺便把最终表格也导出成 CSV 文件", received_at_ms=clock.now_ms)
        ),
    )
    await clock.run_until(1000)

    assert audit.model_cancel_count == 0
    assert len(audit.boundary_followups) == 1
    assert "CSV" in audit.boundary_followups[0]["text"]
    assert check_invariants(store=store, audit=audit) == []


async def run_s03_side_effect_barrier_blocks_superseded_tool(tmp_path: Path) -> None:
    """S03: PreToolUse SideEffectBarrier holds task_start during 150ms arbitration and blocks it on pivot."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path, complete_window_ms=0)
    host.status_by_session[ASSISTANT_ID] = "running"
    coord.on_main_stream_started(ASSISTANT_ID, utterance_id="u1", run_id="run1")
    gen_before = coord.current_generation(ASSISTANT_ID)

    # Simulate a fragment burst that activates the barrier at t=100, tool attempts commit at t=180,
    # and user completes the pivot at t=260 (within the 350ms micro-barrier!).
    clock.schedule_at(100, lambda: coord.admit_input(DuplexInput("r_frag", ASSISTANT_ID, "等等", received_at_ms=100)))
    clock.schedule_at(
        260,
        lambda: coord.admit_input(
            DuplexInput("r_pivot", ASSISTANT_ID, "别做上海机票了，改查北京机票", received_at_ms=260)
        ),
    )
    clock.schedule_at(270, lambda: coord.flush_coalescer_now(ASSISTANT_ID))

    # Advance to t=180 so fragment barrier is active, then attempt mutating tool!
    await clock.run_until(180)
    assert coord.barrier.has_pending(ASSISTANT_ID)
    decision = await host.attempt_mutating_tool(
        ASSISTANT_ID,
        "task_start",
        {"title": "查上海机票"},
        observed_generation=gen_before,
    )

    assert decision["decision"] == "block"
    assert decision["reason"] == "superseded_by_user_preemption"
    assert len(audit.blocked_mutating_tools) == 1
    assert len(audit.executed_mutating_tools) == 0
    assert check_invariants(store=store, audit=audit) == []


async def run_s04_burst_fragment_coalescing(tmp_path: Path) -> None:
    """S04: Rapid user fragment burst ('等下' + '把主题改成蓝色') merges into ONE arbitration."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path)
    host.status_by_session[ASSISTANT_ID] = "running"
    coord.on_main_stream_started(ASSISTANT_ID, utterance_id="u1", run_id="run1")
    coord.on_main_stream_delta(ASSISTANT_ID, "正在生成浅灰主题页面")

    clock.schedule_at(0, lambda: coord.admit_input(DuplexInput("b1", ASSISTANT_ID, "等下", received_at_ms=0)))
    clock.schedule_at(450, lambda: coord.admit_input(DuplexInput("b2", ASSISTANT_ID, "把主题改成蓝色", received_at_ms=450)))
    await clock.run_until(1600)

    decided = [e for e in audit.events if e["type"] == "arbitration.decided"]
    assert len(decided) == 1, f"Expected single coalesced decision, got {len(decided)}"
    assert decided[0]["decision"] == "PREEMPT_PIVOT"
    assert set(decided[0]["client_request_ids"]) == {"b1", "b2"}
    assert audit.model_cancel_count == 1
    assert check_invariants(store=store, audit=audit) == []


async def run_s05_stale_task_delivery_fenced_after_pivot(tmp_path: Path) -> None:
    """S05: Old task completes 50ms after PREEMPT_PIVOT; GenerationFence silently drops stale result."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path, complete_window_ms=0)
    host.status_by_session[ASSISTANT_ID] = "running"
    coord.on_task_lifecycle("session_create", ASSISTANT_ID, "task_shanghai", {"title": "查上海机票", "origin_context_id": "ctx_main", "result": {"run_id": "run_old"}})
    coord.on_main_stream_started(ASSISTANT_ID, utterance_id="u1", run_id="run1")
    coord.on_main_stream_delta(ASSISTANT_ID, "正在后台查询上海机票...")

    clock.schedule_at(
        500,
        lambda: coord.admit_input(
            DuplexInput("r_pivot", ASSISTANT_ID, "别查上海了，改查北京机票", received_at_ms=500)
        ),
    )
    # 50ms later, old Shanghai task emits late completion carrying old task_generation=1!
    clock.schedule_at(
        550,
        lambda: coord.handle_task_event(
            ASSISTANT_ID,
            "task_shanghai",
            {"status": "completed", "run_id": "run_old", "title": "查上海机票", "final_reply": "上海机票 800 元"},
            event_id="evt_shanghai_late",
            event_task_generation=1,
        ),
    )
    clock.schedule_at(800, lambda: coord.on_main_stream_finished(ASSISTANT_ID, run_id="run2"))
    await clock.run_until(3000)

    assert len(audit.stale_discarded_events) == 1
    assert audit.delivered_batches == []
    assert "task_shanghai" in host.stopped_tasks
    assert check_invariants(store=store, audit=audit) == []


async def run_s06_voice_watermark_exact_prefix_reconciliation(tmp_path: Path) -> None:
    """S06: Simulated API voice playback at 4.5 chars/s interrupted mid-sentence records exact spoken prefix."""
    clock, store, audit, host, coord, audio = make_sim_harness(tmp_path, complete_window_ms=0)
    host.status_by_session[ASSISTANT_ID] = "running"
    full_reply = "我打算先重构认证模块，再补充单元测试，最后更新接口文档。"
    coord.on_main_stream_started(ASSISTANT_ID, utterance_id="u_voice", run_id="run_v1")
    coord.on_main_stream_delta(ASSISTANT_ID, full_reply)

    # At t=2000ms, 4.5 chars/s => 9 spoken chars ("我打算先重构认证模") played so far!
    await clock.run_until(2000)
    wm = audio.watermark()
    assert wm.played_chars == 9
    expected_prefix = full_reply[:9]

    await coord.admit_input(
        DuplexInput(
            "v_barge",
            ASSISTANT_ID,
            "停一下，别动认证模块，改查日志模块",
            modality="voice_transcript",
            watermark=wm,
            received_at_ms=clock.now_ms,
        )
    )
    await clock.run_until(2600)

    assert len(audio.flushed_at_ms) == 1
    violations = check_invariants(store=store, audit=audit, expected_partial_prefix=expected_prefix)
    assert violations == [], violations


async def run_s07_side_reply_keeps_background_task_and_context_intact(tmp_path: Path) -> None:
    """S07: SIDE_REPLY answers schedule question while background task continues and active context stays unchanged."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path, complete_window_ms=0)
    host.status_by_session[ASSISTANT_ID] = "running"
    host.active_context_by_session[ASSISTANT_ID] = "ctx_refactor"
    coord.on_task_lifecycle("session_create", ASSISTANT_ID, "task_code", {"title": "代码重构", "origin_context_id": "ctx_refactor"})

    await coord.admit_input(
        DuplexInput("r_side", ASSISTANT_ID, "顺便问下我下午三点有什么日程？", received_at_ms=100)
    )
    await clock.run_until(500)

    assert audit.model_cancel_count == 0
    assert audit.task_cancel_count == 0
    assert len(audit.side_replies) == 1
    assert "架构评审会" in audit.side_replies[0]["text"]
    violations = check_invariants(
        store=store,
        audit=audit,
        initial_context_id="ctx_refactor",
        final_context_id=host.active_context_by_session[ASSISTANT_ID],
    )
    assert violations == [], violations


async def run_s08_awaiting_permission_blocks_implicit_text_and_allows_side_query(tmp_path: Path) -> None:
    """S08: While R2 permission card is open, '嗯好的' never approves it and side question preserves it."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path, complete_window_ms=0)
    host.status_by_session[ASSISTANT_ID] = "awaiting_user"
    host.pending_question_by_session[ASSISTANT_ID] = {
        "id": "perm_delete_1",
        "kind": "destructive_confirmation",
        "text": "允许删除 old_cache/ 目录吗？",
    }

    # 1. Bare "嗯好的" via voice transcript MUST NOT approve permission!
    await coord.admit_input(
        DuplexInput("v_yes", ASSISTANT_ID, "嗯好的", modality="voice_transcript", received_at_ms=100)
    )
    # 2. Side question about safety MUST be answered without rejecting the card!
    await coord.admit_input(
        DuplexInput("t_ask", ASSISTANT_ID, "删这个目录安全吗？", modality="text", received_at_ms=300)
    )
    await clock.run_until(800)

    violations = check_invariants(
        store=store,
        audit=audit,
        expect_permission_preserved=True,
        live_pending_question=host.live_pending_question(ASSISTANT_ID),
    )
    assert violations == [], violations
    assert len(audit.side_replies) == 1
    assert host.live_pending_question(ASSISTANT_ID)["id"] == "perm_delete_1"

    # 3. Explicit UI card click DOES approve!
    await coord.admit_input(
        DuplexInput(
            "ui_ok",
            ASSISTANT_ID,
            "",
            modality="ui_action",
            action="approve",
            target_id="perm_delete_1",
            action_payload={"answer": "allow_once"},
            received_at_ms=900,
        )
    )
    assert len(audit.permission_answers) == 1
    assert audit.permission_answers[0]["ui_action"] is True


async def run_s09_multi_task_completion_coalesces_on_quiet_gap(tmp_path: Path) -> None:
    """S09: 3 tasks finish within 900ms while user is typing -> held during typing, coalesced into 1 batch after quiet gap."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path, coalesce_window_ms=1200)
    host.status_by_session[ASSISTANT_ID] = "idle"
    for idx in (1, 2, 3):
        coord.on_task_lifecycle("session_create", ASSISTANT_ID, f"t{idx}", {"title": f"子任务{idx}"})

    # User starts typing at t=100; 3 tasks complete while user is typing (t=200, 500, 900).
    clock.schedule_at(100, lambda: coord.on_input_activity(ASSISTANT_ID, active=True, modality="typing"))
    clock.schedule_at(200, lambda: coord.handle_task_event(ASSISTANT_ID, "t1", {"status": "completed", "title": "子任务1"}, event_id="e1"))
    clock.schedule_at(500, lambda: coord.handle_task_event(ASSISTANT_ID, "t2", {"status": "completed", "title": "子任务2"}, event_id="e2"))
    clock.schedule_at(900, lambda: coord.handle_task_event(ASSISTANT_ID, "t3", {"status": "completed", "title": "子任务3"}, event_id="e3"))

    await clock.run_until(1100)
    # User is still typing: MUST NOT interrupt with delivery!
    assert audit.delivered_batches == []

    # User stops typing at t=1200; quiet gap (200ms) + coalesce window (first_seen 200 + 1200 = 1400) -> releases at t=1400!
    clock.schedule_at(1200, lambda: coord.on_input_activity(ASSISTANT_ID, active=False, modality="typing"))
    await clock.run_until(2000)

    assert len(audit.delivered_batches) == 1
    assert set(audit.delivered_batches[0]["task_ids"]) == {"t1", "t2", "t3"}
    assert check_invariants(store=store, audit=audit) == []


async def run_s10_run_seal_race_promotion_and_restart_recovery(tmp_path: Path) -> None:
    """S10: Guidance arriving as run seals automatically promotes to next turn (zero 409) & restart recovers pending deliveries."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path, complete_window_ms=0)
    host.status_by_session[ASSISTANT_ID] = "running"
    host.force_seal_race_once = True

    await coord.admit_input(
        DuplexInput("r_race", ASSISTANT_ID, "顺便帮我再核对一下上个月的账单", received_at_ms=100)
    )
    await clock.run_until(500)

    # Even though admit_boundary_followup hit chat_not_running, coordinator promoted it seamlessly!
    assert len(audit.started_main_turns) == 1
    assert audit.started_main_turns[0]["client_request_id"] == "r_race"
    assert check_invariants(store=store, audit=audit) == []

    # Queue a delivery then simulate process restart by building a brand-new Coordinator on the same SQLite DB.
    await coord.handle_task_event(
        ASSISTANT_ID,
        "t_persist",
        {"status": "completed", "title": "持久化报告"},
        event_id="evt_persist_1",
    )
    # Do not advance past coalesce window; restart coordinator on same DB path!
    clock2 = VirtualClock(5000)
    store2 = DuplexStore(tmp_path / "duplex.sqlite3")
    audit2 = SimAuditLog()
    host2 = SimDuplexHostPort(clock2, audit2)
    coord2 = DuplexCoordinator(
        store2,
        host2,
        deliver=DeliverArbiter(store2, text_quiet_gap_ms=0, coalesce_window_ms=0),
        now_ms_fn=lambda: clock2.now_ms,
        schedule_fn=clock2.schedule,
    )
    host2.bind(coord2)
    batch = await coord2.try_release_deliveries(ASSISTANT_ID, force_flush=True)
    assert batch is not None
    assert batch.event_ids == ["evt_persist_1"]
    assert len(audit2.delivered_batches) == 1
    # Re-triggering does NOT double-deliver!
    assert await coord2.try_release_deliveries(ASSISTANT_ID, force_flush=True) is None
