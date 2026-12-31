import test from 'node:test';
import assert from 'node:assert/strict';
import { harness } from './hook-harness.test.mjs';

const React = {
  Fragment: 'Fragment',
  createElement(type, props, ...children) {
    return { type, props: { ...props, children } };
  },
};

function renderTree(node) {
  if (!node) return null;
  if (Array.isArray(node)) return node.map(renderTree);
  if (typeof node !== 'object') return node;
  if (typeof node.type === 'function') {
    return renderTree(node.type(node.props || {}));
  }
  const kids = node.props && node.props.children ? renderTree(node.props.children) : [];
  return { ...node, props: { ...(node.props || {}), children: kids } };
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
  const html = node.props?.dangerouslySetInnerHTML?.__html;
  return (html ? String(html) : '') + textOf(node.props?.children);
}

function makeSubagentsHarness(extra = {}) {
  return harness('./subagents-ui.jsx', {
    React,
    WBC_ICONS: { x: '×' },
    WorkbenchChatModel: {
      sendSubagentMessage: () => Promise.resolve({}),
    },
    wbcAgentColor: () => '#3b82f6',
    wbcAgentInitials: (name) => String(name || '?').slice(0, 2).toUpperCase(),
    wbcErrorText: (e) => String(e || ''),
    wbcFormatTime: (ts) => String(ts || '').slice(11, 16),
    wbcHighlightMentions: (html) => html,
    wbcRenderMarkdown: (md) => String(md || ''),
    wbcSubagentStatusClass: (s) => (s === 'running' ? 'running' : s === 'waiting' ? 'waiting' : 'done'),
    wbcSubagentStatusText: (s) => String(s || ''),
    wbcT: (_k, fb, vars) => {
      let out = String(fb || '');
      if (vars) {
        Object.keys(vars).forEach((key) => {
          out = out.replace(new RegExp('\\{' + key + '\\}', 'g'), String(vars[key]));
        });
      }
      return out;
    },
    ...extra,
  });
}

test('WbcSubagentsInlineCard renders dynamic participant preview in discussion mode without hardcoded domain labels', () => {
  const h = makeSubagentsHarness();
  const opened = [];
  const data = {
    mode: 'discussion',
    discussionId: 'maga_live',
    canSendMessage: true,
    agents: [
      { id: 'rt_host', name: 'rt_host', mode: 'discussion', role: 'moderator', status: 'running', task: 'Moderate.' },
      { id: 'rt_p1', name: 'rt_p1', mode: 'discussion', role: 'participant', status: 'waiting', task: 'Viewpoint 1.' },
    ],
    messages: [
      { id: 'm1', from: 'rt_host', to: 'all', content: 'Opening question', type: 'broadcast', createdAt: '2026-12-31T13:43:00Z' },
    ],
  };

  h.run((mod) => mod.WbcSubagentsInlineCard({
    data,
    isOpen: true,
    onOpen: (payload) => opened.push(payload),
  }));
  const tree = renderTree(h.value);
  const fullText = textOf(tree);
  assert.match(fullText, /maga_live/);
  assert.match(fullText, /rt_host、rt_p1/);
  assert.match(fullText, /Opening question/);
  assert.doesNotMatch(fullText, /圆桌实时频道/);

  const rows = collect(tree, (n) => n.type === 'button' && String(n.props?.className || '').includes('wbc-sub-card-row'));
  assert.equal(rows.length, 2);
  rows[1].props.onClick();
  assert.equal(opened.length, 1);
  assert.equal(opened[0].agentId, 'rt_host');
  h.unmount();
});

test('WbcSubagentsTab discussion mode includes floating main composer and omits Output in Members view', () => {
  const h = makeSubagentsHarness();
  const data = {
    mode: 'discussion',
    discussionId: 'maga_live',
    canSendMessage: true,
    rounds: [{ id: 'r1', title: 'r1', status: 'running' }],
    activeRoundId: 'r1',
    agents: [
      {
        id: 'rt_host', name: 'rt_host', mode: 'discussion', role: 'moderator', status: 'running',
        task: 'Moderate the discussion carefully.',
        result: 'Should not render as output in discussion mode',
        metrics: { turns: 2, toolCalls: 1 },
      },
    ],
    messages: [
      { id: 'm1', from: 'rt_host', to: 'all', content: 'Hello peers', type: 'broadcast', createdAt: '2026-12-31T13:43:00Z' },
    ],
  };

  h.run((mod) => mod.WbcSubagentsTab({ data, loading: false, chatId: 'chat-1' }));
  let tree = renderTree(h.value);

  // Discussion stream reuses .wbc-composer-box and .wbc-send with @all + @rt_host pills.
  const composerBox = collect(tree, (n) => String(n.props?.className || '').includes('wbc-composer-box'));
  assert.equal(composerBox.length, 1);
  const targetPills = collect(tree, (n) => String(n.props?.className || '').includes('wbc-sub-target-pill'));
  assert.equal(targetPills.length, 2);
  // No round picker in discussion mode.
  const roundPicker = collect(tree, (n) => String(n.props?.className || '').includes('wbc-subagent-round'));
  assert.equal(roundPicker.length, 0);

  // Switch to Members tab: Prompt must be visible, Output must be omitted!
  const tabs = collect(tree, (n) => n.props?.role === 'tab');
  assert.equal(tabs.length, 2);
  tabs[1].props.onClick();
  h.flush();
  tree = renderTree(h.value);
  const memberText = textOf(tree);
  assert.match(memberText, /Prompt/);
  assert.match(memberText, /Moderate the discussion carefully\./);
  assert.doesNotMatch(memberText, /Should not render as output in discussion mode/);
  h.unmount();
});

test('WbcSubagentsTab execution mode renders Prompt and Output without discussion composer', () => {
  const h = makeSubagentsHarness();
  const data = {
    mode: 'execution',
    discussionId: '',
    canSendMessage: false,
    rounds: [{ id: 'r1', title: 'r1', status: 'done' }],
    activeRoundId: 'r1',
    agents: [
      {
        id: 'housing_researcher', name: 'housing_researcher', mode: 'execution', role: '', status: 'done',
        task: 'Verify cage dimensions from TVT and RSPCA.',
        result: 'Minimum 100x50x50 cm.',
        metrics: { turns: 4, toolCalls: 7 },
      },
    ],
    messages: [],
  };

  h.run((mod) => mod.WbcSubagentsTab({ data, loading: false, chatId: 'chat-2' }));
  const tree = renderTree(h.value);
  const fullText = textOf(tree);
  assert.match(fullText, /Prompt/);
  assert.match(fullText, /Verify cage dimensions from TVT and RSPCA\./);
  assert.match(fullText, /Output/);
  assert.match(fullText, /Minimum 100x50x50 cm\./);
  const composerBox = collect(tree, (n) => String(n.props?.className || '').includes('wbc-composer-box'));
  assert.equal(composerBox.length, 0);
  h.unmount();
});
