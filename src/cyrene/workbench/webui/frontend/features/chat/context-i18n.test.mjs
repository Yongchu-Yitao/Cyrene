import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { build, transformSync } from 'esbuild';
import { localizeGraphError } from './context-graph-errors.mjs';

const CHAT_DIR = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_ROOT = path.resolve(CHAT_DIR, '../..');

async function loadCatalogs() {
  const result = await build({
    stdin: {
      contents: [
        'import { WORKBENCH_TRANSLATIONS_EN as coreEn } from "./shared/i18n/catalog-en.jsx";',
        'import { WORKBENCH_TRANSLATIONS_ZH as coreZh } from "./shared/i18n/catalog-zh.jsx";',
        'import { EXTENSION_TRANSLATIONS as extension } from "./shared/i18n/extension-translations.jsx";',
        'import { ADDITIONAL_TRANSLATIONS as additional } from "./shared/i18n/translations.jsx";',
        'export const en = { ...extension.en, ...coreEn, ...additional.en };',
        'export const zh = { ...extension.zh, ...coreZh, ...additional.zh };',
      ].join('\n'),
      resolveDir: FRONTEND_ROOT,
      sourcefile: 'context-i18n-test-catalog.mjs',
    },
    bundle: true,
    format: 'esm',
    platform: 'node',
    write: false,
    logLevel: 'silent',
  });
  return import('data:text/javascript;base64,' + Buffer.from(result.outputFiles[0].text).toString('base64'));
}

function makeTranslator(dict) {
  return function wbcT(key, fallback, params) {
    let text = Object.hasOwn(dict, key) ? dict[key] : (fallback !== undefined ? fallback : key);
    if (text === '' && !Object.hasOwn(dict, key)) return key;
    if (params) {
      Object.keys(params).forEach((name) => {
        text = text.split('{' + name + '}').join(String(params[name]));
      });
    }
    return text;
  };
}

function extractFunctions(filePath, names, wbcT) {
  const source = fs.readFileSync(filePath, 'utf8')
    .replace(/^\s*import[\s\S]*?from\s+['"][^'"]+['"];?\s*$/gm, '')
    .replace(/^\s*import\s+['"][^'"]+['"];?\s*$/gm, '')
    .replace(/^\s*export\s+\{[\s\S]*?\};?\s*$/gm, '');
  const snippet = names.map((name) => {
    const start = source.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `Expected function ${name} in ${path.basename(filePath)}`);
    let depth = 0;
    let end = start;
    for (let i = source.indexOf('{', start); i < source.length; i++) {
      if (source[i] === '{') depth += 1;
      else if (source[i] === '}') {
        depth -= 1;
        if (depth === 0) {
          end = i + 1;
          break;
        }
      }
    }
    return source.slice(start, end);
  }).join('\n\n');

  const compiled = transformSync(
    `const graphText = key => wbcT('workbenchChat.graph.' + key, key);\n${snippet}\nmodule.exports = { ${names.join(', ')} };`,
    { loader: 'jsx', format: 'cjs', jsx: 'transform' },
  ).code;
  const ctx = { module: { exports: {} }, exports: {}, wbcT };
  vm.runInNewContext(compiled, ctx);
  return ctx.module.exports;
}

test('context panel, inspector, and graph localize builtin context kinds, prefixes, sources, and tool previews', async () => {
  const { en, zh } = await loadCatalogs();
  const zhT = makeTranslator(zh);
  const enT = makeTranslator(en);

  const panel = extractFunctions(path.join(CHAT_DIR, 'context-panel.jsx'), ['wbcBlockLabel'], zhT);
  assert.equal(panel.wbcBlockLabel({ id: 'context.user_language' }), '语言偏好');
  assert.equal(panel.wbcBlockLabel({ id: 'context.response_style' }), '回复风格');
  assert.equal(panel.wbcBlockLabel({ id: 'context.current_time' }), '当前时间');
  assert.equal(panel.wbcBlockLabel({ id: 'context.pinned_topbar_resources' }), '顶栏固定资源');
  assert.equal(panel.wbcBlockLabel({ id: 'context.task_capacity.ctx_abc123' }), '上下文容量提醒');
  assert.equal(panel.wbcBlockLabel({ id: 'context.task_catalog_capacity.ctx_abc123.30' }), '上下文目录整理提醒');
  assert.equal(panel.wbcBlockLabel({ id: 'context.custom_third_party' }), '本轮上下文');

  const indicator = extractFunctions(
    path.join(CHAT_DIR, 'context-indicator.jsx'),
    ['wbcContextKindLabel', 'wbcContextSourceLabel', 'wbcContextCompositionSourceLabel', 'wbcContextChronologyLabel', 'wbcContextFormatLabel', 'wbcContextLifecycleLabel'],
    zhT,
  );
  assert.equal(indicator.wbcContextKindLabel('user_language'), '语言偏好');
  assert.equal(indicator.wbcContextKindLabel('assistant_cards'), '助手卡片');
  assert.equal(indicator.wbcContextKindLabel('task_capacity.ctx_abc123'), '上下文容量提醒');
  assert.equal(indicator.wbcContextKindLabel('task_catalog_capacity.ctx_abc123.50'), '上下文目录整理提醒');
  assert.equal(indicator.wbcContextKindLabel('plugin_session.custom'), '插件会话上下文');
  assert.equal(indicator.wbcContextSourceLabel('cyrene_user_language'), '语言偏好');
  assert.equal(indicator.wbcContextSourceLabel('core.context_capacity.mount'), '上下文容量监控');
  assert.equal(indicator.wbcContextSourceLabel('session_management.import'), '会话导入');
  assert.equal(indicator.wbcContextCompositionSourceLabel('agent_tree'), '对话上下文树');
  assert.equal(indicator.wbcContextChronologyLabel('model_input'), '按发给模型的先后顺序');
  assert.equal(indicator.wbcContextFormatLabel('json'), '结构化 JSON');
  assert.equal(indicator.wbcContextLifecycleLabel('session'), '整个会话期间');

  const graphZh = extractFunctions(
    path.join(CHAT_DIR, 'context-graph.jsx'),
    ['graphToolPhase', 'graphToolNamesPreview', 'graphNodePreview', 'graphNodeSubtitle', 'graphNodeTitle', 'graphContextLabel', 'formatGraphTimestamp', 'graphRevisionSummary', 'graphSourceRows'],
    zhT,
  );
  assert.equal(
    graphZh.graphNodePreview({ role: 'assistant', toolGroup: true, toolPhase: 'call', toolNames: ['switch_context', 'Read'], preview: 'switch_context · Read' }),
    '切换任务上下文 · 读取文件',
  );
  assert.equal(
    graphZh.graphNodePreview({ role: 'tool_results', toolGroup: true, toolPhase: 'result', toolNames: ['switch_context', 'Read', 'Edit', 'Bash'], preview: 'raw' }),
    '切换任务上下文 · 读取文件 · 编辑文件 · +1',
  );
  assert.equal(graphZh.graphNodeTitle({ role: 'origin' }), '原始来源');
  assert.equal(graphZh.graphNodePreview({ role: 'origin', preview: '来源已删除或不可用' }), '来源已删除或不可用');
  assert.equal(graphZh.graphNodeTitle({ role: 'context', kind: 'task_capacity.ctx_1' }), '上下文容量提醒');
  assert.equal(graphZh.graphNodeSubtitle({ role: 'context', kind: 'user_language' }), '');
  assert.equal(graphZh.graphNodeSubtitle({ role: 'task', kind: 'shared' }), '默认上下文');
  assert.equal(graphZh.graphNodeSubtitle({ role: 'task', kind: 'ctx_abcdef1234' }), '');
  const sourceRows = graphZh.graphSourceRows(
    { role: 'context', createdAt: '2026-12-31T17:20:44.026420+00:00', chars: 620, chatId: 'wbchat_03424ed157', nodeId: 'context_d553' },
    { role: 'context', value: { context_source: 'cyrene_user_language', metadata: { source: 'cyrene_user_language' } }, revisionSource: {} },
  );
  assert.equal(sourceRows.find(r => r.label === '节点类型')?.value, '上下文');
  assert.equal(sourceRows.find(r => r.label === '内容来源')?.value, '语言偏好');
  assert.equal(sourceRows.find(r => r.label === '修订状态')?.value, '原始记录（未修订）');
  assert.equal(graphZh.graphRevisionSummary({ mode: 'edit', scope: 'future' }), '人工修改 · 同时影响该分支之后的对话');

  const graphEn = extractFunctions(
    path.join(CHAT_DIR, 'context-graph.jsx'),
    ['graphToolPhase', 'graphToolNamesPreview', 'graphNodePreview', 'graphNodeSubtitle', 'graphNodeTitle', 'graphContextLabel'],
    enT,
  );
  assert.equal(graphEn.graphNodeTitle({ role: 'origin' }), 'Original source');
  assert.equal(graphEn.graphNodePreview({ role: 'origin', preview: '来源已删除或不可用' }), 'Source deleted or unavailable');
  assert.equal(graphEn.graphNodeSubtitle({ role: 'task', kind: 'shared' }), 'Default context');
  assert.equal(en['workbenchChat.graph.message'], 'Message');
  assert.equal(zh['workbenchChat.graph.message'], '消息');
  assert.equal(
    localizeGraphError('待答请求不能复制或修订 / Resolve the pending question first', key => zhT('workbenchChat.graph.' + key, key)),
    '请先回答当前待确认的问题，再进行复制或修改。',
  );
  assert.equal(
    localizeGraphError('Copy destination must be a completed reply', key => zhT('workbenchChat.graph.' + key, key)),
    '请选择另一分支中已完成的回复作为粘贴位置。',
  );
  assert.equal(
    localizeGraphError('Copy destination must be a completed reply', key => enT('workbenchChat.graph.' + key, key)),
    'Please paste onto a completed reply.',
  );
});
