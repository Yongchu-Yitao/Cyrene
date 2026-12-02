import test from "node:test";
import assert from "node:assert/strict";
import {harness} from "./hook-harness.test.mjs";

test("reading older history replaces one page and returning to latest resumes live updates", async () => {
  const React = {createElement:(type, props, ...children) => ({type, props, children})};
  const chat = {id:"a", messages:[{id:"new"}], historyBefore:8, messageGeneration:1};
  const models = {getChatPage:async () => ({messages:[{id:"old"}], historyBefore:null, historyAfter:7})};
  const h = harness("./history-window.jsx", {React, workbenchServices:{chat:() => ({Model:models})}});
  h.run(api => api.useHistoryWindow(chat));
  await h.value.control.children.filter(Boolean)[0].props.onClick();
  h.flush();
  assert.deepEqual(h.value.messages.map(m => m.id), ["old"]);
  chat.messages = [{id:"newer"}];
  h.flush();
  assert.deepEqual(h.value.messages.map(m => m.id), ["old"]);
  h.value.control.children.filter(Boolean).at(-1).props.onClick();
  h.flush();
  assert.equal(h.value.messages, chat.messages);
});
