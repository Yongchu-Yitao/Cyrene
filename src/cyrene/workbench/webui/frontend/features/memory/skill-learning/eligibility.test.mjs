import assert from "node:assert/strict"
import test from "node:test"

import { collectTurnToolEntries, isEligibleForSkillReminder } from "./eligibility.mjs"

test("isEligibleForSkillReminder returns true for multi-step non-trivial completed assistant turn", () => {
  const messages = [
    { id: "u1", role: "user", content: "build and test" },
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
    { id: "a1", role: "assistant", content: "Done." },
  ];

  assert.equal(collectTurnToolEntries(messages[2], messages).length, 3);
  assert.equal(isEligibleForSkillReminder(messages[2], messages, { running: false }), true);
});

test("isEligibleForSkillReminder suppresses when LoadSkill or SaveSkill ran or turn is running/dismissed", () => {
  const loaded = [
    { id: "u1", role: "user", content: "run skill" },
    {
      id: "a1",
      role: "assistant",
      content: "Done.",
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
    { id: "u1", role: "user", content: "work" },
    {
      id: "a2",
      role: "assistant",
      content: "Done.",
      trace: [
        { tool: "Read", status: "completed" },
        { tool: "Edit", status: "completed" },
        { tool: "Bash", status: "completed" },
      ],
    },
  ];
  assert.equal(isEligibleForSkillReminder(normal[1], normal, { running: true }), false);
  assert.equal(
    isEligibleForSkillReminder(normal[1], normal, { running: false, dismissedSet: new Set(["a2"]) }),
    false,
  );
});

test("isEligibleForSkillReminder ignores trivial tools and failed calls", () => {
  const msg = {
    id: "a3",
    role: "assistant",
    content: "Checked memory.",
    trace: [
      { tool: "RecallMemory", status: "completed" },
      { tool: "SearchSkills", status: "completed" },
      { tool: "Read", status: "completed" },
      { tool: "Bash", status: "failed", error: "boom" },
    ],
  };
  assert.equal(isEligibleForSkillReminder(msg, [msg], { running: false }), false);
});
