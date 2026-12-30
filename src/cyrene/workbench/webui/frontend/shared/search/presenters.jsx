import { DATA } from "../../platform/data-store.jsx"
import { pluginLocalizedField } from "../../platform/plugins.jsx"
import { workbenchServices } from "../runtime/services.jsx"

var SEARCH_TYPES = [
  { id: "all", labelKey: "search.allTypes" },
  { id: "project", labelKey: "search.type.project" },
  { id: "chat", labelKey: "search.type.chat" },
  { id: "knowledge", labelKey: "search.type.knowledge" },
  { id: "memory", labelKey: "search.type.memory" },
  { id: "schedule", labelKey: "search.type.schedule" },
];

var SEARCH_TYPE_ORDER = ["project", "chat", "knowledge", "memory", "schedule"];

var SEARCH_GROUP_KEYS = {
  project: "search.group.projects",
  chat: "search.group.chats",
  knowledge: "search.group.knowledge",
  memory: "search.group.memory",
  schedule: "search.group.schedule",
};

var SEARCH_COMMANDS = [
  { id: "new-chat", labelKey: "search.command.newChat", hintKey: "search.command.newChatHint", icon: "newChat", cat: "chat", shortcutId: "new-chat", keywords: ["新对话", "对话", "chat", "new chat"] },
  { id: "new-project", labelKey: "search.command.newProject", hintKey: "search.command.newProjectHint", icon: "newProject", cat: "project", keywords: ["新项目", "项目", "project", "new project"] },
  { id: "open-settings", labelKey: "search.command.openSettings", hintKey: "search.command.openSettingsHint", icon: "settings", cat: "setting", shortcutId: "settings", keywords: ["设置", "settings", "偏好"] },
  { id: "open-plugin-registry", labelKey: "search.command.openPluginRegistry", hintKey: "search.command.openPluginRegistryHint", icon: "plugin", cat: "memory", keywords: ["插件中心", "插件", "plugin center", "registry", "Skill", "MCP", "CLI"] },
  { id: "open-shortcuts", labelKey: "search.command.openShortcuts", hintKey: "search.command.openShortcutsHint", icon: "keyboard", cat: "command", keywords: ["快捷键", "shortcuts", "按键"] },
  { id: "toggle-theme", labelKey: "search.command.toggleTheme", hintKey: "search.command.toggleThemeHint", icon: "theme", cat: "schedule", keywords: ["主题", "theme", "深色", "浅色"] },
  { id: "open-budget", labelKey: "search.command.openBudget", hintKey: "search.command.openBudgetHint", icon: "budget", cat: "knowledge", keywords: ["预算", "budget", "额度"] },
  { id: "open-about", labelKey: "search.command.openAbout", hintKey: "search.command.openAboutHint", icon: "about", cat: "setting", keywords: ["关于", "about", "版本", "更新"] },
  { id: "toggle-sidebar", labelKey: "search.command.toggleSidebar", hintKey: "search.command.toggleSidebarHint", icon: "sidebar", cat: "command", shortcutId: "toggle-sidebar", keywords: ["侧边栏", "sidebar", "边栏"] },
];

var IDLE_COMMAND_IDS = ["open-plugin-registry", "open-shortcuts", "toggle-theme", "open-budget"];

var ICON_PATHS = {
  search: [
    React.createElement("circle", { key: "c", cx: "11", cy: "11", r: "7" }),
    React.createElement("path", { key: "p", d: "m20 20-3.5-3.5" }),
  ],
  archive: [
    React.createElement("path", { key: "a", d: "M3 12a9 9 0 1 0 3-6.7L3 8" }),
    React.createElement("path", { key: "b", d: "M3 3v5h5" }),
    React.createElement("path", { key: "c", d: "M12 7v5l3 2" }),
  ],
  spinner: [
    React.createElement("path", { key: "a", d: "M21 12a9 9 0 1 1-6.219-8.56" }),
  ],
  close: [
    React.createElement("path", { key: "a", d: "M18 6 6 18M6 6l12 12" }),
  ],
  back: [
    React.createElement("path", { key: "a", d: "m15 18-6-6 6-6" }),
  ],
  newChat: [
    React.createElement("path", { key: "a", d: "M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z" }),
    React.createElement("path", { key: "b", d: "M12 8.5v5M9.5 11h5" }),
  ],
  newProject: [
    React.createElement("path", { key: "a", d: "M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" }),
    React.createElement("path", { key: "b", d: "M12 11v6M9 14h6" }),
  ],
  settings: [
    React.createElement("circle", { key: "a", cx: "12", cy: "12", r: "3" }),
    React.createElement("path", { key: "b", d: "M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" }),
  ],
  project: [
    React.createElement("path", { key: "a", d: "M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" }),
  ],
  chat: [
    React.createElement("path", { key: "a", d: "M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z" }),
    React.createElement("path", { key: "b", d: "M8 9h8M8 13h5" }),
  ],
  knowledge: [
    React.createElement("path", { key: "a", d: "M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H19a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H6.5a1 1 0 0 1 0-5H20" }),
  ],
  memory: [
    React.createElement("path", { key: "a", d: "M12 3a6 6 0 0 0-6 6c0 2.4 1.4 4.4 3.5 5.4V17a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1v-2.6C16.6 13.4 18 11.4 18 9a6 6 0 0 0-6-6Z" }),
    React.createElement("path", { key: "b", d: "M9.5 21h5" }),
  ],
  schedule: [
    React.createElement("rect", { key: "a", x: "3", y: "4", width: "18", height: "18", rx: "2" }),
    React.createElement("path", { key: "b", d: "M16 2v4M8 2v4M3 10h18" }),
  ],
  command: [
    React.createElement("path", { key: "a", d: "m7 17 5-5-5-5" }),
    React.createElement("path", { key: "b", d: "M13 17h4" }),
  ],
  plugin: [
    React.createElement("rect", { key: "a", x: "3", y: "3", width: "7", height: "7", rx: "1.5" }),
    React.createElement("rect", { key: "b", x: "14", y: "3", width: "7", height: "7", rx: "1.5" }),
    React.createElement("rect", { key: "c", x: "14", y: "14", width: "7", height: "7", rx: "1.5" }),
    React.createElement("rect", { key: "d", x: "3", y: "14", width: "7", height: "7", rx: "1.5" }),
  ],
  keyboard: [
    React.createElement("rect", { key: "a", x: "2", y: "5", width: "20", height: "14", rx: "2.5" }),
    React.createElement("path", { key: "b", d: "M6 9h.01M10 9h.01M14 9h.01M18 9h.01M7 15h10" }),
  ],
  theme: [
    React.createElement("circle", { key: "a", cx: "12", cy: "12", r: "4" }),
    React.createElement("path", { key: "b", d: "M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" }),
  ],
  budget: [
    React.createElement("path", { key: "a", d: "M3 3v18h18" }),
    React.createElement("path", { key: "b", d: "m7 14 4-4 3 3 5-6" }),
  ],
  about: [
    React.createElement("circle", { key: "a", cx: "12", cy: "12", r: "9" }),
    React.createElement("path", { key: "b", d: "M12 16v-4M12 8h.01" }),
  ],
  sidebar: [
    React.createElement("rect", { key: "a", x: "3", y: "4", width: "18", height: "16", rx: "2.5" }),
    React.createElement("path", { key: "b", d: "M9 4v16" }),
  ],
};

function SearchIcon({ name, size, className }) {
  var px = size || 16;
  var paths = ICON_PATHS[name] || ICON_PATHS.search;
  return React.createElement(
    "svg",
    {
      className: className || undefined,
      width: px,
      height: px,
      viewBox: "0 0 24 24",
      fill: "none",
      stroke: "currentColor",
      strokeWidth: "1.85",
      strokeLinecap: "round",
      strokeLinejoin: "round",
      "aria-hidden": "true",
    },
    paths
  );
}

function getSettingsIndex() {
  try {
    return workbenchServices.settingsIndex();
  } catch (e) {
    return null;
  }
}

function getShortcutBadge(shortcutId) {
  if (!shortcutId) return "";
  try {
    var sc = workbenchServices.shortcuts();
    if (!sc || typeof sc.list !== "function") return "";
    var isMac = typeof sc.isMacPlatform === "function" ? sc.isMacPlatform() : false;
    var entry = sc.list().find(function (item) { return item && item.id === shortcutId; });
    if (!entry || !Array.isArray(entry.keys) || !entry.keys.length) return "";
    var glyphs = entry.keys.map(function (token) {
      return typeof sc.shortcutGlyph === "function" ? sc.shortcutGlyph(token, isMac) : token;
    });
    return isMac ? glyphs.join("") : glyphs.join("+");
  } catch (e) {
    return "";
  }
}

function queryMatches(text, q) {
  return String(text || "").toLowerCase().indexOf(q) >= 0;
}

function buildCommandEntry(cmd, t) {
  return {
    kind: "command",
    id: cmd.id,
    label: t(cmd.labelKey),
    hint: cmd.hintKey ? t(cmd.hintKey) : "",
    icon: cmd.icon || "command",
    cat: cmd.cat || "command",
    shortcut: getShortcutBadge(cmd.shortcutId),
  };
}

function getQuickActionEntries(t) {
  return SEARCH_COMMANDS.slice(0, 3).map(function (cmd) {
    return buildCommandEntry(cmd, t);
  });
}

function getIdleCommandEntries(t) {
  return IDLE_COMMAND_IDS.map(function (id) {
    return SEARCH_COMMANDS.find(function (cmd) { return cmd.id === id; });
  }).filter(Boolean).map(function (cmd) {
    return buildCommandEntry(cmd, t);
  });
}

function matchCommands(query, t) {
  var q = query.trim().toLowerCase();
  if (!q) return [];
  return SEARCH_COMMANDS.filter(function (cmd) {
    if (queryMatches(t(cmd.labelKey), q)) return true;
    if (cmd.hintKey && queryMatches(t(cmd.hintKey), q)) return true;
    return (cmd.keywords || []).some(function (kw) { return queryMatches(kw, q); });
  }).map(function (cmd) {
    return buildCommandEntry(cmd, t);
  });
}

function settingTabAvailable(tab, pluginModules) {
  var requirements = {
    search: ["search"], network: ["extensions"], maps: ["map"], models: ["model"], media: ["media"],
    agents: ["soul", "proactive", "skills", "subagent"], voice: ["voice"], channels: ["channels"],
    remote: ["remote"], integrations: ["office", "knowledge"],
  };
  return !requirements[tab] || requirements[tab].some(function (marker) { return pluginModules.indexOf(marker) >= 0; });
}

function settingItemAvailable(item, pluginModules) {
  if (item.id === "setting-agent-proxy") return pluginModules.indexOf("extensions") >= 0;
  if (item.id === "setting-map-provider") return pluginModules.indexOf("map") >= 0;
  if (item.id === "setting-zotero") return pluginModules.indexOf("knowledge") >= 0;
  return true;
}

function matchSettings(query, pluginModules, t) {
  var q = query.trim().toLowerCase();
  var index = getSettingsIndex();
  if (!q || !index) return [];
  var tabs = (index.tabs || []).filter(function (tab) { return settingTabAvailable(tab.id, pluginModules); });
  var items = (index.items || []).filter(function (item) {
    return settingTabAvailable(item.tab, pluginModules) && settingItemAvailable(item, pluginModules);
  });
  var tabsById = {};
  tabs.forEach(function (tab) { tabsById[tab.id] = tab; });
  var itemHits = items.filter(function (item) {
    return queryMatches(t(item.labelKey), q)
      || (item.hintKey && queryMatches(t(item.hintKey), q))
      || (item.keywords || []).some(function (kw) { return queryMatches(kw, q); });
  }).slice(0, 8).map(function (item) {
    var tab = tabsById[item.tab];
    return {
      kind: "setting",
      id: item.id,
      tab: item.tab,
      tabLabel: tab ? t(tab.labelKey) : "",
      label: t(item.labelKey),
      hint: item.hintKey ? t(item.hintKey) : (tab ? t(tab.labelKey) : ""),
    };
  });
  var hitTabIds = {};
  itemHits.forEach(function (item) { hitTabIds[item.tab] = true; });
  var tabHits = tabs.filter(function (tab) {
    return !hitTabIds[tab.id] && queryMatches(t(tab.labelKey), q);
  }).slice(0, 4).map(function (tab) {
    return { kind: "setting", id: null, tab: tab.id, tabLabel: t(tab.labelKey), label: t(tab.labelKey), hint: "" };
  });
  return itemHits.concat(tabHits);
}

function parseTimestamp(value) {
  if (!value) return 0;
  var parsed = Date.parse(value);
  return isNaN(parsed) ? 0 : parsed;
}

function formatRecentTime(value) {
  var ts = parseTimestamp(value);
  if (!ts) return "";
  try {
    return workbenchServices.i18n().formatDate(new Date(ts), { dateStyle: "medium" });
  } catch (e) {
    return "";
  }
}

function buildRecentEntries(projects, recentChatsByProject, t) {
  var projectList = Array.isArray(projects) ? projects : [];
  var chatsMap = recentChatsByProject && typeof recentChatsByProject === "object" ? recentChatsByProject : {};
  var projectById = {};
  projectList.forEach(function (proj) {
    if (proj && proj.id) projectById[String(proj.id)] = proj;
  });
  var chats = [];
  Object.keys(chatsMap).forEach(function (pid) {
    var list = Array.isArray(chatsMap[pid]) ? chatsMap[pid] : [];
    var proj = projectById[pid];
    list.forEach(function (chat) {
      if (!chat || !chat.id) return;
      chats.push({
        kind: "recent",
        type: "chat",
        id: String(chat.id),
        chatId: String(chat.id),
        projectId: String(chat.projectId || pid),
        title: chat.title || t("search.default.newChat"),
        meta: (proj && proj.name && !proj.isDefault ? proj.name + " · " : "") + t("search.result.chat"),
        time: formatRecentTime(chat.updatedAt || chat.createdAt),
        sortTs: parseTimestamp(chat.updatedAt || chat.createdAt),
      });
    });
  });
  chats.sort(function (a, b) { return b.sortTs - a.sortTs; });
  var picked = chats.slice(0, 3);
  var topProject = projectList.find(function (proj) { return proj && proj.id && !proj.isDefault; }) || projectList[0];
  if (topProject && topProject.id) {
    picked.push({
      kind: "recent",
      type: "project",
      id: String(topProject.id),
      projectId: String(topProject.id),
      title: topProject.name || t("search.default.workspace"),
      meta: topProject.workspacePath || t("search.result.project"),
      time: formatRecentTime(topProject.updatedAt || topProject.createdAt),
      sortTs: 0,
    });
  }
  return picked.slice(0, 4);
}

function highlightSnippet(text, query) {
  if (!query || !query.trim() || !text) return text;
  var q = query.trim();
  var escaped = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  var re = new RegExp("(" + escaped + ")", "gi");
  return String(text).split(re).map(function (part, i) {
    return part.toLowerCase() === q.toLowerCase()
      ? React.createElement("mark", { key: i }, part)
      : part;
  });
}

function formatResultMeta(result, t) {
  var parts = [];
  if (result.projectName && !result.projectNameDefault) parts.push(result.projectName);
  var label = t("search.result." + (result.type || "conversation"), {}, result.type || "");
  if (label) parts.push(label);
  var time = result.updatedAt || result.nextRun || result.createdAt || result.dueDate;
  var formatted = formatRecentTime(time);
  if (formatted) parts.push(formatted);
  return parts.join(" · ");
}

function renderQuickActionTile(cmd, idx, selectedIndex, onHover, onActivate, onKeyDown) {
  var isSelected = idx === selectedIndex;
  return React.createElement("button", {
    key: "quick_" + cmd.id,
    type: "button",
    className: "search-new-action" + (isSelected ? " is-selected" : ""),
    "data-search-index": idx,
    "aria-label": cmd.label + (cmd.hint ? ", " + cmd.hint : ""),
    onMouseEnter: function () { onHover(idx); },
    onClick: function () { onActivate(cmd); },
    onKeyDown: function (e) { onKeyDown(e, cmd); },
  },
    React.createElement("span", { className: "search-badge-icon is-" + cmd.cat, "aria-hidden": "true" },
      React.createElement(SearchIcon, { name: cmd.icon, size: 15 })
    ),
    React.createElement("span", { className: "search-new-action-copy" },
      React.createElement("span", { className: "search-new-action-head" },
        React.createElement("span", { className: "search-new-action-title" }, cmd.label),
        cmd.shortcut && React.createElement("kbd", { className: "search-kbd" }, cmd.shortcut)
      ),
      cmd.hint && React.createElement("span", { className: "search-new-action-hint" }, cmd.hint)
    )
  );
}

function renderRecentRow(item, idx, selectedIndex, onHover, onActivate, onKeyDown) {
  var isSelected = idx === selectedIndex;
  return React.createElement("div", {
    key: "recent_" + item.type + "_" + item.id,
    className: "search-result-item search-result-compact" + (isSelected ? " is-selected" : ""),
    "data-search-index": idx,
    tabIndex: 0,
    role: "button",
    "aria-label": item.title + (item.meta ? ", " + item.meta : ""),
    onMouseEnter: function () { onHover(idx); },
    onClick: function () { onActivate(item); },
    onKeyDown: function (e) { onKeyDown(e, item); },
  },
    React.createElement("span", { className: "search-badge-icon is-" + item.type, "aria-hidden": "true" },
      React.createElement(SearchIcon, { name: item.type, size: 15 })
    ),
    React.createElement("div", { className: "search-row-body" },
      React.createElement("div", { className: "search-result-title-line" }, item.title),
      item.meta && React.createElement("div", { className: "search-result-subline" }, item.meta)
    ),
    item.time && React.createElement("span", { className: "search-row-time" }, item.time),
    React.createElement("kbd", { className: "search-kbd search-enter-cue", "aria-hidden": "true" }, "↵")
  );
}

function renderIdleCommandRow(cmd, idx, selectedIndex, onHover, onActivate, onKeyDown) {
  var isSelected = idx === selectedIndex;
  return React.createElement("div", {
    key: "idle_cmd_" + cmd.id,
    className: "search-result-item search-result-compact search-idle-cmd" + (isSelected ? " is-selected" : ""),
    "data-search-index": idx,
    tabIndex: 0,
    role: "button",
    "aria-label": cmd.label + (cmd.hint ? ", " + cmd.hint : ""),
    onMouseEnter: function () { onHover(idx); },
    onClick: function () { onActivate(cmd); },
    onKeyDown: function (e) { onKeyDown(e, cmd); },
  },
    React.createElement("span", { className: "search-badge-icon is-" + cmd.cat, "aria-hidden": "true" },
      React.createElement(SearchIcon, { name: cmd.icon, size: 15 })
    ),
    React.createElement("div", { className: "search-row-body" },
      React.createElement("div", { className: "search-result-title-line" }, cmd.label),
      cmd.hint && React.createElement("div", { className: "search-result-subline" }, cmd.hint)
    )
  );
}

function renderStandardResultRow(opts) {
  var isSelected = opts.idx === opts.selectedIndex;
  return React.createElement("div", {
    key: opts.key,
    className: "search-result-item" + (opts.extraClass ? " " + opts.extraClass : "") + (isSelected ? " is-selected" : ""),
    "data-search-index": opts.idx,
    tabIndex: 0,
    role: "button",
    "aria-label": opts.ariaLabel,
    title: opts.titleAttr || undefined,
    onMouseEnter: function () { opts.onHover(opts.idx); },
    onClick: function () { opts.onActivate(opts.entry); },
    onKeyDown: function (e) { opts.onKeyDown(e, opts.entry); },
  },
    React.createElement("span", { className: "search-badge-icon is-" + opts.cat, "aria-hidden": "true" },
      React.createElement(SearchIcon, { name: opts.icon, size: 15 })
    ),
    React.createElement("div", { className: "search-row-body" },
      React.createElement("div", { className: "search-row-head" },
        React.createElement("span", { className: "search-result-title-line" }, opts.titleNode),
        opts.meta && React.createElement("span", { className: "search-result-context" }, opts.meta)
      ),
      opts.snippetNode && React.createElement("div", { className: "search-result-snippet" }, opts.snippetNode),
      opts.tags && opts.tags.length > 0 && React.createElement("div", { className: "search-result-excerpt" },
        opts.tags.map(function (tag, i) {
          return React.createElement("span", { className: "search-result-tag", key: i }, tag);
        })
      )
    ),
    opts.shortcut
      ? React.createElement("kbd", { className: "search-kbd" }, opts.shortcut)
      : React.createElement("kbd", { className: "search-kbd search-enter-cue", "aria-hidden": "true" }, "↵")
  );
}

function renderArchiveResultRow(result, idx, query, selectedIndex, handlers, t) {
  var assistantLabel = t("search.assistantLabel", { name: DATA.assistantName || "Cyrene" });
  var snippet = result.snippet || ((result.user_body || "") + " " + (result.assistant_body || "")).trim();
  var titleText = result.session_title || result.date || "—";
  return renderStandardResultRow({
    key: "arch_" + (result.date || "") + "_" + (result.timestamp || "") + "_" + idx,
    idx: idx,
    selectedIndex: selectedIndex,
    cat: "archive",
    icon: "archive",
    titleNode: highlightSnippet(titleText, query),
    meta: result.session_title ? result.date : "",
    snippetNode: snippet ? highlightSnippet(snippet, query) : null,
    tags: [t("search.userLabel"), assistantLabel],
    ariaLabel: titleText + ", " + snippet,
    titleAttr: (result.date || "") + " " + (result.timestamp || ""),
    entry: result,
    onHover: handlers.onHover,
    onActivate: handlers.onActivate,
    onKeyDown: handlers.onKeyDown,
  });
}

function renderSkeletonRows() {
  return React.createElement("div", { className: "search-loading-skeleton", "aria-busy": "true" },
    [0, 1, 2].map(function (i) {
      return React.createElement("div", { className: "search-skeleton-row", key: i },
        React.createElement("div", { className: "search-skeleton-box search-skeleton-icon" }),
        React.createElement("div", { className: "search-skeleton-lines" },
          React.createElement("div", { className: "search-skeleton-box search-skeleton-title" }),
          React.createElement("div", { className: "search-skeleton-box search-skeleton-desc" })
        )
      );
    })
  );
}

function getPluginSearchMeta() {
  try {
    var list = workbenchServices.pluginContributions().searchPresenters();
    var extraTypes = [];
    var extraOrder = [];
    var extraLabels = {};
    list.forEach(function (item) {
      var id = String(item && item.result_type || "");
      if (!id) return;
      var title = pluginLocalizedField(item, "title") || item.title || id;
      extraTypes.push({ id: id, labelKey: "", title: title });
      extraOrder.push(id);
      extraLabels[id] = title;
    });
    return { extraTypes: extraTypes, extraOrder: extraOrder, extraLabels: extraLabels };
  } catch (error) {
    return { extraTypes: [], extraOrder: [], extraLabels: {} };
  }
}

export {
  SEARCH_TYPES,
  SEARCH_TYPE_ORDER,
  SEARCH_GROUP_KEYS,
  SearchIcon,
  getPluginSearchMeta,
  getQuickActionEntries,
  getIdleCommandEntries,
  matchCommands,
  matchSettings,
  buildRecentEntries,
  highlightSnippet,
  formatResultMeta,
  renderQuickActionTile,
  renderRecentRow,
  renderIdleCommandRow,
  renderStandardResultRow,
  renderArchiveResultRow,
  renderSkeletonRows,
}
