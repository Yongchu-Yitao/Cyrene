import { pluginLocalizedField } from "../../platform/plugins.jsx"

var useBridgeEffect = React.useEffect;
var useBridgeRef = React.useRef;

function matchesRuntimeDockTarget(detail, targetPage) {
  if (!detail || typeof detail !== "object") return false;
  return String(detail.targetPage || "chat") === String(targetPage || "chat");
}

function runRuntimeDockAction(cur, detail) {
  if (!detail || typeof detail !== "object") return false;
  if (detail.type === "open-terminal" && detail.terminalId && cur.onOpenTerminal) {
    cur.onOpenTerminal(detail.terminalId, detail.side || "right");
    return true;
  }
  if (detail.type === "create-terminal" && cur.onCreateTerminal) {
    cur.onCreateTerminal(detail.side ? { side: detail.side } : { side: "right" });
    return true;
  }
  if (detail.type === "delete-terminal" && detail.terminalId && cur.onDeleteTerminal) {
    cur.onDeleteTerminal(detail.terminalId);
    return true;
  }
  if (detail.type === "open-plugin" && detail.tool && cur.onOpenPluginTool) {
    cur.onOpenPluginTool(detail.tool, detail.openOptions || { replaceWorkspace: false, restore: false, side: "right", ownerScope: "chat" });
    return true;
  }
  return false;
}

function wbcBuildPluginToolPayload(tool, projectId) {
  var packId = String(tool.pack_id || "");
  var viewId = String(tool.view || "");
  var title = pluginLocalizedField(tool, "title") || tool.id || packId;
  var subtitle = pluginLocalizedField(tool, "subtitle") || packId;
  return {
    packId: packId,
    viewId: viewId,
    instanceId: String(tool.instance_id || tool.instanceId || "default"),
    projectId: String(projectId || ""),
    paneOwnerScope: "chat",
    title: title,
    subtitle: subtitle,
    state: tool.state == null ? null : tool.state,
  };
}

function wbcBuildPluginToolRequest(tool, projectId, openOverride) {
  if (!tool || typeof tool !== "object") return null;
  if (String(tool.presentation || "") === "collection") return null;
  if (!String(tool.pack_id || "") || !String(tool.view || "")) return null;
  var openOptions = Object.assign(
    { side: "right" },
    openOverride || {},
    { replaceWorkspace: false, restore: false, ownerScope: "chat" }
  );
  return { payload: wbcBuildPluginToolPayload(tool, projectId), openOptions: openOptions };
}

function resolveAssistantPluginSide(layout, protectedChatId, preferredSide) {
  var side = preferredSide === "left" || preferredSide === "right" ? preferredSide : "right";
  if (!protectedChatId || !layout) return side;
  var targetCards = Array.isArray(layout[side]) ? layout[side] : [];
  var hasProtected = targetCards.some(function (card) {
    return card && card.kind === "chat" && String(card.payload || "") === String(protectedChatId);
  });
  if (!hasProtected) return side;
  return side === "right" ? "left" : "right";
}

function findOpenPluginCard(layout, payload) {
  var left = layout && Array.isArray(layout.left) ? layout.left : [];
  var right = layout && Array.isArray(layout.right) ? layout.right : [];
  return left.concat(right).find(function (card) {
    if (!card || card.kind !== "plugin-view") return false;
    var p = card.payload && typeof card.payload === "object" ? card.payload : {};
    return String(p.packId || p.pack_id || "") === payload.packId
      && String(p.viewId || p.view_id || "") === payload.viewId
      && String(p.instanceId || p.instance_id || "default") === payload.instanceId;
  }) || null;
}

function collectLayoutPluginViews(layout, items, seen) {
  if (!layout || typeof layout !== "object") return;
  var cards = (Array.isArray(layout.left) ? layout.left : []).concat(
    Array.isArray(layout.right) ? layout.right : []
  );
  cards.forEach(function (card) {
    if (!card || card.kind !== "plugin-view") return;
    var p = card.payload && typeof card.payload === "object" ? card.payload : {};
    var packId = String(p.packId || p.pack_id || "");
    var viewId = String(p.viewId || p.view_id || "");
    var key = packId + ":" + viewId + ":" + String(p.instanceId || p.instance_id || "default");
    if (!packId || seen[key]) return;
    seen[key] = true;
    items.push({ id: String(card.id || key), kind: "plugin-view", payload: p });
  });
}

function collectAssistantPluginViews(paneLayout, paneLayoutsByChat) {
  var items = [];
  var seen = {};
  collectLayoutPluginViews(paneLayout, items, seen);
  if (paneLayoutsByChat && typeof paneLayoutsByChat === "object") {
    Object.keys(paneLayoutsByChat).forEach(function (ownerId) {
      collectLayoutPluginViews(paneLayoutsByChat[ownerId], items, seen);
    });
  }
  return items;
}

function assistantPluginViewsSignature(items) {
  return items.map(function (item) {
    var p = item && item.payload && typeof item.payload === "object" ? item.payload : {};
    return String(p.packId || p.pack_id || "")
      + ":" + String(p.viewId || p.view_id || "")
      + ":" + String(p.instanceId || p.instance_id || "default");
  }).join("|");
}

function publishAssistantPluginViews(items) {
  window.__cyreneAssistantPluginViews = items;
  window.dispatchEvent(new CustomEvent("workbench:assistant-plugins-sync", { detail: { items: items } }));
}

function openAssistantPluginAction(cur, detail) {
  if (!detail || detail.type !== "open-plugin" || !detail.tool || !cur.onOpenPluginView) return false;
  var req = wbcBuildPluginToolRequest(detail.tool, cur.projectId, detail.openOptions);
  if (!req) return false;
  var existing = findOpenPluginCard(cur.paneLayout, req.payload);
  if (existing) {
    if (req.payload.state != null && cur.onUpdatePaneCard) {
      cur.onUpdatePaneCard(existing.id, function (card) {
        return Object.assign({}, card, {
          payload: Object.assign({}, card.payload || {}, { state: req.payload.state }),
        });
      });
    }
    return true;
  }
  var side = resolveAssistantPluginSide(cur.paneLayout, cur.protectedChatId, req.openOptions.side);
  cur.onOpenPluginView(req.payload, Object.assign({}, req.openOptions, { side: side }));
  return true;
}

function WbcAssistantRuntimeDockBridge(opts) {
  var latestRef = useBridgeRef(opts);
  latestRef.current = opts;
  var queuedRef = useBridgeRef(null);
  var enabled = Boolean(opts.enabled);
  var ready = Boolean(enabled && opts.active && !opts.loading && opts.activeChatId);
  var pluginViews = enabled ? collectAssistantPluginViews(opts.paneLayout, opts.paneLayoutsByChat) : [];
  var pluginViewsKey = enabled ? assistantPluginViewsSignature(pluginViews) : "";

  useBridgeEffect(function () {
    if (!enabled) return undefined;
    publishAssistantPluginViews(pluginViews);
    return undefined;
  }, [enabled, pluginViewsKey]);

  useBridgeEffect(function () {
    if (!enabled) return undefined;
    return function () { publishAssistantPluginViews([]); };
  }, [enabled]);

  useBridgeEffect(function () {
    if (!enabled) return undefined;
    function onDockAction(event) {
      var detail = event && event.detail;
      if (!matchesRuntimeDockTarget(detail, "cyrene")) return;
      var cur = latestRef.current;
      if (!cur.active || cur.loading || !cur.activeChatId) {
        if (detail.type === "open-plugin" && detail.tool) {
          queuedRef.current = detail;
          event.preventDefault();
        }
        return;
      }
      if (openAssistantPluginAction(cur, detail)) event.preventDefault();
    }
    window.addEventListener("workbench:runtime-dock-action", onDockAction);
    return function () {
      window.removeEventListener("workbench:runtime-dock-action", onDockAction);
    };
  }, [enabled]);

  useBridgeEffect(function () {
    if (!ready) return;
    var queued = queuedRef.current;
    if (queued) {
      queuedRef.current = null;
      openAssistantPluginAction(latestRef.current, queued);
    }
    var pending = window.__cyrenePendingRuntimeAction;
    if (pending && matchesRuntimeDockTarget(pending, "cyrene")) {
      window.__cyrenePendingRuntimeAction = null;
      openAssistantPluginAction(latestRef.current, pending);
    }
  }, [ready]);

  return null;
}

function WbcTopbarRailBridge(opts) {
  var latestRef = useBridgeRef(opts);
  latestRef.current = opts;
  var available = Boolean(opts.fileEntryAvailable && !opts.collapsed && opts.railMode === "chat");
  var view = opts.fileToolsExpanded ? "file" : "chat";

  useBridgeEffect(function () {
    var payload = { available: available, view: view, projectId: String(opts.projectId || "") };
    window.__cyreneRailViewState = payload;
    window.dispatchEvent(new CustomEvent("workbench:rail-view-state", { detail: payload }));
  }, [available, view, opts.projectId]);

  useBridgeEffect(function () {
    if (!Array.isArray(opts.terminals)) return;
    window.dispatchEvent(new CustomEvent("workbench:terminals-sync", {
      detail: { projectId: String(opts.projectId || ""), terminals: opts.terminals },
    }));
  }, [opts.projectId, opts.terminals]);

  useBridgeEffect(function () {
    function onViewRequest(event) {
      var targetView = event && event.detail && event.detail.view;
      var cur = latestRef.current;
      if (targetView === "file" && cur.fileEntryAvailable) {
        cur.setTerminalToolsExpanded(false);
        cur.setFileToolsExpanded(true);
      } else if (targetView === "chat") {
        cur.setFileToolsExpanded(false);
      }
    }
    function onDockAction(event) {
      var detail = event && event.detail;
      if (!matchesRuntimeDockTarget(detail, latestRef.current.targetPage)) return;
      if (runRuntimeDockAction(latestRef.current, detail)) event.preventDefault();
    }
    window.addEventListener("workbench:rail-view-request", onViewRequest);
    window.addEventListener("workbench:runtime-dock-action", onDockAction);
    if (window.__cyrenePendingRuntimeAction && matchesRuntimeDockTarget(window.__cyrenePendingRuntimeAction, latestRef.current.targetPage)) {
      var pending = window.__cyrenePendingRuntimeAction;
      window.__cyrenePendingRuntimeAction = null;
      runRuntimeDockAction(latestRef.current, pending);
    }
    return function () {
      window.removeEventListener("workbench:rail-view-request", onViewRequest);
      window.removeEventListener("workbench:runtime-dock-action", onDockAction);
    };
  }, []);

  return null;
}

export {
  WbcTopbarRailBridge,
  WbcAssistantRuntimeDockBridge,
  matchesRuntimeDockTarget,
  wbcBuildPluginToolRequest,
  resolveAssistantPluginSide,
  findOpenPluginCard,
  collectAssistantPluginViews,
  openAssistantPluginAction,
};
