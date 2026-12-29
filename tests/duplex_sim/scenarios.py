"""10 canonical concurrency & race scenarios for the deterministic duplex simulator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cyrene.plugins.builtin.cyrene_duplex.arbitrator import ParallelArbitrator
from cyrene.plugins.builtin.cyrene_duplex.barrier import SideEffectBarrier
from cyrene.plugins.builtin.cyrene_duplex.coordinator import DuplexCoordinator
from cyrene.plugins.builtin.cyrene_duplex.deliver import DeliverArbiter
from cyrene.plugins.builtin.cyrene_duplex.models import DuplexInput
from cyrene.plugins.builtin.cyrene_duplex.recall_tools import TalkRecallRegistry
from cyrene.plugins.builtin.cyrene_duplex.side_responder import SideResponder
from cyrene.plugins.builtin.cyrene_duplex.store import DuplexStore
from cyrene.plugins.builtin.cyrene_duplex.voice_adapters import (
    ApiVoiceCapabilities,
    CyreneApiVoiceEgress,
    pcm16_to_wav_bytes,
)

from .clock import VirtualClock
from .doubles import FakeAudioClient, SimAuditLog, SimDuplexHostPort
from .invariants import check_invariants, compute_slo_metrics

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

    # Simulate typing activity activating the coalescing window at t=90, fragment at t=100,
    # tool attempt at t=180, and user completing the pivot at t=260 (within the 350ms micro-barrier!).
    clock.schedule_at(90, lambda: coord.on_input_activity(ASSISTANT_ID, active=True, modality="typing"))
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

    # Rapid typing burst coalesces purely via input_activity + time window (zero keyword matching).
    clock.schedule_at(0, lambda: coord.on_input_activity(ASSISTANT_ID, active=True, modality="typing"))
    clock.schedule_at(10, lambda: coord.admit_input(DuplexInput("b1", ASSISTANT_ID, "等下", received_at_ms=10)))
    clock.schedule_at(450, lambda: coord.admit_input(DuplexInput("b2", ASSISTANT_ID, "把主题改成蓝色", received_at_ms=450)))
    clock.schedule_at(460, lambda: coord.on_input_activity(ASSISTANT_ID, active=False, modality="typing"))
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


async def run_s11_semantic_only_no_keyword_shortcut_and_ui_tier0(tmp_path: Path) -> None:
    """S11: All natural language routes to semantic LLM (zero keyword shortcuts); UI actions stay 0ms Tier-0."""
    tier1_seen: list[str] = []

    async def semantic_tier1(unit, _ctx):
        tier1_seen.append(unit.merged_text)
        if unit.merged_text == "别说了":
            return {
                "decision": "PREEMPT_STOP",
                "interrupt_main_turn": False,
                "cancel_target_tasks": False,
                "keep_pending_question": True,
                "confidence": 0.96,
                "reason_code": "mute_speech_keep_working",
            }
        if unit.merged_text == "嗯好":
            return {
                "decision": "IGNORE",
                "interrupt_main_turn": False,
                "keep_pending_question": True,
                "confidence": 0.95,
                "reason_code": "semantic_backchannel",
            }
        return {
            "decision": "PREEMPT_STOP",
            "interrupt_main_turn": True,
            "cancel_target_tasks": False,
            "keep_pending_question": False,
            "confidence": 0.97,
            "reason_code": "semantic_cancel_work",
        }

    clock, store, audit, host, coord, _ = make_sim_harness(
        tmp_path,
        tier1_classifier=semantic_tier1,
        complete_window_ms=0,
    )
    host.status_by_session[ASSISTANT_ID] = "running"
    coord.on_main_stream_started(ASSISTANT_ID, utterance_id="u_s11", run_id="run_s11")
    coord.on_main_stream_delta(ASSISTANT_ID, "正在详细汇报分析过程...")

    # 1. Natural language ("别说了", "嗯好") MUST go through semantic LLM (no unreliable keyword bypass!).
    r_mute = await coord.admit_input(
        DuplexInput("r_mute", ASSISTANT_ID, "别说了", modality="voice_transcript", received_at_ms=clock.now_ms)
    )
    assert r_mute["decision"]["decision"] == "PREEMPT_STOP"
    assert r_mute["decision"]["tier"] == "tier1"
    assert r_mute["decision"]["interrupt_main_turn"] is False
    assert audit.model_cancel_count == 0

    r_ok = await coord.admit_input(
        DuplexInput("r_ok", ASSISTANT_ID, "嗯好", modality="text", received_at_ms=clock.now_ms)
    )
    assert r_ok["decision"]["decision"] == "IGNORE"
    assert r_ok["decision"]["tier"] == "tier1"
    assert audit.model_cancel_count == 0
    assert tier1_seen == ["别说了", "嗯好"]

    # 2. Deterministic UI stop_all action settles in 0ms on Tier-0 without invoking LLM.
    r_ui_stop = await coord.admit_input(
        DuplexInput("r_ui_stop", ASSISTANT_ID, "", modality="ui_action", action="stop_all", received_at_ms=clock.now_ms)
    )
    assert r_ui_stop["decision"]["decision"] == "PREEMPT_STOP"
    assert r_ui_stop["decision"]["tier"] == "tier0"
    assert r_ui_stop["decision"]["interrupt_main_turn"] is True
    assert audit.model_cancel_count == 1
    assert tier1_seen == ["别说了", "嗯好"]

    slo = compute_slo_metrics(audit, expected_cancels=1)
    assert slo.max_tier0_stop_ms == 0
    assert slo.false_interruption_count == 0
    assert check_invariants(store=store, audit=audit) == []


async def run_s12_unified_single_pass_talk_arbiter_and_kv_prefix_stability(tmp_path: Path) -> None:
    """S12: Single-pass streaming Talk-Arbiter settles decision on Line 1, streams Line 2+, and freezes KV prefix."""
    import asyncio
    import struct

    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    caps = ApiVoiceCapabilities(
        voice_duplex=True, voice_policy="api_only", asr_ready=True, tts_ready=True,
        asr_provider="deepseek", tts_provider="minimax",
    )
    fake_wav = pcm16_to_wav_bytes(struct.pack("<400h", *([600] * 400)), sample_rate=16000)
    seen_prompts: list[list[dict[str, str]]] = []
    barrier_released_mid_stream = False

    async def unified_stream(messages, *, on_delta=None, **_kwargs):
        nonlocal barrier_released_mid_stream
        seen_prompts.append(messages)
        turn = len(seen_prompts)
        header = '{"decision":"SIDE_REPLY","interrupt_main_turn":false,"target_task_ids":[],"cancel_target_tasks":false,"keep_pending_question":true,"confidence":0.95,"reason_code":"parallel_chat"}\n'
        body_a = f"第{turn}轮："
        body_b = "澳洲行程我先陪你聊，手头任务还在跑。"
        if callable(on_delta):
            maybe = on_delta(header)
            if asyncio.iscoroutine(maybe):
                await maybe
            # Barrier MUST already be released right after Line-1 header, BEFORE body finishes!
            barrier_released_mid_stream = not coord.barrier.has_pending(ASSISTANT_ID)
            for chunk in (body_a, body_b):
                maybe = on_delta(chunk)
                if asyncio.iscoroutine(maybe):
                    await maybe
        return header + body_a + body_b

    async def forbidden_tier1(_unit, _ctx):
        raise AssertionError("Separate Tier-1 call must not run when unified single-pass succeeds")

    coord = DuplexCoordinator(
        store,
        host,
        arbitrator=ParallelArbitrator(tier1_classifier=forbidden_tier1),
        side_responder=SideResponder(),
        unified_stream_call=unified_stream,
        voice_egress=CyreneApiVoiceEgress(synthesize_fn=lambda _: fake_wav, capabilities_fn=lambda: caps),
        voice_capabilities_fn=lambda: caps,
        now_ms_fn=lambda: clock.now_ms,
        schedule_fn=clock.schedule,
        complete_window_ms=0,
    )
    host.bind(coord)

    await coord.set_voice_mode(ASSISTANT_ID, enabled=True, wake_agent=False)
    await coord.admit_input(DuplexInput("w0", ASSISTANT_ID, "整理年度复盘报告", received_at_ms=1000))
    coord.on_main_tool_started(ASSISTANT_ID, "WebSearch", run_id="run_s12")

    for idx, prompt in enumerate(("顺便聊下墨尔本咖啡？", "那悉尼歌剧院值得去吗？", "签证大概要多久？"), start=1):
        res = await coord.admit_input(
            DuplexInput(f"s12_{idx}", ASSISTANT_ID, prompt, modality="voice_transcript", received_at_ms=1000 + idx * 100)
        )
        assert res["decision"]["decision"] == "SIDE_REPLY"

    await asyncio.sleep(0.05)
    assert barrier_released_mid_stream is True
    assert len(seen_prompts) == 3
    # Every assistant turn in multi-turn side_history preserves the Line-1 JSON + Line-2 body schema!
    for prompt_msgs in seen_prompts[1:]:
        hist_assistant = [m["content"] for m in prompt_msgs[3:] if m["role"] == "assistant"]
        assert hist_assistant
        assert all(c.startswith('{"decision":"SIDE_REPLY"') and "\n" in c for c in hist_assistant)
    # Append-only frozen KV prefix: messages[0:3] are 100% byte-identical across all 3 turns!
    prefix_hits = sum(1 for p in seen_prompts[1:] if p[0:3] == seen_prompts[0][0:3])
    slo = compute_slo_metrics(audit, kv_prefix_hits=prefix_hits, kv_prefix_total=len(seen_prompts) - 1)
    assert slo.kv_prefix_hit_ratio == 1.0
    assert slo.false_interruption_count == 0
    assert len(slo.talk_first_token_latencies_ms) == 3
    assert check_invariants(store=store, audit=audit) == []
    await coord.shutdown()


async def run_s13_talk_recall_micro_tool_timeout_and_isolation(tmp_path: Path) -> None:
    """S13: Talk Channel recall_context grounds answers without touching TaskContexts/approval cards, and honors 1.5s timeout."""
    import asyncio

    clock = VirtualClock(1000)
    store = DuplexStore(tmp_path / "duplex.sqlite3")
    audit = SimAuditLog()
    host = SimDuplexHostPort(clock, audit)
    host.status_by_session[ASSISTANT_ID] = "awaiting_user"
    host.active_context_by_session[ASSISTANT_ID] = "ctx_main"
    host.pending_question_by_session[ASSISTANT_ID] = {
        "id": "perm_s13",
        "kind": "destructive_confirmation",
        "text": "允许覆盖配置吗？",
    }

    recall_calls: list[tuple[str, str]] = []

    def fake_context_search(session_id: str, query: str, limit: int) -> dict[str, Any]:
        recall_calls.append((session_id, query))
        return {"contexts": [{"context_id": "ctx_old", "title": "预算讨论", "matches": [{"snippet": "Q3 预算上限是 50 万"}]}]}

    async def hanging_knowledge(_query: str, _limit: int) -> list[dict[str, Any]]:
        await asyncio.sleep(5.0)
        return []

    registry = TalkRecallRegistry(
        store=store,
        context_searcher=fake_context_search,
        knowledge_searcher=hanging_knowledge,
        timeout_s=0.05,
    )

    # 1. Verify hard timeout on slow micro-tool degrades gracefully.
    timed_out = await registry.execute("quick_knowledge", "慢查询", session_id=ASSISTANT_ID)
    assert timed_out.ok is False and timed_out.timed_out is True

    # 2. Unified Talk-Arbiter emits a Line-1 recall directive -> grounded SideResponder reply.
    async def unified_with_recall(_messages, *, on_delta=None, **_kwargs):
        header = '{"decision":"SIDE_REPLY","interrupt_main_turn":false,"keep_pending_question":true,"confidence":0.94,"reason_code":"recall_needed","recall":{"tool":"recall_context","query":"预算"}}\n'
        if callable(on_delta):
            maybe = on_delta(header)
            if asyncio.iscoroutine(maybe):
                await maybe
        return header

    async def grounded_side_model(messages, **_kwargs):
        assert "50 万" in messages[-1]["content"]
        return "之前聊过，Q3 预算上限是 50 万。"

    coord = DuplexCoordinator(
        store,
        host,
        side_responder=SideResponder(model_call=grounded_side_model, recall_registry=registry),
        unified_stream_call=unified_with_recall,
        now_ms_fn=lambda: clock.now_ms,
        complete_window_ms=0,
    )
    host.bind(coord)

    res = await coord.admit_input(DuplexInput("r_recall", ASSISTANT_ID, "刚才说的预算上限是多少来着？", received_at_ms=1100))
    assert res["decision"]["decision"] == "SIDE_REPLY"
    assert recall_calls == [(ASSISTANT_ID, "预算")]
    assert any("50 万" in item["text"] for item in audit.side_replies)
    violations = check_invariants(
        store=store,
        audit=audit,
        expect_permission_preserved=True,
        live_pending_question=host.live_pending_question(ASSISTANT_ID),
        initial_context_id="ctx_main",
        final_context_id=host.active_context_by_session[ASSISTANT_ID],
    )
    assert violations == [], violations


async def run_s14_multi_turn_talk_work_audio_handoff_slo(tmp_path: Path) -> None:
    """S14: Interleaved Talk turns + 2 background tasks + mute-only + deferred work handoff pass invariants & SLO."""
    clock, store, audit, host, coord, _ = make_sim_harness(tmp_path, complete_window_ms=0, coalesce_window_ms=400)
    host.status_by_session[ASSISTANT_ID] = "running"
    coord.on_task_lifecycle("session_create", ASSISTANT_ID, "bg_1", {"title": "数据汇总"})
    coord.on_task_lifecycle("session_create", ASSISTANT_ID, "bg_2", {"title": "生成图表"})
    coord.on_main_tool_started(ASSISTANT_ID, "WebSearch", run_id="run_s14")

    # Talk while work runs -> zero cancels.
    r1 = await coord.admit_input(DuplexInput("s14_talk1", ASSISTANT_ID, "顺便问下三点有什么日程？", received_at_ms=100))
    assert r1["decision"]["decision"] == "SIDE_REPLY"
    r2 = await coord.admit_input(DuplexInput("s14_talk2", ASSISTANT_ID, "那我先喝杯咖啡等你", received_at_ms=200))
    assert r2["decision"]["decision"] == "SIDE_REPLY"

    # Both background tasks finish while main finishes -> coalesced single delivery on quiet gap.
    await coord.handle_task_event(ASSISTANT_ID, "bg_1", {"status": "completed", "title": "数据汇总"}, event_id="ev_bg1")
    await coord.handle_task_event(ASSISTANT_ID, "bg_2", {"status": "completed", "title": "生成图表"}, event_id="ev_bg2")
    host.status_by_session[ASSISTANT_ID] = "idle"
    coord.on_main_stream_finished(ASSISTANT_ID, run_id="run_s14", final_text="主任务完成。")
    await clock.run_until(1500)

    assert len(audit.delivered_batches) == 1
    assert set(audit.delivered_batches[0]["task_ids"]) == {"bg_1", "bg_2"}
    slo = compute_slo_metrics(audit, expected_cancels=0)
    assert slo.false_interruption_count == 0
    assert check_invariants(store=store, audit=audit) == []
