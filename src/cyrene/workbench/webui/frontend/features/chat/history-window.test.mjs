import test from "node:test";
import assert from "node:assert/strict";
import {harness} from "./hook-harness.test.mjs";

test("reading older history retains the adjacent page and returning to latest resumes live updates", async () => {
  const React = {createElement:(type, props, ...children) => ({type, props, children})};
  let chat = {id:"a", messages:[{id:"new"}], historyBefore:8, messageGeneration:1};
  const models = {getChatPage:async () => ({messages:[{id:"old"}], historyBefore:null, historyAfter:7, messageGeneration:1})};
  const h = harness("./history-window.jsx", {React, workbenchServices:{chat:() => ({Model:models})}});
  h.run(api => api.useHistoryWindow(chat));
  await h.value.control.children.filter(Boolean)[0].props.onClick();
  h.flush();
  assert.deepEqual(Array.from(h.value.messages, m => m.id), ["old","new"]);
  chat = {...chat, messages:[{id:"newer"}]};
  h.flush();
  assert.deepEqual(Array.from(h.value.messages, m => m.id), ["old","new"]);
  h.value.control.children.filter(Boolean).at(-1).props.onClick();
  h.flush();
  assert.equal(h.value.messages, chat.messages);
});

test("scrolling at the top loads older rows once and bounds the mounted pages", async () => {
  const React = {createElement:(type, props, ...children) => ({type, props, children})};
  const listeners = {};
  const thread = {scrollTop:0, scrollHeight:1000, clientHeight:100,
    addEventListener:(name, fn) => listeners[name] = fn, removeEventListener() {},
    getBoundingClientRect:() => ({top:0}), querySelectorAll:() => []};
  let reads = 0;
  const page = i => ({id:"a", messages:[{id:String(i)}], historyBefore:i || null, historyAfter:i+1});
  const models = {async getChatPage(id, before) { reads++; return page(before - 1); }};
  const h = harness("./history-window.jsx", {React, workbenchServices:{chat:() => ({Model:models})}});
  const chat = page(5), ref = {current:thread};
  h.run(api => api.useHistoryWindow(chat, ref));
  for (let i = 0; i < 4; i++) {
    listeners.wheel({deltaY:-10});
    listeners.wheel({deltaY:-10});
    await new Promise(resolve => setImmediate(resolve));
    h.flush();
  }
  assert.equal(reads, 4);
  assert.deepEqual(Array.from(h.value.messages, m => m.id), ["1","2","3"]);
  h.unmount();
});
