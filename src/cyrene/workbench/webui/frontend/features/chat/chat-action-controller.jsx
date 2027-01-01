import { beginAnswerProjection, guidanceProjection, hydrateAnswerProjection } from "./answer-projection.mjs"
import { isPermissionQuestion } from "./behavior.mjs"
import { WbcVoice, wbcClearModelOutputForRetry, wbcErrorText, wbcMergeChronologicalMessages, wbcNormalizePermissionMode, wbcRetryTurnSelection } from "../../workbench-chat.jsx"
import { wbcIsLiveAgentRequest } from "./conversation.jsx"

function wbcHandleGuidance(context, message, attachments = [], viewerSelections = []) {
  var chatId = context.activeChatIdRef.current;
  var text = String(message || "").trim();
  var selections = Array.isArray(viewerSelections) ? viewerSelections : [];
  if (!chatId || (!text && !attachments.length && !selections.length)) return Promise.resolve(null);
  if (!context.runtimeEngine.isRunning(chatId)) {
    if (context.runtimeEngine && typeof context.runtimeEngine.deferSend === "function") {
      context.runtimeEngine.deferSend(chatId, { message: text, attachments, viewerSelections: selections }, context.model);
      return Promise.resolve({ deferred: true });
    }
    return Promise.reject(new Error("chat_not_running"));
  }
  var requestId = "guide_" + Date.now();
  var optimistic = {
    id: "guidance_pending_" + requestId, role: "user", content: text, attachments,
    ...(selections.length ? { viewerSelections: selections } : {}),
    createdAt: new Date().toISOString(), guidance: true, optimistic: true,
    clientRequestId: requestId,
  };
  context.setError("");
  guidanceProjection(context, chatId, { type: "begin", message: optimistic }, wbcMergeChronologicalMessages);
  return context.model.sendGuidance(chatId, text, requestId, attachments, selections).then(function (response) {
    if (response && response.userMessage) {
      guidanceProjection(context, chatId, { type: "confirm", message: response.userMessage, optimisticId: optimistic.id }, wbcMergeChronologicalMessages);
    }
    return response;
  }).catch(function (error) {
    guidanceProjection(context, chatId, { type: "reject", requestId: requestId }, wbcMergeChronologicalMessages);
    if (error && error.code === "chat_not_running") {
      context.runtimeEngine.deferSend(chatId, { message: text, attachments, viewerSelections: selections }, context.model);
      return { deferred: true };
    }
    context.setErrorKind("message");
    context.setError(wbcErrorText(error));
    throw error;
  });
}

function wbcAnswerLiveAgentRequest(context, chatId, questionId, optionText, formAnswer, request) {
  var response = String(request.kind || "") === "permission.requested"
    ? { type: "option", optionId: String(optionText || "") }
    : (formAnswer
      ? { type: "form", form: optionText.values && typeof optionText.values === "object" ? optionText.values : {} }
      : { type: "text", text: String(optionText || "") });
  beginAnswerProjection({ setChats: context.setChats, setActiveChat: context.setActiveChat,
    cache: context.chatCache.details }, chatId);
  context.runtimeEngine.update(chatId, function (runtime) {
    return runtime ? { ...runtime, pendingQuestion: null } : runtime;
  });
  return context.model.answerAgentRequest(chatId, questionId, response).catch(function (error) {
    context.runtimeEngine.update(chatId, function (runtime) {
      return runtime ? { ...runtime, pendingQuestion: request } : runtime;
    });
    if (context.chatCache.details[chatId]) {
      context.chatCache.details[chatId] = { ...context.chatCache.details[chatId], pendingQuestion: request, status: "idle" };
    }
    context.setChats(function (chats) {
      return chats.map(function (chat) { return String(chat.id || "") === chatId
        ? { ...chat, pendingQuestion: request, status: "idle", runStatus: "awaiting_user" } : chat; });
    });
    context.setActiveChat(function (previous) {
      return previous && String(previous.id || "") === chatId
        ? { ...previous, pendingQuestion: request, status: "idle" } : previous;
    });
    if (context.activeChatIdRef.current === chatId) context.setError(wbcErrorText(error));
    throw error;
  });
}

function wbcHydrateAnsweredChat(context, chatId) {
  var hydrationSequence = context.beginChatHydration(chatId);
  return context.model.getChat(chatId).then(function (chat) {
    hydrateAnswerProjection({
      cache: context.chatCache.details, setActiveChat: context.setActiveChat,
      activeChatId: function () { return context.activeChatIdRef.current; },
      isCurrent: function () { return context.isCurrentChatHydration(chatId, hydrationSequence); },
    }, chatId, chat);
  });
}

function wbcAnswerRegularQuestion(context, chatId, questionId, optionText, resumeMode, summary, request) {
  var permissionMode = context.activeChatIdRef.current === chatId
    && context.activeChat && context.activeChat.permissionMode
    ? context.activeChat.permissionMode : summary.permissionMode;
  var suppressUserMessage = isPermissionQuestion(request) || String(questionId || "").startsWith("permission_");
  beginAnswerProjection({ setChats: context.setChats, setActiveChat: context.setActiveChat,
    cache: context.chatCache.details }, chatId);
  context.beginChatHydration(chatId);
  return Promise.resolve(context.runtimeEngine.start(chatId, {
    message: optionText, questionId: questionId,
    suppressUserMessage: suppressUserMessage,
    mode: wbcNormalizePermissionMode(resumeMode, permissionMode || "default"),
  }, context.model)).finally(function () {
    return wbcHydrateAnsweredChat(context, chatId).then(function () { return context.refreshChats(); });
  });
}

function wbcAnswerQuestionForChat(context, chatId, questionId, optionText, resumeMode) {
  chatId = String(chatId || "");
  var formAnswer = optionText && typeof optionText === "object" && optionText.__agentForm === true;
  if (!chatId || !questionId || (!formAnswer && !optionText)) return Promise.resolve(null);
  WbcVoice.stop();
  var summary = context.chatsRef.current.find(function (chat) {
    return String(chat && chat.id || "") === chatId;
  }) || {};
  var detail = context.activeChatIdRef.current === chatId
    ? (context.activeChat || {}) : (context.chatCache.details[chatId] || {});
  var request = detail.pendingQuestion || summary.pendingQuestion || null;
  if (context.activeChatIdRef.current === chatId) context.setError("");
  if (wbcIsLiveAgentRequest(request)) {
    return wbcAnswerLiveAgentRequest(context, chatId, questionId, optionText, formAnswer, request);
  }
  return wbcAnswerRegularQuestion(context, chatId, questionId, optionText, resumeMode, summary, request);
}

function wbcHandleRetryMessage(context, messageId) {
  var chat = context.activeChat;
  if (!chat) return;
  if (context.runtimeEngine.isRunning(chat.id)) {
    workbenchServices.feedback().showToast(wbcT("workbenchChat.error.retryRunning", "Wait for the run to end, or stop it before retrying."), "info");
    return;
  }
  if (context.retryPendingChatIdRef.current) {
    workbenchServices.feedback().showToast(wbcT("workbenchChat.error.retryPending", "Retry is already being prepared."), "info");
    return;
  }
  var chatId = String(chat.id || "");
  var targetMessageId = typeof messageId === "string" ? messageId : "";
  var selection = wbcRetryTurnSelection(chat, targetMessageId);
  var retryMode = wbcNormalizePermissionMode(chat.permissionMode, "auto");
  context.retryPendingChatIdRef.current = chatId;
  // A transcript request started before retry still contains the durable old
  // output. Invalidate it before the clear animation so its late response
  // cannot restore the reply that the user just removed.
  context.beginChatHydration(chatId);
  context.setError(""); context.setErrorKind("load");
  context.setRetryClearingMessageIds(selection.outputIds);
  function startRetryAfterClear() {
    var cached = context.chatCache.details[chatId];
    if (cached) context.chatCache.details[chatId] = wbcClearModelOutputForRetry(cached, targetMessageId);
    context.setActiveChat(function (previous) {
      return !previous || String(previous.id || "") !== chatId
        ? previous : wbcClearModelOutputForRetry(previous, targetMessageId);
    });
    context.setRetryClearingMessageIds([]);
    context.retryPendingChatIdRef.current = "";
    context.runtimeEngine.start(chatId, {
      retry: true,
      mode: retryMode,
      retryTruncateAfterMessageId: selection.truncateAfterMessageId,
      ...(typeof chat.boostActive === "boolean" ? { boost: chat.boostActive } : {}),
      ...(typeof chat.boostAllowExternalAgents === "boolean" ? { boostAllowExternalAgents: chat.boostAllowExternalAgents } : {}),
    }, context.model);
  }
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!selection.outputIds.length || reduceMotion) { startRetryAfterClear(); return; }
  context.retryClearCommitRef.current = startRetryAfterClear;
}

function wbcSyncUpdatedChat(context, updatedChat) {
  if (!updatedChat || !updatedChat.id) return;
  if (context.chatCache && context.chatCache.details) {
    context.chatCache.details[updatedChat.id] = updatedChat;
  }
  context.setActiveChat(function (previous) {
    return previous && previous.id === updatedChat.id ? updatedChat : previous;
  });
  context.setChats(function (previous) {
    return (Array.isArray(previous) ? previous : []).map(function (item) {
      if (!item || item.id !== updatedChat.id) return item;
      return {
        ...item,
        updatedAt: updatedChat.updatedAt || item.updatedAt,
        messageCount: Array.isArray(updatedChat.messages) ? updatedChat.messages.length : item.messageCount,
      };
    });
  });
}

function wbcHandleEditMessage(context, messageId, newContent, options) {
  var chat = context.activeChat;
  if (!chat || context.runtimeEngine.isRunning(chat.id) || !messageId || !newContent) return;
  context.setError("");
  var replayMode = wbcNormalizePermissionMode(chat.permissionMode, "auto");
  var useFork = options && options.mode === "fork";
  if (useFork) {
    context.model.forkChat(chat.id, messageId, newContent).then(function (newChat) {
      newChat = { ...newChat, permissionMode: replayMode };
      context.setChats(function (previous) { return [newChat].concat(previous); });
      context.skipNextHydrationChatIdRef.current = newChat.id;
      context.selectChat(newChat.id);
      context.setActiveChat(newChat);
      return context.runtimeEngine.start(
        newChat.id,
        Object.assign({ retry: true, forkReplay: true, mode: replayMode }, typeof newChat.boostActive === "boolean" ? { boost: newChat.boostActive } : {}),
        context.model
      );
    }).catch(function (error) { context.setError(wbcErrorText(error)); });
    return;
  }
  context.model.editChatMessage(chat.id, messageId, newContent).then(function (result) {
    var updated = result && result.chat ? { ...result.chat, permissionMode: replayMode } : null;
    if (!updated) return null;
    context.skipNextHydrationChatIdRef.current = updated.id;
    wbcSyncUpdatedChat(context, updated);
    return context.runtimeEngine.start(
      updated.id,
      Object.assign({ retry: true, forkReplay: true, mode: replayMode }, typeof updated.boostActive === "boolean" ? { boost: updated.boostActive } : {}),
      context.model
    );
  }).catch(function (error) { context.setError(wbcErrorText(error)); });
}

function wbcHandleForkFromMessage(context, messageId) {
  var chat = context.activeChat;
  if (!chat || context.runtimeEngine.isRunning(chat.id) || !messageId) return Promise.resolve(null);
  context.setError("");
  return context.model.forkChat(chat.id, messageId, "", { preserveMessage: true }).then(function (newChat) {
    context.setChats(function (previous) { return [newChat].concat(previous); });
    context.skipNextHydrationChatIdRef.current = newChat.id;
    context.selectChat(newChat.id);
    context.setActiveChat(newChat);
    workbenchServices.feedback().showToast(wbcT("workbenchChat.msg.forkedToast", "Created a new branch"), "info");
    return newChat;
  }).catch(function (error) { context.setError(wbcErrorText(error)); return null; });
}

function wbcHandleDeleteMessages(context, messageIds, mode) {
  var chat = context.activeChat;
  if (!chat) return Promise.resolve(null);
  if (context.runtimeEngine.isRunning(chat.id)) {
    workbenchServices.feedback().showToast(wbcT("workbenchChat.msg.deleteRunning", "Wait for the run to finish before deleting messages."), "info");
    return Promise.resolve(null);
  }
  var ids = Array.isArray(messageIds) ? messageIds.filter(Boolean) : [];
  if (!ids.length) return Promise.resolve(null);
  context.setError("");
  return context.model.deleteChatMessages(chat.id, ids, mode || "single").then(function (result) {
    if (result && result.chat) wbcSyncUpdatedChat(context, result.chat);
    var count = ids.length;
    var label = mode === "single" && count === 1
      ? wbcT("workbenchChat.msg.deletedSingleToast", "Message deleted")
      : wbcT("workbenchChat.msg.deletedToast", "Deleted {count} messages", { count: count });
    workbenchServices.feedback().showToast(label, "info");
    return result;
  }).catch(function (error) { context.setError(wbcErrorText(error)); return null; });
}

function wbcHandleCreateChat(context) {
  return context.model.createChat(context.projectId).then(function (chat) {
    context.setChats(function (previous) { return [chat].concat(previous); });
    context.skipNextHydrationChatIdRef.current = chat.id;
    context.selectChat(chat.id);
    context.setActiveChat(chat);
    return chat;
  }).catch(function (error) { context.setError(wbcErrorText(error)); });
}

function wbcHandleRenameChat(context, chatId, title) {
  if (!chatId) return Promise.resolve();
  return context.model.renameChat(chatId, title).then(function (chat) {
    context.setActiveChat(function (previous) {
      return previous && previous.id === chat.id ? { ...previous, title: chat.title } : previous;
    });
    context.setChats(function (previous) {
      return previous.map(function (item) { return item.id === chat.id ? { ...item, title: chat.title } : item; });
    });
    return chat;
  });
}

function wbcHandleRename(context, title) {
  if (!context.activeChat) return Promise.resolve();
  return wbcHandleRenameChat(context, context.activeChat.id, title);
}

function wbcOpenQuickRename(context) {
  if (!context.activeChat) return;
  context.closePageContextMenu();
  context.setQuickRenameChat(context.activeChat);
}

export {
  wbcAnswerQuestionForChat, wbcHandleCreateChat, wbcHandleDeleteMessages,
  wbcHandleEditMessage, wbcHandleForkFromMessage, wbcHandleGuidance,
  wbcHandleRename, wbcHandleRenameChat, wbcHandleRetryMessage,
  wbcOpenQuickRename,
}
