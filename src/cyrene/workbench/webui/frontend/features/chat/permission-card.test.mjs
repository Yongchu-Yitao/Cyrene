import test from "node:test"
import assert from "node:assert/strict"

import { buildPermissionCardModel, cleanPermissionPlainText, stripPermissionEmoji } from "./permission-card.mjs"

const ZH_STRINGS = {
  "workbenchChat.permissionAction": "Agent 尝试执行{action}",
  "workbenchChat.permissionConfirmExact": "请确认是否允许此精确操作。",
  "workbenchChat.permissionSessionHint": "选择本次会话允许后，同一工具的同类操作无需再次确认。",
};

const ZH_TOOLS = {
  Bash: "执行命令",
  Read: "读取文件",
  "cyrene.ui.double_click": "双击界面组件",
};

function zhHelpers() {
  return {
    lang: "zh",
    t: (key, fallback, params) => {
      let text = ZH_STRINGS[key] || fallback || key;
      if (params) {
        for (const [k, v] of Object.entries(params)) {
          text = text.split(`{${k}}`).join(String(v));
        }
      }
      return text;
    },
    toolName: (id) => ZH_TOOLS[String(id || "").replace(/\.r[23]$/, "")] || String(id || ""),
  };
}

test("structured Bash delete prompt renders target, reason, and shell command cleanly without emojis", () => {
  const cmd = "rm /Users/syw/Desktop/index.html && echo 'deleted' ; ls -la /Users/syw/Desktop/index.html 2>&1 | tail -1";
  const model = buildPermissionCardModel({
    id: "permission_1",
    kind: "destructive_confirmation",
    meta: {
      kind: "destructive_confirmation",
      tool_name: "Bash",
      operation: "文件删除操作",
      reason: `包含工作区外、受保护目录或通配范围不可控的删除目标：/Users/syw/Desktop/index.html\n命令：${cmd}\nFile checks: /Users/syw/Desktop/index.html`,
    },
    options: [
      { id: "allow_once", label: "允许这次", decision: "allow", scope: "once" },
      { id: "deny", label: "拒绝", decision: "deny", scope: "none" },
    ],
  }, zhHelpers());

  assert.equal(model.structured, true);
  assert.equal(model.toolLabel, "执行命令");
  assert.equal(model.summary, "Agent 尝试执行文件删除操作");
  assert.deepEqual(model.targetPaths, ["/Users/syw/Desktop/index.html"]);
  assert.equal(model.reason, "包含工作区外、受保护目录或通配范围不可控的删除目标");
  assert.equal(model.command, cmd);
  assert.equal(model.commandLang, "sh");
  assert.deepEqual(model.fileChecks, []);
  assert.equal(model.note, "请确认是否允许此精确操作。");
  assert.equal(model.sessionHint, "");
});

test("legacy emoji and fenced markdown text parses into structured fields without raw backticks or emojis", () => {
  const cmd = "echo ``` && rm -f /Users/syw/Desktop/index.html";
  const model = buildPermissionCardModel({
    id: "permission_legacy",
    kind: "destructive_confirmation",
    text: [
      "⚠️ Agent 尝试执行 文件删除操作",
      "",
      "工具：Bash",
      "💡 原因：包含工作区外、受保护目录或通配范围不可控的删除目标：/Users/syw/Desktop/index.html",
      "命令：",
      "````sh",
      cmd,
      "````",
      "File checks: /Users/syw/Desktop/index.html, /Users/syw/Desktop/extra.txt",
      "",
      "请确认是否允许此精确操作。",
    ].join("\n"),
    options: [{ id: "allow_once", decision: "allow", scope: "once" }, { id: "deny", decision: "deny", scope: "none" }],
  }, zhHelpers());

  assert.equal(model.structured, true);
  assert.equal(model.summary, "Agent 尝试执行文件删除操作");
  assert.equal(model.toolLabel, "执行命令");
  assert.deepEqual(model.targetPaths, ["/Users/syw/Desktop/index.html"]);
  assert.equal(model.reason, "包含工作区外、受保护目录或通配范围不可控的删除目标");
  assert.equal(model.command, cmd);
  assert.equal(model.commandLang, "sh");
  assert.deepEqual(model.fileChecks, ["/Users/syw/Desktop/index.html", "/Users/syw/Desktop/extra.txt"]);
  assert.equal(model.note, "请确认是否允许此精确操作。");
  assert.doesNotMatch(JSON.stringify(model), /[⚠️📂💡]/);
});

test("structured path_hint deduplicates identical trailing path in reason and includes session hint when offered", () => {
  const model = buildPermissionCardModel({
    id: "permission_read",
    kind: "read_elevation",
    meta: {
      kind: "read_elevation",
      tool_name: "Read",
      operation: "读取文件",
      scope_hint: "workspace 之外的 ",
      path_hint: "/Users/syw/Desktop/notes.md",
      reason: "目标路径位于当前 workspace 之外：/Users/syw/Desktop/notes.md",
    },
    options: [
      { id: "allow_once", decision: "allow", scope: "once" },
      { id: "allow_session", decision: "allow", scope: "session" },
      { id: "deny", decision: "deny", scope: "none" },
    ],
  }, zhHelpers());

  assert.equal(model.summary, "Agent 尝试执行 workspace 之外的读取文件");
  assert.deepEqual(model.targetPaths, ["/Users/syw/Desktop/notes.md"]);
  assert.equal(model.reason, "目标路径位于当前 workspace 之外");
  assert.equal(model.sessionHint, "选择本次会话允许后，同一工具的同类操作无需再次确认。");
});

test("internal cyrene-setting targets are hidden and capability ids localize cleanly", () => {
  const model = buildPermissionCardModel({
    id: "permission_ui",
    kind: "self_configuration_confirmation",
    meta: {
      kind: "self_configuration_confirmation",
      tool_name: "cyrene.ui.double_click.r2",
      operation: "cyrene.ui.double_click.r2",
      path_hint: "cyrene-setting:runtime",
      reason: "Update UI preference",
    },
    options: [{ id: "allow_once", decision: "allow", scope: "once" }, { id: "deny", decision: "deny", scope: "none" }],
  }, zhHelpers());

  assert.equal(model.toolLabel, "双击界面组件");
  assert.equal(model.summary, "Agent 尝试执行双击界面组件");
  assert.deepEqual(model.targetPaths, []);
  assert.equal(model.reason, "Update UI preference");
});

test("unstructured custom permission prompt strips emojis and keeps readable fallback text", () => {
  const model = buildPermissionCardModel({
    id: "permission_custom",
    kind: "permission.requested",
    text: "⚠️ Allow MCP server github to create a pull request?",
  }, zhHelpers());

  assert.equal(model.structured, false);
  assert.equal(model.fallbackText, "Allow MCP server github to create a pull request?");
  assert.equal(stripPermissionEmoji("💡 Reason"), "Reason");
  assert.equal(cleanPermissionPlainText("⚠️ Run\n```sh\nls -la\n```"), "Run\nls -la");
});
