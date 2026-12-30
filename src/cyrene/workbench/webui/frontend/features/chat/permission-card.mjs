// Pure view-model builder for permission approval cards.
// Keeps structured metadata and legacy plain-text prompts consistent and emoji-free.

const PERMISSION_EMOJI_LINE_RE = /^(?:⚠️|⚠|📂|💡|🔐|🔒|🛡️|🛡)\s*/gm;
const INTERNAL_TARGET_RE = /^cyrene-(?:setting|lifecycle):/;
const FENCE_RE = /(`{3,})([^\n`]*)\n([\s\S]*?)\n\1/;
const FILE_CHECKS_RE = /(?:^|\r?\n)File checks:\s*([^\r\n]+)\s*$/i;
const TRAILING_TARGET_RE = /^(.+?(?:目标|路径|目录))[：:]\s*(\S.+)$/;
const LOOKS_LIKE_PATH_RE = /^(?:\/|~\/|\.\/|\.\.\/|[A-Za-z]:\\|[^:\s]+\/)/;
const FOOTER_LINE_RE = /^(?:请确认是否允许|是否允许此操作|选择本次会话允许|Allow this operation|Please confirm whether to allow)/i;

export function stripPermissionEmoji(value) {
  return String(value == null ? "" : value).replace(PERMISSION_EMOJI_LINE_RE, "");
}

function unwrapInlineCode(value) {
  const text = String(value || "").trim();
  const match = text.match(/^(`+)([\s\S]+?)\1$/);
  return match ? match[2].trim() : text;
}

function splitPathItems(value) {
  const raw = unwrapInlineCode(value);
  if (!raw) return [];
  return raw.split(/,\s*/).map((item) => unwrapInlineCode(item)).filter(Boolean);
}

function extractCodeFence(text) {
  const match = FENCE_RE.exec(String(text || ""));
  if (!match) return null;
  const before = text.slice(0, match.index).trim();
  const after = text.slice(match.index + match[0].length).trim();
  return {
    before,
    after,
    lang: String(match[2] || "").trim(),
    code: match[3].replace(/\r\n/g, "\n").trim(),
  };
}

function normalizeSummarySpacing(text) {
  return String(text || "")
    .replace(/尝试执行\s+([\u4e00-\u9fff])/g, "尝试执行$1")
    .replace(/的\s+([\u4e00-\u9fff])/g, "的$1")
    .trim();
}

function joinScopeAndOperation(scopeHint, operation) {
  const scope = String(scopeHint || "").trim();
  const op = String(operation || "").trim();
  if (!scope) return op;
  if (!op) return scope;
  const needsSpace = /[A-Za-z0-9]$/.test(scope) && /^[A-Za-z0-9]/.test(op);
  return needsSpace ? `${scope} ${op}` : `${scope}${op}`;
}

function extractReasonDetails(rawReason, rawTool, fromMarkdown) {
  let body = stripPermissionEmoji(rawReason).replace(/\r\n/g, "\n").trim();
  let fileChecks = [];
  const checksMatch = FILE_CHECKS_RE.exec(body);
  if (checksMatch) {
    fileChecks = splitPathItems(checksMatch[1]);
    body = body.slice(0, checksMatch.index).trim();
  }
  let reason = body;
  let command = "";
  let commandLang = "";
  const cmdMarker = body.match(/(?:^|\n)(?:命令|Command)[：:]\s*/i);
  if (cmdMarker) {
    reason = body.slice(0, cmdMarker.index).trim();
    const afterCmd = body.slice(cmdMarker.index + cmdMarker[0].length).trim();
    const fenced = extractCodeFence(afterCmd);
    if (fenced) {
      command = fenced.code;
      commandLang = fenced.lang || (rawTool === "Bash" ? "sh" : "");
      if (fenced.after) reason = [reason, fenced.after].filter(Boolean).join("\n");
    } else {
      command = afterCmd;
      commandLang = rawTool === "Bash" ? "sh" : "";
    }
  } else {
    const fenced = extractCodeFence(body);
    if (fenced) {
      reason = [fenced.before, fenced.after].filter(Boolean).join("\n");
      command = fenced.code;
      commandLang = fenced.lang || (rawTool === "Bash" ? "sh" : "");
    }
  }
  if (fromMarkdown) {
    reason = reason.replace(/\\\$/g, "$");
  }
  return { reason, command, commandLang, fileChecks };
}

function refineTargetAndReason(rawTarget, rawReason, rawChecks) {
  let target = unwrapInlineCode(stripPermissionEmoji(rawTarget));
  if (INTERNAL_TARGET_RE.test(target)) target = "";
  let reason = String(rawReason || "").trim();
  if (target && reason) {
    const suffixZh = `：${target}`;
    const suffixEn = `: ${target}`;
    if (reason.endsWith(suffixZh)) reason = reason.slice(0, -suffixZh.length).trim();
    else if (reason.endsWith(suffixEn)) reason = reason.slice(0, -suffixEn.length).trim();
  } else if (!target && reason) {
    const match = reason.match(TRAILING_TARGET_RE);
    if (match && LOOKS_LIKE_PATH_RE.test(match[2].trim())) {
      reason = match[1].trim();
      target = unwrapInlineCode(match[2].trim());
    }
  }
  const targetPaths = splitPathItems(target);
  const targetSet = new Set(targetPaths);
  const fileChecks = (rawChecks || []).filter((item) => !INTERNAL_TARGET_RE.test(item));
  const uniqueChecks = targetSet.size > 0 && fileChecks.every((item) => targetSet.has(item))
    ? []
    : fileChecks;
  return { targetPaths, reason, fileChecks: uniqueChecks };
}

function hasSessionOption(options) {
  return Array.isArray(options) && options.some((opt) => (
    opt && typeof opt === "object" && (opt.scope === "session" || opt.id === "allow_session")
  ));
}

function splitLegacyFooter(lines) {
  const body = [];
  const footer = [];
  let inFence = false;
  for (const line of lines) {
    if (/^`{3,}/.test(line.trim())) inFence = !inFence;
    if (!inFence && FOOTER_LINE_RE.test(line.trim())) {
      footer.push(line.trim());
    } else if (footer.length > 0 && !line.trim()) {
      continue;
    } else if (footer.length > 0) {
      footer.push(line.trim());
    } else {
      body.push(line);
    }
  }
  return { body, footer };
}

function parseLegacyFields(bodyLines) {
  let summary = "";
  let rawTool = "";
  let rawTarget = "";
  const reasonLines = [];
  let inReason = false;
  let inFence = false;
  for (const line of bodyLines) {
    const trimmed = line.trim();
    if (/^`{3,}/.test(trimmed)) inFence = !inFence;
    if (!inFence && !inReason) {
      const toolMatch = trimmed.match(/^(?:工具|Tool)[：:]\s*(.+)$/i);
      if (toolMatch) { rawTool = toolMatch[1].trim(); continue; }
      const targetMatch = trimmed.match(/^(?:目标|Target)[：:]\s*(.+)$/i);
      if (targetMatch) { rawTarget = targetMatch[1].trim(); continue; }
      const reasonMatch = trimmed.match(/^(?:原因|Reason)[：:]\s*(.*)$/i);
      if (reasonMatch) { inReason = true; if (reasonMatch[1]) reasonLines.push(reasonMatch[1]); continue; }
      const cmdMatch = trimmed.match(/^(?:命令|Command)[：:]\s*(.*)$/i);
      if (cmdMatch) { inReason = true; reasonLines.push(line); continue; }
      if (!summary && trimmed) { summary = normalizeSummarySpacing(trimmed); continue; }
    }
    if (inReason || inFence) reasonLines.push(line);
  }
  return { summary, rawTool, rawTarget, rawReason: reasonLines.join("\n").trim() };
}

function formatMetaSummary(meta, helpers) {
  const opId = String(meta.operation || meta.tool_name || "").trim();
  const localizedOp = helpers.toolName ? helpers.toolName(opId) : opId;
  const action = joinScopeAndOperation(meta.scope_hint, localizedOp);
  const leadSpace = helpers.lang === "zh" && action && /^[A-Za-z0-9]/.test(action) ? " " : "";
  const template = helpers.t(
    "workbenchChat.permissionAction",
    "Agent wants to perform {action}",
    { action: `${leadSpace}${action}` }
  );
  return normalizeSummarySpacing(template);
}

function resolveSessionHint(options, t) {
  if (!hasSessionOption(options)) return "";
  return t(
    "workbenchChat.permissionSessionHint",
    "Allowing for this session skips repeated prompts for similar actions by this tool."
  );
}

function buildStructuredMetaModel(question, meta, helpers) {
  const rawTool = String(meta.tool_name || meta.operation || "").trim();
  const details = extractReasonDetails(meta.reason || "", rawTool, false);
  const refined = refineTargetAndReason(meta.path_hint || "", details.reason, details.fileChecks);
  return {
    structured: true,
    toolLabel: rawTool ? helpers.toolName(rawTool) : "",
    summary: formatMetaSummary(meta, helpers),
    targetPaths: refined.targetPaths,
    reason: refined.reason,
    command: details.command,
    commandLang: details.commandLang,
    fileChecks: refined.fileChecks,
    note: helpers.t("workbenchChat.permissionConfirmExact", "Please confirm whether to allow this exact operation."),
    sessionHint: resolveSessionHint(question.options, helpers.t),
    fallbackText: "",
  };
}

function buildLegacyTextModel(question, helpers) {
  const cleaned = stripPermissionEmoji(question.text || "").replace(/\r\n/g, "\n").trim();
  const { body, footer } = splitLegacyFooter(cleaned.split("\n"));
  const parsed = parseLegacyFields(body);
  const details = extractReasonDetails(parsed.rawReason, parsed.rawTool, true);
  const refined = refineTargetAndReason(parsed.rawTarget, details.reason, details.fileChecks);
  const hasStructured = Boolean(
    parsed.rawTool || refined.targetPaths.length || refined.reason || details.command || refined.fileChecks.length
  );
  if (!hasStructured) {
    return {
      structured: false,
      toolLabel: "",
      summary: "",
      targetPaths: [],
      reason: "",
      command: "",
      commandLang: "",
      fileChecks: [],
      note: "",
      sessionHint: "",
      fallbackText: cleaned,
    };
  }
  return {
    structured: true,
    toolLabel: parsed.rawTool ? helpers.toolName(parsed.rawTool) : "",
    summary: parsed.summary,
    targetPaths: refined.targetPaths,
    reason: refined.reason,
    command: details.command,
    commandLang: details.commandLang,
    fileChecks: refined.fileChecks,
    note: footer[0] || helpers.t("workbenchChat.permissionConfirmExact", "Please confirm whether to allow this exact operation."),
    sessionHint: footer.slice(1).join(" ").trim() || resolveSessionHint(question.options, helpers.t),
    fallbackText: "",
  };
}

export function buildPermissionCardModel(pending, rawHelpers = {}) {
  const helpers = {
    t: typeof rawHelpers.t === "function" ? rawHelpers.t : (_k, fallback) => fallback,
    toolName: typeof rawHelpers.toolName === "function" ? rawHelpers.toolName : (id) => String(id || ""),
    lang: rawHelpers.lang || "en",
  };
  const question = pending && typeof pending === "object" ? pending : {};
  const meta = question.meta && typeof question.meta === "object" ? question.meta : null;
  if (meta && (meta.operation || meta.tool_name)) {
    return buildStructuredMetaModel(question, meta, helpers);
  }
  return buildLegacyTextModel(question, helpers);
}

export function cleanPermissionPlainText(text) {
  const cleaned = stripPermissionEmoji(text).replace(/\r\n/g, "\n");
  return cleaned.replace(/`{3,}[^\n`]*\n([\s\S]*?)\n`{3,}/g, "$1").trim();
}
