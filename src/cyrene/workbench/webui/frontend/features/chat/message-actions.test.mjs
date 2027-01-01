import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MESSAGE_TRANSLATIONS } from "../../shared/i18n/message-translations.mjs";

import { clampMenuPosition, detectContextMenuResourceTarget } from "../../shared/file-context-menu/model.mjs";

function loadMessageActions(lang = "zh") {
  const source = readFileSync(new URL("./message-actions.jsx", import.meta.url), "utf8");
  const { code } = transformSync(source, { loader: "jsx", format: "cjs" });
  const dict = MESSAGE_TRANSLATIONS[lang] || MESSAGE_TRANSLATIONS.en;
  const deps = {
    WBC_ICONS: {
      copy: "C", check: "✓", edit: "E", retry: "R", trash: "T", dots: "…",
      fork: "F", chat: "Q", checklist: "M", send: "↑", infoCircle: "i",
    },
    useWbcEffect() {},
    useWbcLayoutEffect() {},
    useWbcMemo: fn => fn(),
    useWbcRef: init => ({ current: init }),
    useWbcState: init => [typeof init === "function" ? init() : init, () => {}],
    wbcFormatTime: () => "19:56",
    wbcT: (key, fallback, params = {}) => {
      const tpl = dict[key] || fallback || "";
      return String(tpl).replace(/\{(\w+)\}/g, (_m, k) => (params && params[k] != null ? String(params[k]) : ""));
    },
    WbcMessageAttachment: () => null,
    WbcPluginMenuItems: () => null,
    clampMenuPosition,
    detectContextMenuResourceTarget,
  };
  const context = { module: { exports: {} }, require: () => deps, React };
  vm.runInNewContext(code, context);
  return context.module.exports;
}

test("MESSAGE_TRANSLATIONS has exact EN and ZH key parity", () => {
  assert.deepEqual(
    Object.keys(MESSAGE_TRANSLATIONS.en).sort(),
    Object.keys(MESSAGE_TRANSLATIONS.zh).sort(),
  );
});

test("WbcUserMessageFooter places hover actions before flush-right timestamp", () => {
  const mod = loadMessageActions("zh");
  const actions = {
    enabled: true,
    canDelete: true,
    canFork: true,
    canQuote: true,
    openMenuId: "m1",
    afterCount: () => 2,
    isLastForFlip: () => false,
  };
  const html = renderToStaticMarkup(React.createElement(mod.WbcUserMessageFooter, {
    msg: { id: "m1", content: "hello", createdAt: "2026-12-29T11:56:00Z" },
    copied: false,
    onCopy: () => {},
    canEdit: true,
    onStartEdit: () => {},
    onRetryMessage: () => {},
    actions,
  }));
  assert.ok(html.indexOf("wbc-msg-actions") < html.indexOf("wbc-msg-time"));
  assert.match(html, /19:56/);
  assert.match(html, /删除此消息/);
  assert.match(html, /删除此消息及之后/);
  assert.match(html, /3 条/);
  assert.match(html, /open-down/);
});

test("WbcUserMessageInlineEditor defaults to in-place mode with truncation warning and switches cleanly to fork", () => {
  const mod = loadMessageActions("zh");
  const inplaceHtml = renderToStaticMarkup(React.createElement(mod.WbcUserMessageInlineEditor, {
    draft: "updated prompt",
    setDraft: () => {},
    editMode: "inplace",
    setEditMode: () => {},
    onCancel: () => {},
    onSave: () => {},
    onKeyDown: () => {},
    taRef: { current: null },
    hasAttachments: false,
    attachments: [],
    onOpenFile: () => {},
    canFork: true,
    afterCount: 4,
  }));
  assert.match(inplaceHtml, /将移除其后 4 条消息并从此处重发/);
  assert.match(inplaceHtml, /当前对话/);
  assert.match(inplaceHtml, /重新发送/);

  const forkHtml = renderToStaticMarkup(React.createElement(mod.WbcUserMessageInlineEditor, {
    draft: "updated prompt",
    setDraft: () => {},
    editMode: "fork",
    setEditMode: () => {},
    onCancel: () => {},
    onSave: () => {},
    onKeyDown: () => {},
    taRef: { current: null },
    hasAttachments: false,
    attachments: [],
    onOpenFile: () => {},
    canFork: true,
    afterCount: 4,
  }));
  assert.doesNotMatch(forkHtml, /将移除其后/);
  assert.match(forkHtml, /分支发送/);
});

test("wbcMessageRowInteractionProps opens context menu at cursor and yields on links and code URLs", () => {
  const mod = loadMessageActions("zh");
  const openedAt = [];
  const actions = {
    enabled: true,
    selecting: false,
    openMenuId: "",
    openMenu: null,
    setOpenMenuId: () => {},
    openContextMenu: (id, x, y) => openedAt.push({ id, x, y }),
    isLatest: () => false,
  };
  const props = mod.wbcMessageRowInteractionProps({ id: "m1" }, actions, false, "assistant");

  // Right-click on a URL anchor must NOT be hijacked
  let prevented = false;
  let stopped = false;
  props.onContextMenu({
    defaultPrevented: false,
    clientX: 120,
    clientY: 220,
    target: { nodeType: 1, closest: sel => sel.split(",").includes("a") ? {} : null },
    preventDefault: () => { prevented = true; },
    stopPropagation: () => { stopped = true; },
  });
  assert.equal(prevented, false);
  assert.equal(stopped, false);
  assert.deepEqual(openedAt, []);

  // Right-click on inline <code> containing a URL must also yield
  const codeNode = { textContent: "https://example.com/path", closest: () => null };
  props.onContextMenu({
    defaultPrevented: false,
    clientX: 140,
    clientY: 240,
    target: { nodeType: 1, closest: sel => sel === "code" ? codeNode : null },
    preventDefault: () => { prevented = true; },
    stopPropagation: () => { stopped = true; },
  });
  assert.equal(prevented, false);
  assert.equal(stopped, false);
  assert.deepEqual(openedAt, []);

  // Right-click on normal message body text opens context menu at cursor (clientX, clientY)
  props.onContextMenu({
    defaultPrevented: false,
    clientX: 310,
    clientY: 420,
    target: { nodeType: 1, closest: () => null },
    preventDefault: () => { prevented = true; },
    stopPropagation: () => { stopped = true; },
  });
  assert.equal(prevented, true);
  assert.equal(stopped, true);
  assert.deepEqual(openedAt, [{ id: "m1", x: 310, y: 420 }]);

  // Context-mode menu renders at cursor coordinates with .wbc-msg-context-layer and .is-context
  const ctxHtml = renderToStaticMarkup(React.createElement(mod.WbcUserMessageFooter, {
    msg: { id: "m1", content: "hello", createdAt: "2026-12-29T11:56:00Z" },
    copied: false,
    onCopy: () => {},
    canEdit: true,
    onStartEdit: () => {},
    onRetryMessage: () => {},
    actions: {
      enabled: true,
      canDelete: true,
      canFork: true,
      canQuote: true,
      openMenuId: "m1",
      openMenu: { id: "m1", mode: "context", x: 310, y: 420 },
      afterCount: () => 1,
      isLastForFlip: () => false,
    },
  }));
  assert.match(ctxHtml, /wbc-msg-context-layer/);
  assert.match(ctxHtml, /wbc-msg-popover is-context/);
  assert.match(ctxHtml, /left:310px/);
  assert.match(ctxHtml, /top:420px/);
});

test("opening a message menu does not elevate the message row above the floating composer", () => {
  const css = readFileSync(new URL("./conversation.css", import.meta.url), "utf8");
  assert.doesNotMatch(
    css,
    /\.wbc-thread-item:has\(\.wbc-msg-row-shell\.is-menu-open\)\s*\{[^}]*z-index\s*:/,
    "thread item must not lift its z-index above the floating composer when a message menu is open",
  );
  const rowOpenBlock = css.match(/\.wbc-msg-row-shell\.is-menu-open\s*\{([^}]*)\}/);
  assert.ok(rowOpenBlock, ".wbc-msg-row-shell.is-menu-open rule should exist for highlight styling");
  assert.doesNotMatch(
    rowOpenBlock[1],
    /z-index\s*:/,
    "row shell must not create a stacking context above the floating composer when a message menu is open",
  );
  assert.match(css, /\.wbc-msg-popover\s*\{[^}]*z-index:\s*60;/);
  assert.match(css, /\.wbc-msg-popover\.is-context\s*\{[^}]*z-index:\s*10151;/);
});
