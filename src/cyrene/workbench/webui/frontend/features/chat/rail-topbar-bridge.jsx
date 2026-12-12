var useBridgeEffect = React.useEffect;
var useBridgeRef = React.useRef;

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
    cur.onOpenPluginTool(detail.tool, detail.openOptions || { replaceWorkspace: false, side: "right", ownerScope: "chat" });
    return true;
  }
  return false;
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
      if (runRuntimeDockAction(latestRef.current, event && event.detail)) event.preventDefault();
    }
    window.addEventListener("workbench:rail-view-request", onViewRequest);
    window.addEventListener("workbench:runtime-dock-action", onDockAction);
    if (window.__cyrenePendingRuntimeAction) {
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

export { WbcTopbarRailBridge };
