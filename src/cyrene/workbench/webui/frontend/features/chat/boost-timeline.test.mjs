import test from "node:test";
import assert from "node:assert/strict";
import { insertBoostCardsIntoTimeline } from "../boost/boost-timeline.mjs";

test("active Boost card stays pinned at the very bottom even with follow-up turns and continuation", () => {
  const timeline = [
    { id: "u1", role: "user", content: "做音频动感改造", createdAt: "2026-12-12T17:10:00Z" },
    { id: "a1", role: "assistant", runId: "run_1", content: "已派发任务组", createdAt: "2026-12-12T17:12:55Z" },
    { id: "u2", role: "user", content: "要减少低音，要更加明快。", createdAt: "2026-12-12T17:39:07Z" },
    { id: "a2", role: "assistant", runId: "run_2", content: "已调整调音方向", createdAt: "2026-12-12T17:43:17Z" },
    { id: "cont", role: "assistant", runtimeContinuation: true, runId: "run_2" },
  ];
  const groups = [
    { group_id: "g_audio", trigger_run_id: "run_1", status: "running", created_at: "2026-12-12T17:12:47Z" },
  ];
  const result = insertBoostCardsIntoTimeline(timeline, groups);
  assert.deepEqual(result.map(x => x.id), ["u1", "a1", "u2", "a2", "cont", "boost-group:g_audio"]);
  assert.equal(result[5].isHistorical, false);
});

test("completed Boost card stays locked at the turn where it finished (not its earlier start turn)", () => {
  const timeline = [
    { id: "u1", role: "user", content: "做音频动感改造", createdAt: "2026-12-12T17:10:00Z" },
    { id: "a1", role: "assistant", runId: "run_1", content: "已派发", createdAt: "2026-12-12T17:12:55Z" },
    { id: "u2", role: "user", content: "要减少低音，要更加明快。", createdAt: "2026-12-12T17:39:07Z" },
    { id: "a2", role: "assistant", runId: "run_2", content: "已按新口径完成验收并交付", createdAt: "2026-12-12T17:50:15Z" },
    { id: "u3", role: "user", content: "接下来做成就系统", createdAt: "2026-12-12T18:00:00Z" },
    { id: "a3", role: "assistant", runId: "run_3", content: "好的，开始做成就系统", createdAt: "2026-12-12T18:01:00Z" },
  ];
  const groups = [
    {
      group_id: "g_audio",
      trigger_run_id: "run_1",
      status: "completed",
      created_at: "2026-12-12T17:12:47Z",
      delivered_at: "2026-12-12T17:50:00Z",
    },
  ];
  const result = insertBoostCardsIntoTimeline(timeline, groups);
  assert.deepEqual(result.map(x => x.id), ["u1", "a1", "u2", "a2", "boost-group:g_audio", "u3", "a3"]);
  assert.equal(result[4].isHistorical, true);
});

test("completed Boost card stays expanded at bottom while still on its completion turn", () => {
  const timeline = [
    { id: "u1", role: "user", content: "做个贪吃蛇", createdAt: "2026-12-12T02:37:00Z" },
    { id: "a1", role: "assistant", runId: "run_1", content: "已完成验收并交付", createdAt: "2026-12-12T02:45:10Z" },
  ];
  const groups = [
    {
      group_id: "g1",
      trigger_run_id: "run_1",
      status: "completed",
      created_at: "2026-12-12T02:37:05Z",
      delivered_at: "2026-12-12T02:45:00Z",
    },
  ];
  const result = insertBoostCardsIntoTimeline(timeline, groups);
  assert.deepEqual(result.map(x => x.id), ["u1", "a1", "boost-group:g1"]);
  assert.equal(result[2].isHistorical, false);
});

test("consecutive Boost turns lock finished Turn 1 card above Turn 2 while keeping active Turn 2 card at bottom", () => {
  const timeline = [
    { id: "u1", role: "user", content: "做个贪吃蛇", createdAt: "2026-12-12T02:37:00Z" },
    { id: "a1", role: "assistant", runId: "run_1", content: "贪吃蛇交付", createdAt: "2026-12-12T02:45:00Z" },
    { id: "u2", role: "user", content: "再做个俄罗斯方块", createdAt: "2026-12-12T02:50:00Z" },
    { id: "a2", role: "assistant", runId: "run_2", content: "俄罗斯方块派发中", createdAt: "2026-12-12T02:50:10Z" },
  ];
  const groups = [
    { group_id: "g2", trigger_run_id: "run_2", status: "running", created_at: "2026-12-12T02:50:05Z" },
    {
      group_id: "g1",
      trigger_run_id: "run_1",
      status: "completed",
      created_at: "2026-12-12T02:37:05Z",
      delivered_at: "2026-12-12T02:44:50Z",
    },
  ];
  const result = insertBoostCardsIntoTimeline(timeline, groups);
  assert.deepEqual(result.map(x => x.id), ["u1", "a1", "boost-group:g1", "u2", "a2", "boost-group:g2"]);
  assert.equal(result[2].isHistorical, true);
  assert.equal(result[5].isHistorical, false);
});

test("paginated history window omits older unloaded completed Boost card and keeps active card at bottom", () => {
  const tailWindow = [
    { id: "a4_1011", role: "assistant", runId: "run_audio", content: "音频引擎重构中", createdAt: "2026-12-12T17:12:55Z" },
    { id: "a4_1063", role: "assistant", runId: "run_audio", content: "等待子任务收尾", createdAt: "2026-12-12T17:17:23Z" },
    { id: "cont", role: "assistant", runtimeContinuation: true, runId: "run_audio" },
  ];
  const groups = [
    {
      group_id: "g_art",
      trigger_run_id: "run_art",
      status: "completed",
      created_at: "2026-12-12T06:43:54Z",
      delivered_at: "2026-12-12T08:19:59Z",
    },
    { group_id: "g_audio", trigger_run_id: "run_audio", status: "running", created_at: "2026-12-12T17:12:47Z" },
  ];
  const result = insertBoostCardsIntoTimeline(tailWindow, groups);
  assert.deepEqual(result.map(x => x.id), ["a4_1011", "a4_1063", "cont", "boost-group:g_audio"]);
  assert.equal(result[3].isHistorical, false);
});

test("paginated history window locks a completed Boost card right above the next human turn when its completion falls in the pre-turn tail", () => {
  const windowWithPreTurnCompletion = [
    { id: "a3_deliver_tool", role: "assistant", runId: "run_3", content: "", createdAt: "2026-12-12T17:49:50Z" },
    { id: "a3_deliver", role: "assistant", runId: "run_3", content: "音频改造全部交付", createdAt: "2026-12-12T17:50:15Z" },
    { id: "u4", role: "user", content: "做成就系统", createdAt: "2026-12-12T18:00:00Z" },
    { id: "a4", role: "assistant", runId: "run_4", content: "好的", createdAt: "2026-12-12T18:01:00Z" },
  ];
  const groups = [
    {
      group_id: "g_art",
      trigger_run_id: "run_art",
      status: "completed",
      created_at: "2026-12-12T06:43:54Z",
      delivered_at: "2026-12-12T08:19:59Z",
    },
    {
      group_id: "g_audio",
      trigger_run_id: "run_1",
      status: "completed",
      created_at: "2026-12-12T17:12:47Z",
      delivered_at: "2026-12-12T17:50:00Z",
    },
  ];
  const result = insertBoostCardsIntoTimeline(windowWithPreTurnCompletion, groups);
  assert.deepEqual(result.map(x => x.id), ["a3_deliver_tool", "a3_deliver", "boost-group:g_audio", "u4", "a4"]);
  assert.equal(result[2].isHistorical, true);
});

test("cancelled Boost card stays pinned at ended_at even if updated_at changes later", () => {
  const timeline = [
    { id: "u1", role: "user", content: "第一轮", createdAt: "2026-12-12T10:00:00Z" },
    { id: "a1", role: "assistant", runId: "r1", content: "取消了", createdAt: "2026-12-12T10:05:00Z" },
    { id: "u2", role: "user", content: "第二轮", createdAt: "2026-12-12T10:20:00Z" },
    { id: "a2", role: "assistant", runId: "r2", content: "继续", createdAt: "2026-12-12T10:25:00Z" },
  ];
  const groups = [
    {
      group_id: "g_cancel",
      status: "cancelled",
      created_at: "2026-12-12T10:01:00Z",
      ended_at: "2026-12-12T10:04:00Z",
      updated_at: "2026-12-12T10:30:00Z",
    },
  ];
  const result = insertBoostCardsIntoTimeline(timeline, groups);
  assert.deepEqual(result.map(x => x.id), ["u1", "a1", "boost-group:g_cancel", "u2", "a2"]);
  assert.equal(result[2].isHistorical, true);
});
