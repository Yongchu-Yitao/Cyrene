import assert from "node:assert/strict"
import test from "node:test"

import {
  collectTurnToolEntries,
  findLatestSkillReminderCandidate,
  isEligibleForSkillReminder,
} from "./eligibility.mjs"

test("isEligibleForSkillReminder returns true for multi-step non-trivial completed latest assistant turn", () => {
  const messages = [
    { id: "u1", role: "user", content: "apply patch and update delivery app" },
    {
      id: "ag1",
      role: "assistant",
      activityGroup: true,
      items: [
        { tool: "Read", status: "completed" },
        { tool: "Edit", status: "completed" },
        { tool: "Bash", status: "completed" },
      ],
    },
    { id: "a1", role: "assistant", content: "Patch applied and delivery app rebuilt successfully." },
  ];

  assert.equal(collectTurnToolEntries(messages[2], messages).length, 3);
  assert.equal(isEligibleForSkillReminder(messages[2], messages, { running: false }), true);

  const candidate = findLatestSkillReminderCandidate(messages, { running: false });
  assert.ok(candidate);
  assert.equal(candidate.msg.id, "a1");
  assert.deepEqual(candidate.payload.tool_counts, { Read: 1, Edit: 1, Bash: 1 });
  assert.equal(candidate.payload.failed_count, 0);
});

test("isEligibleForSkillReminder only triggers on latest turn and excludes automated/proactive turns", () => {
  const messages = [
    { id: "u1", role: "user", content: "build delivery" },
    {
      id: "a1",
      role: "assistant",
      content: "Delivery package rebuilt and verified completely.",
      trace: [
        { kind: "tool", text: "Read", status: "completed", failed: false },
        { kind: "tool", text: "Edit", status: "completed", failed: false },
        { kind: "tool", text: "Bash", status: "completed", failed: false },
      ],
    },
    { id: "u2", role: "user", content: "thanks" },
    { id: "a2", role: "assistant", content: "You are welcome!" },
  ];
  assert.equal(isEligibleForSkillReminder(messages[1], messages, { running: false }), false);
  assert.equal(findLatestSkillReminderCandidate(messages, { running: false }), null);

  const proactive = [
    { id: "u-p", role: "user", content: "This is a scheduler-initiated proactive check-in." },
    {
      id: "a-p",
      role: "assistant",
      content: "Completed scheduled presence verification report.",
      trace: [
        { kind: "tool", text: "Bash", status: "completed", failed: false },
        { kind: "tool", text: "Read", status: "completed", failed: false },
        { kind: "tool", text: "Write", status: "completed", failed: false },
      ],
    },
  ];
  assert.equal(isEligibleForSkillReminder(proactive[1], proactive, { running: false }), false);
});

test("isEligibleForSkillReminder suppresses when LoadSkill ran, turn is running/dismissed/cooledDown, or last tool failed", () => {
  const loaded = [
    { id: "u1", role: "user", content: "run skill" },
    {
      id: "a1",
      role: "assistant",
      content: "Executed the requested workflow cleanly.",
      trace: [
        { tool: "LoadSkill", status: "completed" },
        { tool: "Read", status: "completed" },
        { tool: "Edit", status: "completed" },
        { tool: "Bash", status: "completed" },
      ],
    },
  ];
  assert.equal(isEligibleForSkillReminder(loaded[1], loaded, { running: false }), false);

  const normal = [
    { id: "u1", role: "user", content: "work on release" },
    {
      id: "a2",
      role: "assistant",
      content: "Release steps finished and verified cleanly.",
      trace: [
        { tool: "Read", status: "completed" },
        { tool: "Edit", status: "completed" },
        { tool: "Bash", status: "completed" },
      ],
    },
  ];
  assert.equal(isEligibleForSkillReminder(normal[1], normal, { running: true }), false);
  assert.equal(isEligibleForSkillReminder(normal[1], normal, { running: false, cooledDown: true }), false);
  assert.equal(
    isEligibleForSkillReminder(normal[1], normal, { running: false, dismissedSet: new Set(["a2"]) }),
    false,
  );
});

test("isEligibleForSkillReminder reads real timeline kind=tool text, failed/exitCode, and supports multi-turn guided convergence", () => {
  const messages = [
    { id: "u1", role: "user", content: "verify and build" },
    {
      id: "ag-real",
      role: "assistant",
      activityGroup: true,
      activities: [
        {
          id: "act1",
          activityCard: true,
          trace: [
            { kind: "phase1", text: "Planning" },
            { kind: "tool", text: "read_file", status: "completed", failed: false },
            { kind: "tool", text: "edit_file", status: "completed", failed: false },
            { kind: "tool", text: "bash", status: "completed", failed: false, exitCode: 0 },
          ],
        },
      ],
    },
    { id: "a-real", role: "assistant", content: "All checks passed and static bundle rebuilt cleanly." },
  ];
  assert.equal(collectTurnToolEntries(messages[2], messages).length, 3);
  assert.equal(isEligibleForSkillReminder(messages[2], messages, { running: false }), true);

  const failedTurn = [
    { id: "u2", role: "user", content: "run failing build" },
    {
      id: "act2",
      role: "assistant",
      activityCard: true,
      trace: [
        { kind: "tool", text: "read_file", status: "completed", failed: false },
        { kind: "tool", text: "edit_file", status: "completed", failed: false },
        { kind: "tool", text: "bash", status: "completed", failed: false, exitCode: 1 },
      ],
    },
    { id: "a-fail", role: "assistant", content: "Build failed with exit code 1." },
  ];
  assert.equal(isEligibleForSkillReminder(failedTurn[2], failedTurn, { running: false }), false);

  const multiTurnGuided = [
    { id: "u1", role: "user", content: "Write a paper reading guide" },
    { id: "a1", role: "assistant", content: "Draft 1." },
    { id: "u2", role: "user", content: "Don't ask me to read the paper first; walk me through Part A step by step." },
    { id: "a2", role: "assistant", content: "Draft 2." },
    { id: "u3", role: "user", content: "Make it plain language, no compressed bullet notes." },
    {
      id: "a3",
      role: "assistant",
      content: "Rewrote the entire ICME reading guide into plain connected prose walking through Part A, method, experiments, and references in exact order.",
      trace: [{ kind: "tool", text: "Write", status: "completed", failed: false }],
    },
  ];
  assert.equal(isEligibleForSkillReminder(multiTurnGuided[5], multiTurnGuided, { running: false }), true);
});
