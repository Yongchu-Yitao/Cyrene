// Central query & action dispatch hub for M2 plugin UI contributions:
// pages, menu items, composer items, shortcuts, search presenters,
// markdown renderers, tool result renderers, message decorators & slash commands.

import { workbenchServices } from "../shared/runtime/services.jsx"
import { PluginFrontendService, pluginLocalizedField } from "./plugins.jsx"

function readArray(key) {
  var snap = PluginFrontendService.snapshot();
  return Array.isArray(snap && snap[key]) ? snap[key] : [];
}

function byOrder(a, b) {
  return Number(a && a.order || 100) - Number(b && b.order || 100);
}

function matchesMenuPredicate(when, ctx) {
  if (!when || typeof when !== "object") return true;
  if (Array.isArray(when.extensions) && when.extensions.length) {
    var path = String(ctx && (ctx.path || ctx.name) || "").toLowerCase();
    var ok = when.extensions.some(function (ext) { return path.endsWith(String(ext || "").toLowerCase()); });
    if (!ok) return false;
  }
  if (Array.isArray(when.roles) && when.roles.length) {
    var role = String(ctx && ctx.role || "").toLowerCase();
    if (when.roles.indexOf(role) < 0) return false;
  }
  if (typeof when.isDirectory === "boolean" && Boolean(ctx && ctx.isDirectory) !== when.isDirectory) {
    return false;
  }
  return true;
}

function getPages() {
  return readArray("workbenchPages").slice().sort(byOrder);
}

function getPageById(pageId) {
  var key = String(pageId || "");
  return getPages().find(function (item) { return item && item.id === key; }) || null;
}

function getMenuItems(location, ctx) {
  var loc = String(location || "");
  return readArray("workbenchMenuItems").filter(function (item) {
    return item && item.location === loc && matchesMenuPredicate(item.when, ctx);
  }).sort(byOrder);
}

function getComposerItems(kind) {
  var list = readArray("workbenchComposerItems");
  var filtered = kind ? list.filter(function (item) { return item && item.kind === kind; }) : list;
  return filtered.slice().sort(byOrder);
}

function getShortcuts() {
  return readArray("workbenchShortcuts").slice();
}

function getSearchPresenters() {
  return readArray("workbenchSearchPresenters").slice();
}

function getSearchPresenterFor(resultType) {
  var key = String(resultType || "");
  return getSearchPresenters().find(function (item) { return item && item.result_type === key; }) || null;
}

function getMarkdownRendererForFence(lang) {
  var norm = String(lang || "").trim().toLowerCase();
  if (!norm) return null;
  return readArray("markdownRenderers").find(function (item) {
    return Array.isArray(item && item.fence_languages) && item.fence_languages.indexOf(norm) >= 0;
  }) || null;
}

function getMarkdownRendererForDirective(name) {
  var norm = String(name || "").trim().toLowerCase();
  if (!norm) return null;
  return readArray("markdownRenderers").find(function (item) {
    return Array.isArray(item && item.directive_names) && item.directive_names.indexOf(norm) >= 0;
  }) || null;
}

function getToolResultRendererFor(toolName) {
  var name = String(toolName || "").trim();
  if (!name) return null;
  var matches = readArray("toolResultRenderers").filter(function (item) {
    return Array.isArray(item && item.tool_names) && item.tool_names.indexOf(name) >= 0;
  });
  matches.sort(function (a, b) { return Number(b.priority || 0) - Number(a.priority || 0); });
  return matches[0] || null;
}

function getMessageDecoratorsFor(role, position) {
  var r = String(role || "").toLowerCase();
  var pos = String(position || "footer");
  return readArray("messageDecorators").filter(function (item) {
    return item && item.position === pos && Array.isArray(item.roles) && item.roles.indexOf(r) >= 0;
  });
}

function getClientSlashCommand(name) {
  var clean = String(name || "").replace(/^\/+/, "").trim().toLowerCase();
  if (!clean) return null;
  return readArray("workbenchSlashCommands").find(function (cmd) {
    return cmd && String(cmd.id || "").toLowerCase() === clean && Boolean(cmd.client_action);
  }) || null;
}

function interpolateTemplate(template, ctx) {
  var text = String(template || "");
  var map = ctx && typeof ctx === "object" ? ctx : {};
  return text.replace(/\{([A-Za-z0-9_]+)\}/g, function (_, k) {
    return map[k] != null ? String(map[k]) : "";
  });
}

function dispatchSlotEvent(packId, eventName, detail) {
  window.dispatchEvent(new CustomEvent("cyrene:plugin-slot-event", {
    detail: { packId: packId, event: eventName, payload: detail || {} },
  }));
}

function runMenuItem(item, ctx) {
  if (!item) return Promise.resolve(null);
  var context = ctx && typeof ctx === "object" ? ctx : {};
  var kind = item.action_kind;
  if (kind === "rpc" && item.method) {
    return PluginFrontendService.call(item.pack_id, item.method, context, context.projectId || "");
  }
  if (kind === "open_view" && item.view) {
    workbenchServices.navigation().navigate({
      type: "plugin_view",
      packId: item.pack_id,
      viewId: item.view,
      mode: item.view_mode || "split",
      title: pluginLocalizedField(item, "title") || item.title,
      state: context,
      projectId: context.projectId || "",
    });
    return Promise.resolve(true);
  }
  if (kind === "composer_insert") {
    var text = interpolateTemplate(item.template || "{text}", context);
    window.dispatchEvent(new CustomEvent("cyrene:composer-draft-command", {
      detail: { kind: "insert_text", packId: item.pack_id, projectId: context.projectId, chatId: context.chatId, payload: { text: text } },
    }));
    return Promise.resolve(true);
  }
  if (kind === "slot_event" && item.event_name) {
    dispatchSlotEvent(item.pack_id, item.event_name, context);
    return Promise.resolve(true);
  }
  return Promise.resolve(null);
}

function runShortcut(item, ctx) {
  if (!item) return false;
  var context = ctx && typeof ctx === "object" ? ctx : {};
  var kind = item.action_kind;
  if (kind === "rpc" && item.method) {
    PluginFrontendService.call(item.pack_id, item.method, context, context.projectId || "").catch(function () {});
    return true;
  }
  if (kind === "open_view" && item.view) {
    workbenchServices.navigation().navigate({
      type: "plugin_view", packId: item.pack_id, viewId: item.view,
      title: pluginLocalizedField(item, "title") || item.title, projectId: context.projectId || "",
    });
    return true;
  }
  if (kind === "open_page" && item.page_id) {
    workbenchServices.navigation().navigate({ type: "plugin_page", packId: item.pack_id, pageId: item.page_id });
    return true;
  }
  if (kind === "slot_event" && item.event_name) {
    dispatchSlotEvent(item.pack_id, item.event_name, context);
    return true;
  }
  return false;
}

function runClientSlashCommand(cmd, argsText, ctx) {
  if (!cmd || !cmd.client_action) return false;
  var action = String(cmd.client_action || "");
  var context = Object.assign({ args: String(argsText || "") }, ctx || {});
  if (action.indexOf("open_view:") === 0) {
    workbenchServices.navigation().navigate({
      type: "plugin_view", packId: cmd.pack_id, viewId: action.slice("open_view:".length),
      state: context, projectId: context.projectId || "",
    });
    return true;
  }
  if (action.indexOf("open_page:") === 0 || action.indexOf("open_settings:") === 0) {
    workbenchServices.navigation().navigate({
      type: action.startsWith("open_settings:") ? "plugin_settings" : "plugin_page",
      packId: cmd.pack_id, pageId: action.slice(action.indexOf(":") + 1),
    });
    return true;
  }
  if (action.indexOf("rpc:") === 0) {
    PluginFrontendService.call(cmd.pack_id, action.slice("rpc:".length), context, context.projectId || "").catch(function () {});
    return true;
  }
  if (action.indexOf("slot:") === 0) {
    dispatchSlotEvent(cmd.pack_id, action.slice("slot:".length), context);
    return true;
  }
  return false;
}

function openSearchResult(item) {
  if (!item) return false;
  var presenter = getSearchPresenterFor(item.type);
  if (!presenter) return false;
  var nav = workbenchServices.navigation();
  if (presenter.target_kind === "plugin_view" && presenter.view) {
    nav.navigate({ type: "plugin_view", packId: presenter.pack_id, viewId: presenter.view, state: item, projectId: item.projectId || "" });
    return true;
  }
  if (presenter.target_kind === "plugin_page" && presenter.page_id) {
    nav.navigate({ type: "plugin_page", packId: presenter.pack_id, pageId: presenter.page_id });
    return true;
  }
  if (presenter.target_kind === "plugin_settings") {
    nav.navigate({ type: "plugin_settings", packId: presenter.pack_id, pageId: presenter.page_id || "" });
    return true;
  }
  if (presenter.target_kind === "rpc" && presenter.method) {
    PluginFrontendService.call(presenter.pack_id, presenter.method, item, item.projectId || "").catch(function () {});
    return true;
  }
  return false;
}

var PluginContributionsService = {
  pages: getPages,
  pageById: getPageById,
  menuItems: getMenuItems,
  composerItems: getComposerItems,
  shortcuts: getShortcuts,
  searchPresenters: getSearchPresenters,
  searchPresenterFor: getSearchPresenterFor,
  markdownRendererForFence: getMarkdownRendererForFence,
  markdownRendererForDirective: getMarkdownRendererForDirective,
  toolResultRendererFor: getToolResultRendererFor,
  messageDecoratorsFor: getMessageDecoratorsFor,
  clientSlashCommand: getClientSlashCommand,
  runMenuItem: runMenuItem,
  runShortcut: runShortcut,
  runClientSlashCommand: runClientSlashCommand,
  openSearchResult: openSearchResult,
};

if (typeof window !== "undefined" && window.CyreneUI) {
  window.CyreneUI.pluginContributions = window.CyreneUI.register("plugin-contributions", PluginContributionsService);
}

export { PluginContributionsService }
