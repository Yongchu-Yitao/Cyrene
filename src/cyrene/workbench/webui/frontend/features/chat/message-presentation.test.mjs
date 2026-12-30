import test from "node:test";
import assert from "node:assert/strict";
import { presentConversationMessages } from "./message-presentation.mjs";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { transformSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const header = "[Task input]\nThis message and its files are execution inputs, not a direct human upload or additional human authorization.\n\n";

test("hide internal notifications, preserving the assistant's result", () => {
  const notification = { agentMessageKind: "task_notification", role: "user", agentOriginated: true, content: '[Task status update]\n{"status":"completed"}' };
  const boostEvent = { agentMessageKind: "boost_group_event", role: "user", agentOriginated: true, content: "[Boost task group boost_123 ready for review]\nAll delegated tasks have finished:" };
  const reply = { role: "assistant", content: "Task completed" };
  assert.deepEqual(presentConversationMessages([notification, boostEvent, reply]), [reply]);
  assert.ok(notification.content.startsWith("[Task status update]"));
});

test("show task body and attachments without changing stored content or provenance", () => {
  const message = { id: "task", role: "user", agentOriginated: true,
    originSessionId: "assistant_example", attachments: [{ id: "file" }],
    content: header + "Research diffusion.\n\nKeep this formatting." };
  const [display] = presentConversationMessages([message]);
  assert.equal(display.content, "Research diffusion.\n\nKeep this formatting.");
  assert.equal(display.agentOriginated, true);
  assert.equal(display.assistantTaskMessage, true);
  assert.equal(display.originSessionId, message.originSessionId);
  assert.equal(display.attachments, message.attachments);
  assert.equal(message.content, header + display.content);
});

test("ordinary human messages and other Agent inputs remain unchanged", () => {
  const messages = [
    { role: "user", content: "[Task status update]\nquoted example" },
    { role: "user", content: header + "quoted example" },
    { role: "user", agentOriginated: true, content: "Other Agent input" },
    { role: "user", agentOriginated: true, content: "[Task status update]\nquoted example" },
    { role: "user", agentMessageKind: "task_notification", content: "human input" },
  ];
  assert.deepEqual(presentConversationMessages(messages), messages);
});

test("the assistant's actual Transcript component filters saved and live inputs", () => {
  const source = readFileSync(new URL("./messages.jsx", import.meta.url), "utf8");
  const code = transformSync(source + `
    wbcGroupConsecutiveActivityMessages = messages => messages;
    WbcUserMessage = ({msg}) => React.createElement('p', null, msg.content);
    WbcAssistantMessageBoundary = ({msg}) => React.createElement('p', null, msg.content);
  `, { loader: "jsx", format: "cjs" }).code;
  const deps = {
    presentConversationMessages,
    createDisclosureSubscriptions: () => new Map(),
    wbcProjectTranscript: (messages, runtime) => messages.concat(runtime?.timeline.messages || []),
    WbcThreadItem: ({children}) => React.createElement('section', null, children),
  };
  const context = { module: { exports: {} }, require: () => deps, React };
  vm.runInNewContext(code, context);
  const notification = { agentMessageKind: "task_notification", id: "notice", role: "user", agentOriginated: true, content: "[Task status update]\ninternal status" };
  const task = { id: "task", role: "user", agentOriginated: true, content: header + "Actual task" };
  for (const live of [false, true]) {
    const html = renderToStaticMarkup(React.createElement(context.module.exports.WbcTranscript, {
      messages: live ? [] : [notification, task],
      runtime: live ? { timeline: { messages: [notification, task] } } : null,
    }));
    assert.match(html, /Actual task/);
    assert.doesNotMatch(html, /Task status update|internal status|Task input|assistant_example|human authorization/);
  }
});

 test("notification visibility never depends on its wording", () => {
  for (const content of ["", "任务完成", "arbitrary updated format", "[Task input]\nexample"]) {
    assert.deepEqual(presentConversationMessages([
      {role: "user", agentOriginated: true, agentMessageKind: "task_notification", content}
    ]), []);
  }
});

test("place each completed plugin view after its owner, including live and replayed tool calls", () => {
  const presentation = { kind: "plugin_view", packId: "reports", viewId: "report", instanceId: "tool_" + "a".repeat(32) };
  const tool = { status: "completed", presentation };
  const live = { id: "activity", runtimeActivity: { progress: [tool] } };
  const history = { id: "stored", trace: [tool] };
  const reply = { id: "reply", role: "assistant", content: "Report ready" };
  const inline = presentConversationMessages([history, reply])[1];
  assert.equal(inline.pluginView, presentation);
  assert.deepEqual(presentConversationMessages([live, history, reply]), [live, inline, history, reply]);
  const failed = { trace: [{ ...tool, failed: true }, { ...tool, status: "running" }] };
  assert.deepEqual(presentConversationMessages([failed]), [failed]);
});

test("hide resolved permission prompts and answers while keeping clarification Q&A visible", () => {
  const userTurn = { id: "u1", role: "user", content: "Clean scratch folder" };
  const permPrompt = {
    id: "msg_question_permission_abc",
    role: "assistant",
    content: "⚠️ Agent 尝试执行 文件删除操作",
    questionPrompt: true,
    questionId: "permission_abc",
    questionKind: "delete_confirmation",
  };
  const permAnswer = {
    id: "u_ans_perm",
    role: "user",
    content: "本次会话内总是允许",
    answerToQuestionId: "permission_abc",
  };
  const orphanedPermAnswer = {
    id: "u_ans_orphan",
    role: "user",
    content: "拒绝",
    answerToQuestionId: "permission_older",
  };
  const clarPrompt = {
    id: "msg_question_clar_1",
    role: "assistant",
    content: "Which format?",
    questionPrompt: true,
    questionId: "clar_1",
    questionKind: "clarification",
  };
  const clarAnswer = {
    id: "u_ans_clar",
    role: "user",
    content: "Markdown",
    answerToQuestionId: "clar_1",
  };
  const reply = { id: "a1", role: "assistant", content: "Done" };

  // While active, a legacy permission prompt remains in place for WbcQuestionPrompt.
  assert.deepEqual(
    presentConversationMessages([userTurn, permPrompt], "chat", null, "permission_abc"),
    [userTurn, permPrompt],
  );
  // Once resolved (pending cleared), both prompt and answer vanish immediately with zero flash.
  assert.deepEqual(
    presentConversationMessages(
      [userTurn, permPrompt, permAnswer, orphanedPermAnswer, clarPrompt, clarAnswer, reply],
      "chat",
      null,
      "",
    ),
    [userTurn, clarPrompt, clarAnswer, reply],
  );
});
