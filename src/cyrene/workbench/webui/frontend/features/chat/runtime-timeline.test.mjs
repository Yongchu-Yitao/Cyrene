import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import test from "node:test"
import vm from "node:vm"
import { transformSync } from "esbuild"
import React from "react"
import { createLruRecord } from "../../shared/runtime/lru-cache.mjs"

const source = readFileSync(new URL("./runtime-timeline.jsx", import.meta.url), "utf8")
const { code } = transformSync(source, { loader: "jsx", format: "cjs" })
const context = {
  module: { exports: {} },
  exports: {},
  require: id => id === "../../shared/runtime/lru-cache.mjs" ? { createLruRecord } : {},
  React,
}
context.exports = context.module.exports
vm.runInNewContext(code, context)

const {
  wbcProjectRuntimeTranscript,
  wbcProjectTranscript,
  wbcRuntimeTimelineMessages,
} = context.module.exports

function plain(value) {
  return JSON.parse(JSON.stringify(value))
}

test("local send feedback preserves history and stays suppressed while waiting or reconnecting", () => {
  const history = [{ id: "old", role: "assistant", content: "Earlier reply" }]
  const user = { id: "new", role: "user", content: "Next question", optimistic: true }
  const runtime = { chatId: "chat", startedAt: 1000, userMessages: [user] }
  const before = JSON.stringify({ history, runtime })
  const rows = plain(wbcProjectTranscript(history, runtime))
  assert.deepEqual(rows.slice(0, 2), [...history, user])
  assert.equal(rows.at(-1).runtimeInitial, true)
  for (const state of [{ pendingQuestion: { id: "q" } }, { reconnecting: true }, { finalizing: true },
    { text: "Reply" }, { activities: [{ id: "tool" }] }, { segments: [{ text: "Earlier update" }] }]) {
    assert.equal(wbcProjectTranscript(history, { ...runtime, ...state }).some(row => row.runtimeContinuation), false)
  }
  assert.deepEqual(plain(wbcProjectTranscript(history, null)), history)
  assert.equal(JSON.stringify({ history, runtime }), before)
})

test("runtime activity keeps its server timeline identity", () => {
  const messages = wbcRuntimeTimelineMessages({
    chatId: "chat_1",
    startedAt: Date.parse("2026-09-06T08:17:00Z"),
    activities: [{ id: "run_1:activity:4", progress: [] }],
  })
  const activity = messages.find(message => message.runtimeActivity)
  assert.equal(activity.id, "run_1:activity:4")
})

test("legacy projection replaces a checkpointed activity instead of rendering both", () => {
  const durable = [{
    id: "run_1:activity:4",
    role: "assistant",
    activityCard: true,
    createdAt: "2026-09-06T08:17:01Z",
    trace: [{ kind: "tool", toolCallId: "call_search_1", status: "running" }],
  }]
  const runtime = wbcRuntimeTimelineMessages({
    chatId: "chat_1",
    startedAt: Date.parse("2026-09-06T08:17:00Z"),
    activities: [{
      id: "run_1:activity:4",
      createdAt: Date.parse("2026-09-06T08:17:01Z"),
      progress: [{ kind: "tool", toolCallId: "call_search_1", status: "completed" }],
    }],
  })

  const projected = wbcProjectRuntimeTranscript(durable, runtime)
  const activities = projected.filter(message => message.activityCard || message.runtimeActivity)
  assert.equal(activities.length, 1)
  assert.ok(activities[0].runtimeActivity)
  assert.equal(activities[0].runtimeActivity.progress[0].status, "completed")
})

test("legacy projection deduplicates old prefixed ids by tool call identity", () => {
  const durable = [{
    id: "checkpoint_activity_7",
    role: "assistant",
    activityCard: true,
    createdAt: "2026-09-06T09:17:20Z",
    trace: [{ kind: "tool", toolCallId: "call_write_1", status: "completed" }],
  }]
  const runtime = [{
    id: "runtime_run_2:activity:18",
    role: "assistant",
    createdAt: "2026-09-06T09:17:20Z",
    runtimeActivity: {
      id: "run_2:activity:18",
      progress: [{ kind: "tool", toolCallId: "call_write_1", status: "completed" }],
    },
  }]

  const projected = wbcProjectRuntimeTranscript(durable, runtime)
  assert.equal(projected.filter(message => message.activityCard || message.runtimeActivity).length, 1)
  assert.equal(projected[0].id, "runtime_run_2:activity:18")
})

test("unified timeline suppresses a legacy checkpoint with a different activity id", () => {
  const durable = [{
    id: "legacy_activity_9",
    role: "assistant",
    activityCard: true,
    createdAt: "2026-09-06T09:18:00Z",
    trace: [{ kind: "tool", toolCallId: "call_bash_1", status: "completed" }],
  }]
  const runtime = {
    userMessages: [],
    timeline: {
      runId: "run_3",
      revision: 4,
      status: "running",
      messages: [{
        id: "run_3:activity:20",
        role: "assistant",
        activityCard: true,
        createdAt: "2026-09-06T09:18:00Z",
        status: "completed",
        trace: [{ kind: "tool", toolCallId: "call_bash_1", status: "completed" }],
      }],
    },
  }

  const projected = plain(wbcProjectTranscript(durable, runtime))
  assert.equal(projected.filter(message => message.activityCard).length, 1)
  assert.equal(projected[0].id, "run_3:activity:20")
})

test("live Bash activity replaces its own checkpoint and keeps earlier calls with the same ID", () => {
  const trace = [{ kind: "tool", tool: "Bash", toolCallId: "reused", status: "completed" }]
  const saved = (id, runId, sourceId) => ({
    id, runId, sourceId, role: "assistant", activityCard: true, trace,
    createdAt: "2026-09-06T09:18:00Z",
  })
  const history = [
    saved("older-turn", "run_1"),
    saved("earlier-call", "run_2", "earlier"),
    saved("checkpoint", "run_2", "current"),
  ]
  const live = saved("live", "run_2", "current")
  const timeline = { runId: "run_2", messages: [live] }
  const legacy = { id: "live", role: "assistant", createdAt: live.createdAt,
    runtimeActivity: { ...live, progress: trace } }

  for (const messages of [
    wbcProjectTranscript(history, { timeline }),
    wbcProjectRuntimeTranscript(history, [legacy]),
  ]) {
    assert.deepEqual(Array.from(messages, message => message.id), ["older-turn", "earlier-call", "live"])
  }
})

const { wbcApplyTimeline } = context.module.exports

test("run fallback only fills quiet gaps without changing reasoning, tools or prose", () => {
  let runtime = {}
  const records = new Map()
  const frames = [
    [],
    [{ id: "a", activityCard: true, status: "running", reasoningActive: true, trace: [] }],
    [{ id: "a", activityCard: true, status: "completed", reasoningActive: false, trace: [] }],
    [{ id: "a", activityCard: true, status: "running", trace: [{ toolCallId: "tool", status: "running" }] }],
    [{ id: "a", activityCard: true, status: "completed", trace: [{ toolCallId: "tool", status: "failed", failed: true }] }],
    [{ id: "reply", status: "running", content: "" }],
    [{ id: "reply", status: "running", content: "Working on it" }],
    [{ id: "reply", status: "completed", intermediate: true, content: "Working on it" }],
    [{ id: "b", activityCard: true, status: "running", trace: [{ toolCallId: "next", status: "running" }] }],
    [{ id: "b", activityCard: true, status: "completed", trace: [{ toolCallId: "next", status: "completed" }] }],
    [{ id: "final", status: "running", content: "The answer" }],
    [{ id: "final", status: "completed", content: "The answer", attachments: [{ id: "file", url: "/file" }] }],
  ]
  for (const [index, updates] of frames.entries()) {
    const messages = updates.map(message => ({
      ...message, role: "assistant", timelineVersion: 1,
      timelineOrder: ["a", "reply", "b", "final"].indexOf(message.id),
      timelineRevision: index + 1, createdAt: "2026-09-12T00:00:00Z",
    }))
    for (const message of messages) records.set(message.id, message)
    runtime = wbcApplyTimeline(runtime, { version: 1, runId: "run", revision: index + 1, status: "running", messages })
    const before = JSON.stringify(runtime)
    // Also exercise checkpoint hydration while the same run is still active.
    const projected = plain(wbcProjectTranscript(Array.from(records.values()), runtime))
    const expectedFallback = [true, false, true, false, true, true, false, true, false, true, false, false][index]
    assert.equal(projected.filter(message => message.runtimeContinuation).length, Number(expectedFallback), `frame ${index}`)
    if (expectedFallback) assert.equal(projected.at(-1).id, "run:continuation")
    assert.deepEqual(projected.filter(message => !message.runtimeContinuation), Array.from(records.values()))
    assert.equal(JSON.stringify(runtime), before)
  }
  for (const status of ["completed", "failed", "cancelled"]) {
    const terminal = { ...runtime, timeline: { ...runtime.timeline, status } }
    assert.deepEqual(plain(wbcProjectTranscript([], terminal)), Array.from(records.values()))
  }
  assert.deepEqual(plain(wbcProjectTranscript(Array.from(records.values()), null)), Array.from(records.values()))
})

test("a completed reply stays quiet through save and subsequent work restores feedback", () => {
  const reply = { id: "reply", role: "assistant", status: "completed", content: "你好" }
  const runtime = { timeline: { runId: "run", status: "running", messages: [reply] } }
  const showsProcessing = (messages, saved = []) => wbcProjectTranscript(saved, {
    ...runtime, timeline: { ...runtime.timeline, messages },
  }).some(message => message.runtimeContinuation)
  assert.equal(showsProcessing([reply]), false)
  assert.equal(showsProcessing([{ ...reply, content: "", attachments: [{ url: "/file" }] }]), false)
  assert.equal(showsProcessing([{ ...reply, content: "" }]), true)
  assert.equal(showsProcessing([reply, { id: "guidance", role: "user", status: "completed", content: "继续" }]), true)
  assert.equal(showsProcessing([reply, { id: "next", role: "assistant", status: "running", content: "" }]), true)
  assert.equal(showsProcessing([reply], [{ ...reply, timelineRevision: 2, intermediate: true }]), true)
})

test("waiting and reconnection keep the existing suppression and resume the same run indicator", () => {
  const base = { timeline: { runId: "run", status: "running", messages: [] } }
  for (const runtime of [
    { ...base, pendingQuestion: { id: "question" } },
    { ...base, reconnecting: true },
    { ...base, finalizing: true },
    { timeline: { ...base.timeline, status: "waiting" } },
  ]) {
    assert.deepEqual(plain(wbcProjectTranscript([], runtime)), [])
  }
  assert.equal(wbcProjectTranscript([], base).at(-1).id, "run:continuation")
})

test("legacy status stays after checkpointed segments without altering activity state", () => {
  const base = { chatId: "legacy", startedAt: 1000 }
  const saved = [{ id: "later", role: "assistant", content: "checkpoint", createdAt: "2026-09-12T00:00:00Z" }]
  for (const state of [
    {},
    { activities: [{ id: "tool", progress: [{ status: "running" }] }] },
    { activities: [{ id: "tool", progress: [{ status: "completed" }] }] },
    { text: "reply" },
    { artifacts: [{ id: "file" }] },
  ]) {
    const runtime = { ...base, ...state }
    const before = JSON.stringify(runtime)
    const projected = wbcProjectRuntimeTranscript(saved, wbcRuntimeTimelineMessages(runtime))
    assert.equal(projected.filter(message => message.runtimeContinuation).length, 0)
    assert.equal(projected.find(message => message.id === "later"), saved[0])
    assert.equal(JSON.stringify(runtime), before)
  }
  const quiet = wbcProjectRuntimeTranscript(saved, wbcRuntimeTimelineMessages(base, { showReasoningPlaceholder: false }))
  assert.equal(quiet.at(-1).id, "runtime_continuation_legacy")
  assert.equal(quiet.filter(message => message.runtimeContinuation).length, 1)
  for (const state of [{ finalizing: true }, { pendingQuestion: { id: "q" } }, { reconnecting: true }]) {
    assert.equal(wbcRuntimeTimelineMessages({ ...base, ...state }).some(message => message.runtimeContinuation), false)
  }
})

test("running tools in earlier or folded activities suppress fallback, even after a newer activity completes", () => {
  const messages = [0, 1, 2].map(index => ({
    id: `activity-${index}`, role: "assistant", timelineVersion: 1, timelineRevision: 1,
    activityCard: true, status: index === 0 ? "running" : "completed",
    trace: [{ toolCallId: `call-${index}`, status: index === 0 ? "running" : "completed" }],
  }))
  const runtime = { timeline: { runId: "run", status: "running", messages } }
  assert.equal(wbcProjectTranscript([], runtime).some(message => message.runtimeContinuation), false)
  // The actual rendered checkpoint is newer than the live patch. Its liveness
  // must decide whether a second progress indicator would be redundant.
  const completed = { ...messages[0], timelineRevision: 2, status: "completed", trace: [{ toolCallId: "call-0", status: "completed" }] }
  assert.equal(wbcProjectTranscript([completed], runtime).at(-1).id, "run:continuation")
  runtime.timeline.messages[0] = completed
  const restarted = { ...completed, timelineRevision: 3, status: "running" }
  assert.equal(wbcProjectTranscript([restarted], runtime).some(message => message.runtimeContinuation), false)
})

test("a skewed client clock cannot move run records above their starting turn", () => {
  const at = seconds => new Date(Date.UTC(2026, 11, 10, 15, 25, seconds)).toISOString()
  const prior = { id: "previous", role: "assistant", content: "Earlier reply", createdAt: at(-4) }
  const prompt = { id: "prompt", role: "user", content: "Start", clientRequestId: "request", createdAt: at(0) }
  const optimistic = { ...prompt, id: "pending", createdAt: at(3), optimistic: true }
  const records = ["thinking", "guidance", "tool", "next-thought"].map((id, i) => ({
    id, runId: "run", turnUserMessageId: prompt.id, timelineOrder: i + 1, timelineVersion: 1,
    role: id === "guidance" ? "user" : "assistant", activityCard: id !== "guidance",
    status: "completed", createdAt: at([1, 2, 8, 12][i]),
  }))
  const timeline = { runId: "run", status: "completed", messages: records }
  const live = wbcProjectTranscript([prior, prompt], { userMessages: [optimistic], timeline })
  const saved = context.module.exports.wbcMergeSavedAssistantMessages(
    { messages: [prior, records[0], { ...prompt, createdAt: at(3) }] }, records)
  const expected = ["previous", "prompt", "thinking", "guidance", "tool", "next-thought"]
  for (const rows of [live, saved.messages, wbcProjectTranscript(saved.messages, { timeline }),
    wbcProjectTranscript([prior, records[0], prompt, ...records.slice(1)], null)]) {
    assert.deepEqual(Array.from(rows, row => row.id), expected)
  }
})
