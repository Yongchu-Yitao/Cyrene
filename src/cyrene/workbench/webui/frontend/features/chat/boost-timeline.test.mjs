import test from "node:test";
import assert from "node:assert/strict";
import { insertBoostCardsIntoTimeline } from "../boost/boost-timeline.mjs";

test("places active Boost card at the bottom of its turn before trailing continuation", () => {
  const timeline = [
    { id: "u1", role: "user", content: "做个贪吃蛇", createdAt: "2026-12-12T02:37:00Z" },
    { id: "a1", role: "assistant", runId: "run_1", content: "已派发任务组", createdAt: "2026-12-12T02:37:10Z" },
    { id: "cont", role: "assistant", runtimeContinuation: true, runId: "run_1" },
  ];
  const groups = [
    { group_id: "g1", trigger_run_id: "run_1", status: "running", created_at: "2026-12-12T02:37:05Z" },
  ];
  const result = insertBoostCardsIntoTimeline(timeline, groups);
  assert.deepEqual(result.map(x => x.id), ["u1", "a1", "boost-group:g1", "cont"]);
  assert.equal(result[2].isHistorical, false);
});

test("keeps Turn 1 Boost card above Turn 2 user message (including multi-run convergence)", () => {
  const timeline = [
    { id: "u1", role: "user", content: "做个贪吃蛇", createdAt: "2026-12-12T02:37:00Z" },
    { id: "a1_dispatch", role: "assistant", runId: "run_1", content: "已派发", createdAt: "2026-12-12T02:37:10Z" },
    { id: "a1_deliver", role: "assistant", runId: "run_2_wakeup", content: "已完成验收并交付", createdAt: "2026-12-12T02:45:00Z" },
    { id: "u2", role: "user", content: "帮我加个排行榜", createdAt: "2026-12-12T02:50:00Z" },
    { id: "a2", role: "assistant", runId: "run_3", content: "好的，已加上排行榜", createdAt: "2026-12-12T02:51:00Z" },
  ];
  const groups = [
    { group_id: "g1", trigger_run_id: "run_1", status: "completed", created_at: "2026-12-12T02:37:05Z" },
  ];
  const result = insertBoostCardsIntoTimeline(timeline, groups);
  assert.deepEqual(result.map(x => x.id), ["u1", "a1_dispatch", "a1_deliver", "boost-group:g1", "u2", "a2"]);
  assert.equal(result[3].isHistorical, true);
});

test("consecutive Boost turns anchor each card to its own turn", () => {
  const timeline = [
    { id: "u1", role: "user", content: "做个贪吃蛇", createdAt: "2026-12-12T02:37:00Z" },
    { id: "a1", role: "assistant", runId: "run_1", content: "贪吃蛇交付", createdAt: "2026-12-12T02:45:00Z" },
    { id: "u2", role: "user", content: "再做个俄罗斯方块", createdAt: "2026-12-12T02:50:00Z" },
    { id: "a2", role: "assistant", runId: "run_2", content: "俄罗斯方块派发中", createdAt: "2026-12-12T02:50:10Z" },
  ];
  const groups = [
    // Intentionally pass newest first (as returned by SQLite DESC) to verify chronological ordering
    { group_id: "g2", trigger_run_id: "run_2", status: "running", created_at: "2026-12-12T02:50:05Z" },
    { group_id: "g1", trigger_run_id: "run_1", status: "completed", created_at: "2026-12-12T02:37:05Z" },
  ];
  const result = insertBoostCardsIntoTimeline(timeline, groups);
  assert.deepEqual(result.map(x => x.id), ["u1", "a1", "boost-group:g1", "u2", "a2", "boost-group:g2"]);
  assert.equal(result[2].isHistorical, true);
  assert.equal(result[5].isHistorical, false);
});

test("falls back to created_at timestamp when trigger_run_id is missing", () => {
  const timeline = [
    { id: "u1", role: "user", content: "第一轮", createdAt: "2026-12-12T02:00:00Z" },
    { id: "a1", role: "assistant", content: "第一轮回复", createdAt: "2026-12-12T02:01:00Z" },
    { id: "u2", role: "user", content: "第二轮", createdAt: "2026-12-12T02:10:00Z" },
    { id: "a2", role: "assistant", content: "第二轮回复", createdAt: "2026-12-12T02:11:00Z" },
  ];
  const groups = [
    { group_id: "g_legacy", trigger_run_id: "", status: "completed", created_at: "2026-12-12T02:00:30Z" },
  ];
  const result = insertBoostCardsIntoTimeline(timeline, groups);
  assert.deepEqual(result.map(x => x.id), ["u1", "a1", "boost-group:g_legacy", "u2", "a2"]);
  assert.equal(result[2].isHistorical, true);
});

test("paginated history window omits older unloaded completed Boost card instead of stacking it on current turn", () => {
  // Simulates a long chat (>1000 messages) where only the latest 60 messages of Turn 4 are loaded
  // so neither Turn 1's user message nor Turn 4's user message is in the loaded slice.
  const tailWindow = [
    { id: "a4_1011", role: "assistant", runId: "run_audio", content: "音频引擎重构中", createdAt: "2026-12-12T17:12:55Z" },
    { id: "a4_1063", role: "assistant", runId: "run_audio", content: "等待子任务收尾", createdAt: "2026-12-12T17:17:23Z" },
    { id: "cont", role: "assistant", runtimeContinuation: true, runId: "run_audio" },
  ];
  const groups = [
    { group_id: "g_art", trigger_run_id: "run_art", status: "completed", created_at: "2026-12-12T06:43:54Z" },
    { group_id: "g_audio", trigger_run_id: "run_audio", status: "running", created_at: "2026-12-12T17:12:47Z" },
  ];
  const result = insertBoostCardsIntoTimeline(tailWindow, groups);
  assert.deepEqual(result.map(x => x.id), ["a4_1011", "a4_1063", "boost-group:g_audio", "cont"]);
  assert.equal(result[2].isHistorical, false);
});

test("paginated history window also omits older unloaded completed Boost card when current turn user message IS loaded", () => {
  const windowWithCurrentUser = [
    { id: "u4", role: "user", content: "接下来增加音效", createdAt: "2026-12-12T17:10:17Z" },
    { id: "a4", role: "assistant", runId: "run_audio", content: "已派发音频改造", createdAt: "2026-12-12T17:12:55Z" },
  ];
  const groups = [
    { group_id: "g_art", trigger_run_id: "run_art", status: "completed", created_at: "2026-12-12T06:43:54Z" },
    { group_id: "g_audio", trigger_run_id: "run_audio", status: "running", created_at: "2026-12-12T17:12:47Z" },
  ];
  const result = insertBoostCardsIntoTimeline(windowWithCurrentUser, groups);
  assert.deepEqual(result.map(x => x.id), ["u4", "a4", "boost-group:g_audio"]);
  assert.equal(result[2].isHistorical, false);
});

test("active Boost card whose trigger_run_id scrolled out of window stays right above the next human turn", () => {
  const windowAfterFollowup = [
    { id: "a4_wakeup", role: "assistant", runId: "run_wakeup_4f", content: "埋点已完成", createdAt: "2026-12-12T17:20:59Z" },
    { id: "u5", role: "user", content: "要减少低音，要更加明快。", createdAt: "2026-12-12T17:39:07Z" },
    { id: "a5", role: "assistant", runId: "run_5", content: "好的正在调整", createdAt: "2026-12-12T17:43:17Z" },
  ];
  const groups = [
    { group_id: "g_audio", trigger_run_id: "run_audio", status: "running", created_at: "2026-12-12T17:12:47Z" },
  ];
  const result = insertBoostCardsIntoTimeline(windowAfterFollowup, groups);
  assert.deepEqual(result.map(x => x.id), ["a4_wakeup", "boost-group:g_audio", "u5", "a5"]);
  assert.equal(result[1].isHistorical, true);
});

test("active Boost card whose trigger_run_id scrolled out of window stays at bottom when no newer human turn exists", () => {
  const windowOnlyWakeup = [
    { id: "a4_w1", role: "assistant", runId: "run_wakeup_4f", content: "子任务汇报 1", createdAt: "2026-12-12T17:20:50Z" },
    { id: "a4_w2", role: "assistant", runId: "run_wakeup_4f", content: "子任务汇报 2", createdAt: "2026-12-12T17:20:59Z" },
  ];
  const groups = [
    { group_id: "g_audio", trigger_run_id: "run_audio", status: "running", created_at: "2026-12-12T17:12:47Z" },
  ];
  const result = insertBoostCardsIntoTimeline(windowOnlyWakeup, groups);
  assert.deepEqual(result.map(x => x.id), ["a4_w1", "a4_w2", "boost-group:g_audio"]);
  assert.equal(result[2].isHistorical, false);
});
