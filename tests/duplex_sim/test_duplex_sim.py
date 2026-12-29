"""Pytest entrypoints for the deterministic VirtualClock duplex simulator (S01-S10 + voice ports)."""

from __future__ import annotations

import asyncio

import pytest

from cyrene.plugins.builtin.cyrene_duplex.arbitrator import (
    ArbitrationContext,
    ParallelArbitrator,
)
from cyrene.plugins.builtin.cyrene_duplex.models import (
    ArbitrationDecision,
    ArbitrationUnit,
    PlaybackWatermark,
    SteeringDecision,
    UtteranceProjection,
)
from cyrene.plugins.builtin.cyrene_duplex.protocol import (
    BINARY_FRAME_AUDIO_UP,
    pack_binary_audio_frame,
    unpack_binary_audio_frame,
)
from cyrene.plugins.builtin.cyrene_duplex.voice_ports import SilenceGate

from .scenarios import (
    run_s01_backchannel_no_cancel,
    run_s02_non_conflicting_followup_boundary,
    run_s03_side_effect_barrier_blocks_superseded_tool,
    run_s04_burst_fragment_coalescing,
    run_s05_stale_task_delivery_fenced_after_pivot,
    run_s06_voice_watermark_exact_prefix_reconciliation,
    run_s07_side_reply_keeps_background_task_and_context_intact,
    run_s08_awaiting_permission_blocks_implicit_text_and_allows_side_query,
    run_s09_multi_task_completion_coalesces_on_quiet_gap,
    run_s10_run_seal_race_promotion_and_restart_recovery,
    run_s11_semantic_only_no_keyword_shortcut_and_ui_tier0,
    run_s12_unified_single_pass_talk_arbiter_and_kv_prefix_stability,
    run_s13_talk_recall_micro_tool_timeout_and_isolation,
    run_s14_multi_turn_talk_work_audio_handoff_slo,
)


@pytest.mark.parametrize(
    "scenario_fn",
    [
        run_s01_backchannel_no_cancel,
        run_s02_non_conflicting_followup_boundary,
        run_s03_side_effect_barrier_blocks_superseded_tool,
        run_s04_burst_fragment_coalescing,
        run_s05_stale_task_delivery_fenced_after_pivot,
        run_s06_voice_watermark_exact_prefix_reconciliation,
        run_s07_side_reply_keeps_background_task_and_context_intact,
        run_s08_awaiting_permission_blocks_implicit_text_and_allows_side_query,
        run_s09_multi_task_completion_coalesces_on_quiet_gap,
        run_s10_run_seal_race_promotion_and_restart_recovery,
        run_s11_semantic_only_no_keyword_shortcut_and_ui_tier0,
        run_s12_unified_single_pass_talk_arbiter_and_kv_prefix_stability,
        run_s13_talk_recall_micro_tool_timeout_and_isolation,
        run_s14_multi_turn_talk_work_audio_handoff_slo,
    ],
)
def test_duplex_sim_scenario(tmp_path, scenario_fn) -> None:
    asyncio.run(scenario_fn(tmp_path))


def test_dual_coordinate_markdown_to_spoken_watermark_mapping() -> None:
    projection = UtteranceProjection(utterance_id="u1", generation=1)
    projection.append_display("**第一句总结。**\n```python\nprint('hidden')\n```\n第二句结论。")
    assert len(projection.spoken_segments) == 2
    assert projection.spoken_segments[0].spoken_text == "第一句总结。"
    assert projection.spoken_segments[1].spoken_text == "第二句结论。"

    # Interrupted at end of first spoken segment maps cleanly before the code fence!
    prefix, cutoff = projection.resolve_display_cutoff(
        PlaybackWatermark(spoken_segment_id=0, played_chars=len("第一句总结。"))
    )
    assert "第一句总结" in prefix
    assert "第二句结论" not in prefix
    assert cutoff == len(prefix)


def test_tier0_voice_self_echo_and_low_confidence_downgrade() -> None:
    async def low_conf_tier1(_unit, _ctx):
        return ArbitrationDecision(
            decision=SteeringDecision.PREEMPT_PIVOT,
            interrupt_main_turn=True,
            confidence=0.45,
        )

    arb = ParallelArbitrator(tier1_classifier=low_conf_tier1)

    # 1. Self-echo from speakers must be ignored as IGNORE_ECHO.
    echo_unit = ArbitrationUnit("u1", "assistant_global", ("r1",), "正在为你查询北京机票", modality="voice_transcript")
    ctx = ArbitrationContext(session_status="running", active_utterance_spoken="好的，正在为你查询北京机票，请稍等。")
    echo_decision = asyncio.run(arb.arbitrate(echo_unit, ctx))
    assert echo_decision.decision == SteeringDecision.IGNORE_ECHO

    # 2. Low-confidence Tier-1 preemption downgrades safely to COALESCED_FOLLOWUP.
    ambig_unit = ArbitrationUnit("u2", "assistant_global", ("r2",), "我觉得表格配色还可以调整一下", modality="text")
    downgraded = asyncio.run(arb.arbitrate(ambig_unit, ArbitrationContext(session_status="running")))
    assert downgraded.decision == SteeringDecision.COALESCED_FOLLOWUP
    assert downgraded.interrupt_main_turn is False
    assert downgraded.reason_code == "low_confidence_downgrade"


def test_api_voice_silence_gate_and_binary_frame_codec() -> None:
    gate = SilenceGate(idle_suspend_ms=2000)
    assert gate.should_forward_audio(100) is False
    gate.on_speech_activity(True, 500)
    assert gate.should_forward_audio(600) is True
    gate.on_speech_activity(False, 1000)
    assert gate.should_forward_audio(2400) is True  # within grace tail
    assert gate.should_forward_audio(4000) is False  # suspended -> zero cloud ASR cost!
    assert gate.frames_dropped_silent == 2

    raw = pack_binary_audio_frame(
        kind=BINARY_FRAME_AUDIO_UP,
        generation=7,
        utterance_hash=42,
        seq=3,
        payload=b"\x01\x02\x03\x04",
    )
    header, payload = unpack_binary_audio_frame(raw)
    assert header == {"kind": BINARY_FRAME_AUDIO_UP, "flags": 0, "generation": 7, "utterance_hash": 42, "seq": 3}
    assert payload == b"\x01\x02\x03\x04"
