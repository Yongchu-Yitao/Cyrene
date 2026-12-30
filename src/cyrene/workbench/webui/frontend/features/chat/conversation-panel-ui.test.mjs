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

test('context bar keeps every multi-item layer unified at rest and explodes only the hovered layer with localized tool labels', () => {
  const dict = {
    'workbenchChat.ctxBlocks.layer.tools': '工具调用',
    'workbenchChat.ctxBlocks.layer.turn_context': '每轮上下文',
    'workbenchChat.ctxTools.definitions': '工具定义',
    'workbenchChat.ctxTools.other': '其他工具 ({count})',
    'workbenchChat.ctxTools.summary': '{label} · {calls} 次调用 · 参数 {args} / 结果 {results}',
    'workbenchChat.ctxTools.summarySingle': '{label} · 1 次调用 · 参数 {args} / 结果 {results}',
    'workbenchChat.ctx.seg.tool': '工具',
    'toolName.Read': '读取文件',
    'toolName.browser_snapshot': '检查页面',
  };
  const h = harness('./conversation-panel-ui.jsx', {
    React,
    wbcT: (key, fallback, params) => {
      let text = dict[key] || fallback || key;
      if (params) {
        Object.keys(params).forEach((name) => {
          text = text.split('{' + name + '}').join(String(params[name]));
        });
      }
      return text;
    },
  });
  const mod = h.run((m) => m);

  const layers = [
    { id: 'turn_context', label: '每轮上下文', totalTokens: 1400, blocks: [] },
    {
      id: 'tools',
      label: '工具调用',
      totalTokens: 77960,
      blocks: [
        { id: 'tool.definitions', type: 'tool_schema', toolName: 'definitions', tokens_est: 14000, callCount: 0, argTokens: 0, resultTokens: 0 },
        { id: 'tool.Read', type: 'tool', toolName: 'Read', tokens_est: 62400, callCount: 11, argTokens: 900, resultTokens: 61500 },
        { id: 'tool.browser_snapshot', type: 'tool', toolName: 'browser_snapshot', tokens_est: 14800, callCount: 1, argTokens: 300, resultTokens: 14500 },
        { id: 'tool.other', type: 'tool_other', toolName: 'other', tokens_est: 760, callCount: 3, otherToolCount: 2, argTokens: 200, resultTokens: 560 },
      ],
    },
    {
      id: 'messages',
      label: '对话消息',
      totalTokens: 4260,
      blocks: [
        { id: 'segment.user', type: 'user', tokens_est: 2280 },
        { id: 'segment.assistant', type: 'assistant', tokens_est: 1980 },
      ],
    },
    {
      id: 'system_prefix',
      label: '系统前缀',
      totalTokens: 15300,
      blocks: [{ id: 'system.behavior', type: 'instructions', tokens_est: 15300 }],
    },
  ];

  const entries = mod.wbcBuildContextLayerEntries(layers, {
    formatTokens: (n) => String(n),
    systemLabel: (b) => b.id,
    systemColorIndex: () => 2,
    messageLabel: (k) => k,
  });

  // Order must be system_prefix -> messages -> tools -> turn_context.
  assert.deepEqual(Array.from(entries, (e) => e.id), ['system_prefix', 'messages', 'tools', 'turn_context']);
  assert.equal(entries[2].label, '工具调用');
  assert.equal(entries[3].label, '每轮上下文');
  assert.deepEqual(Array.from(entries[2].items, (i) => i.label), ['工具定义', '读取文件', '检查页面', '其他工具 (2)']);
  assert.equal(entries[2].items[0].title, '工具定义 · 14000');
  assert.equal(entries[2].items[0].count, 0);
  assert.equal(entries[2].items[1].title, '读取文件 · 11 次调用 · 参数 900 / 结果 61500');
  assert.equal(entries[2].items[2].title, '检查页面 · 1 次调用 · 参数 300 / 结果 14500');
  assert.equal(entries[2].items[0].dotClass, 'sub tool-sub-0');
  assert.equal(entries[2].items[1].dotClass, 'sub tool-sub-1');
  assert.equal(entries[2].items[3].dotClass, 'sub tool-sub-other');
  assert.equal(mod.wbcContextToolBlockLabel({ id: 'tool.tool', type: 'tool', toolName: 'tool' }), '工具');

  // At rest (no hoverTarget), no layer is exploded.
  assert.equal(mod.wbcContextGroupProps(entries[0], null, null).className.includes('is-exploded'), false);
  assert.equal(mod.wbcContextGroupProps(entries[1], null, null).className.includes('is-exploded'), false);
  assert.equal(mod.wbcContextGroupProps(entries[2], null, null).className.includes('is-exploded'), false);

  // Hovering the tools layer header explodes ONLY tools and lights all its sub-segments.
  const toolsLayerHover = { type: 'layer', id: 'tools', layerId: 'tools' };
  const toolsGroupLit = mod.wbcContextGroupProps(entries[2], toolsLayerHover, null);
  assert.match(toolsGroupLit.className, /is-exploded/);
  assert.match(toolsGroupLit.className, /is-layer-lit/);
  assert.equal(mod.wbcContextGroupProps(entries[0], toolsLayerHover, null).className.includes('is-exploded'), false);
  assert.equal(mod.wbcContextGroupProps(entries[1], toolsLayerHover, null).className.includes('is-exploded'), false);

  // Hovering a specific tool explodes tools, clears is-layer-lit, and highlights only that tool segment.
  const readHover = { type: 'seg', id: 'tools-tool.Read', layerId: 'tools' };
  const toolsGroupItem = mod.wbcContextGroupProps(entries[2], readHover, null);
  assert.match(toolsGroupItem.className, /is-exploded/);
  assert.equal(toolsGroupItem.className.includes('is-layer-lit'), false);
  assert.match(mod.wbcContextSegProps(entries[2].items[1], '', readHover, null).className, /is-highlighted/);
  assert.equal(mod.wbcContextSegProps(entries[2].items[2], '', readHover, null).className.includes('is-highlighted'), false);

  // Moving hover to messages explodes messages and collapses tools back.
  const msgHover = { type: 'seg', id: 'messages-user', layerId: 'messages' };
  assert.match(mod.wbcContextGroupProps(entries[1], msgHover, null).className, /is-exploded/);
  assert.equal(mod.wbcContextGroupProps(entries[2], msgHover, null).className.includes('is-exploded'), false);
  h.unmount();
});

test('useWbcContextHoverSync updates hovered context target in real time during scroll', () => {
  const scrollerListeners = new Map();
  const windowListeners = new Map();
  const readRow = {
    getAttribute: (name) => ({
      'data-ctx-hover-type': 'seg',
      'data-ctx-hover-id': 'tools-tool.Read',
      'data-ctx-layer-id': 'tools',
    })[name] || null,
    closest: (sel) => (sel === '[data-ctx-hover-type]' ? readRow : null),
  };
  const outsideNode = { closest: () => null };
  const root = {
    contains: (node) => node === root || node === readRow,
    closest: (sel) => (sel === '.wbc-side-body' ? scroller : null),
  };
  const scroller = {
    contains: (node) => node === scroller || node === root || node === readRow,
    addEventListener: (type, fn) => scrollerListeners.set(type, fn),
    removeEventListener: (type) => scrollerListeners.delete(type),
  };

  let hitElement = readRow;
  let hover = { type: 'layer', id: 'system_prefix', layerId: 'system_prefix' };
  const setHover = (updater) => {
    hover = typeof updater === 'function' ? updater(hover) : updater;
  };

  const h = harness('./conversation-panel-ui.jsx', { React });
  h.context.window.addEventListener = (type, fn) => windowListeners.set(type, fn);
  h.context.window.removeEventListener = (type) => windowListeners.delete(type);
  h.context.window.requestAnimationFrame = (fn) => { fn(); return 1; };
  h.context.window.cancelAnimationFrame = () => {};
  h.context.document.elementFromPoint = () => hitElement;

  const rootRef = { current: root };
  h.run((mod) => {
    mod.useWbcContextHoverSync(rootRef, setHover);
    return null;
  });

  // Record pointer position and scroll the list under the stationary pointer.
  scrollerListeners.get('pointermove')({ clientX: 120, clientY: 260 });
  windowListeners.get('scroll')({ target: scroller });
  assert.deepEqual({ ...hover }, { type: 'seg', id: 'tools-tool.Read', layerId: 'tools' });

  // Scrolling past the context breakdown clears hover smoothly.
  hitElement = outsideNode;
  windowListeners.get('scroll')({ target: scroller });
  assert.equal(hover, null);
  h.unmount();
});

test('wbcContextUsageNote appends total contexts used and WbcDynamicContextSection renders current, switched, and archived metrics', () => {
  const dict = {
    'workbenchChat.ctx.compactAt': '压缩触发于 {pct}%',
    'workbenchChat.ctx.compacted': '已压缩 {n} 次',
    'workbenchChat.ctx.contextsUsedSuffix': ' · 共使用 {count} 份上下文',
    'workbenchChat.ctx.contextsUsedSuffixSingle': ' · 共使用 1 份上下文',
    'workbenchChat.dynamicContext.title': '动态上下文',
    'workbenchChat.dynamicContext.totalCount': '共 {count} 份',
    'workbenchChat.dynamicContext.current': '当前上下文',
    'workbenchChat.dynamicContext.defaultName': '默认上下文',
    'workbenchChat.dynamicContext.untitled': '无标题',
    'workbenchChat.dynamicContext.switched': '已切换',
    'workbenchChat.dynamicContext.archived': '已归档',
    'workbenchChat.dynamicContext.countTag': '{count} 份',
  };
  const h = harness('./conversation-panel-ui.jsx', {
    React,
    WBC_ICONS: { chevronDown: 'v' },
    wbcT: (key, fallback, params) => {
      let text = dict[key] || fallback || key;
      if (params) {
        Object.keys(params).forEach((name) => {
          text = text.split('{' + name + '}').join(String(params[name]));
        });
      }
      return text;
    },
  });
  const mod = h.run((m) => m);

  const noteTrigger = mod.wbcContextUsageNote({
    limit: 1000000,
    triggerPct: 60,
    compaction: { active: false, count: 0 },
    dynamicContexts: { totalCount: 3 },
  });
  assert.equal(noteTrigger.text, '压缩触发于 60% · 共使用 3 份上下文');
  assert.equal(noteTrigger.hot, false);

  const noteCompacted = mod.wbcContextUsageNote({
    limit: 1000000,
    triggerPct: 60,
    compaction: { active: true, count: 2 },
    dynamicContexts: { totalCount: 4 },
  });
  assert.equal(noteCompacted.text, '已压缩 2 次 · 共使用 4 份上下文');
  assert.equal(noteCompacted.hot, true);

  // Reflection-only active flag with count === 0 falls back cleanly to trigger threshold.
  const noteReflect = mod.wbcContextUsageNote({
    limit: 1000000,
    triggerPct: 60,
    compaction: { active: true, count: 0 },
    dynamicContexts: { totalCount: 1 },
  });
  assert.equal(noteReflect.text, '压缩触发于 60% · 共使用 1 份上下文');

  const section = mod.WbcDynamicContextSection({
    formatTokens: (n) => (n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n)),
    data: {
      dynamicContexts: {
        totalCount: 4,
        current: { id: 'ctx_1', title: '重构对话面板', isDefault: false, tokens: 252000, ratio: 0.252 },
        switchedCount: 2,
        switchedTokens: 86500,
        switchedRatio: 0.0865,
        switched: [
          { id: 'ctx_2', title: '调研端口隔离', tokens: 48200, ratio: 0.0482 },
          { id: 'ctx_3', title: '性能分析', tokens: 38300, ratio: 0.0383 },
        ],
        archivedCount: 1,
        archivedTokens: 12600,
        archivedRatio: 0.0126,
        archived: [
          { id: 'ctx_4', title: '修复测试', tokens: 12600, ratio: 0.0126 },
        ],
      },
    },
  });
  const text = textOf(section);
  assert.match(text, /动态上下文/);
  assert.match(text, /共 4 份/);
  assert.match(text, /当前上下文/);
  assert.match(text, /重构对话面板/);
  assert.match(text, /252\.0k · 25%/);

  const untitledSection = mod.WbcDynamicContextSection({
    formatTokens: (n) => String(n),
    data: {
      dynamicContexts: {
        totalCount: 3,
        current: { id: 'ctx_9999', title: '', isDefault: false, tokens: 50, ratio: 0.0005 },
        switchedCount: 2,
        switchedTokens: 300,
        switchedRatio: 0.003,
        switched: [
          { id: 'ctx_8a5c2d27ae95fa5d', title: '', isDefault: true, tokens: 200, ratio: 0.002 },
          { id: 'ctx_abcdef1234567890', title: 'ctx_abcdef1234567890', isDefault: false, tokens: 100, ratio: 0.001 },
        ],
        archivedCount: 0,
        archivedTokens: 0,
        archivedRatio: 0,
        archived: [],
      },
    },
  });
  const untitledText = textOf(untitledSection);
  assert.match(untitledText, /无标题/);
  assert.doesNotMatch(untitledText, /ctx_9999/);

  const switchedEl = find(untitledSection, (n) => n && typeof n.type === 'function' && n.props && n.props.tone === 'switched');
  assert.ok(switchedEl);
  const switchedRow = h.run(() => switchedEl.type(switchedEl.props));
  const switchedText = textOf(switchedRow);
  assert.match(switchedText, /默认上下文/);
  assert.match(switchedText, /无标题/);
  assert.doesNotMatch(switchedText, /ctx_8a5c2d27ae95fa5d/);
  assert.doesNotMatch(switchedText, /ctx_abcdef1234567890/);
  h.unmount();
});
