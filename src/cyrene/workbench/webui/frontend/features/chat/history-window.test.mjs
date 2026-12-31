import test from "node:test";
import assert from "node:assert/strict";
import {harness} from "./hook-harness.test.mjs";

const flushPromises = () => new Promise(resolve => setImmediate(resolve));

function page(start, end, extra = {}) {
  const messages = Array.from({length:end - start}, (_, i) => {
    const ordinal = start + i;
    return {id:String(ordinal), historyOrdinal:ordinal, role:"assistant", content:"Message " + ordinal};
  });
  return {id:"a", messageGeneration:1, historyBefore:start || null, historyEnd:end, messages, ...extra};
}

// Model keyed DOM rows with a real scroll range. React commits the rows before
// the hook's layout effect, so a missing or doubled scroll correction is observable.
function mount(initial, height = 200) {
  const reads = [];
  const stick = {current:true};
  const listeners = new Map();
  const nodes = new Map();
  let chat = initial;
  let top = 0;
  const thread = {
    children:[], clientHeight:height,
    get scrollHeight() { return Math.max(height, this.children.length * 25); },
    get scrollTop() { return top; },
    set scrollTop(value) { top = Math.max(0, Math.min(value, this.scrollHeight - height)); },
    addEventListener(name, listener) { listeners.set(name, listener); },
    removeEventListener(name, listener) { if (listener === listeners.get(name)) listeners.delete(name); },
    getBoundingClientRect:() => ({top:0, bottom:height}),
  };
  const model = {
    getChatPage(id, before, options, limit = 64) {
      return new Promise((resolve, reject) => reads.push({id, before, options, limit, resolve, reject}));
    },
  };
  const api = harness("./history-window.jsx", {
    CHAT_HISTORY_PAGE_SIZE:64, workbenchServices:{chat:() => ({Model:model})},
  });
  const ref = {current:thread};
  api.run(mod => {
    const value = mod.useHistoryWindow(chat, ref, stick);
    for (const node of thread.children) node.parentElement = null;
    thread.children = Array.from(value.messages, row => {
      const key = row.id || String(row.historyOrdinal);
      let node = nodes.get(key);
      if (!node) {
        node = {getBoundingClientRect() {
          const y = thread.children.indexOf(node) * 25 - thread.scrollTop;
          return {top:y, bottom:y + 25};
        }};
        nodes.set(key, node);
      }
      node.parentElement = thread;
      return node;
    });
    thread.scrollTop = top;
    return value;
  });
  api.value.followLatest();
  const fire = (type, event = {}) => listeners.get(type)?.({...event, target:thread});
  return {
    api, stick, reads, thread, fire, listeners,
    ids:() => Array.from(api.value.messages, row => row.id),
    offset:id => nodes.get(String(id)).getBoundingClientRect().top,
    update(next) { chat = next; api.flush(); },
    scroll(y) { thread.scrollTop = y; fire("scroll"); },
    async respond(index, result) { reads[index].resolve(result); await flushPromises(); api.flush(); },
  };
}

test("upward motion requests one page, anchors the current row and keeps the live tail updating", async () => {
  const f = mount(page(86, 150));
  f.fire("wheel", {deltaY:200});
  f.fire("wheel", {deltaY:-200, ctrlKey:true});
  assert.equal(f.reads.length, 0);
  f.scroll(80);
  f.fire("wheel", {deltaY:-10});
  assert.equal(f.reads.length, 1);
  assert.equal(f.reads[0].before, 86);
  f.scroll(43);
  const y = f.offset(88);
  // A saved reply rolls the latest page while the earlier read is in flight.
  f.update(page(87, 151));
  assert.equal(f.offset(88), y);
  await f.respond(0, page(22, 86));
  assert.equal(f.offset(88), y);
  assert.deepEqual(f.ids(), page(22, 151).messages.map(row => row.id));
  const edited = page(88, 152);
  edited.messages[0].content = "Updated";
  f.update(edited);
  assert.equal(f.api.value.messages.find(row => row.id === "88").content, "Updated");
  assert.equal(f.ids().at(-1), "151");
  assert.equal(f.offset(88), y);
  assert.equal(f.stick.current, false);
  assert.equal(f.reads.length, 1);
  f.api.unmount();
});

test("a tail refresh more than a page ahead fills only the missing interval in bounded reads", async () => {
  const f = mount(page(64, 128));
  f.scroll(500); // Reading above the bottom, far from the older-history threshold.
  assert.equal(f.reads.length, 0);
  const y = f.offset(85);
  f.update(page(270, 334));
  assert.equal(f.ids().at(-1), "333");
  for (const [i, [start, end]] of [[206,270], [142,206], [128,142]].entries()) {
    assert.equal(f.reads[i].before, end);
    assert.equal(f.reads[i].limit, end - start);
    await f.respond(i, page(start, end));
  }
  assert.deepEqual(f.ids(), page(64, 334).messages.map(row => row.id));
  assert.equal(f.offset(85), y);
  assert.equal(f.reads.length, 3);
  f.api.unmount();
});

test("following after a send wins over an older request already in flight", async () => {
  const f = mount(page(64, 128));
  f.scroll(35);
  f.api.value.followLatest();
  assert.equal(f.thread.scrollTop, f.thread.scrollHeight - f.thread.clientHeight);
  await f.respond(0, page(0, 64));
  assert.equal(f.thread.scrollTop, f.thread.scrollHeight - f.thread.clientHeight);
  assert.equal(f.stick.current, true);
  f.api.unmount();
});

test("short windows can read with the keyboard or touch, retry after a failure and cross hidden pages", async () => {
  const f = mount(page(192, 193));
  f.fire("keydown", {key:"PageUp"});
  assert.equal(f.reads[0].before, 192);
  f.reads[0].reject(new Error("Offline"));
  await flushPromises();
  f.api.flush();
  assert.deepEqual(f.ids(), ["192"]);
  f.fire("touchstart", {touches:[{clientY:50}]});
  f.fire("touchmove", {touches:[{clientY:65}]});
  assert.equal(f.reads[1].before, 192);
  await f.respond(1, page(128, 192, {messages:[]}));
  assert.equal(f.reads[2].before, 128);
  await f.respond(2, page(64, 128));
  assert.deepEqual(f.ids(), [...page(64, 128).messages.map(row => row.id), "192"]);
  assert.equal(f.api.value.control, undefined);
  f.api.unmount();
});

test("a borrowed user stays above a long tool turn until its actual row is loaded", async () => {
  const borrowed = {id:"4", role:"user", content:"Request", historyOrdinal:4};
  const tail = page(130, 194);
  const f = mount({...tail, historyAnchorId:borrowed.id, messages:[borrowed, ...tail.messages]});
  f.scroll(5);
  await f.respond(0, page(66, 130));
  assert.equal(f.ids()[0], "4");
  f.update(page(131, 195));
  assert.equal(f.ids()[0], "4");
  f.scroll(0);
  await f.respond(1, page(2, 66));
  assert.deepEqual(f.ids(), page(2, 195).messages.map(row => row.id));
  f.api.unmount();
});

test("changing conversations or clearing history cancels late reads and discards the old cursor", async () => {
  for (const next of [page(0, 2, {id:"b"}), page(0, 1, {messageGeneration:2})]) {
    const f = mount(page(64, 128));
    f.scroll(25);
    f.update(next);
    assert.equal(f.reads[0].options.signal.aborted, true);
    await f.respond(0, page(0, 64));
    assert.deepEqual(f.ids(), next.messages.map(row => row.id));
    f.api.unmount();
    assert.equal(f.listeners.size, 0);
  }
});

test("disclosure animations suppress synthetic scroll clamping from re-sticking or fetching older pages", () => {
  const f = mount(page(64, 128));
  f.stick.current = false;
  f.thread.wbcDisclosureActive = true;
  // Scroll clamp downward near the top must not trigger older-history reads.
  f.scroll(10);
  assert.equal(f.reads.length, 0);
  // Programmatic anchor compensation back to the bottom must not re-lock stick.
  f.scroll(f.thread.scrollHeight - f.thread.clientHeight);
  assert.equal(f.stick.current, false);
  f.thread.wbcDisclosureActive = false;
  f.api.unmount();
});

test("loadUntil fetches bounded backward chunks until target ordinal and commits contiguously", async () => {
  const f = mount(page(300, 364));
  assert.equal(f.api.value.hasEarlier, true);
  assert.equal(f.api.value.before, 300);

  // Target already inside the loaded tail resolves immediately without fetching.
  assert.equal(await f.api.value.loadUntil(320), true);
  assert.equal(f.reads.length, 0);

  // Jumping to ordinal 0 fetches in <=200 chunks and commits once complete.
  const jump = f.api.value.loadUntil(0);
  assert.equal(f.stick.current, false);
  assert.equal(f.reads.length, 1);
  assert.equal(f.reads[0].before, 300);
  assert.equal(f.reads[0].limit, 200);
  await f.respond(0, page(100, 300));
  assert.equal(f.reads.length, 2);
  assert.equal(f.reads[1].before, 100);
  assert.equal(f.reads[1].limit, 116);
  await f.respond(1, page(0, 100));
  assert.equal(await jump, true);
  assert.equal(f.api.value.hasEarlier, false);
  assert.equal(f.api.value.before, 0);
  assert.deepEqual(f.ids(), page(0, 364).messages.map(row => row.id));
  f.api.unmount();
});

test("a newer loadUntil supersedes an in-flight older jump cleanly", async () => {
  const f = mount(page(200, 264));
  const first = f.api.value.loadUntil(0);
  assert.equal(f.reads.length, 1);
  const second = f.api.value.loadUntil(160);
  assert.equal(f.reads[0].options.signal.aborted, true);
  assert.equal(f.reads.length, 2);
  assert.equal(f.reads[1].before, 200);
  assert.equal(f.reads[1].limit, 64);
  await f.respond(0, page(0, 200));
  assert.equal(await first, false);
  await f.respond(1, page(136, 200));
  assert.equal(await second, true);
  assert.equal(f.api.value.before, 136);
  assert.deepEqual(f.ids(), page(136, 264).messages.map(row => row.id));
  f.api.unmount();
});
