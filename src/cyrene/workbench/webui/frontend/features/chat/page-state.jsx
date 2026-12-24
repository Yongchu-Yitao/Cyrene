import { useWbcEffect, useWbcRef, useWbcState, wbcLoadDraftAgentBinding, wbcSaveDraftAgentBinding } from "../../workbench-chat.jsx"

// Request ownership remains with the page sequencer. Only matching project
// projections may populate the shared cache. Keep notification dependencies
// tied to data changes, so a project switch cannot publish the old list again.
export function useWbcChatProjections(projectId, chatCache, onChatsChange) {
  var [chats, setChats] = useWbcState([]);
  var chatsRef = useWbcRef([]);
  var chatsProjectIdRef = useWbcRef("");
  var [activeChat, setActiveChat] = useWbcState(null);
  useWbcEffect(function () {
    chatsRef.current = chats;
    if (
      projectId
      && chatsProjectIdRef.current === projectId
      && Array.isArray(chats)
      && chats.every(function (chat) { return String((chat && chat.projectId) || "") === String(projectId); })
    ) {
      chatCache.lists[projectId] = chats;
    }
    if (onChatsChange && projectId) onChatsChange(projectId, chats);
  }, [chats]);
  useWbcEffect(function () {
    if (
      activeChat
      && activeChat.id
      && String(activeChat.projectId || "") === String(projectId)
    ) {
      chatCache.details[activeChat.id] = activeChat;
    }
  }, [activeChat]);
  return { chats, setChats, chatsRef, chatsProjectIdRef, activeChat, setActiveChat };
}

export function useWbcDraftAgentBinding(projectId, agentsAvailable) {
  // Draft Agent binding for a not-yet-created chat (handoff §8.3): the first
  // message's lazy createChat() submits this binding instead of creating a
  // default-Agent chat and immediately rebinding it.
  var [draftAgentBinding, setDraftAgentBinding] = useWbcState(function () {
    return wbcLoadDraftAgentBinding(projectId);
  });
  var draftAgentBindingRef = useWbcRef(draftAgentBinding);
  if (!agentsAvailable) draftAgentBindingRef.current = null;
  useWbcEffect(function () { draftAgentBindingRef.current = draftAgentBinding; }, [draftAgentBinding]);
  useWbcEffect(function () {
    if (agentsAvailable) return;
    draftAgentBindingRef.current = null;
    setDraftAgentBinding(null);
    wbcSaveDraftAgentBinding(projectId, null);
  }, [agentsAvailable, projectId]);
  function handleDraftAgentChange(binding) {
    setDraftAgentBinding(binding || null);
    wbcSaveDraftAgentBinding(projectId, binding || null);
  }
  return { draftAgentBinding, setDraftAgentBinding, draftAgentBindingRef, handleDraftAgentChange };
}

export function useWbcSplitSide() {
  // Which side of the conversation the detail split anchors to. Global across
  // chats (like the split width) so the choice survives conversation switches.
  var [splitSide, setSplitSide] = useWbcState(function () {
    try {
      return localStorage.getItem("wbc-split-side") === "left" ? "left" : "right";
    } catch (e) {
      return "right";
    }
  });
  function toggleSplitSide() {
    setSplitSide(function (current) {
      var next = current === "left" ? "right" : "left";
      try { localStorage.setItem("wbc-split-side", next); } catch (e) {}
      return next;
    });
  }
  // Idempotent setter used by the grip drag so moving the pointer across the
  // window midline follows the split live without toggling on every move.
  function setSplitSideDirect(next) {
    setSplitSide(function (current) {
      if (current === next) return current;
      try { localStorage.setItem("wbc-split-side", next); } catch (e) {}
      return next;
    });
  }
  return { splitSide, toggleSplitSide, setSplitSideDirect };
}

function wbcPruneBlockedPaneCards(current, blockedKinds, defaultPaneLayout) {
  var next = Object.assign({}, current);
  var changed = false;
  Object.keys(current).forEach(function (key) {
    var layout = current[key] || {};
    var prevLeft = layout.left || [];
    var prevRight = layout.right || [];
    var left = prevLeft.filter(function (card) { return !blockedKinds.has(card && card.kind); });
    var right = prevRight.filter(function (card) { return !blockedKinds.has(card && card.kind); });
    if (left.length === prevLeft.length && right.length === prevRight.length) return;
    if (!left.length && right.length) { left = right; right = []; }
    var emptyOwner = String(key).indexOf("project:") === 0 ? "" : key;
    next[key] = left.length || right.length
      ? Object.assign({}, layout, { left: left, right: right })
      : defaultPaneLayout(emptyOwner);
    changed = true;
  });
  return changed ? next : current;
}

export function wbcPruneDisabledPluginResources(ctx) {
  if (ctx.mapAvailable && ctx.browserAvailable && ctx.sideChatAvailable) return;
  var blocked = [];
  if (!ctx.mapAvailable) blocked.push("map");
  if (!ctx.browserAvailable) blocked.push("browser");
  if (!ctx.sideChatAvailable) blocked.push("side-chat");
  var blockedKinds = new Set(blocked);
  ctx.splitSelection.pruneResources(function (value) { return value && blockedKinds.has(value.type); });
  ctx.setPaneLayoutsByChat(function (current) {
    return wbcPruneBlockedPaneCards(current, blockedKinds, ctx.defaultPaneLayout);
  });
  if ((!ctx.mapAvailable && ctx.sideTab === "map")
      || (!ctx.browserAvailable && ctx.sideTab === "browser")
      || (!ctx.sideChatAvailable && ctx.sideTab === "side-chats")) {
    ctx.setSideTab("");
  }
  if (!ctx.browserAvailable) {
    ctx.browserRestoredRef.current = {};
    ctx.setBrowserActiveByChat({});
    ctx.setBrowserWindowModeByChat({});
  }
}

function wbcSerializePaneCardKind(card) {
  var kind = card && card.kind;
  if (kind === "plugin-view" || kind === "chat" || kind === "terminal") return kind;
  if (kind === "file" || kind === "viewer") return "file";
  return "other";
}

function wbcReadStringField(obj, primary, fallback) {
  if (!obj) return "";
  return String(obj[primary] || obj[fallback] || "");
}

function wbcSerializePluginViewFields(card) {
  var isPluginView = Boolean(card && card.kind === "plugin-view");
  if (!isPluginView) {
    return { pack_id: "", view_id: "", instance_id: "", device_id: "", session_id: "" };
  }
  var payload = card.payload && typeof card.payload === "object" ? card.payload : null;
  var state = payload && payload.state && typeof payload.state === "object" ? payload.state : null;
  var instanceId = wbcReadStringField(payload, "instanceId", "instance_id");
  return {
    pack_id: wbcReadStringField(payload, "packId", "pack_id"),
    view_id: wbcReadStringField(payload, "viewId", "view_id"),
    instance_id: instanceId,
    device_id: state && state.device_id ? String(state.device_id) : instanceId,
    session_id: state && state.session_id ? String(state.session_id) : "",
  };
}

export function wbcSerializePaneCardSummary(card) {
  var isChat = Boolean(card && card.kind === "chat");
  var pluginFields = wbcSerializePluginViewFields(card);
  return Object.assign({
    card_id: String(card && card.id || ""),
    kind: wbcSerializePaneCardKind(card),
    chat_id: isChat ? String(card.payload || "") : "",
    meta: Object.assign({}, card && card.meta || {}),
  }, pluginFields);
}

function wbcOpenWorkspaceChatTab(ctx, request, item, complete) {
  var targetChatId = String(item.id || "");
  if (!targetChatId || targetChatId === String(ctx.activeChatId || "")) {
    complete();
    return;
  }
  var sameProject = ctx.chatsProjectIdRef.current === String(ctx.projectId || "");
  var hasChat = sameProject && ctx.chats.some(function (chat) {
    return String(chat && chat.id || "") === targetChatId;
  });
  if (hasChat) {
    ctx.selectChat(targetChatId);
    return;
  }
  if (!ctx.loading && sameProject && ctx.workspaceTabRefreshRequestRef.current !== request.id) {
    ctx.workspaceTabRefreshRequestRef.current = request.id;
    ctx.refreshChats(targetChatId).then(function (list) {
      if (!list.some(function (chat) { return String(chat && chat.id || "") === targetChatId; })) complete();
    }).catch(complete);
  }
}

function wbcOpenWorkspaceLocationTab(ctx, item, location, complete) {
  var ownerChatId = String(location.ownerChatId || "");
  if (!ownerChatId) {
    if (!ctx.projectPaneActiveRef.current) ctx.activateProjectPaneWorkspace();
    ctx.setSelectedWorkspaceTabKey(String(item.kind || "") + ":" + String(item.id || ""));
    complete();
    return;
  }
  if (ownerChatId !== String(ctx.activeChatId || "")) {
    ctx.selectChat(ownerChatId);
    return;
  }
  ctx.setSelectedWorkspaceTabKey(String(item.kind || "") + ":" + String(item.id || ""));
  complete();
}

function wbcCloseWorkspaceTab(ctx, location, complete) {
  var ownerKey = ctx.paneOwnerKey(location.ownerChatId);
  var fallback = ownerKey === ctx.paneOwnerKey(ctx.activeChatId) ? ctx.paneLayout : null;
  var ownerLayout = ctx.paneLayoutsByChat[ownerKey] || fallback;
  var card = ownerLayout && ownerLayout.left.concat(ownerLayout.right).find(function (candidate) {
    return String(candidate && candidate.id || "") === String(location.paneCardId || "");
  });
  if (!card) {
    complete();
    return;
  }
  Promise.resolve(ctx.closePaneCardWithConfirmation(card, location.ownerChatId)).then(complete, complete);
}

export function wbcHandleWorkspaceTabRequest(ctx) {
  var request = ctx.workspaceTabRequest;
  var item = request && request.item;
  if (!request || !item || String(item.projectId || "") !== String(ctx.projectId || "")) return;
  function complete() {
    if (ctx.onWorkspaceTabRequestHandled) ctx.onWorkspaceTabRequestHandled(request.id);
  }
  if (request.action === "open" && item.kind === "chat") {
    wbcOpenWorkspaceChatTab(ctx, request, item, complete);
    return;
  }
  var locations = Array.isArray(item.locations) ? item.locations : [];
  var location = locations.find(function (entry) {
    return String(entry && entry.ownerChatId || "") === String(ctx.activeChatId || "");
  }) || locations[0];
  if (!location) { complete(); return; }
  if (request.action === "open") {
    wbcOpenWorkspaceLocationTab(ctx, item, location, complete);
  } else if (request.action === "close") {
    wbcCloseWorkspaceTab(ctx, location, complete);
  } else {
    complete();
  }
}

function wbcMatchesPluginViewCard(card, target) {
  if (!card || card.kind !== "plugin-view") return false;
  var candidate = card.payload || {};
  return wbcReadStringField(candidate, "packId", "pack_id") === target.packId
    && wbcReadStringField(candidate, "viewId", "view_id") === target.viewId
    && wbcReadStringField(candidate, "instanceId", "instance_id") === target.instanceId;
}

function wbcCollectReplacedPluginCards(ctx, projectOwned, projectOwnerId, target) {
  var layout = ctx.paneLayoutFor(projectOwned ? projectOwnerId : ctx.activeChatId);
  var cards = layout.left.concat(layout.right);
  if (!projectOwned) return cards;
  Object.keys(ctx.paneLayoutsByChat).forEach(function (ownerId) {
    if (ownerId === projectOwnerId) return;
    var other = ctx.paneLayoutsByChat[ownerId] || {};
    var matched = (other.left || []).concat(other.right || []).filter(function (card) {
      return wbcMatchesPluginViewCard(card, target);
    });
    cards = cards.concat(matched);
  });
  return cards;
}

function wbcPluginCloseTarget(existingCard) {
  if (!existingCard || existingCard.kind !== "plugin-view") return null;
  var payload = existingCard.payload;
  var state = payload && payload.state ? payload.state : {};
  var method = String(state.closeMethod || "");
  var sessionId = String(state.session_id || "");
  if (!method || !sessionId) return null;
  return { packId: String(payload.packId || ""), method: method, sessionId: sessionId };
}

function wbcClosePluginCardSessions(cards, pluginFrontendService, projectId) {
  var closed = {};
  cards.forEach(function (existingCard) {
    var existingCardId = String(existingCard && existingCard.id || "");
    if (existingCardId && closed[existingCardId]) return;
    if (existingCardId) closed[existingCardId] = true;
    var target = wbcPluginCloseTarget(existingCard);
    if (!target) return;
    pluginFrontendService.call(
      target.packId,
      target.method,
      { session_id: target.sessionId },
      projectId
    ).catch(function () {});
  });
}

function wbcPruneOtherPluginOwners(current, projectOwnerId, target) {
  var next = {};
  Object.keys(current).forEach(function (ownerId) {
    var layout = current[ownerId] || {};
    function keep(card) { return ownerId === projectOwnerId || !wbcMatchesPluginViewCard(card, target); }
    next[ownerId] = Object.assign({}, layout, {
      left: (layout.left || []).filter(keep),
      right: (layout.right || []).filter(keep),
    });
  });
  return next;
}

export function wbcOpenPluginViewCard(ctx, payload, options) {
  var scopeSource = (options && options.ownerScope) || (payload && payload.paneOwnerScope) || "chat";
  var projectOwned = String(scopeSource) === "project";
  var projectOwnerId = projectOwned ? ctx.projectPaneOwnerKey() : "";
  var requestedOptions = Object.assign({}, options || {}, projectOwned ? { ownerChatId: projectOwnerId } : {});
  var target = {
    packId: wbcReadStringField(payload, "packId", "pack_id"),
    viewId: wbcReadStringField(payload, "viewId", "view_id"),
    instanceId: wbcReadStringField(payload, "instanceId", "instance_id"),
  };
  if (options && options.replaceWorkspace) {
    var replaced = wbcCollectReplacedPluginCards(ctx, projectOwned, projectOwnerId, target);
    wbcClosePluginCardSessions(replaced, ctx.pluginFrontendService, ctx.projectId);
    if (projectOwned) {
      ctx.setPaneLayoutsByChat(function (current) {
        return wbcPruneOtherPluginOwners(current, projectOwnerId, target);
      });
    }
  }
  ctx.activateWorkspace();
  if (projectOwned) ctx.activateProjectPaneWorkspace();
  var openedCard = ctx.openPaneContent(
    "plugin-view",
    Object.assign({ projectId: ctx.projectId }, payload || {}),
    requestedOptions
  );
  if (projectOwned && openedCard) {
    ctx.setSelectedWorkspaceTabKey("plugin-view:" + String(openedCard.id || ""));
  }
  return openedCard;
}
