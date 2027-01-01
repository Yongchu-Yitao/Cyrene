import assert from "node:assert/strict"
import test from "node:test"
import React from "react"
import { createDisclosureSubscriptions, subscribeDisclosureUpdates } from "./disclosure-subscriptions.mjs"
import { harness } from "./hook-harness.test.mjs"
import { wbcDisplayReasoningText, wbcTraceTimelineItems } from "./trace-timeline.mjs"

function setupMessages() {
  const storage = new Map()
  return harness("./messages.jsx", {
    React,
    createDisclosureSubscriptions,
    subscribeDisclosureUpdates,
    WBC_ICONS: {},
    useWorkbenchI18n() {},
    workbenchServices: { i18n: () => ({ getLang: () => "en" }) },
    wbcToolPreviewText: preview => String(preview || ""),
    wbcFormatProcessingDuration: ms => `${ms / 1000}s`,
    wbcT: (_key, fallback, params = {}) => fallback.replace(/\{(\w+)\}/g, (_, key) => params[key]),
    localStorage: { getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value) },
  })
}

test("wbcDisplayReasoningText and wbcTraceTimelineItems treat whitespace and empty quote placeholders as blank", () => {
  for (const sample of ["", " ", "\n\t ", '" "', '""', '"', "' '", "''", "` `", "“ ”", "‘ ’"]) {
    assert.equal(wbcDisplayReasoningText(sample), "", `expected blank for ${JSON.stringify(sample)}`)
    assert.deepEqual(wbcTraceTimelineItems([], sample), [])
  }

  const real = "Check the SVG output."
  assert.equal(wbcDisplayReasoningText(real), real)
  assert.deepEqual(wbcTraceTimelineItems([], real), [{ kind: "reasoning", text: real }])

  const prefixed = '" "Now create the final assets.'
  assert.equal(wbcDisplayReasoningText(prefixed), prefixed)
  assert.deepEqual(wbcTraceTimelineItems([], prefixed), [{ kind: "reasoning", text: prefixed }])

  const withTool = [{ kind: "tool", toolCallId: "call-1", status: "completed", text: "bash", reasoningOffset: 3 }]
  assert.deepEqual(wbcTraceTimelineItems(withTool, '" "'), [{ kind: "trace", entry: withTool[0], index: 0 }])
})

test("completed timeline v1 blank-reasoning activity cards are omitted without splitting groups", () => {
  const h = setupMessages()
  const toolBefore = {
    id: "run:activity:1", runId: "run", role: "assistant", timelineVersion: 1,
    activityCard: true, status: "completed", reasoning: "",
    trace: [{ kind: "tool", toolCallId: "call-1", status: "completed", text: "bash" }],
    createdAt: "2027-01-01T17:34:20Z", endedAt: "2027-01-01T17:34:21Z",
  }
  const blankQuote = {
    id: "run:activity:2", runId: "run", role: "assistant", timelineVersion: 1,
    activityCard: true, status: "completed", reasoning: '" "', trace: [],
    createdAt: "2027-01-01T17:34:22Z", endedAt: "2027-01-01T17:34:23Z",
  }
  const blankSpace = {
    id: "run:activity:3", runId: "run", role: "assistant", timelineVersion: 1,
    activityCard: true, status: "completed", reasoning: " ", trace: [],
    createdAt: "2027-01-01T17:34:24Z", endedAt: "2027-01-01T17:34:25Z",
  }
  const realThought = {
    id: "run:activity:4", runId: "run", role: "assistant", timelineVersion: 1,
    activityCard: true, status: "completed", reasoning: "Inspecting the result.", trace: [],
    createdAt: "2027-01-01T17:34:26Z", endedAt: "2027-01-01T17:34:27Z",
  }
  const toolAfter = {
    id: "run:activity:5", runId: "run", role: "assistant", timelineVersion: 1,
    activityCard: true, status: "completed", reasoning: '" "',
    trace: [{ kind: "tool", toolCallId: "call-2", status: "completed", text: "read" }],
    createdAt: "2027-01-01T17:34:28Z", endedAt: "2027-01-01T17:34:29Z",
  }

  const rows = h.context.module.exports.wbcGroupConsecutiveActivityMessages(
    [toolBefore, blankQuote, blankSpace, realThought, toolAfter],
    null,
  )
  assert.equal(rows.length, 1)
  assert.equal(rows[0].activityGroup, true)
  assert.deepEqual(
    Array.from(rows[0].activities, item => item.id),
    ["run:activity:1", "run:activity:4", "run:activity:5"],
  )

  // A run containing only completed blank-reasoning cards produces no empty group.
  assert.deepEqual(
    Array.from(h.context.module.exports.wbcGroupConsecutiveActivityMessages([blankQuote, blankSpace], null)),
    [],
  )

  // A still-running card stays visible while streaming even before real text arrives.
  const runningBlank = { ...blankQuote, id: "run:activity:6", status: "running", reasoningActive: true }
  const runningRows = h.context.module.exports.wbcGroupConsecutiveActivityMessages([runningBlank], null)
  assert.equal(runningRows.length, 1)
  assert.equal(runningRows[0].active, true)
  assert.deepEqual(Array.from(runningRows[0].activities, item => item.id), ["run:activity:6"])

  // A tool card with placeholder reasoning passes empty reasoning to WbcTraceCard.
  const toolCard = h.run(module => module.WbcLiveActivityCard({
    activity: { id: toolAfter.id, reasoning: toolAfter.reasoning, progress: toolAfter.trace },
    active: false,
    live: false,
  }))
  assert.equal(toolCard.props.reasoning, "")
  assert.equal(toolCard.props.label, "Execution")

  h.unmount()
})
