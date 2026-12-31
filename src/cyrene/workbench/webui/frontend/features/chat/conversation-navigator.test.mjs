import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';

for (const flag of ['wbcResizeActive', 'wbcDisclosureActive']) test('navigator defers history measurements during ' + flag, () => {
  const source = readFileSync(new URL('./conversation-navigator.jsx', import.meta.url), 'utf8');
  const code = source.slice(source.indexOf('function wbcConversationResizeActive'), source.indexOf('function WbcConversationNavigator({'));
  let pending, reads = 0;
  const thread = new EventTarget();
  Object.assign(thread, {[flag]:true, clientHeight:500, scrollTop:0});
  const context = {document:{body:{classList:{contains:()=>false}}}, window:new EventTarget(),
    requestAnimationFrame(fn) { pending=fn; return 1; }, cancelAnimationFrame(){}};
  vm.createContext(context);
  const Observer = vm.runInContext(code+'\nWbcConversationNavigatorObserver', context);
  const observer = new Observer(thread, fn => fn({markers:[]}));
  observer.itemsDirty = false;
  observer.items = [{get offsetTop(){reads++; return 0},get offsetHeight(){reads++;return 100}}];
  observer.start();
  observer.invalidateAll(); observer.measure();
  assert.equal(reads, 0);
  assert.equal(pending, undefined);
  thread[flag] = false;
  thread.dispatchEvent(new Event('workbench:transcript-resize-end'));
  assert.equal(typeof pending, 'function');
  pending();
  assert.equal(reads, 2);
  observer.stop();
});

function loadMergeHelpers() {
  const source = readFileSync(new URL('./conversation-navigator.jsx', import.meta.url), 'utf8');
  const start = source.indexOf('function wbcNavigationMarkerKey(');
  const end = source.indexOf('function wbcScrollThreadToNavNode(');
  const code = source.slice(start, end);
  const context = { Map, Set, Array, Number, String, Math, Infinity };
  vm.createContext(context);
  return vm.runInContext(code + '\n({ wbcMergeNavigationMarkers, wbcFindNavDomNode, wbcFindNearestNavDomNode })', context);
}

test('wbcMergeNavigationMarkers combines unloaded earlier messages with loaded DOM markers and maps active index', () => {
  const { wbcMergeNavigationMarkers } = loadMergeHelpers();
  const format = item => ({ role: 'user', label: 'You: ' + item.content, text: item.content });
  const remoteItems = [
    { id: 'u0', ordinal: 0, content: 'First' },
    { id: 'u1', ordinal: 2, content: 'Second' },
    { id: 'u2', ordinal: 4, content: 'Third' },
    { id: 'u3', ordinal: 100, content: 'Fourth' },
    { id: 'u4', ordinal: 102, content: 'Fifth' },
  ];
  const domMarkers = [
    { index: 0, id: 'u3', ordinal: 100, clientRequestId: '', role: 'user', label: 'You: Fourth', text: 'Fourth' },
    { index: 1, id: 'u4', ordinal: 102, clientRequestId: '', role: 'user', label: 'You: Fifth', text: 'Fifth' },
    { index: 2, id: 'opt1', ordinal: null, clientRequestId: 'req_opt', role: 'user', label: 'You: Live', text: 'Live' },
  ];
  const merged = wbcMergeNavigationMarkers(remoteItems, domMarkers, {
    hasEarlierHistory: true,
    oldestLoadedOrdinal: 100,
    domActive: 1,
  }, format);
  assert.deepEqual(Array.from(merged.markers, m => [m.id, m.index, m.domIndex, m.loaded]), [
    ['u0', 0, -1, false],
    ['u1', 1, -1, false],
    ['u2', 2, -1, false],
    ['u3', 3, 0, true],
    ['u4', 4, 1, true],
    ['opt1', 5, 2, true],
  ]);
  assert.equal(merged.active, 4);
});

test('wbcMergeNavigationMarkers deduplicates a borrowed anchor user message from earlier history', () => {
  const { wbcMergeNavigationMarkers } = loadMergeHelpers();
  const format = item => ({ role: 'user', label: 'You: ' + item.content, text: item.content });
  const remoteItems = [
    { id: 'u0', ordinal: 0, content: 'Early' },
    { id: 'u1', ordinal: 4, content: 'Tool turn request' },
  ];
  const domMarkers = [
    { index: 0, id: 'u1', ordinal: 4, clientRequestId: '', role: 'user', label: 'You: Tool turn request', text: 'Tool turn request' },
  ];
  const merged = wbcMergeNavigationMarkers(remoteItems, domMarkers, {
    hasEarlierHistory: true,
    oldestLoadedOrdinal: 130,
    domActive: 0,
  }, format);
  assert.deepEqual(Array.from(merged.markers, m => [m.id, m.domIndex, m.loaded]), [
    ['u0', -1, false],
    ['u1', 0, true],
  ]);
  assert.equal(merged.active, 1);
});

test('wbcFindNavDomNode resolves loaded targets by id or ordinal after history expansion', () => {
  const { wbcFindNavDomNode, wbcFindNearestNavDomNode } = loadMergeHelpers();
  const nodes = [
    { dataset: { wbcNavId: 'u0', wbcNavOrdinal: '0' }, offsetTop: 10 },
    { dataset: { wbcNavId: 'u1', wbcNavOrdinal: '4' }, offsetTop: 120 },
    { dataset: { wbcNavId: 'u2', wbcNavOrdinal: '10' }, offsetTop: 260 },
  ];
  const thread = { querySelectorAll: () => nodes };
  assert.equal(wbcFindNavDomNode(thread, { id: 'u0', ordinal: 0, domIndex: -1 }), nodes[0]);
  assert.equal(wbcFindNavDomNode(thread, { id: '', ordinal: 4, domIndex: -1 }), nodes[1]);
  assert.equal(wbcFindNearestNavDomNode(thread, 8), nodes[2]);
});
