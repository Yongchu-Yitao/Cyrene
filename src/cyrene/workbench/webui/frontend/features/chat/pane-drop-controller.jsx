import { wbcChatDropReplacesActiveConversation, wbcHasChatDrag, wbcHasPluginViewDrag, wbcHasResourceDrag, wbcHasSplitDrag, wbcPaneCard, wbcPaneCardLocation, wbcPlacePaneCard, wbcReadChatDrag, wbcReadPluginViewDrag, wbcReadResourceDrag, wbcReadSplitDrag } from "../../workbench-chat.jsx"

function wbcCommittedPaneDropEdge(context, targetCardId, eventEdge) {
  var preview = context && context.paneDropTarget;
  var previewEdge = String(preview && preview.edge || "");
  var previewMatchesTarget = preview
    && String(preview.cardId || "") === String(targetCardId || "");
  if (previewMatchesTarget
    && ["top", "left", "replace", "right", "bottom"].indexOf(previewEdge) >= 0) {
    return previewEdge;
  }
  return ["top", "left", "replace", "right", "bottom"].indexOf(eventEdge) >= 0
    ? eventEdge : "bottom";
}

function wbcIsNewConversationDrop(context, targetCardId) {
  return !context.activeChatIdRef.current && String(targetCardId || "") === "new-conversation";
}

function wbcResolvePaneDropTarget(layout, targetCardId) {
  var target = wbcPaneCardLocation(layout, targetCardId);
  if (target) return { target: target, isEmptyWorkspace: false };
  var empty = !layout.left.length && !layout.right.length
    && String(targetCardId || "") === "new-conversation";
  if (!empty) return null;
  return {
    target: { side: "left", index: 0, card: { id: "new-conversation", kind: "chat", payload: "", ownerChatId: "" } },
    isEmptyWorkspace: true,
  };
}

function wbcEffectivePaneDropEdge(layout, target, committedEdge, isEmptyWorkspace) {
  if (isEmptyWorkspace) return "replace";
  if (committedEdge === "left" || committedEdge === "right") return committedEdge;
  return (layout[target.side] || []).length >= 2 ? "replace" : committedEdge;
}

function wbcClearPaneDropState(context) {
  context.setPaneCardDragId("");
  context.setResourceDragSession(false);
  context.setChatDragKind("");
  context.setPaneDropTarget(null);
}

function wbcDroppedConversationResourceCard(context, layout, targetCardId, resource) {
  var resourceChatId = String(resource.conversationId || resource.ownerSessionId || "");
  if (!resourceChatId) return { card: null, sourceCardId: "", droppedChatSelection: "" };
  var droppedChatSelection = wbcIsNewConversationDrop(context, targetCardId) ? resourceChatId : "";
  var resourceChatCardId = "chat:" + resourceChatId;
  var existing = wbcPaneCardLocation(layout, resourceChatCardId);
  var card = existing ? wbcPaneCard("chat", resourceChatId, {
    ownerChatId: resourceChatId,
    freshInstance: true,
  }) : wbcPaneCard("chat", resourceChatId, {
    id: resourceChatCardId,
    ownerChatId: resourceChatId,
  });
  return { card: card, sourceCardId: "", droppedChatSelection: droppedChatSelection };
}

function wbcDroppedBrowserResourceCard(context, layout, resource) {
  if (!resource.tabId || !resource.ownerSessionId) {
    return { card: null, sourceCardId: "", droppedChatSelection: "" };
  }
  // Browser tabs belong to their source session even when dropped next to
  // another task or the main assistant. Never retarget to the active chat.
  var existing = (layout.left || []).concat(layout.right || []).find(function (candidate) {
    return candidate.kind === "browser" && String(candidate.payload) === String(resource.tabId)
      && candidate.ownerChatId === resource.ownerSessionId;
  });
  var card = existing || context.paneContentCard(
    "browser", String(resource.tabId), String(resource.ownerSessionId)
  );
  return { card: card, sourceCardId: existing ? existing.id : "", droppedChatSelection: "" };
}

function wbcDroppedResourcePaneCard(context, layout, targetCardId, resource) {
  if (!resource) return { card: null, sourceCardId: "", droppedChatSelection: "" };
  if (resource.kind === "conversation") {
    return wbcDroppedConversationResourceCard(context, layout, targetCardId, resource);
  }
  if (resource.kind === "file") {
    var file = resource.file && Object.keys(resource.file).length ? resource.file : resource;
    return {
      card: context.paneContentCard("file", file, context.activeChatIdRef.current),
      sourceCardId: "",
      droppedChatSelection: "",
    };
  }
  if (resource.kind === "browser") return wbcDroppedBrowserResourceCard(context, layout, resource);
  if (resource.kind === "terminal" && resource.terminalId) {
    context.setActiveTerminalId(String(resource.terminalId));
    context.terminalClient.activate(context.projectId, String(resource.terminalId)).catch(function () {});
    return {
      card: context.paneContentCard("terminal", String(resource.terminalId), context.activeChatIdRef.current),
      sourceCardId: "",
      droppedChatSelection: "",
    };
  }
  return { card: null, sourceCardId: "", droppedChatSelection: "" };
}

function wbcDroppedPaneCard(context, event, layout, target, targetCardId, effectiveEdge) {
  var sourceCardId = "";
  var card = null;
  var droppedChatSelection = "";
  var splitPayload = wbcReadSplitDrag(event);
  if (splitPayload && splitPayload.kind === "pane-card") {
    sourceCardId = String(splitPayload.cardId || "");
    var source = wbcPaneCardLocation(layout, sourceCardId);
    card = source && source.card;
  } else if (wbcHasChatDrag(event)) {
    var chatPayload = wbcReadChatDrag(event);
    if (chatPayload && chatPayload.id) {
      var chatId = String(chatPayload.id);
      if (wbcIsNewConversationDrop(context, targetCardId)
        || wbcChatDropReplacesActiveConversation(
          target, effectiveEdge, chatId, context.activeChatIdRef.current
        )) droppedChatSelection = chatId;
      var chatCardId = "chat:" + chatId;
      var existingChat = wbcPaneCardLocation(layout, chatCardId);
      var replacingChat = existingChat
        && String(existingChat.card && existingChat.card.id || "") === String(targetCardId || "")
        && effectiveEdge === "replace";
      sourceCardId = replacingChat ? chatCardId : "";
      card = replacingChat ? existingChat.card : wbcPaneCard("chat", chatId, {
        id: existingChat ? undefined : chatCardId,
        ownerChatId: chatId,
        freshInstance: !!existingChat,
      });
    }
  } else if (wbcHasPluginViewDrag(event)) {
    var pluginPayload = wbcReadPluginViewDrag(event);
    if (pluginPayload) {
      var pluginOwnerChatId = String(pluginPayload.paneOwnerScope || "chat") === "project"
        ? context.projectPaneOwnerKey()
        : context.activeChatIdRef.current;
      var pluginCard = context.paneContentCard(
        "plugin-view",
        Object.assign({ projectId: context.projectId }, pluginPayload),
        pluginOwnerChatId
      );
      var existingPlugin = wbcPaneCardLocation(layout, pluginCard.id);
      var replacingPlugin = existingPlugin
        && String(existingPlugin.card && existingPlugin.card.id || "") === String(targetCardId || "")
        && effectiveEdge === "replace";
      sourceCardId = replacingPlugin ? pluginCard.id : "";
      card = replacingPlugin ? existingPlugin.card : (existingPlugin
        ? wbcPaneCard("plugin-view", pluginCard.payload, {
            ownerChatId: pluginCard.ownerChatId,
            freshInstance: true,
          })
        : pluginCard);
    }
  } else if (wbcHasResourceDrag(event)) {
    return wbcDroppedResourcePaneCard(context, layout, targetCardId, wbcReadResourceDrag(event));
  }
  return { card: card, sourceCardId: sourceCardId, droppedChatSelection: droppedChatSelection };
}

function wbcHandlePaneDrop(context, event, targetCardId, edge) {
  if (!wbcHasSplitDrag(event) && !wbcHasChatDrag(event)
    && !wbcHasPluginViewDrag(event)
    && !wbcHasResourceDrag(event)) return;
  event.preventDefault();
  event.stopPropagation();
  var layout = context.paneLayoutFor();
  var resolved = wbcResolvePaneDropTarget(layout, targetCardId);
  if (!resolved) return;
  var target = resolved.target;
  var isEmptyWorkspace = resolved.isEmptyWorkspace;
  // Commit the drop target that was actually presented to the user. Overlapping
  // native drag sensors can report a different final `drop` element from the
  // last rendered preview, so the visible replace/split action owns the result.
  var committedEdge = wbcCommittedPaneDropEdge(context, targetCardId, edge);
  var effectiveEdge = wbcEffectivePaneDropEdge(layout, target, committedEdge, isEmptyWorkspace);
  var pluginPayload = wbcHasPluginViewDrag(event) ? wbcReadPluginViewDrag(event) : null;
  var projectOwnedPlugin = String(pluginPayload && pluginPayload.paneOwnerScope || "chat") === "project";
  var projectScoped = isEmptyWorkspace || projectOwnedPlugin;
  var destinationOwnerId = projectScoped && context.projectPaneOwnerKey
    ? context.projectPaneOwnerKey() : "";
  var dropped = wbcDroppedPaneCard(context, event, layout, target, targetCardId, effectiveEdge);
  if (!dropped.card) return;
  if (context.paneCardDragImageCleanupRef.current) context.paneCardDragImageCleanupRef.current();
  if (dropped.droppedChatSelection) {
    wbcClearPaneDropState(context);
    context.selectChat(dropped.droppedChatSelection);
    return;
  }
  context.updatePaneLayout(function (current) {
    var placementLayout = projectScoped ? layout : current;
    return wbcPlacePaneCard(
      placementLayout, dropped.card, target.side, effectiveEdge, dropped.sourceCardId, targetCardId
    );
  }, destinationOwnerId || undefined);
  if (projectScoped && context.activateProjectPaneWorkspace) context.activateProjectPaneWorkspace();
  wbcClearPaneDropState(context);
}

function wbcPlaceExistingPaneCard(context, sourceCardId, targetCardId, edge) {
  var layout = context.paneLayoutFor();
  var source = wbcPaneCardLocation(layout, sourceCardId);
  var target = wbcPaneCardLocation(layout, targetCardId);
  if (!source || !target || String(sourceCardId || "") === String(targetCardId || "")) return;
  var axisEdge = edge === "left" || edge === "right";
  var effectiveEdge = axisEdge
    ? edge : ((layout[target.side] || []).length >= 2 ? "replace" : edge);
  context.updatePaneLayout(function (current) {
    var currentSource = wbcPaneCardLocation(current, sourceCardId);
    var currentTarget = wbcPaneCardLocation(current, targetCardId);
    if (!currentSource || !currentTarget) return current;
    if (!axisEdge && currentSource.side === currentTarget.side
      && current[currentTarget.side].length === 2) {
      var reordered = {
        left: current.left.slice(), right: current.right.slice(),
        leftRatio: current.leftRatio, rightRatio: current.rightRatio,
      };
      if (currentSource.index !== currentTarget.index) reordered[currentTarget.side].reverse();
      return reordered;
    }
    return wbcPlacePaneCard(
      current, currentSource.card, currentTarget.side,
      effectiveEdge, sourceCardId, targetCardId
    );
  });
  context.setPaneCardDragId("");
  context.setPaneDropTarget(null);
}

export { wbcDroppedPaneCard, wbcCommittedPaneDropEdge, wbcHandlePaneDrop, wbcPlaceExistingPaneCard }
