import { WbcVoice, useWbcEffect, useWbcRef, useWbcState, wbcErrorText } from "../../workbench-chat.jsx"
import { createSideChat, createSideChatDraft, deleteSideChat, isSideChatDraft, listSideChats } from "./side-chat-api.jsx"

function mergeSideChatList(current, incoming) {
  if (!incoming || !incoming.id) return current;
  var matchKey = incoming.clientKey || incoming.id;
  var found = false;
  var next = current.map(function (item) {
    if (item.id === incoming.id || (item.clientKey && item.clientKey === matchKey)) {
      found = true;
      return Object.assign({}, item, incoming, {
        clientKey: item.clientKey || incoming.clientKey || "",
        messages: Array.isArray(item.messages) && item.messages.length && !(Array.isArray(incoming.messages) && incoming.messages.length)
          ? item.messages
          : (incoming.messages || item.messages || []),
      });
    }
    return item;
  });
  return found ? next : next.concat([incoming]);
}

function useSideChatEvents(enabled, activeChatIdRef, setSideChats, setActiveId, closeSideChatCard, setSideTab) {
  var closeCardRef = useWbcRef(closeSideChatCard);
  closeCardRef.current = closeSideChatCard;
  useWbcEffect(function () {
    if (!enabled) return undefined;
    function onEvent(event) {
      var detail = event && event.detail;
      if (!detail || String(detail.parent_chat_id || "") !== String(activeChatIdRef.current || "")) return;
      if (detail.change === "created" && detail.sideChat) {
        setSideChats(function (current) { return mergeSideChatList(current, detail.sideChat); });
      } else if (detail.change === "deleted" && detail.side_chat_id) {
        var deletedId = String(detail.side_chat_id);
        function pruneDeleted() {
          setSideChats(function (current) {
            var next = current.filter(function (item) { return String(item.id || "") !== deletedId; });
            if (!next.length && setSideTab) setSideTab(function (tab) { return tab === "side-chats" ? "" : tab; });
            setActiveId(function (prev) { return prev === deletedId ? (next.length ? next[next.length - 1].id : "") : prev; });
            return next;
          });
        }
        if (closeCardRef.current) closeCardRef.current(deletedId, pruneDeleted);
        else pruneDeleted();
      } else if (detail.change === "parent_deleted") {
        setSideChats([]);
        setActiveId("");
      } else if (detail.sideChat && detail.sideChat.id) {
        setSideChats(function (current) {
          var targetId = String(detail.sideChat.id);
          if (!current.some(function (item) { return String(item.id || "") === targetId; })) return current;
          return mergeSideChatList(current, detail.sideChat);
        });
      }
    }
    window.addEventListener("cyrene:side-chat-changed", onEvent);
    return function () { window.removeEventListener("cyrene:side-chat-changed", onEvent); };
  }, [enabled]);
}

function useSideChatLoader(enabled, activeChatId, activeChatIdRef, setSideChats, setLoading, setActiveId) {
  useWbcEffect(function () {
    var chatId = String(activeChatId || "");
    var cancelled = false;
    if (!enabled || !chatId) {
      setSideChats([]); setLoading(false); setActiveId("");
      return undefined;
    }
    setSideChats([]); setLoading(true);
    listSideChats(chatId).then(function (items) {
      if (cancelled || activeChatIdRef.current !== chatId) return;
      setSideChats(items);
      if (items.length) setActiveId(items[items.length - 1].id);
    }).catch(function () {
      if (!cancelled && activeChatIdRef.current === chatId) setSideChats([]);
    }).finally(function () {
      if (!cancelled && activeChatIdRef.current === chatId) setLoading(false);
    });
    return function () { cancelled = true; };
  }, [enabled, activeChatId]);
}

function persistSideChatDraft(draft, ctx) {
  var key = String(draft && (draft.clientKey || draft.id) || "");
  if (!draft || !isSideChatDraft(draft)) return Promise.resolve(draft);
  if (ctx.pendingPersistRef.current[key]) return ctx.pendingPersistRef.current[key];
  var currentParent = String(ctx.activeChatIdRef.current || "");
  var parentPromise = currentParent ? Promise.resolve(currentParent) : ctx.ensureChat();
  var promise = parentPromise.then(function (parentChatId) {
    return createSideChat(parentChatId, {
      quote: draft.sourceQuote || "",
      sourceMessageId: draft.sourceMessageId || "",
      anchorCreatedAt: draft.anchorCreatedAt || "",
    });
  }).then(function (created) {
    delete ctx.pendingPersistRef.current[key];
    if (!created || !created.id) return null;
    var hydrated = Object.assign({}, created, { clientKey: key, isDraft: false });
    ctx.setSideChats(function (current) {
      var replaced = false;
      var next = [];
      current.forEach(function (item) {
        if (item.id === draft.id || item.clientKey === key) {
          if (!replaced) {
            var existingMessages = Array.isArray(item.messages) ? item.messages : [];
            var keepMessages = existingMessages.length && !(Array.isArray(hydrated.messages) && hydrated.messages.length);
            var nextStatus = item.status === "running" && hydrated.status !== "running" ? "running" : hydrated.status;
            next.push(Object.assign({}, hydrated, {
              status: nextStatus,
              messages: keepMessages ? existingMessages : (hydrated.messages || []),
            }));
            replaced = true;
          }
          return;
        }
        if (item.id === created.id) return;
        next.push(item);
      });
      return replaced ? next : next.concat([hydrated]);
    });
    ctx.setActiveId(created.id);
    if (ctx.replaceSideChatCardPayload) ctx.replaceSideChatCardPayload(draft.id, created.id);
    return hydrated;
  }).catch(function (error) {
    delete ctx.pendingPersistRef.current[key];
    if (ctx.setErrorKind) ctx.setErrorKind("message");
    if (ctx.setError) ctx.setError(wbcErrorText(error));
    throw error;
  });
  ctx.pendingPersistRef.current[key] = promise;
  return promise;
}

function removeSideChatItem(targetId, ctx) {
  var id = String(targetId || "");
  if (!id) return Promise.resolve();
  var existing = ctx.sideChats.find(function (item) { return item.id === id; });
  function pruneState() {
    ctx.setSideChats(function (current) {
      var next = current.filter(function (item) { return item.id !== id; });
      if (!next.length && ctx.setSideTab) ctx.setSideTab(function (tab) { return tab === "side-chats" ? "" : tab; });
      ctx.setActiveId(function (prev) { return prev === id ? (next.length ? next[next.length - 1].id : "") : prev; });
      return next;
    });
  }
  function pruneLocal() {
    if (ctx.closeSideChatCard) ctx.closeSideChatCard(id, pruneState);
    else pruneState();
  }
  if (!existing || isSideChatDraft(existing)) { pruneLocal(); return Promise.resolve(); }
  WbcVoice.stop();
  pruneLocal();
  return deleteSideChat(id).catch(function (error) {
    if (ctx.setErrorKind) ctx.setErrorKind("message");
    if (ctx.setError) ctx.setError(wbcErrorText(error));
  });
}

function seedDraftInitialSubmission(draft, submission) {
  if (!submission) return draft;
  var msg = {
    id: "side_pending_" + Date.now(),
    role: "user",
    content: String(submission.message || "").trim(),
    attachments: Array.isArray(submission.attachments) ? submission.attachments : [],
    createdAt: new Date().toISOString(),
    optimistic: true,
  };
  if (Array.isArray(submission.viewerSelections) && submission.viewerSelections.length) {
    msg.viewerSelections = submission.viewerSelections;
  }
  return Object.assign({}, draft, { status: "running", messages: [msg] });
}

function useSideChatController(config) {
  var { enabled, activeChat, activeChatId, activeChatIdRef, ensureChat, openPaneContent, replaceSideChatCardPayload, closeSideChatCard, setSideTab, setError, setErrorKind } = config;
  var [sideChats, setSideChats] = useWbcState([]);
  var [loading, setLoading] = useWbcState(false);
  var [activeId, setActiveId] = useWbcState("");
  var pendingPersistRef = useWbcRef({});
  var initialSubmissionsRef = useWbcRef({});
  useSideChatLoader(enabled, activeChatId, activeChatIdRef, setSideChats, setLoading, setActiveId);
  useSideChatEvents(enabled, activeChatIdRef, setSideChats, setActiveId, closeSideChatCard, setSideTab);

  function updateSideChat(nextItem) {
    if (!nextItem || !nextItem.id) return;
    setSideChats(function (current) {
      return current.map(function (item) {
        return (item.id === nextItem.id || (nextItem.clientKey && item.clientKey === nextItem.clientKey)) ? nextItem : item;
      });
    });
  }
  function openNewSideChat(options) {
    if (!enabled) return null;
    var opts = options || {};
    var draft = createSideChatDraft(activeChat, { quote: opts.quote || "", sourceMessageId: opts.sourceMessageId || "" });
    if (opts.initialSubmission) {
      initialSubmissionsRef.current[draft.clientKey] = opts.initialSubmission;
      draft = seedDraftInitialSubmission(draft, opts.initialSubmission);
    }
    setSideChats(function (current) { return current.concat([draft]); });
    setActiveId(draft.id);
    openPaneContent("side-chat", draft.id, { side: "right", sourceCardId: "chat:" + String(activeChatId || ""), promoteSourceLeft: true });
    return draft;
  }
  var ops = { pendingPersistRef, activeChatIdRef, ensureChat, setSideChats, setActiveId, replaceSideChatCardPayload, closeSideChatCard, setSideTab, setError, setErrorKind, sideChats };
  return {
    sideChats: sideChats, loading: loading, activeId: activeId, setActiveId: setActiveId,
    openNewSideChat: openNewSideChat,
    ensurePersisted: function (draft) { return persistSideChatDraft(draft, ops); },
    updateSideChat: updateSideChat,
    deleteSideChat: function (id) { return removeSideChatItem(id, ops); },
    getInitialSubmission: function (item) { var k = item && (item.clientKey || item.id); return k ? (initialSubmissionsRef.current[k] || null) : null; },
    consumeInitialSubmission: function (key) { if (key && initialSubmissionsRef.current[key]) delete initialSubmissionsRef.current[key]; },
    findSideChat: function (id) { return sideChats.find(function (item) { return String(item.id || "") === String(id || "") || String(item.clientKey || "") === String(id || ""); }) || null; },
  };
}

export { useSideChatController }
