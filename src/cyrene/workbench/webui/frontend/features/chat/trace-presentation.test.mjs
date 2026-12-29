import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildActivityGroupRunningSummary,
  buildTraceCollapsedSummary,
  extractTraceFile,
  extractTraceImage,
  resolveToolInvocation,
} from './trace-presentation.mjs';
import { buildTraceDetailModel } from './trace-detail.mjs';
import { TRACE_TRANSLATIONS } from '../../shared/i18n/trace-translations.mjs';

const CORE_ZH_FALLBACK = {
  "workbenchChat.traceAction.read": "读取了文件",
  "workbenchChat.traceAction.command": "运行了命令",
  "workbenchChat.traceAction.edited": "编辑了文件",
  "workbenchChat.traceAction.wrote": "写入了文件",
  "workbenchChat.traceAction.listedTools": "查看了可用工具",
  "workbenchChat.traceAction.listSeparator": "、",
};

const tZh = (key, fallback, params) => {
  const tpl = TRACE_TRANSLATIONS.zh[key] || CORE_ZH_FALLBACK[key] || fallback;
  return String(tpl).replace(/\{(\w+)\}/g, (_m, k) => (params && params[k] != null ? String(params[k]) : ''));
};

test('i18n trace translations have identical EN and ZH keys', () => {
  const enKeys = Object.keys(TRACE_TRANSLATIONS.en).sort();
  const zhKeys = Object.keys(TRACE_TRANSLATIONS.zh).sort();
  assert.deepEqual(enKeys, zhKeys);
});

test('Read image extracts thumbnail from both structured imageObservation and historical preview', () => {
  const structured = {
    kind: 'tool', tool: 'Read', status: 'completed',
    input: { path: '/workspace/.cyrene/scratch/floating-test/shots/bub_12.png' },
    imageObservation: {
      snapshotId: 'c43ca994c37d9d3df5103fa8.png',
      url: '/api/workbench/tool-snapshots/c43ca994c37d9d3df5103fa8.png',
      name: 'bub_12.png', format: 'PNG', width: 140, height: 120,
    },
  };
  const s1 = buildTraceCollapsedSummary([structured], '', false, tZh);
  assert.equal(s1.verb, '读取了图片');
  assert.equal(s1.target, 'bub_12.png');
  assert.equal(s1.iconKind, 'artifact');
  const d1 = buildTraceDetailModel(structured, tZh);
  assert.equal(d1.kind, 'image_card');
  assert.equal(d1.image.url, '/api/workbench/tool-snapshots/c43ca994c37d9d3df5103fa8.png');

  const historical = {
    kind: 'tool', tool: 'Read', status: 'completed',
    preview: "kind: image, path: /Users/syw/Library/Application Support/Cyrene/workspace/.cyrene/scratch/imu/sec_y42.5.png, image_meta: {'format': 'PNG', 'width': 1000, 'height': 1000}, _cyrene_image_observation: {'path': '/Users/syw/Library/Application Support/Cyrene/data/attachment_cache/snapshots/de35ec45e44988195b6fc484.png', 'source_path': '/Users/syw/Library/Application Support/Cyrene/workspace/.cyrene/scratch/imu/sec_y42.5.png'}",
  };
  const img = extractTraceImage(historical);
  assert.equal(img.name, 'sec_y42.5.png');
  assert.equal(img.width, 1000);
  assert.equal(img.height, 1000);
  assert.equal(img.url, '/api/workbench/tool-snapshots/de35ec45e44988195b6fc484.png');
});

test('Read, Edit, Write, AnalyzeAttachment, and send_file produce clean mini-cards', () => {
  const readText = {
    kind: 'tool', tool: 'Read', status: 'completed',
    input: { path: '/Users/syw/workspace/opencode-quota/__init__.py', start_line: 1, end_line: 60 },
    presentation: { locations: [{ kind: 'file', projectId: 'proj_a', path: 'opencode-quota/__init__.py' }] },
  };
  const rf = extractTraceFile(readText, null, tZh);
  assert.equal(rf.name, '__init__.py');
  assert.equal(rf.tag, 'L1–60');
  assert.equal(rf.tone, 'green');
  assert.equal(rf.url, '/api/projects/proj_a/files/content/opencode-quota/__init__.py');

  const analyzeStep = {
    kind: 'tool', tool: 'toolbox', status: 'completed',
    input: { operation: 'invoke', name: 'analyze_attachment', arguments: { path: '/Users/syw/data/webui_uploads/7a53eec90d254fb29ee7a90d1bcafc51_IMU_boxV2.step' } },
    preview: JSON.stringify({ name: '7a53eec90d254fb29ee7a90d1bcafc51_IMU_boxV2.step', size: 142496 }),
  };
  const asSummary = buildTraceCollapsedSummary([analyzeStep], '', false, tZh);
  assert.equal(asSummary.verb, '分析了附件');
  assert.equal(asSummary.target, 'IMU_boxV2.step');
  const asDetail = buildTraceDetailModel(analyzeStep, tZh);
  assert.equal(asDetail.kind, 'file_card');
  assert.equal(asDetail.file.tone, 'teal');
  assert.equal(asDetail.file.tag, '139 KB');
  assert.equal(asDetail.file.url, '/api/workbench/uploads/7a53eec90d254fb29ee7a90d1bcafc51_IMU_boxV2.step');

  const sendImg = {
    kind: 'tool', tool: 'send_file', status: 'completed',
    input: { name: '护照-裁切版-预览.png', path: '/workspace/passport-crop/preview.png' },
    preview: JSON.stringify({ status: 'sent', attachment: { name: '护照-裁切版-预览.png', kind: 'image', url: '/api/workbench/exports/prev.png', width: 1156, height: 2700 } }),
  };
  assert.equal(buildTraceCollapsedSummary([sendImg], '', false, tZh).verb, '发送了图片');
  assert.equal(buildTraceDetailModel(sendImg, tZh).kind, 'image_card');
});

test('toolbox unwrapping covers browser, UI, weather, list/describe and real Cyrene tools', () => {
  const nav = resolveToolInvocation({
    kind: 'tool', tool: 'toolbox',
    input: { operation: 'invoke', name: 'browser_navigate', arguments: { url: 'https://ys.mihoyo.com/cloud/#/queue' } },
    preview: '标题：云·原神\n网址：https://ys.mihoyo.com/cloud/#/',
  });
  assert.equal(nav.effectiveTool, 'browser_navigate');
  const navSummary = buildTraceCollapsedSummary([{ kind: 'tool', tool: 'toolbox', input: { operation: 'invoke', name: 'browser_navigate', arguments: { url: 'https://ys.mihoyo.com/cloud/#/queue' } } }], '', false, tZh);
  assert.equal(navSummary.verb, '打开了网页');
  assert.equal(navSummary.target, 'ys.mihoyo.com');

  const uiClick = buildTraceCollapsedSummary([{ kind: 'tool', tool: 'toolbox', input: { operation: 'invoke', name: 'CyreneUIClick', arguments: {} } }], '', false, tZh);
  assert.equal(uiClick.verb, '点击了界面元素');

  const tbList = buildTraceCollapsedSummary([{ kind: 'tool', tool: 'toolbox', input: { operation: 'list' } }], '', false, tZh);
  assert.equal(tbList.verb, '查看了可用工具');
  assert.equal(tbList.quiet, true);
  assert.equal(tbList.hasDetails, false);

  const webSearch = {
    kind: 'tool', tool: 'WebSearch', status: 'completed',
    input: { query: '深圳 异宠医院 仓鼠' },
    preview: 'WebSearch returned source evidence from DeepSeek Search.\n\n[1] 深圳百丽宠上天\nURL: https://baike.baidu.com/item/x\n\n[2] 深圳异宠医院\nURL: https://www.zhihu.com/question/1',
  };
  const wsSummary = buildTraceCollapsedSummary([webSearch], '', false, tZh);
  assert.equal(wsSummary.verb, '搜索了网页');
  assert.equal(wsSummary.target, '深圳 异宠医院 仓鼠');
  const wsDetail = buildTraceDetailModel(webSearch, tZh);
  assert.equal(wsDetail.kind, 'search_box');
  assert.equal(wsDetail.hits.length, 2);
  assert.equal(wsDetail.hits[1].host, 'zhihu.com');

  const cardUpdate = {
    kind: 'tool', tool: 'card.update', status: 'completed',
    input: { card_id: 'card_1', changes: { title: '中午好，深圳', subtitle: '22℃ 晴天' } },
  };
  assert.equal(buildTraceCollapsedSummary([cardUpdate], '', false, tZh).verb, '更新了卡片');
  assert.equal(buildTraceCollapsedSummary([cardUpdate], '', false, tZh).target, '中午好，深圳');
  assert.equal(buildTraceDetailModel(cardUpdate, tZh).kind, 'file_card');
});

test('multi-tool batches summarize cleanly for images, files, and mixed tools', () => {
  const img1 = { kind: 'tool', tool: 'Read', imageObservation: { url: '/api/workbench/tool-snapshots/a.png', name: 'a.png' } };
  const img2 = { kind: 'tool', tool: 'Read', imageObservation: { url: '/api/workbench/tool-snapshots/b.png', name: 'b.png' } };
  const imgBatch = buildTraceCollapsedSummary([img1, img2], '', false, tZh);
  assert.equal(imgBatch.verb, '读取了 2 张图片');
  assert.equal(imgBatch.target, 'a.png 等');

  const mixed = buildTraceCollapsedSummary([
    { kind: 'tool', tool: 'Read', input: { path: 'a.py' } },
    { kind: 'tool', tool: 'Bash', input: { command: 'pytest' } },
  ], '', false, tZh);
  assert.equal(mixed.verb, '读取了文件、运行了命令');
  assert.equal(mixed.badge, '2 项');
});

test('running activity group and live tools use present-progressive verbs, targets, and running detail states', () => {
  const readImg = { kind: 'tool', tool: 'Read', status: 'running', input: { path: '/ws/sec_y42.5.png' } };
  const imgGroup = buildActivityGroupRunningSummary([readImg], 0, tZh);
  assert.equal(imgGroup.label, '正在读取图片');
  assert.equal(imgGroup.target, 'sec_y42.5.png');
  assert.equal(imgGroup.iconKind, 'artifact');

  const nav = { kind: 'tool', tool: 'toolbox', status: 'running', input: { operation: 'invoke', name: 'browser_navigate', arguments: { url: 'https://docs.python.org/3/' } } };
  const navGroup = buildActivityGroupRunningSummary([nav, { kind: 'tool', tool: 'task_stop', status: 'running' }], 0, tZh);
  assert.equal(navGroup.label, '正在打开网页');
  assert.equal(navGroup.target, 'docs.python.org');
  assert.equal(navGroup.badge, '2 项');
  assert.equal(navGroup.iconKind, 'browser');

  const stop = buildTraceCollapsedSummary([{ kind: 'tool', tool: 'task_stop', status: 'running' }], '', true, tZh);
  assert.equal(stop.verb, '正在停止后台任务');

  const bashRunning = buildTraceDetailModel({ kind: 'tool', tool: 'Bash', status: 'running', input: { command: 'uv run pytest' } }, tZh);
  assert.equal(bashRunning.kind, 'command_box');
  assert.equal(bashRunning.running, true);
  assert.equal(bashRunning.exitCode, null);

  const imgRunning = buildTraceDetailModel(readImg, tZh);
  assert.equal(imgRunning.kind, 'image_card');
  assert.equal(imgRunning.image.running, true);
});
