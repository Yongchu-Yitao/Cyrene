import test from 'node:test';
import assert from 'node:assert/strict';
import { harness } from './hook-harness.test.mjs';
import { wbcContextRingColors } from './context-indicator.mjs';

const React = {
  Fragment: 'Fragment',
  createElement(type, props, ...children) {
    return { type, props: { ...props, children } };
  },
};

function find(node, predicate) {
  if (!node) return null;
  if (Array.isArray(node)) {
    for (const item of node) {
      const hit = find(item, predicate);
      if (hit) return hit;
    }
    return null;
  }
  if (typeof node !== 'object') return null;
  if (predicate(node)) return node;
  return find(node.props?.children, predicate);
}

function collect(node, predicate, out = []) {
  if (!node) return out;
  if (Array.isArray(node)) {
    node.forEach((item) => collect(item, predicate, out));
    return out;
  }
  if (typeof node !== 'object') return out;
  if (predicate(node)) out.push(node);
  return collect(node.props?.children, predicate, out);
}

function textOf(node) {
  if (node == null || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(textOf).join('');
  return textOf(node.props?.children);
}

test('WbcAnimatedPanelLayer retains closing snapshot with is-closing class until timer completes', () => {
  let open = true;
  let body = 'panel-content';
  const h = harness('./conversation-panel-ui.jsx', { React });
  h.run((mod) => mod.WbcAnimatedPanelLayer({
    open,
    className: 'wbc-pane-floating-conversation-panel',
    role: 'dialog',
    ariaLabel: 'Conversation panel',
    closeDuration: 170,
    children: open ? React.createElement('span', null, body) : null,
  }));

  assert.equal(h.value.props.className, 'wbc-pane-floating-conversation-panel');
  assert.equal(h.value.props.role, 'dialog');
  assert.equal(textOf(h.value), 'panel-content');

  open = false;
  h.flush();
  assert.equal(h.value.props.className, 'wbc-pane-floating-conversation-panel is-closing');
  assert.equal(h.value.props.role, undefined);
  assert.equal(h.value.props['aria-hidden'], 'true');
  assert.equal(textOf(h.value), 'panel-content');
  assert.equal(h.timers.size, 1);

  const [closeTimer] = Array.from(h.timers.values());
  h.timers.clear();
  closeTimer();
  h.flush();
  assert.equal(h.value, null);
  h.unmount();
});

test('context usage and cache bar colors follow the composer ring color interpolation', () => {
  const h = harness('./conversation-panel-ui.jsx', { React, WBC_ICONS: {}, WBC_SIDE_TAB_ICONS: {} });
  const mod = h.run((m) => m);

  const lowCtx = mod.wbcContextUsageState({ ctxUsed: 20000, ctxLimit: 200000, compactTriggerRatio: 0.6 });
  assert.equal(lowCtx.barColor, wbcContextRingColors({ contextRatio: 0.1, compactTriggerRatio: 0.6, hasContextLimit: true }).context);

  const highCtx = mod.wbcContextUsageState({ ctxUsed: 120000, ctxLimit: 200000, compactTriggerRatio: 0.6 });
  assert.equal(highCtx.barColor, wbcContextRingColors({ contextRatio: 0.6, compactTriggerRatio: 0.6, hasContextLimit: true }).context);

  const noLimit = mod.wbcContextUsageState({ ctxUsed: 5000, ctxLimit: 0 });
  assert.equal(noLimit.barColor, 'var(--wb-muted)');

  assert.equal(mod.wbcCacheBarColor(916, 84), wbcContextRingColors({ cacheRatio: 0.916, hasCacheUsage: true }).cache);
  assert.equal(mod.wbcCacheBarColor(200, 800), wbcContextRingColors({ cacheRatio: 0.2, hasCacheUsage: true }).cache);
  assert.equal(mod.wbcCacheBarColor(0, 0), 'var(--wb-muted)');
  h.unmount();
});

test('WbcOverviewTab places identity first, context occupancy second, cache + tokens third, without status or facts', () => {
  const chat = {
    id: 'chat_c809e41b',
    updatedAt: '2026-12-29T12:00:00Z',
    contextRevision: 1,
    usage: { prompt_tokens: 68400, completion_tokens: 9800, total_tokens: 78200 },
    latestUsage: { prompt_cache_hit_tokens: 9160, prompt_cache_miss_tokens: 840 },
  };
  const runtime = {
    activeModel: 'claude-opus-4-1',
    contextUsage: { used: 78200, size: 200000 },
    usage: { prompt_tokens: 68400, completion_tokens: 9800, total_tokens: 78200 },
  };
  const h = harness('./context-panel.jsx', {
    React,
    WBC_ICONS: { copy: 'copy', check: 'check', chevronRight: '>' },
    WBC_SIDE_TAB_ICONS: {},
    wbcChatAgent: () => ({ installationId: 'builtin', agentId: 'cyrene', displayName: 'Cyrene Agent', builtin: true }),
    wbcAgentDisplayName: () => 'Cyrene Agent',
    wbcIsBuiltinAgent: () => true,
    wbcAgentConnectionLabel: () => '',
    wbcModelAccessLabel: () => '',
    wbcUsageReported: () => true,
    wbcCompactNumber: (n) => String(n),
    wbcCurrentModel: () => 'claude-opus-4-1',
    wbcModelContextLimit: () => 200000,
    wbcFriendlyModelName: (s) => s,
    wbcAttachmentVisualKind: () => 'file',
    wbcFileViewKind: () => 'text',
    WorkbenchChatModel: {},
    workbenchServices: {},
  });
  h.context.fetch = () => new Promise(() => {});

  const tree = h.run((mod) => mod.WbcOverviewTab({ chat, loading: false, detailed: true, runtime }));
  const renderedSections = tree.props.children
    .flat()
    .filter((child) => child && typeof child === 'object')
    .map((child) => {
      if (typeof child.type === 'function') return child.type(child.props);
      return child;
    })
    .filter(Boolean);

  assert.equal(renderedSections.length, 3);
  assert.match(renderedSections[0].props.className, /wbc-overview-session/);
  assert.match(renderedSections[1].props.className, /wbc-context-usage-compact/);
  assert.match(renderedSections[2].props.className, /wbc-overview-usage/);

  // Status badge and message/createdAt facts must not appear.
  assert.equal(find(renderedSections[0], (n) => /wbc-overview-status|wbc-overview-facts/.test(String(n.props?.className || ''))), null);

  // Context bar uses composer ring context color.
  const ctxBarFill = find(renderedSections[1], (n) => n.props?.className === 'wbc-ctx-bar-fill');
  assert.equal(
    ctxBarFill.props.style.background,
    wbcContextRingColors({ contextRatio: 78200 / 200000, compactTriggerRatio: 0.6, hasContextLimit: true }).context,
  );

  // Cache bar uses composer ring cache color and token grid puts value above label.
  const cacheTrack = find(renderedSections[2], (n) => n.props?.className === 'wbc-overview-cache-track');
  const cacheBar = find(cacheTrack, (n) => n.type === 'i');
  assert.equal(
    cacheBar.props.style.background,
    wbcContextRingColors({ cacheRatio: 9160 / 10000, hasCacheUsage: true }).cache,
  );
  const tokenGrid = find(renderedSections[2], (n) => n.props?.className === 'wbc-overview-token-grid');
  const tokenCells = collect(tokenGrid, (n) => n.type === 'div' && n !== tokenGrid);
  assert.equal(tokenCells.length, 3);
  assert.equal(tokenCells[0].props.children[0].type, 'b');
  assert.equal(tokenCells[0].props.children[1].type, 'span');
  h.unmount();
});

test('WbcSideSplitDock dispatches clicked split item and wbcSideMetaSummary computes glanceable metadata', () => {
  const opened = [];
  const h = harness('./conversation-panel-ui.jsx', {
    React,
    WBC_ICONS: { openExternal: '↗', layers: 'L' },
    WBC_SIDE_TAB_ICONS: { workspace: 'W', subagents: 'S', browser: 'B' },
    wbcFriendlyModelName: () => 'Opus 4.1',
  });
  const mod = h.run((m) => m);
  const dock = mod.WbcSideSplitDock({
    items: [
      { id: 'workspace', label: 'Workspace', meta: '' },
      { id: 'subagents', label: 'Subagents', meta: '2' },
    ],
    onOpen: (item) => opened.push(item.id),
  });
  const buttons = collect(dock, (n) => n.type === 'button');
  assert.equal(buttons.length, 2);
  buttons[1].props.onClick();
  assert.deepEqual(opened, ['subagents']);

  const summary = mod.wbcSideMetaSummary({
    runtime: { activeModel: 'claude-opus-4-1', contextUsage: { used: 78200, size: 200000 } },
    liveMetrics: { compactTriggerRatio: 0.6 },
    conversationChanges: { payload: { additions: 142, deletions: 38, fileCount: 3 } },
    pendingPlan: { steps: [{ status: 'completed' }, { status: 'completed' }, { status: 'pending' }] },
    fileItems: [{}, {}, {}],
    artifactItems: [{}],
    viewerItems: [{}, {}],
    conversationTerminals: [{}],
    sideChats: [],
  });
  assert.equal(summary.meta.overview, 'Opus 4.1');
  assert.equal(textOf(summary.meta.context), '39%');
  assert.equal(
    summary.meta.context.props.style.color,
    wbcContextRingColors({ contextRatio: 78200 / 200000, compactTriggerRatio: 0.6, hasContextLimit: true }).context,
  );
  assert.equal(mod.wbcSideContextMeta({ ctxUsed: 5000, ctxLimit: 0 }, null), null);
  assert.equal(mod.wbcSideContextMeta({ ctxUsed: 0, ctxLimit: 200000 }, null), null);
  assert.equal(mod.wbcSideContextMeta(null, null), null);
  assert.equal(summary.meta.plan, '2/3');
  assert.equal(summary.meta.files, '3');
  assert.equal(summary.meta.artifacts, '1');
  assert.equal(summary.meta.terminal, '1');
  assert.equal(textOf(summary.meta.changes), '+142-38');
  h.unmount();
});

test('context hover helpers link list items, layers, and horizontal bar segments bidirectionally', () => {
  const h = harness('./conversation-panel-ui.jsx', { React });
  const mod = h.run((m) => m);
  const segA = { id: 'system_prefix-persona', layerId: 'system_prefix', dotClass: 'sys-sub-1', pct: 40 };
  const segB = { id: 'system_prefix-memory', layerId: 'system_prefix', dotClass: 'sys-sub-2', pct: 20 };
  const segMsg = { id: 'messages-user', layerId: 'messages', dotClass: 'seg-user', pct: 30 };
  const segEph = { id: 'ephemeral', layerId: 'ephemeral', dotClass: 'seg-ephemeral', pct: 10 };

  // Hovering a specific child block highlights only its segment.
  const segHover = { type: 'seg', id: 'system_prefix-persona', layerId: 'system_prefix' };
  assert.equal(mod.wbcContextSegHighlighted(segA, segHover), true);
  assert.equal(mod.wbcContextSegHighlighted(segB, segHover), false);
  assert.equal(mod.wbcContextSegHighlighted(segMsg, segHover), false);
  assert.equal(mod.wbcContextRowHighlighted('seg', 'system_prefix-persona', segHover), true);
  assert.equal(mod.wbcContextRowHighlighted('seg', 'system_prefix-memory', segHover), false);

  // Hovering a layer header highlights all segments belonging to that layer.
  const layerHover = { type: 'layer', id: 'system_prefix', layerId: 'system_prefix' };
  assert.equal(mod.wbcContextSegHighlighted(segA, layerHover), true);
  assert.equal(mod.wbcContextSegHighlighted(segB, layerHover), true);
  assert.equal(mod.wbcContextSegHighlighted(segMsg, layerHover), false);
  assert.equal(mod.wbcContextRowHighlighted('layer', 'system_prefix', layerHover), true);

  // Hovering a non-exploded layer segment highlights its row too.
  const ephHover = { type: 'seg', id: 'ephemeral', layerId: 'ephemeral' };
  assert.equal(mod.wbcContextSegHighlighted(segEph, ephHover), true);
  assert.equal(mod.wbcContextRowHighlighted('row', 'ephemeral', ephHover), true);
  h.unmount();
});

test('WbcCopyableId uses Electron desktop clipboard bridge and falls back cleanly', async () => {
  const nativeWrites = [];
  const h = harness('./conversation-panel-ui.jsx', {
    React,
    WBC_ICONS: { copy: 'copy', check: 'check' },
  });
  h.context.window.cyrene = {
    writeClipboardText: async (value) => {
      nativeWrites.push(value);
      return true;
    },
  };
  h.run((mod) => mod.WbcCopyableId({ value: 'wbchat_83af5792' }));
  assert.equal(textOf(h.value), 'wbchat_83af5792copy');

  h.value.props.onClick({ stopPropagation() {} });
  await new Promise((resolve) => setTimeout(resolve, 0));
  h.flush();
  assert.deepEqual(nativeWrites, ['wbchat_83af5792']);
  assert.match(h.value.props.className, /is-copied/);
  assert.equal(textOf(h.value), 'Copiedcheck');

  // When desktop bridge fails and navigator.clipboard rejects, fall back to execCommand.
  let execCopied = '';
  h.context.window.cyrene = { writeClipboardText: async () => false };
  h.context.navigator = { clipboard: { writeText: async () => { throw new Error('denied'); } } };
  h.context.document.body = {
    appendChild(el) { this.el = el; },
    removeChild() { this.el = null; },
  };
  h.context.document.createElement = () => ({
    value: '',
    style: {},
    setAttribute() {},
    focus() {},
    select() {},
  });
  h.context.document.execCommand = (cmd) => {
    if (cmd === 'copy') execCopied = h.context.document.body.el.value;
    return true;
  };
  const fallbackOk = await h.context.module.exports.wbcWriteClipboardText('wbchat_fallback');
  assert.equal(fallbackOk, true);
  assert.equal(execCopied, 'wbchat_fallback');
  h.unmount();
});
