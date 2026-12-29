// Structured detail-model builders for expanded tool trace items (6 clean templates).

import {
  extractTraceFile,
  extractTraceImage,
  isEntryFailed,
  resolveToolInvocation,
} from "./trace-presentation.mjs";

function parseJsonSafe(value) {
  if (value && typeof value === "object") return value;
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed || (trimmed[0] !== "{" && trimmed[0] !== "[")) return null;
  try {
    return JSON.parse(trimmed);
  } catch (_) {
    return null;
  }
}

function unescapePyString(text) {
  return String(text || "")
    .replace(/\\n/g, "\n")
    .replace(/\\t/g, "\t")
    .replace(/\\'/g, "'")
    .replace(/\\"/g, '"')
    .replace(/\\\\/g, "\\");
}

function extractBashOutput(entry, previewText) {
  const rawObj = parseJsonSafe(entry?.output) || parseJsonSafe(previewText);
  if (rawObj && typeof rawObj === "object") {
    const out = [rawObj.stdout, rawObj.stderr, rawObj.error].filter(Boolean).join("\n").trim();
    if (out) return out.slice(0, 1200);
  }
  if (/^\{?\s*['"]?exit_code['"]?\s*:/.test(previewText)) {
    const stdoutMatch = previewText.match(/['"]?stdout['"]?\s*:\s*(['"])([\s\S]*?)\1(?:\s*[,}]|$)/);
    const stderrMatch = previewText.match(/['"]?stderr['"]?\s*:\s*(['"])([\s\S]*?)\1(?:\s*[,}]|$)/);
    const parts = [stdoutMatch && unescapePyString(stdoutMatch[2]), stderrMatch && unescapePyString(stderrMatch[2])].filter(Boolean);
    if (parts.length) return parts.join("\n").trim().slice(0, 1200);
    const plainStderr = previewText.match(/stderr:\s*([\s\S]+)/);
    return plainStderr ? plainStderr[1].trim().slice(0, 1200) : "";
  }
  return previewText.slice(0, 1200);
}

function parseWebSearchHits(previewText) {
  const hits = [];
  const blockRe = /\[(\d+)\]\s+([^\n]+)\nURL:\s*([^\s\n]+)/g;
  let match;
  while ((match = blockRe.exec(previewText)) !== null && hits.length < 5) {
    let host = "";
    try { host = new URL(match[3]).hostname.replace(/^www\./, ""); } catch (_) { host = match[3].slice(0, 32); }
    hits.push({ title: match[2].trim(), host, url: match[3].trim() });
  }
  return hits;
}

function parseContextSearchHits(previewText, t) {
  const hits = [];
  const itemRe = /'title':\s*'([^']+)'[^}]*?'archived':\s*(True|False)/g;
  let match;
  while ((match = itemRe.exec(previewText)) !== null && hits.length < 5) {
    hits.push({
      title: match[1].trim(),
      host: match[2] === "True"
        ? t("workbenchChat.traceContext.archived", "Archived")
        : t("workbenchChat.traceContext.active", "Active"),
    });
  }
  return hits;
}

function buildBashDetail(entry, inv, failed, running) {
  const command = String(inv.args?.command || entry?.command || "").trim();
  const exitCode = running ? null : (Number.isInteger(entry?.exitCode) ? entry.exitCode : (failed ? 1 : 0));
  return {
    kind: "command_box",
    command: command || inv.previewText.slice(0, 240),
    exitCode,
    running,
    output: command ? extractBashOutput(entry, inv.previewText) : "",
    failed,
  };
}

function buildCardDetail(inv, t) {
  if (!inv.normalized.startsWith("card_")) return null;
  const a = inv.args || {};
  const title = String(a.spec?.title || a.changes?.title || "").trim();
  const subtitle = String(a.spec?.subtitle || a.changes?.subtitle || "").trim();
  if (!title && !subtitle) return null;
  return {
    kind: "file_card",
    file: {
      name: title || t("workbenchChat.traceCard.defaultTitle", "Assistant card"),
      dir: subtitle,
      tag: a.scope === "home" ? t("workbenchChat.traceCard.home", "Home") : "",
      tone: "purple",
      tileIcon: "layers",
      proseSub: true,
      noOpen: true,
    },
  };
}

function buildTaskDetail(inv, t) {
  if (!inv.normalized.startsWith("task_")) return null;
  const a = inv.args || {};
  const titleMatch = inv.previewText.match(/title:\s*([^,\n]+)/);
  const statusMatch = inv.previewText.match(/status:\s*([A-Za-z_]+)/);
  const title = String(a.title || (titleMatch ? titleMatch[1].trim() : "")).trim();
  const status = statusMatch ? statusMatch[1] : "";
  if (inv.normalized === "task_start" && title) {
    return { kind: "file_card", file: { name: title, dir: status || t("workbenchChat.traceTask.started", "Queued"), tone: "teal", tileIcon: "checklist", proseSub: true, noOpen: true } };
  }
  const body = String(a.message || a.answer || "").trim().slice(0, 220);
  return (title || body) ? { kind: "note_box", title: [status, title].filter(Boolean).join(" · "), body } : null;
}

function buildBoostDetail(inv) {
  if (!inv.normalized.startsWith("boost_")) return null;
  const a = inv.args || {};
  const receiptMatch = inv.previewText.match(/receipt['"]?\s*:\s*['"]([^'"]+)/);
  const title = String(a.title || (receiptMatch ? receiptMatch[1] : "") || a.task_key || "").trim();
  const body = String(a.message || a.question || a.summary || "").trim().slice(0, 240);
  return (title || body) ? { kind: "note_box", title, body } : null;
}

function buildContextDetail(inv, t) {
  if (!inv.normalized.includes("context")) return null;
  if (inv.normalized === "search_context") {
    const hits = parseContextSearchHits(inv.previewText, t);
    if (hits.length) return { kind: "search_box", hits };
  }
  const a = inv.args || {};
  const title = String(a.title || "").trim();
  const body = String(a.summary || a.content || "").trim().slice(0, 240);
  return (title || body) ? { kind: "note_box", title, body } : null;
}

function buildBrowserOrWebDetail(inv) {
  if (inv.normalized === "web_search") {
    const hits = parseWebSearchHits(inv.previewText);
    if (hits.length) return { kind: "search_box", hits };
  }
  if (inv.normalized === "browser_navigate" || inv.normalized === "web_fetch") {
    const titleMatch = inv.previewText.match(/标题[：:]\s*([^\n]+)/);
    const url = String(inv.args?.url || "").trim();
    if (titleMatch || url) return { kind: "note_box", title: titleMatch ? titleMatch[1].trim() : "", body: url };
  }
  return null;
}

function buildSearchCommandDetail(inv, failed, running) {
  if (inv.normalized !== "grep" && inv.normalized !== "glob") return null;
  const q = String(inv.args?.pattern || inv.previewText || "").trim();
  const prefix = inv.normalized === "grep" ? "Grep " : "Glob ";
  return { kind: "command_box", command: prefix + q, exitCode: running ? null : (failed ? 1 : 0), running, output: inv.args?.path ? String(inv.args.path) : "", failed };
}

function cleanFallbackPreview(text) {
  let clean = String(text || "").trim().replace(/^WebSearch returned source evidence[\s\S]*?\n\n/, "");
  if (!clean) return "";
  const parsed = parseJsonSafe(clean);
  const preferred = parsed && (parsed.message || parsed.result || parsed.summary || parsed.error || parsed.receipt);
  if (typeof preferred === "string" && preferred.trim()) return preferred.trim().slice(0, 320);
  return clean.slice(0, 320);
}

const SPECIALIZED_DETAIL_BUILDERS = [buildCardDetail, buildTaskDetail, buildBoostDetail, buildContextDetail, buildBrowserOrWebDetail];

function buildSpecializedDetail(inv, failed, running, t) {
  for (const builder of SPECIALIZED_DETAIL_BUILDERS) {
    const built = builder(inv, t);
    if (built) return { ...built, failed };
  }
  return buildSearchCommandDetail(inv, failed, running);
}

function buildMediaOrFileDetail(entry, inv, failed, running, t) {
  const img = extractTraceImage(entry, inv);
  if (img) {
    const tag = img.tagKey === "sent" ? t("workbenchChat.traceFile.sent", "Sent") : "";
    return { kind: "image_card", image: { ...img, tag, running }, failed };
  }
  const file = extractTraceFile(entry, inv, t);
  return file ? { kind: "file_card", file, failed } : null;
}

function buildFallbackDetail(inv, failed) {
  const fromPreview = cleanFallbackPreview(inv.previewText);
  const fromArgs = String(inv.args?.text || inv.args?.content || inv.args?.task || "").trim().slice(0, 260);
  const body = fromPreview || fromArgs;
  return body ? { kind: "note_box", title: "", body, failed } : { kind: "empty" };
}

export function buildTraceDetailModel(entry, t = (_k, fb) => fb) {
  if (!entry) return { kind: "empty" };
  const failed = isEntryFailed(entry);
  const running = String(entry.status || "").trim().toLowerCase() === "running";
  if (String(entry.kind || "").toLowerCase() === "permission") {
    const body = String(entry.preview || "").trim();
    return body ? { kind: "note_box", title: "", body, failed } : { kind: "empty" };
  }
  const inv = resolveToolInvocation(entry);
  const media = buildMediaOrFileDetail(entry, inv, failed, running, t);
  if (media) return media;
  if (inv.normalized === "bash") return buildBashDetail(entry, inv, failed, running);
  if (inv.normalized === "toolbox_list") return { kind: "empty" };
  return buildSpecializedDetail(inv, failed, running, t) || buildFallbackDetail(inv, failed);
}
