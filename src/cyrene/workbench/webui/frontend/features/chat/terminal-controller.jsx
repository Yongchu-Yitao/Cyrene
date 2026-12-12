import { workbenchServices } from "../../shared/runtime/services.jsx"
import { useWbcState, wbcErrorText, wbcNormalizePaneLayout, wbcPaneCardLocation, wbcT } from "../../workbench-chat.jsx"

function wbcSubscribeTerminalRefresh(projectId, refreshTerminals) {
  var frame = 0;
  function refresh() { refreshTerminals({ background: true }); }
  function schedule() {
    if (frame) return;
    frame = window.requestAnimationFrame(function () {
      frame = 0;
      refresh();
    });
  }
  function onTerminalListChanged(event) {
    if (!event || event.type !== "terminal_list_changed") return;
    var eventProjectId = String(event.project_id || "");
    if (!eventProjectId || eventProjectId === String(projectId)) schedule();
  }
  function onVisibility() { if (!document.hidden) schedule(); }
  var unsubscribe = workbenchServices.events().subscribe(onTerminalListChanged);
  window.addEventListener("focus", schedule);
  document.addEventListener("visibilitychange", onVisibility);
  return function () {
    if (frame) window.cancelAnimationFrame(frame);
    unsubscribe();
    window.removeEventListener("focus", schedule);
    document.removeEventListener("visibilitychange", onVisibility);
  };
}

function useWbcTerminalCatalog(projectId, enabled) {
  var terminalClient = workbenchServices.terminal().Client;
  var [terminals, setTerminals] = useWbcState([]);
  var [terminalsLoading, setTerminalsLoading] = useWbcState(false);
  var [activeTerminalId, setActiveTerminalId] = useWbcState("");
  var [loadedProjectId, setLoadedProjectId] = useWbcState("");

  function refresh(options) {
    if (!enabled || !projectId) {
      setTerminals([]);
      setTerminalsLoading(false);
      setActiveTerminalId("");
      setLoadedProjectId(String(projectId || ""));
      return Promise.resolve([]);
    }
    if (!(options && options.background)) {
      setTerminalsLoading(true);
      setLoadedProjectId("");
    }
    return terminalClient.list(projectId).then(function (payload) {
      var items = Array.isArray(payload && payload.terminals) ? payload.terminals : [];
      setTerminals(items);
      // The daemon's active id is catalog selection state. Opening a terminal
      // pane remains an explicit user or Agent presentation action.
      var activeId = String(payload && payload.activeTerminalId || "");
      setActiveTerminalId(items.some(function (item) {
        return String(item.id) === activeId;
      }) ? activeId : "");
      setLoadedProjectId(String(projectId));
      return items;
    }).catch(function (err) {
      if (!(options && options.background)) workbenchServices.feedback().showToast(wbcErrorText(err), "error");
      return [];
    }).finally(function () {
      if (!(options && options.background)) setTerminalsLoading(false);
    });
  }

  function updateSummary(terminal) {
    if (!terminal || !terminal.id) return;
    setTerminals(function (current) {
      var found = false;
      var next = current.map(function (item) {
        if (String(item.id) !== String(terminal.id)) return item;
        found = true;
        return Object.assign({}, item, terminal);
      });
      return found ? next : [terminal].concat(next);
    });
  }

  function rename(terminalId, title) {
    return terminalClient.rename(terminalId, title).then(function (terminal) {
      updateSummary(terminal);
      return terminal;
    });
  }

  function updateLayout(order, pinned) {
    return terminalClient.layout(projectId, order, pinned).then(function (payload) {
      if (Array.isArray(payload && payload.terminals)) setTerminals(payload.terminals);
      return payload;
    }).catch(function (err) {
      workbenchServices.feedback().showToast(wbcErrorText(err), "error");
      return null;
    });
  }

  return {
    client: terminalClient,
    terminals: terminals,
    setTerminals: setTerminals,
    loading: terminalsLoading,
    hydrated: loadedProjectId === String(projectId || ""),
    setLoading: setTerminalsLoading,
    activeId: activeTerminalId,
    setActiveId: setActiveTerminalId,
    refresh: refresh,
    updateSummary: updateSummary,
    rename: rename,
    updateLayout: updateLayout,
  };
}

function wbcOpenTerminal(context, terminalId, side) {
  var id = String(terminalId || "");
  if (!id) return;
  if (side !== "left" && side !== "right") {
    context.replaceWithTerminal(id);
    return;
  }
  context.setActiveTerminalId(id);
  context.terminalClient.activate(context.projectId, id).catch(function () {});
  context.openPaneContent("terminal", id, { side: side });
}

function wbcShowAgentTerminal(context, terminalId, preferredSide) {
  var id = String(terminalId || "");
  if (!id) return null;
  var ownerChatId = String(context.activeChatIdRef.current || "");
  var layout = context.paneLayoutFor(ownerChatId);
  var existing = wbcPaneCardLocation(layout, "terminal:" + id);
  context.setActiveTerminalId(id);
  context.terminalClient.activate(context.projectId, id).catch(function () {});
  if (existing) return existing.card;
  var card = context.paneContentCard("terminal", id, ownerChatId);
  var requestedSide = preferredSide === "left" ? "left" : "right";
  context.updatePaneLayout(function (current) {
    var next = {
      left: current.left.slice(), right: current.right.slice(),
      leftRatio: current.leftRatio, rightRatio: current.rightRatio,
    };
    var count = next.left.length + next.right.length;
    if (count <= 1) {
      var occupiedSide = next.left.length ? "left" : (next.right.length ? "right" : "");
      var targetSide = occupiedSide === requestedSide
        ? (requestedSide === "left" ? "right" : "left")
        : requestedSide;
      next[targetSide] = [card];
      return next;
    }
    var replaceSide = next[requestedSide].length
      ? requestedSide
      : (requestedSide === "left" ? "right" : "left");
    var replaceIndex = Math.max(0, next[replaceSide].length - 1);
    next[replaceSide][replaceIndex] = card;
    return next;
  }, ownerChatId);
  return card;
}

function wbcReplaceWithTerminal(context, terminalId, options) {
  var id = String(terminalId || "");
  if (!id) return;
  var ownerChatId = String(
    options && options.ownerChatId != null
      ? options.ownerChatId
      : (context.activeChatIdRef.current || "")
  );
  var currentLayout = context.paneLayoutFor(ownerChatId);
  var currentCards = currentLayout.left.concat(currentLayout.right);
  var replacedTerminal = currentCards.length === 1 && currentCards[0].kind === "terminal"
    ? currentCards[0]
    : null;
  context.setActiveTerminalId(id);
  if (!(options && options.skipPersist)) {
    context.terminalClient.activate(context.projectId, id).catch(function () {});
  }
  if (replacedTerminal && String(replacedTerminal.payload || "") === id) return;
  var restoreLayouts = context.paneLayoutRestoreRef.current;
  var restoreLayout = replacedTerminal
    && Object.prototype.hasOwnProperty.call(restoreLayouts, replacedTerminal.id)
    ? restoreLayouts[replacedTerminal.id]
    : currentLayout;
  if (replacedTerminal) delete restoreLayouts[replacedTerminal.id];
  context.openPaneContent("terminal", id, {
    replaceWorkspace: true,
    restore: true,
    restoreLayout: restoreLayout,
    ownerChatId: ownerChatId,
  });
}

function wbcCreateTerminal(context, options) {
  context.setTerminalsLoading(true);
  return context.terminalClient.create(context.projectId).then(function (terminal) {
    context.updateTerminalSummary(terminal);
    var side = options && options.side;
    if (side === "left" || side === "right") wbcOpenTerminal(context, terminal.id, side);
    else context.replaceWithTerminal(terminal.id);
    return terminal;
  }).catch(function (err) {
    workbenchServices.feedback().showToast(wbcErrorText(err), "error");
    return null;
  }).finally(function () { context.setTerminalsLoading(false); });
}

function pruneDeletedTerminalFromLayouts(current, terminalId, restoreMap) {
  var id = String(terminalId || "");
  var next = {};
  Object.keys(current).forEach(function (ownerId) {
    var ownerChatId = ownerId.indexOf("project:") === 0 ? "" : ownerId;
    var layout = wbcNormalizePaneLayout(current[ownerId], ownerChatId);
    var cards = layout.left.concat(layout.right);
    if (cards.length === 1 && cards[0].kind === "terminal" && String(cards[0].payload) === id) {
      var restored = restoreMap && restoreMap[cards[0].id];
      if (restoreMap) delete restoreMap[cards[0].id];
      next[ownerId] = restored
        ? wbcNormalizePaneLayout(restored, ownerChatId)
        : wbcNormalizePaneLayout({ left: [], right: [], leftRatio: layout.leftRatio, rightRatio: layout.rightRatio }, ownerChatId);
      return;
    }
    var left = layout.left.filter(function (card) { return !(card.kind === "terminal" && String(card.payload) === id); });
    var right = layout.right.filter(function (card) { return !(card.kind === "terminal" && String(card.payload) === id); });
    if (!left.length && right.length) { left = right; right = []; }
    next[ownerId] = wbcNormalizePaneLayout(Object.assign({}, layout, { left: left, right: right }), ownerChatId);
  });
  return next;
}

function finalizeDeletedTerminalState(context, terminalId) {
  var id = String(terminalId || "");
  context.setTerminals(function (current) {
    return current.filter(function (item) { return String(item.id) !== id; });
  });
  context.setActiveTerminalId(function (current) {
    return String(current) === id ? "" : current;
  });
  context.setPaneLayoutsByChat(function (current) {
    return pruneDeletedTerminalFromLayouts(current, id, context.paneLayoutRestoreRef && context.paneLayoutRestoreRef.current);
  });
}

function wbcDeleteTerminal(context, terminalId) {
  var id = String(terminalId || "");
  var terminal = context.terminals.find(function (item) { return String(item.id) === id; });
  var feedback = workbenchServices.feedback();
  var confirmation = feedback.confirmModal ? feedback.confirmModal({
    title: wbcT("terminal.deleteTitle", "Delete terminal"),
    body: wbcT("terminal.deleteBody", "This will stop the running process, cancel any pending Agent wake, and remove {title}.", { title: terminal && terminal.title || "Terminal" }),
    confirmLabel: wbcT("terminal.delete", "Delete terminal"),
    danger: true,
  }) : Promise.resolve(window.confirm(wbcT("terminal.deleteBody", "This will stop the running process and remove this terminal.")));
  return confirmation.then(function (confirmed) {
    if (!confirmed) return null;
    window.dispatchEvent(new CustomEvent("workbench:terminal-deleting", { detail: { terminalId: id } }));
    finalizeDeletedTerminalState(context, id);
    return context.terminalClient.remove(id).catch(function (err) {
      var msg = String(err && err.message || "");
      if (/not found|未找到/i.test(msg)) return { deleted: true };
      workbenchServices.feedback().showToast(wbcErrorText(err), "error");
      return null;
    });
  });
}

export {
  useWbcTerminalCatalog,
  wbcSubscribeTerminalRefresh,
  wbcCreateTerminal,
  wbcDeleteTerminal,
  wbcOpenTerminal,
  wbcReplaceWithTerminal,
  wbcShowAgentTerminal,
}
