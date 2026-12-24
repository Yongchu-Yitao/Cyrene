import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbcT } from "../../workbench-chat.jsx"

var SIDE_CHAT_KIND = "side-chat";
var SIDE_CHAT_CLIENT_COMMAND_ID = "side";
var SIDE_CHAT_CLIENT_ACTION = "open_side_chat";
var SIDE_CHAT_DRAFT_PREFIX = "side_draft_";

function sideChatApiJson(url, options) {
  return workbenchServices.api().json(url, options);
}

function getSideChatClientCommand() {
  return {
    id: SIDE_CHAT_CLIENT_COMMAND_ID,
    pack_id: "cyrene_side_chat",
    label: wbcT("workbenchChat.command.side.label", "Side chat"),
    description: wbcT("workbenchChat.command.side.desc", "Open a new side conversation branched from the current chat."),
    desc: wbcT("workbenchChat.command.side.desc", "Open a new side conversation branched from the current chat."),
    group: "workflow",
    source: "plugin_client",
    execution: "client",
    client_action: SIDE_CHAT_CLIENT_ACTION,
    activation: null,
    workflow: null,
  };
}

function listSideChats(parentChatId) {
  var id = String(parentChatId || "").trim();
  if (!id) return Promise.resolve([]);
  return sideChatApiJson(
    "/api/workbench/chats/" + encodeURIComponent(id) + "/side-chats",
    { toast: false }
  ).then(function (payload) {
    return Array.isArray(payload && payload.sideChats) ? payload.sideChats : [];
  });
}

function resolveAnchorTimestamp(parentChat) {
  var bestMs = Date.now();
  function consider(value) {
    var parsed = value ? Date.parse(String(value)) : NaN;
    if (Number.isFinite(parsed) && parsed > bestMs) bestMs = parsed;
  }
  if (parentChat && typeof parentChat === "object") {
    consider(parentChat.updatedAt);
    var messages = Array.isArray(parentChat.messages) ? parentChat.messages : [];
    for (var i = messages.length - 1; i >= 0; i -= 1) {
      var item = messages[i];
      if (!item || item.optimistic) continue;
      consider(item.createdAt);
      break;
    }
  }
  return new Date(bestMs).toISOString();
}

function createSideChat(parentChatId, options) {
  var id = String(parentChatId || "").trim();
  var opts = options || {};
  return sideChatApiJson(
    "/api/workbench/chats/" + encodeURIComponent(id) + "/side-chats",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        quote: String(opts.quote || ""),
        title: opts.title ? String(opts.title) : null,
        sourceMessageId: String(opts.sourceMessageId || ""),
        anchorCreatedAt: String(opts.anchorCreatedAt || ""),
        anchorUserTurns: typeof opts.anchorUserTurns === "number" ? opts.anchorUserTurns : null,
      }),
    }
  ).then(function (payload) {
    return payload && payload.sideChat ? payload.sideChat : null;
  });
}

function deleteSideChat(sideChatId) {
  var id = String(sideChatId || "").trim();
  if (!id) return Promise.resolve(null);
  return sideChatApiJson("/api/workbench/chats/" + encodeURIComponent(id), {
    method: "DELETE",
  });
}

function isSideChatDraft(sideChat) {
  return !!(sideChat && (sideChat.isDraft === true || String(sideChat.id || "").indexOf(SIDE_CHAT_DRAFT_PREFIX) === 0));
}

function countDurableUserTurns(chat) {
  if (!chat || typeof chat !== "object") return 0;
  var messages = Array.isArray(chat.messages) ? chat.messages : null;
  if (messages) {
    return messages.filter(function (item) {
      return item
        && item.role === "user"
        && !item.optimistic
        && !item.runtimeGuidance
        && !item.runtime_guidance;
    }).length;
  }
  return Math.max(0, Number(chat.completedTurnCount || 0));
}

function sideChatDisplayTitle(sideChat) {
  var raw = String((sideChat && (sideChat.sourceQuote || sideChat.title)) || "")
    .replace(/\s+/g, " ")
    .trim();
  return raw || wbcT("workbenchChat.sideChat.untitled", "Side chat");
}

function pickInheritedChatFields(parentChat) {
  var p = parentChat || {};
  return {
    model: String(p.model || ""),
    modelSelectionId: String(p.modelSelectionId || ""),
    reasoningEffort: String(p.reasoningEffort || ""),
    permissionMode: String(p.permissionMode || "default"),
    soulActive: p.soulActive,
    workspaceActive: p.workspaceActive,
    workspaceOverride: String(p.workspaceOverride || ""),
    shortTermMemoryActive: p.shortTermMemoryActive,
    projectMemoryActive: p.projectMemoryActive,
    contextActivations: p.contextActivations ? Object.assign({}, p.contextActivations) : {},
    remoteDeviceIds: Array.isArray(p.remoteDeviceIds) ? p.remoteDeviceIds.slice() : [],
  };
}

function createSideChatDraft(parentChat, options) {
  var opts = options || {};
  var quote = String(opts.quote || "").trim().slice(0, 12000);
  var sourceMessageId = String(opts.sourceMessageId || "").trim().slice(0, 160);
  var now = new Date().toISOString();
  var draftId = SIDE_CHAT_DRAFT_PREFIX + Date.now() + "_" + Math.random().toString(36).slice(2, 8);
  var compactQuote = quote.replace(/\s+/g, " ");
  return Object.assign({
    id: draftId,
    clientKey: draftId,
    kind: SIDE_CHAT_KIND,
    isDraft: true,
    parentChatId: String(parentChat && parentChat.id || ""),
    projectId: String(parentChat && parentChat.projectId || ""),
    title: compactQuote.slice(0, 28) || wbcT("workbenchChat.sideChat.untitled", "Side chat"),
    sourceQuote: quote,
    sourceMessageId: sourceMessageId,
    anchorCreatedAt: resolveAnchorTimestamp(parentChat),
    contextBranched: true,
    status: "idle",
    messages: [],
    createdAt: now,
    updatedAt: now,
  }, pickInheritedChatFields(parentChat));
}

function replaceSideChatCardInLayouts(current, draftId, persistedId) {
  var next = Object.assign({}, current), changed = false;
  function swap(card) {
    if (card && card.kind === "side-chat" && String(card.payload || "") === String(draftId)) {
      changed = true; return Object.assign({}, card, { payload: persistedId });
    }
    return card;
  }
  Object.keys(current).forEach(function (key) {
    var layout = current[key] || {};
    var prevChanged = changed;
    var left = (layout.left || []).map(swap), right = (layout.right || []).map(swap);
    if (changed !== prevChanged) next[key] = Object.assign({}, layout, { left: left, right: right });
  });
  return changed ? next : current;
}

function removeSideChatCardFromLayouts(current, targetId, defaultLayout) {
  var next = Object.assign({}, current), changed = false;
  function keep(card) {
    return !(card && card.kind === "side-chat" && String(card.payload || "") === String(targetId));
  }
  Object.keys(current).forEach(function (key) {
    var layout = current[key] || {};
    var left = (layout.left || []).filter(keep), right = (layout.right || []).filter(keep);
    if (left.length === (layout.left || []).length && right.length === (layout.right || []).length) return;
    if (!left.length && right.length) { left = right; right = []; }
    next[key] = left.length || right.length
      ? Object.assign({}, layout, { left: left, right: right })
      : defaultLayout(String(key).indexOf("project:") === 0 ? "" : key);
    changed = true;
  });
  return changed ? next : current;
}

export {
  SIDE_CHAT_CLIENT_ACTION,
  SIDE_CHAT_CLIENT_COMMAND_ID,
  SIDE_CHAT_DRAFT_PREFIX,
  SIDE_CHAT_KIND,
  countDurableUserTurns,
  createSideChat,
  createSideChatDraft,
  deleteSideChat,
  getSideChatClientCommand,
  isSideChatDraft,
  listSideChats,
  removeSideChatCardFromLayouts,
  replaceSideChatCardInLayouts,
  sideChatDisplayTitle,
}
