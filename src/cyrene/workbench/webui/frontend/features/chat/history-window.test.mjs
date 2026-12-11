import test from "node:test";
import assert from "node:assert/strict";
import {harness} from "./hook-harness.test.mjs";

function findNodes(node, predicate, out = []) {
  if (!node || typeof node !== "object") return out;
  if (predicate(node)) out.push(node);
  for (const child of node.children || []) findNodes(child, predicate, out);
  return out;
}

test("reading older history retains the adjacent page and returning to latest resumes live updates", async () => {
  const React = {createElement:(type, props, ...children) => ({type, props, children})};
  let chat = {id:"a", messages:[{id:"new"}], historyBefore:8, messageGeneration:1};
  const models = {getChatPage:async () => ({messages:[{id:"old"}], historyBefore:null, historyAfter:7, messageGeneration:1})};
  const h = harness("./history-window.jsx", {React, workbenchServices:{chat:() => ({Model:models})}});
  const thread = {scrollTop:400, clientHeight:500, addEventListener(name, fn) {this[name] = fn;},
    removeEventListener() {}, getBoundingClientRect:() => ({top:0}), querySelectorAll:() => []};
  const ref = {current:thread};
  h.run(api => api.useHistoryWindow(chat, ref));
  assert.equal(findNodes(h.value.control, node => node.type === "button").length, 1);
  thread.wheel({deltaY:-10});
  await new Promise(resolve => setImmediate(resolve));
  h.flush();
  assert.equal(h.value.control, null);
  assert.deepEqual(Array.from(h.value.messages, m => m.id), ["old","new"]);
  chat = {...chat, messages:[{id:"newer"}]};
  h.flush();
  assert.deepEqual(Array.from(h.value.messages, m => m.id), ["old","new"]);
  h.value.latest();
  h.flush();
  assert.equal(h.value.messages, chat.messages);
  h.unmount();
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
  assert.equal(reads, 5); // Four visible loads plus one prefetched page.
  assert.deepEqual(Array.from(h.value.messages, m => m.id), ["1","2","3"]);
  h.unmount();
});

test("short history fitting in one screen exposes a focusable earlier-messages button for keyboard and touch users", async () => {
  const React = {createElement:(type, props, ...children) => ({type, props, children})};
  let resolvePage;
  let reads = 0;
  const pagesByBefore = {
    2: () => new Promise(resolve => { resolvePage = resolve; }),
    1: () => Promise.resolve({messages:[{id:"oldest"}], historyBefore:null, historyAfter:2, messageGeneration:1}),
  };
  const models = {getChatPage(id, before) { reads++; return pagesByBefore[before](); }};
  const chat = {id:"short", messages:[{id:"latest"}], historyBefore:2, messageGeneration:1};
  // Content fits within a single viewport (scrollHeight <= clientHeight), so scroll events never fire.
  const thread = {scrollTop:0, scrollHeight:180, clientHeight:600,
    addEventListener() {}, removeEventListener() {},
    getBoundingClientRect:() => ({top:0}), querySelectorAll:() => []};
  const ref = {current:thread};
  const h = harness("./history-window.jsx", {React, workbenchServices:{chat:() => ({Model:models})}});
  h.run(api => api.useHistoryWindow(chat, ref));

  assert.equal(h.value.control?.type, "nav");
  const initialButtons = findNodes(h.value.control, node => node.type === "button");
  assert.equal(initialButtons.length, 1);
  assert.equal(initialButtons[0].props.type, "button");
  assert.equal(initialButtons[0].props.disabled, false);
  assert.deepEqual(initialButtons[0].children, ["Load earlier messages"]);

  // Activating the button (keyboard Enter/Space or touch tap) loads the prefetched page without duplicate fetches.
  const loadPromise = initialButtons[0].props.onClick();
  h.flush();
  assert.equal(findNodes(h.value.control, node => node.type === "button")[0].props.disabled, true);
  assert.equal(reads, 1);

  resolvePage({messages:[{id:"middle"}], historyBefore:1, historyAfter:3, messageGeneration:1});
  await loadPromise;
  h.flush();
  assert.deepEqual(Array.from(h.value.messages, m => m.id), ["middle", "latest"]);
  assert.equal(reads, 2); // Includes eager prefetch of the next older page.

  const nextButtons = findNodes(h.value.control, node => node.type === "button");
  assert.equal(nextButtons.length, 1);
  assert.equal(nextButtons[0].props.disabled, false);

  await nextButtons[0].props.onClick();
  h.flush();
  assert.deepEqual(Array.from(h.value.messages, m => m.id), ["oldest", "middle", "latest"]);
  assert.equal(h.value.control, null);
  assert.equal(reads, 2);
  h.unmount();
});

test("failed earlier-messages load keeps the retry button alongside the error status and omits control when no history exists", async () => {
  const React = {createElement:(type, props, ...children) => ({type, props, children})};
  let attempts = 0;
  const models = {
    async getChatPage() {
      attempts++;
      if (attempts === 1) throw new Error("Network offline");
      return {messages:[{id:"old"}], historyBefore:null, historyAfter:2, messageGeneration:1};
    },
  };
  let chat = {id:"err", messages:[{id:"new"}], historyBefore:1, messageGeneration:1};
  const h = harness("./history-window.jsx", {React, workbenchServices:{chat:() => ({Model:models})}});
  h.run(api => api.useHistoryWindow(chat));

  // Initial prefetch fails; clicking the button surfaces the error and allows retrying.
  await findNodes(h.value.control, node => node.type === "button")[0].props.onClick();
  h.flush();
  const statusNodes = findNodes(h.value.control, node => node.props?.role === "status");
  assert.equal(statusNodes.length, 1);
  assert.deepEqual(statusNodes[0].children, ["Network offline"]);
  const retryButton = findNodes(h.value.control, node => node.type === "button")[0];
  assert.equal(retryButton.props.disabled, false);

  await retryButton.props.onClick();
  h.flush();
  assert.deepEqual(Array.from(h.value.messages, m => m.id), ["old", "new"]);
  assert.equal(h.value.control, null);

  chat = {id:"single", messages:[{id:"only"}], historyBefore:null, messageGeneration:1};
  h.flush();
  assert.equal(h.value.control, null);
  h.unmount();
});

test("a wheel step coalesced with a page prepend keeps reading history", async () => {
  const React = {createElement:(type, props, ...children) => ({type, props, children})};
  const thread = {scrollTop:940, scrollHeight:1611, clientHeight:670,
    addEventListener(name, fn) {this[name] = fn;}, removeEventListener() {},
    getBoundingClientRect:() => ({top:0}), querySelectorAll:() => [anchor]};
  const anchor = {isConnected:true, getBoundingClientRect:() => ({
    top:thread.scrollHeight - 1611 - thread.scrollTop, bottom:100
  })};
  const model = {getChatPage:async () => ({messages:[{id:"old"}], historyAfter:7})};
  const h = harness("./history-window.jsx", {React, workbenchServices:{chat:() => ({Model:model})}});
  const chat = {id:"a", messages:[{id:"new"}], historyBefore:8}, ref = {current:thread};
  h.run(api => api.useHistoryWindow(chat, ref));
  thread.wheel({deltaY:-1});
  await new Promise(resolve => setImmediate(resolve));
  thread.scrollHeight += 422;
  h.flush();
  assert.equal(thread.scrollTop, 1362);
  thread.scrollTop -= 1;
  thread.scroll();
  h.flush();
  assert.equal(h.value.browsing, true);
  thread.scrollTop = 1363;
  thread.scroll();
  h.flush();
  assert.equal(h.value.browsing, false);
  h.unmount();
});
