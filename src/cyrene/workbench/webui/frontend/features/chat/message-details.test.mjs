import { createDisclosureSubscriptions } from './disclosure-subscriptions.mjs';
import { wbcDisplayReasoningText } from './trace-timeline.mjs';
import { buildActivityGroupRunningSummary, buildTraceCollapsedSummary } from './trace-presentation.mjs';
import { buildTraceDetailModel } from './trace-detail.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import {transformSync} from 'esbuild';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';

function loadTraceCards(deps) {
  const source = readFileSync(new URL('./trace-cards.jsx', import.meta.url), 'utf8');
  const { code } = transformSync(source, { loader: 'jsx', format: 'cjs' });
  const context = {
    module: { exports: {} },
    require: id => {
      if (id === './trace-detail.mjs') return { buildTraceDetailModel };
      return deps;
    },
    React,
  };
  vm.runInNewContext(code, context);
  return context.module.exports;
}

function mount(name, initialExpanded = false) {
  const source = readFileSync(new URL('./messages.jsx', import.meta.url), 'utf8');
  let expanded = initialExpanded, ref, count = 0;
  const baseDeps = {
    createDisclosureSubscriptions,
    wbcDisplayReasoningText,
    buildActivityGroupRunningSummary,
    buildTraceCollapsedSummary,
    wbcTraceTimelineItems(entries, reasoning) {
      count++;
      const items = [];
      if (reasoning) items.push({ kind: 'reasoning', text: reasoning });
      entries.forEach((entry, index) => items.push(entry.kind === 'tool' || entry.tool || entry.kind === 'permission' ? { kind: 'trace', entry, index } : { kind: 'reasoning', text: entry.text }));
      return items;
    },
    useWorkbenchI18n(){},
    usePluginToolResults: () => [],
    useWbcMessageActions: () => ({}),
    useWbcRef(initial){return ref ||= {current:initial}},
    useWbcState(initial){return [typeof initial === 'function' ? initial() : initial, () => {}]},
    useWbcEffect(){},
    useWbcLayoutEffect(){},
    openFileContextMenu(){},
    WBC_ICONS:{ chevronRight: '›', x: '×', fileText: 'F', code: 'C', pdf: 'P', layers: 'L', checklist: 'T' },
    wbcT:(_key, fallback, params) => String(fallback || '').replace(/\{(\w+)\}/g, (_m, k) => (params && params[k] != null ? String(params[k]) : '')),
    workbenchServices:{ i18n: () => ({ getLang: () => 'en' }) },
    wbcToolPresentationKind: () => 'generic',
    wbcToolPresentationText: () => '',
    wbcToolPreviewText: preview => preview,
  };
  const traceCards = loadTraceCards(baseDeps);
  const deps = { ...baseDeps, ...traceCards };
  const injected = `
    wbcUseDisclosure = () => [readExpanded(), () => {}];
    wbcActivityMessageView = () => { countDetails(); return {visible:true,activity:{}}; };
    export { WbcTraceCard };
  `;
  const { code } = transformSync(source + injected, { loader: 'jsx', format: 'cjs' });
  const context = {
    module: { exports: {} },
    require: id => (id === './trace-cards.jsx' ? traceCards : deps),
    React,
    readExpanded: () => expanded,
    countDetails: () => count++,
  };
  vm.runInNewContext(code, context);
  const component = context.module.exports[name];
  return {
    render(extra = {}) {
      return component({
        ...(name === 'WbcTraceCard' ? { trace: [{ kind: 'tool', text: 'tool', preview: 'ok' }], disclosureId: 'test' } : { group: { id: 'test', activities: [{ id: 'a' }, { id: 'b' }] } }),
        ...extra,
      });
    },
    setExpanded(value) { expanded = value; },
    get count() { return count; },
  };
}

for (const name of ['WbcTraceCard', 'WbcActivityGroup']) {
  test(`${name} defers unopened details and retains them for closing animation`, () => {
    const card = mount(name);
    card.render(); card.render(); assert.equal(card.count, 0);
    card.setExpanded(true); card.render(); assert.ok(card.count > 0);
    const opened = card.count; card.setExpanded(false); card.render(); assert.ok(card.count > opened);
  });
  test(`${name} immediately renders a saved expanded disclosure`, () => {
    const card = mount(name, true);
    card.render(); assert.ok(card.count > 0);
  });
}

test('live summary remains active while closed and first disclosure uses the latest entries', () => {
  const card = mount('WbcTraceCard');
  const busy = card.render({ live: true, running: true, trace: [{ kind: 'tool', text: 'first', status: 'running' }] });
  assert.equal(busy.props['aria-busy'], 'true');
  assert.equal(card.count, 0);
  card.setExpanded(true);
  const open = card.render({ live: true, running: true, trace: [{ kind: 'tool', text: 'latest', status: 'running', preview: 'running detail' }] });
  assert.match(renderToStaticMarkup(open), /latest/);
  card.setExpanded(false);
  const completed = card.render({ live: true, running: false, trace: [{ kind: 'tool', text: 'completed', status: 'completed', preview: 'done' }] });
  assert.equal(completed.props['aria-busy'], undefined);
  assert.match(renderToStaticMarkup(completed), /completed/);
});

test('Bash renders compact command box with exit code while Read renders file and image mini-cards', () => {
  const card = mount('WbcTraceCard', true);
  const trace = [
    {
      kind: 'tool', toolCallId: 'bash', tool: 'Bash', text: 'Bash', status: 'completed', failed: false, exitCode: 1,
      command: 'python3 scripts/check.py', preview: "{'exit_code': 1, 'stderr': 'AssertionError: mismatch'}",
    },
    {
      kind: 'tool', toolCallId: 'read-img', tool: 'Read', text: 'Read', status: 'completed',
      input: { path: '/Users/syw/workspace/.cyrene/scratch/imu/sec_y42.5.png' },
      preview: "kind: image, path: /Users/syw/workspace/.cyrene/scratch/imu/sec_y42.5.png, image_meta: {'format': 'PNG', 'width': 1000, 'height': 1000}, _cyrene_image_observation: {'path': '/Users/syw/data/attachment_cache/snapshots/de35ec45e44988195b6fc484.png'}",
    },
    {
      kind: 'tool', toolCallId: 'read-file', tool: 'Read', text: 'Read', status: 'completed',
      input: { path: '/Users/syw/workspace/features/chat/messages.jsx', start_line: 10, end_line: 40 },
      presentation: { locations: [{ kind: 'file', projectId: 'proj_1', path: 'features/chat/messages.jsx' }] },
      preview: 'export function WbcTraceCard() {}',
    },
  ];
  const html = renderToStaticMarkup(card.render({ trace, onOpenFile: () => {} }));

  assert.match(html, /wbc-trace-box wbc-trace-cmd is-failed/);
  assert.match(html, /\$ python3 scripts\/check\.py/);
  assert.match(html, /exit 1/);
  assert.match(html, /AssertionError: mismatch/);
  assert.match(html, /wbc-trace-mini-card is-image/);
  assert.match(html, /\/api\/workbench\/tool-snapshots\/de35ec45e44988195b6fc484\.png/);
  assert.match(html, /sec_y42\.5\.png/);
  assert.match(html, /PNG · 1000 × 1000/);
  assert.doesNotMatch(html, /_cyrene_image_observation/);
  assert.match(html, /wbc-trace-mini-card/);
  assert.match(html, /messages\.jsx/);
  assert.match(html, /L10–40/);
});

test('Thinking block defaults to 2-line clamp wrapper without vertical guide line', () => {
  const card = mount('WbcTraceCard', true);
  const html = renderToStaticMarkup(card.render({ trace: [], reasoning: 'Line 1\nLine 2\nLine 3\nLine 4', label: 'Thinking process' }));
  assert.match(html, /wbc-thinking-block" data-full="false"/);
  assert.match(html, /Line 1/);
});

test('Empty permission review renders as quiet static row without chevron', () => {
  const card = mount('WbcTraceCard', false);
  const html = renderToStaticMarkup(card.render({ trace: [{ kind: 'permission', text: 'Permission review', status: 'completed', preview: '' }] }));
  assert.match(html, /Permission approved/);
  assert.match(html, /is-quiet is-static/);
  assert.doesNotMatch(html, /wbc-trace-summary-chevron/);
});

test('Running Bash and image Read render running states without fake exit 0 or unavailable snapshot', () => {
  const card = mount('WbcTraceCard', true);
  const html = renderToStaticMarkup(card.render({
    live: true,
    running: true,
    trace: [
      { kind: 'tool', toolCallId: 'b1', tool: 'Bash', status: 'running', input: { command: 'uv run pytest' } },
      { kind: 'tool', toolCallId: 'r1', tool: 'Read', status: 'running', input: { path: '/ws/shot.png' } },
    ],
  }));
  assert.match(html, /wbc-trace-cmd-exit is-running">running</);
  assert.doesNotMatch(html, /exit 0/);
  assert.match(html, /Reading…/);
  assert.doesNotMatch(html, /Snapshot unavailable/);
});
