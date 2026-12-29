import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MESSAGE_TRANSLATIONS } from "../../shared/i18n/message-translations.mjs";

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
    useWbcMemo: fn => fn(),
    useWbcState: init => [typeof init === "function" ? init() : init, () => {}],
    wbcFormatTime: () => "19:56",
    wbcT: (key, fallback, params = {}) => {
      const tpl = dict[key] || fallback || "";
      return String(tpl).replace(/\{(\w+)\}/g, (_m, k) => (params && params[k] != null ? String(params[k]) : ""));
    },
    WbcMessageAttachment: () => null,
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
