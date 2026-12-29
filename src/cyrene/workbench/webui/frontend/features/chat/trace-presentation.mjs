// Pure tool-trace normalization, image/file extraction, and collapsed summary helpers.

const IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp|bmp|svg)$/i;
const UPLOAD_PREFIX_RE = /^[0-9a-f]{32}_/i;
const SNAPSHOT_URL_RE = /attachment_cache[\\/]snapshots[\\/]([A-Za-z0-9_.-]+\.(?:png|jpe?g|gif|webp))/i;
const UPLOAD_PATH_RE = /webui_uploads[\\/]([A-Za-z0-9_.-]+)/i;

function parseMaybeJson(value) {
  if (value && typeof value === "object") return value;
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed || (trimmed[0] !== "{" && trimmed[0] !== "[")) return null;
  try {
    const parsed = JSON.parse(trimmed);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch (_) {
    return null;
  }
}

function normalizeToolName(raw) {
  return String(raw || "")
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1_$2")
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

function cleanDisplayFilename(rawPath) {
  const normalized = String(rawPath || "").replace(/\\/g, "/").replace(/\/+$/, "");
  const base = normalized.split("/").pop() || "";
  return base.replace(UPLOAD_PREFIX_RE, "") || base;
}

function shortenDirectory(rawPath) {
  const normalized = String(rawPath || "").replace(/\\/g, "/").replace(/\/+$/, "");
  const idx = normalized.lastIndexOf("/");
  if (idx <= 0) return "";
  let dir = normalized.slice(0, idx);
  const wsIdx = dir.lastIndexOf("/workspace/");
  if (wsIdx >= 0) dir = dir.slice(wsIdx + "/workspace/".length);
  const parts = dir.split("/").filter(Boolean);
  return parts.length > 3 ? parts.slice(-3).join("/") : parts.join("/");
}

function formatByteSize(bytes) {
  const num = Number(bytes);
  if (!Number.isFinite(num) || num <= 0) return "";
  if (num >= 1024 * 1024) return (num / (1024 * 1024)).toFixed(1) + " MB";
  if (num >= 1024) return Math.round(num / 1024) + " KB";
  return num + " B";
}

function extractUrlHost(rawUrl) {
  const text = String(rawUrl || "").trim();
  if (!text) return "";
  try {
    return new URL(text).hostname.replace(/^www\./, "");
  } catch (_) {
    return text.replace(/^https?:\/\//i, "").split("/")[0].slice(0, 48);
  }
}

function firstCommandLine(command) {
  const lines = String(command || "").split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  return lines[0] || "";
}

function unwrapLegacyPreviewTool(rawTool, previewText) {
  if (!previewText) return null;
  const invokeMatch = previewText.match(/^invoke,\s*([A-Za-z0-9_.-]+)/);
  if (invokeMatch) return { tool: invokeMatch[1] };
  if (/^describe\b/.test(previewText) && /_tools$|^toolbox$/.test(rawTool)) return { tool: "toolbox.describe" };
  if (/^list\b/.test(previewText) && /_tools$|^toolbox$/.test(rawTool)) return { tool: "toolbox.list" };
  return null;
}

function unwrapToolboxInvocation(raw, parsedInput, previewText) {
  const op = String(parsedInput.operation || "").trim().toLowerCase();
  const innerName = typeof parsedInput.name === "string" ? parsedInput.name.trim() : "";
  if (op === "invoke" && innerName) {
    return { tool: innerName, args: parseMaybeJson(parsedInput.arguments) || {} };
  }
  if (op === "list" || op === "describe") return { tool: "toolbox." + op, args: parsedInput };
  const legacy = unwrapLegacyPreviewTool(raw, previewText);
  return legacy ? { tool: legacy.tool, args: parsedInput } : { tool: raw, args: parsedInput };
}

export function resolveToolInvocation(entry) {
  const raw = String(entry?.tool || entry?.text || "").trim();
  const parsedInput = parseMaybeJson(entry?.input) || {};
  const previewText = String(entry?.preview || "").trim();
  const rawNorm = normalizeToolName(raw);
  let resolved = { tool: raw, args: parsedInput };
  if (rawNorm === "toolbox") {
    resolved = unwrapToolboxInvocation(raw, parsedInput, previewText);
  } else if (/_tools$/.test(rawNorm)) {
    const legacy = unwrapLegacyPreviewTool(raw, previewText);
    if (legacy) resolved = { tool: legacy.tool, args: parsedInput };
  }
  return { rawTool: raw, effectiveTool: resolved.tool, normalized: normalizeToolName(resolved.tool), args: resolved.args, previewText };
}

function regexGroup(text, pattern) {
  const match = text.match(pattern);
  return match ? match[1].trim() : "";
}

function uploadUrlFromPath(rawPath) {
  const id = regexGroup(String(rawPath || ""), UPLOAD_PATH_RE);
  return id ? "/api/workbench/uploads/" + encodeURIComponent(id) : "";
}

function positiveInt(value) {
  const num = Number(value);
  return Number.isFinite(num) && num > 0 ? Math.round(num) : null;
}

function imageFormatFrom(explicit, filename) {
  const raw = explicit || String(filename || "").split(".").pop() || "PNG";
  return String(raw).toUpperCase();
}

function extractImageFromPreviewString(previewText, fallbackPath) {
  if (!/_cyrene_image_observation|['"]?kind['"]?\s*:\s*['"]?image\b/i.test(previewText)) return null;
  const snapId = regexGroup(previewText, SNAPSHOT_URL_RE);
  const matchedPath = regexGroup(previewText, /source_path['"]?\s*:\s*['"]?([^'",}\n]+)/)
    || regexGroup(previewText, /\bpath['"]?\s*:\s*['"]?([^'",}\n]+)/);
  const sourcePath = matchedPath || String(fallbackPath || "").trim();
  const url = snapId ? "/api/workbench/tool-snapshots/" + encodeURIComponent(snapId) : uploadUrlFromPath(sourcePath);
  const name = cleanDisplayFilename(sourcePath || snapId || "image.png") || "image.png";
  return {
    url,
    name,
    path: sourcePath,
    format: imageFormatFrom(regexGroup(previewText, /format['"]?\s*:\s*['"]?([A-Za-z0-9]+)/i), name),
    width: positiveInt(regexGroup(previewText, /(?:original_)?width['"]?\s*:\s*(\d+)/i)),
    height: positiveInt(regexGroup(previewText, /(?:original_)?height['"]?\s*:\s*(\d+)/i)),
    mimeType: "image/png",
  };
}

function extractSendFileAttachment(entry) {
  const parsed = parseMaybeJson(entry?.output) || parseMaybeJson(entry?.preview);
  const att = parsed?.attachment;
  return att && typeof att === "object" && (att.url || att.name) ? att : null;
}

function imageFromObservation(obs, fallbackPath) {
  const snapId = String(obs.snapshotId || "");
  const url = String(obs.url || (snapId ? "/api/workbench/tool-snapshots/" + encodeURIComponent(snapId) : ""));
  if (!url) return null;
  const sourcePath = String(obs.path || fallbackPath || "");
  const name = cleanDisplayFilename(obs.name || sourcePath || snapId) || "image.png";
  return {
    url,
    name,
    path: sourcePath,
    format: imageFormatFrom(obs.format, name),
    width: positiveInt(obs.width),
    height: positiveInt(obs.height),
    mimeType: String(obs.mimeType || "image/png"),
  };
}

function imageFromSendFile(entry, inv) {
  const att = extractSendFileAttachment(entry);
  if (!att) return null;
  const isImage = att.kind === "image" || IMAGE_EXT_RE.test(String(att.name || ""));
  if (!isImage) return null;
  const name = cleanDisplayFilename(att.name || inv.args?.name || inv.args?.path || "image.png");
  return {
    url: String(att.url || ""),
    name,
    path: String(inv.args?.path || att.name || ""),
    format: imageFormatFrom("", name),
    width: positiveInt(att.width),
    height: positiveInt(att.height),
    mimeType: String(att.content_type || "image/png"),
    tagKey: "sent",
  };
}

function imageFromReadPath(entry, inv) {
  const sourcePath = String(inv.args?.path || "");
  if (inv.normalized !== "read" || !IMAGE_EXT_RE.test(sourcePath)) return null;
  const loc = Array.isArray(entry?.presentation?.locations) ? entry.presentation.locations[0] : null;
  const name = cleanDisplayFilename(sourcePath);
  return {
    url: uploadUrlFromPath(sourcePath) || buildProjectFileUrl(loc),
    name,
    path: sourcePath,
    format: imageFormatFrom("", name),
    width: null,
    height: null,
    mimeType: "image/png",
  };
}

export function extractTraceImage(entry, invocation) {
  const inv = invocation || resolveToolInvocation(entry);
  if (entry?.imageObservation && typeof entry.imageObservation === "object") {
    const direct = imageFromObservation(entry.imageObservation, inv.args?.path);
    if (direct) return direct;
  }
  if (inv.normalized === "send_file" || inv.normalized === "delivery_send_file") {
    const sent = imageFromSendFile(entry, inv);
    if (sent) return sent;
  }
  return extractImageFromPreviewString(inv.previewText, inv.args?.path) || imageFromReadPath(entry, inv);
}

export function buildProjectFileUrl(location) {
  if (!location || !location.projectId || !location.path) return "";
  const rel = String(location.path).replace(/\\/g, "/");
  const encoded = rel.split("/").filter(Boolean).map(encodeURIComponent).join("/");
  return encoded ? "/api/projects/" + encodeURIComponent(String(location.projectId)) + "/files/content/" + encoded : "";
}

const FILE_TILE_RULES = [
  ["blue", "code", ["js", "jsx", "ts", "tsx", "css", "scss", "html", "vue", "svelte", "swift", "kt", "java", "go", "rs", "c", "cpp", "h"]],
  ["green", "code", ["py", "sh", "bash", "zsh", "sql", "csv", "tsv", "xlsx", "xls"]],
  ["amber", "json", ["json", "yaml", "yml", "toml", "xml", "ini", "env"]],
  ["purple", "doc", ["md", "mdx", "txt", "rst", "doc", "docx", "tex"]],
  ["red", "pdf", ["pdf"]],
  ["teal", "cube", ["step", "stp", "stl", "obj", "glb", "gltf", "dxf", "dwg"]],
];

export function fileTileMeta(filename) {
  const ext = String(filename || "").split(".").pop().toLowerCase();
  const hit = FILE_TILE_RULES.find(rule => rule[2].includes(ext));
  return hit ? { tone: hit[0], icon: hit[1] } : { tone: "slate", icon: "doc" };
}

function fileReadLineRange(args) {
  const start = positiveInt(args?.start_line);
  const end = positiveInt(args?.end_line);
  if (start && end && end >= start) return "L" + start + "–" + end;
  return start ? "L" + start + "+" : "";
}

function extractFileTag(norm, inv, att, t) {
  if (norm === "read") return fileReadLineRange(inv.args);
  if (norm === "edit") {
    const rawCount = regexGroup(inv.previewText, /替换次数[：:]\s*(\d+)/) || regexGroup(inv.previewText, /(\d+)\s+replacements?/i);
    const count = Array.isArray(inv.args?.edits) ? inv.args.edits.length : positiveInt(rawCount);
    return count ? t("workbenchChat.traceFile.replaced", "Replaced {n}", { n: count }) : "";
  }
  if (norm === "write") return t("workbenchChat.traceFile.written", "Written");
  if (norm === "send_file" || norm === "delivery_send_file") return t("workbenchChat.traceFile.sent", "Sent");
  if (norm === "analyze_attachment") return formatByteSize(parseMaybeJson(inv.previewText)?.size || att?.size);
  return "";
}

function extractLegacyFilePath(inv) {
  if (inv.args?.path) return String(inv.args.path);
  const first = inv.previewText.split(",")[0].trim();
  if (/^Wrote\s+/i.test(first)) return first.replace(/^Wrote\s+/i, "").trim();
  if (/^已编辑\s+/.test(first)) return first.replace(/^已编辑\s+/, "").replace(/。.*$/, "").trim();
  return first && !first.includes("\n") && /[./\\]/.test(first) && first.length < 220 ? first : "";
}

const FILE_TOOLS = new Set(["read", "edit", "write", "analyze_attachment", "send_file", "delivery_send_file"]);

function resolveFileLocation(entry) {
  const locs = entry?.presentation?.locations;
  return Array.isArray(locs) ? locs[0] : null;
}

function resolveFileFullPath(inv, loc, att) {
  return String(inv.args?.path || loc?.path || att?.name || extractLegacyFilePath(inv) || "").trim();
}

function resolveFileSizeLabel(att, previewText) {
  const bytes = att?.size ?? parseMaybeJson(previewText)?.size;
  return formatByteSize(bytes);
}

function resolveFileUrl(att, fullPath, loc) {
  return String(att?.url || uploadUrlFromPath(fullPath) || buildProjectFileUrl(loc));
}

function resolveFileAttachment(norm, entry) {
  return (norm === "send_file" || norm === "delivery_send_file") ? extractSendFileAttachment(entry) : null;
}

export function extractTraceFile(entry, invocation, t = (_k, fb) => fb) {
  const inv = invocation || resolveToolInvocation(entry);
  if (!FILE_TOOLS.has(inv.normalized) || extractTraceImage(entry, inv)) return null;
  const att = resolveFileAttachment(inv.normalized, entry);
  const loc = resolveFileLocation(entry);
  const fullPath = resolveFileFullPath(inv, loc, att);
  if (!fullPath) return null;
  const name = cleanDisplayFilename(att?.name || inv.args?.name || fullPath) || "file";
  const tile = fileTileMeta(name);
  const relPath = String(loc?.path || fullPath);
  return {
    name,
    path: relPath,
    fullPath,
    dir: shortenDirectory(relPath) || resolveFileSizeLabel(att, inv.previewText),
    url: resolveFileUrl(att, fullPath, loc),
    projectId: loc?.projectId ? String(loc.projectId) : "",
    contentType: String(att?.content_type || ""),
    tag: extractFileTag(inv.normalized, inv, att, t),
    tone: tile.tone,
    tileIcon: tile.icon,
  };
}

const TOOL_SPEC_TABLE = {
  read: { icon: "read", done: ["workbenchChat.traceAction.read", "Read file"], live: ["workbenchChat.traceLive.read", "Reading file"], fail: ["workbenchChat.traceFail.read", "Failed to read file"] },
  edit: { icon: "edit", done: ["workbenchChat.traceAction.edited", "Edited file"], live: ["workbenchChat.traceLive.edited", "Editing file"], fail: ["workbenchChat.traceFail.edited", "Failed to edit file"] },
  write: { icon: "write", done: ["workbenchChat.traceAction.wrote", "Wrote file"], live: ["workbenchChat.traceLive.wrote", "Writing file"], fail: ["workbenchChat.traceFail.wrote", "Failed to write file"] },
  bash: { icon: "command", done: ["workbenchChat.traceAction.command", "Ran command"], live: ["workbenchChat.traceLive.command", "Running command"], fail: ["workbenchChat.traceFail.command", "Command failed"] },
  grep: { icon: "search", done: ["workbenchChat.traceAction.grep", "Searched content"], live: ["workbenchChat.traceLive.grep", "Searching content"] },
  glob: { icon: "search", done: ["workbenchChat.traceAction.glob", "Found files"], live: ["workbenchChat.traceLive.glob", "Finding files"] },
  web_search: { icon: "search", done: ["workbenchChat.traceAction.webSearch", "Searched web"], live: ["workbenchChat.traceLive.webSearch", "Searching web"], prose: true },
  web_fetch: { icon: "browser", done: ["workbenchChat.traceAction.webFetch", "Fetched page"], live: ["workbenchChat.traceLive.webFetch", "Fetching page"] },
  analyze_attachment: { icon: "read", done: ["workbenchChat.traceAction.analyzeAttachment", "Analyzed attachment"], live: ["workbenchChat.traceLive.analyzeAttachment", "Analyzing attachment"] },
  send_file: { icon: "write", done: ["workbenchChat.traceAction.sentFile", "Sent file"], live: ["workbenchChat.traceLive.sentFile", "Sending file"] },
  delivery_send_file: { icon: "write", done: ["workbenchChat.traceAction.sentFile", "Sent file"], live: ["workbenchChat.traceLive.sentFile", "Sending file"] },
  browser_navigate: { icon: "browser", done: ["workbenchChat.traceAction.browserNavigate", "Opened page"], live: ["workbenchChat.traceLive.browserNavigate", "Opening page"] },
  browser_open_file: { icon: "browser", done: ["workbenchChat.traceAction.browserOpenFile", "Opened local page"], live: ["workbenchChat.traceLive.browserOpenFile", "Opening local page"] },
  browser_screenshot: { icon: "browser", done: ["workbenchChat.traceAction.browserScreenshot", "Captured page"], live: ["workbenchChat.traceLive.browserScreenshot", "Capturing page"], prose: true },
  browser_snapshot: { icon: "browser", done: ["workbenchChat.traceAction.browserSnapshot", "Inspected page"], live: ["workbenchChat.traceLive.browserSnapshot", "Inspecting page"] },
  browser_click: { icon: "browser", done: ["workbenchChat.traceAction.browserClick", "Clicked page"], live: ["workbenchChat.traceLive.browserClick", "Clicking page"] },
  browser_click_ref: { icon: "browser", done: ["workbenchChat.traceAction.browserClick", "Clicked page"], live: ["workbenchChat.traceLive.browserClick", "Clicking page"] },
  browser_click_at: { icon: "browser", done: ["workbenchChat.traceAction.browserClick", "Clicked page"], live: ["workbenchChat.traceLive.browserClick", "Clicking page"] },
  browser_click_text: { icon: "browser", done: ["workbenchChat.traceAction.browserClick", "Clicked page"], live: ["workbenchChat.traceLive.browserClick", "Clicking page"] },
  browser_type: { icon: "browser", done: ["workbenchChat.traceAction.browserType", "Typed in page"], live: ["workbenchChat.traceLive.browserType", "Typing in page"] },
  browser_type_ref: { icon: "browser", done: ["workbenchChat.traceAction.browserType", "Typed in page"], live: ["workbenchChat.traceLive.browserType", "Typing in page"] },
  cyrene_ui_snapshot: { icon: "desktop", done: ["workbenchChat.traceAction.uiSnapshot", "Inspected UI"], live: ["workbenchChat.traceLive.uiSnapshot", "Inspecting UI"] },
  cyrene_ui_click: { icon: "desktop", done: ["workbenchChat.traceAction.uiClick", "Clicked UI element"], live: ["workbenchChat.traceLive.uiClick", "Clicking UI element"] },
  cyrene_ui_type: { icon: "desktop", done: ["workbenchChat.traceAction.uiType", "Typed in UI"], live: ["workbenchChat.traceLive.uiType", "Typing in UI"] },
  app_use: { icon: "desktop", done: ["workbenchChat.traceAction.desktop", "Operated desktop app"], live: ["workbenchChat.traceLive.desktop", "Operating desktop app"] },
  card_create: { icon: "layers", done: ["workbenchChat.traceAction.cardCreate", "Created card"], live: ["workbenchChat.traceLive.cardCreate", "Creating card"], prose: true },
  card_update: { icon: "layers", done: ["workbenchChat.traceAction.cardUpdate", "Updated card"], live: ["workbenchChat.traceLive.cardUpdate", "Updating card"], prose: true },
  card_get: { icon: "layers", done: ["workbenchChat.traceAction.cardGet", "Read card"], live: ["workbenchChat.traceLive.cardGet", "Reading card"] },
  card_list: { icon: "layers", done: ["workbenchChat.traceAction.cardList", "Listed cards"], live: ["workbenchChat.traceLive.cardList", "Listing cards"] },
  card_archive: { icon: "layers", done: ["workbenchChat.traceAction.cardArchive", "Archived card"], live: ["workbenchChat.traceLive.cardArchive", "Archiving card"], prose: true },
  task_start: { icon: "planning", done: ["workbenchChat.traceAction.taskStart", "Started task"], live: ["workbenchChat.traceLive.taskStart", "Starting task"], prose: true },
  task_update: { icon: "planning", done: ["workbenchChat.traceAction.taskUpdate", "Updated task"], live: ["workbenchChat.traceLive.taskUpdate", "Updating task"], prose: true },
  task_inspect: { icon: "planning", done: ["workbenchChat.traceAction.taskInspect", "Checked task"], live: ["workbenchChat.traceLive.taskInspect", "Checking task"], prose: true },
  task_list: { icon: "planning", done: ["workbenchChat.traceAction.taskList", "Listed tasks"], live: ["workbenchChat.traceLive.taskList", "Listing tasks"] },
  task_stop: { icon: "planning", done: ["workbenchChat.traceAction.taskStop", "Stopped task"], live: ["workbenchChat.traceLive.taskStop", "Stopping task"] },
  task_answer_question: { icon: "planning", done: ["workbenchChat.traceAction.taskAnswer", "Answered task"], live: ["workbenchChat.traceLive.taskAnswer", "Answering task"] },
  search_context: { icon: "memory", done: ["workbenchChat.traceAction.searchContext", "Searched context"], live: ["workbenchChat.traceLive.searchContext", "Searching context"], prose: true },
  switch_context: { icon: "memory", done: ["workbenchChat.traceAction.switchContext", "Switched context"], live: ["workbenchChat.traceLive.switchContext", "Switching context"], prose: true },
  edit_context_catalog: { icon: "memory", done: ["workbenchChat.traceAction.editContext", "Organized contexts"], live: ["workbenchChat.traceLive.editContext", "Organizing contexts"] },
  append_context: { icon: "memory", done: ["workbenchChat.traceAction.appendContext", "Saved context note"], live: ["workbenchChat.traceLive.appendContext", "Saving context note"] },
  unload_context: { icon: "memory", done: ["workbenchChat.traceAction.unloadContext", "Closed context"], live: ["workbenchChat.traceLive.unloadContext", "Closing context"] },
  load_context: { icon: "memory", done: ["workbenchChat.traceAction.loadContext", "Loaded context"], live: ["workbenchChat.traceLive.loadContext", "Loading context"] },
  replace_context: { icon: "memory", done: ["workbenchChat.traceAction.editContext", "Updated context"], live: ["workbenchChat.traceLive.editContext", "Organizing contexts"] },
  boost_dispatch: { icon: "subagent", done: ["workbenchChat.traceAction.boostDispatch", "Dispatched team"], live: ["workbenchChat.traceLive.boostDispatch", "Dispatching team"], prose: true },
  boost_steer: { icon: "subagent", done: ["workbenchChat.traceAction.boostSteer", "Guided agent"], live: ["workbenchChat.traceLive.boostSteer", "Guiding agent"] },
  boost_ask: { icon: "subagent", done: ["workbenchChat.traceAction.boostAsk", "Asked agent"], live: ["workbenchChat.traceLive.boostAsk", "Asking agent"] },
  boost_inspect: { icon: "subagent", done: ["workbenchChat.traceAction.boostInspect", "Checked agent"], live: ["workbenchChat.traceLive.boostInspect", "Checking agent"] },
  boost_control: { icon: "subagent", done: ["workbenchChat.traceAction.boostControl", "Controlled task"], live: ["workbenchChat.traceLive.boostControl", "Controlling task"] },
  boost_deliver: { icon: "subagent", done: ["workbenchChat.traceAction.boostDeliver", "Delivered result"], live: ["workbenchChat.traceLive.boostDeliver", "Delivering result"] },
  spawn_subagent: { icon: "subagent", done: ["workbenchChat.traceAction.spawnSubagent", "Started subagent"], live: ["workbenchChat.traceLive.spawnSubagent", "Starting subagent"] },
  query_round: { icon: "subagent", done: ["workbenchChat.traceAction.queryRound", "Checked subagents"], live: ["workbenchChat.traceLive.queryRound", "Checking subagents"] },
  send_agent_message: { icon: "subagent", done: ["workbenchChat.traceAction.sendAgentMsg", "Messaged subagent"], live: ["workbenchChat.traceLive.sendAgentMsg", "Messaging subagent"] },
  save_project_memory: { icon: "memory", done: ["workbenchChat.traceAction.saveMemory", "Saved memory"], live: ["workbenchChat.traceLive.saveMemory", "Saving memory"], prose: true },
  retire_project_memory: { icon: "memory", done: ["workbenchChat.traceAction.updateMemory", "Updated memory"], live: ["workbenchChat.traceLive.updateMemory", "Updating memory"] },
  search_library: { icon: "knowledge", done: ["workbenchChat.traceAction.searchLibrary", "Searched library"], live: ["workbenchChat.traceLive.searchLibrary", "Searching library"], prose: true },
  search_knowledge: { icon: "knowledge", done: ["workbenchChat.traceAction.searchKnowledge", "Searched knowledge"], live: ["workbenchChat.traceLive.searchKnowledge", "Searching knowledge"], prose: true },
  list_knowledge_documents: { icon: "knowledge", done: ["workbenchChat.traceAction.listKnowledge", "Listed knowledge"], live: ["workbenchChat.traceLive.listKnowledge", "Listing knowledge"] },
  wttr_current: { icon: "tool", done: ["workbenchChat.traceAction.weather", "Checked weather"], live: ["workbenchChat.traceLive.weather", "Checking weather"], prose: true },
  wttr_forecast: { icon: "tool", done: ["workbenchChat.traceAction.weather", "Checked weather"], live: ["workbenchChat.traceLive.weather", "Checking weather"], prose: true },
  wttr_summary: { icon: "tool", done: ["workbenchChat.traceAction.weather", "Checked weather"], live: ["workbenchChat.traceLive.weather", "Checking weather"], prose: true },
  schedule_create: { icon: "planning", done: ["workbenchChat.traceAction.scheduleCreate", "Created schedule"], live: ["workbenchChat.traceLive.scheduleCreate", "Creating schedule"] },
  schedule_cancel: { icon: "planning", done: ["workbenchChat.traceAction.scheduleCancel", "Cancelled schedule"], live: ["workbenchChat.traceLive.scheduleCancel", "Cancelling schedule"] },
  plugin_reload: { icon: "system", done: ["workbenchChat.traceAction.pluginReload", "Reloaded plugin"], live: ["workbenchChat.traceLive.pluginReload", "Reloading plugin"] },
  plugin_validate: { icon: "system", done: ["workbenchChat.traceAction.pluginValidate", "Validated plugin"], live: ["workbenchChat.traceLive.pluginValidate", "Validating plugin"] },
  ask_user: { icon: "delivery", done: ["workbenchChat.traceAction.askUser", "Asked you"], live: ["workbenchChat.traceLive.askUser", "Asking you"], prose: true },
  read_tool_result: { icon: "read", done: ["workbenchChat.traceAction.readResult", "Read full result"], live: ["workbenchChat.traceLive.readResult", "Reading full result"] },
  toolbox_list: { icon: "tool", done: ["workbenchChat.traceAction.listedTools", "Listed tools"], live: ["workbenchChat.traceLive.listedTools", "Listing tools"] },
  toolbox_describe: { icon: "tool", done: ["workbenchChat.traceAction.inspectedTool", "Inspected tool"], live: ["workbenchChat.traceLive.inspectedTool", "Inspecting tool"] },
};

const TARGET_EXTRACTORS = {
  bash: (entry, inv) => firstCommandLine(inv.args.command || entry?.command || inv.previewText),
  web_fetch: (_e, inv) => extractUrlHost(inv.args.url || inv.previewText),
  browser_navigate: (_e, inv) => extractUrlHost(inv.args.url || inv.previewText),
  browser_open_file: (_e, inv) => cleanDisplayFilename(inv.args.path || inv.args.url || ""),
  browser_screenshot: (_e, inv) => regexGroup(inv.previewText, /标题[：:]\s*([^\n]+)/).slice(0, 48),
  card_create: (_e, inv) => String(inv.args.spec?.title || "").trim().slice(0, 48),
  card_update: (_e, inv) => String(inv.args.changes?.title || "").trim().slice(0, 48),
  card_list: (_e, inv) => String(inv.args.scope || ""),
  task_inspect: (_e, inv) => regexGroup(inv.previewText, /title:\s*([^,\n]+)/).slice(0, 48),
  boost_steer: (_e, inv) => (Array.isArray(inv.args.targets) ? inv.args.targets.join(", ") : ""),
  boost_inspect: (_e, inv) => String(inv.args.task_key || ""),
  boost_control: (_e, inv) => String(inv.args.task_key || ""),
  boost_ask: (_e, inv) => regexGroup(inv.previewText, /routed_to['"]?\s*:\s*['"]([^'"]+)/),
  toolbox_describe: (_e, inv) => String(inv.args.name || (Array.isArray(inv.args.names) ? inv.args.names[0] : "") || ""),
};

const SCALAR_TARGET_KEYS = ["query", "pattern", "title", "agent_id", "to", "city", "text", "path"];

function extractToolTarget(entry, inv, img, file) {
  if (img) return img.name;
  if (file) return file.name;
  const specific = TARGET_EXTRACTORS[inv.normalized];
  if (specific) return specific(entry, inv);
  const key = SCALAR_TARGET_KEYS.find(name => inv.args[name]);
  return key ? String(inv.args[key]).replace(/\s+/g, " ").trim().slice(0, 60) : "";
}

export function isEntryFailed(entry) {
  const status = String(entry?.status || "").trim().toLowerCase();
  const isBash = normalizeToolName(entry?.tool || entry?.text) === "bash";
  return Boolean(entry?.failed)
    || ["failed", "error", "failure", "expired", "cancelled"].includes(status)
    || (isBash && Number.isInteger(entry?.exitCode) && entry.exitCode !== 0);
}

function summarizePermissionEntry(entry, t) {
  const failed = isEntryFailed(entry);
  const verb = failed
    ? t("workbenchChat.traceAction.permissionDenied", "Permission denied")
    : t("workbenchChat.traceAction.permissionApproved", "Permission approved");
  return { verb, target: "", iconKind: "permission", failed, quiet: !failed, hasDetails: Boolean(String(entry?.preview || "").trim()) };
}

function summarizeImageAction(inv, target, running, failed, t) {
  if (inv.normalized === "send_file" || inv.normalized === "delivery_send_file") {
    const verb = running
      ? t("workbenchChat.traceLive.sentImage", "Sending image")
      : t("workbenchChat.traceAction.sentImage", "Sent image");
    return { verb, target, iconKind: "artifact", failed, running, hasDetails: true };
  }
  const verb = running
    ? t("workbenchChat.traceLive.readImage", "Reading image")
    : t("workbenchChat.traceAction.readImage", "Read image");
  return { verb, target, iconKind: "artifact", failed, running, hasDetails: true };
}

function pickSpecLabel(spec, running, failed, t) {
  const pair = failed && spec.fail ? spec.fail : (running && spec.live ? spec.live : spec.done);
  return t(pair[0], pair[1]);
}

function resolveFallbackVerb(inv, localizeToolName, t) {
  const localized = localizeToolName ? localizeToolName(inv.effectiveTool) : inv.effectiveTool;
  return localized || t("workbenchChat.toolFallback", "Tool");
}

function resolveBashFailBadge(entry, inv, failed) {
  if (inv.normalized !== "bash" || !failed || !Number.isInteger(entry?.exitCode)) return "";
  return "exit " + entry.exitCode;
}

function isEntryRunning(entry, live) {
  return Boolean(live) && String(entry?.status || "").trim().toLowerCase() === "running";
}

function buildGenericToolSummary(entry, inv, img, target, running, failed, t, localizeToolName) {
  const badge = resolveBashFailBadge(entry, inv, failed);
  const spec = TOOL_SPEC_TABLE[inv.normalized];
  const quiet = inv.normalized === "toolbox_list" && !failed;
  return {
    verb: spec ? pickSpecLabel(spec, running, failed, t) : resolveFallbackVerb(inv, localizeToolName, t),
    target,
    proseTarget: Boolean(spec?.prose),
    iconKind: img ? "artifact" : (spec?.icon || "tool"),
    badge,
    badgeTone: badge ? "err" : "",
    failed,
    running,
    quiet,
    hasDetails: !quiet,
  };
}

export function summarizeSingleTraceEntry(entry, live, t, localizeToolName) {
  const kind = String(entry?.kind || "").toLowerCase();
  if (kind === "permission") return summarizePermissionEntry(entry, t);
  if (kind === "steering") {
    return { verb: t("workbenchChat.traceAction.steering", "Steering"), target: "", iconKind: "tool", hasDetails: Boolean(String(entry?.preview || "").trim()) };
  }
  const inv = resolveToolInvocation(entry);
  const img = extractTraceImage(entry, inv);
  const file = img ? null : extractTraceFile(entry, inv, t);
  const failed = isEntryFailed(entry);
  const running = isEntryRunning(entry, live);
  const target = extractToolTarget(entry, inv, img, file);
  if (img && ["read", "send_file", "delivery_send_file"].includes(inv.normalized)) {
    return summarizeImageAction(inv, target, running, failed, t);
  }
  return buildGenericToolSummary(entry, inv, img, target, running, failed, t, localizeToolName);
}

const HOMOGENEOUS_BATCH_SPECS = {
  read: ["workbenchChat.traceBatch.readFiles", "Read {count} files", "workbenchChat.traceBatchLive.readFiles", "Reading {count} files", "read"],
  edit: ["workbenchChat.traceBatch.editedFiles", "Edited {count} files", "workbenchChat.traceBatchLive.editedFiles", "Editing {count} files", "edit"],
  bash: ["workbenchChat.traceBatch.commands", "Ran {count} commands", "workbenchChat.traceBatchLive.commands", "Running {count} commands", "command"],
};

function batchSpecVerb(spec, running, count, t) {
  return running ? t(spec[2], spec[3], { count }) : t(spec[0], spec[1], { count });
}

function summarizeHomogeneousBatch(entries, firstTarget, suffix, running, failed, t) {
  if (entries.every(item => Boolean(extractTraceImage(item)))) {
    const verb = running
      ? t("workbenchChat.traceBatchLive.readImages", "Reading {count} images", { count: entries.length })
      : t("workbenchChat.traceBatch.readImages", "Read {count} images", { count: entries.length });
    return { verb, target: suffix, iconKind: "artifact", failed, running, hasDetails: true };
  }
  const norms = entries.map(item => resolveToolInvocation(item).normalized);
  const allSame = Boolean(norms[0]) && norms.every(name => name === norms[0]);
  const homo = allSame ? HOMOGENEOUS_BATCH_SPECS[norms[0]] : null;
  if (!homo) return { allSame };
  return { verb: batchSpecVerb(homo, running, entries.length, t), target: norms[0] === "bash" ? firstTarget : suffix, iconKind: homo[4], failed, running, hasDetails: true };
}

function summarizeBatchToolEntries(entries, live, t, localizeToolName) {
  const singles = entries.map(item => summarizeSingleTraceEntry(item, live, t, localizeToolName));
  const failed = singles.some(item => item.failed);
  const running = singles.some(item => item.running);
  const firstTarget = singles.find(item => item.target)?.target || "";
  const suffix = firstTarget ? t("workbenchChat.traceBatch.etc", "{first} etc.", { first: firstTarget }) : "";
  const special = summarizeHomogeneousBatch(entries, firstTarget, suffix, running, failed, t);
  if (special.verb) return special;
  const uniqueVerbs = [...new Set(singles.map(item => item.verb).filter(Boolean))];
  const verb = uniqueVerbs.slice(0, 2).join(t("workbenchChat.traceAction.listSeparator", ", "));
  return {
    verb: verb || t("workbenchChat.traceSummary", "Executed {count} tool calls", { count: entries.length }),
    target: "",
    badge: t("workbenchChat.traceBatch.count", "{count} items", { count: entries.length }),
    badgeTone: failed ? "err" : "",
    iconKind: special.allSame ? singles[0].iconKind : "layers",
    failed,
    running,
    hasDetails: true,
  };
}

export function buildTraceCollapsedSummary(entries, fallback, live, t, localizeToolName) {
  const list = Array.isArray(entries) ? entries : [];
  const visible = list.filter(entry => entry && entry.kind !== "phase1");
  const actionEntries = visible.filter(entry => entry.kind === "tool" || entry.tool || entry.kind === "permission" || entry.kind === "steering");
  if (actionEntries.length === 1) return summarizeSingleTraceEntry(actionEntries[0], live, t, localizeToolName);
  if (actionEntries.length > 1) return summarizeBatchToolEntries(actionEntries, live, t, localizeToolName);
  const phase1 = list.find(entry => entry && entry.kind === "phase1");
  if (phase1) return { verb: String(phase1.text || fallback || t("workbenchChat.phase1Understood", "Understood the request")), target: "", iconKind: "layers", hasDetails: true };
  return { verb: fallback || t("workbenchChat.thinkingProcess", "Thinking process"), target: "", iconKind: "brain", isThinking: true, hasDetails: true };
}

export function buildActivityGroupRunningSummary(runningEntries, thinkingCount, t, localizeToolName) {
  const list = Array.isArray(runningEntries) ? runningEntries : [];
  if (!list.length) {
    return { label: t("workbenchChat.activityGroup.running.thinking", "Thinking"), target: "", proseTarget: false, badge: "", iconKind: "brain" };
  }
  const first = summarizeSingleTraceEntry(list[0], true, t, localizeToolName);
  const count = list.length + (Number(thinkingCount) || 0);
  return {
    label: first.verb,
    target: first.target || "",
    proseTarget: Boolean(first.proseTarget),
    badge: count > 1 ? t("workbenchChat.traceBatch.count", "{count} items", { count }) : "",
    iconKind: first.iconKind || "tool",
  };
}
