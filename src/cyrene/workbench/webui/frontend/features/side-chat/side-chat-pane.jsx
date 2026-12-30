import { WBC_ICONS, WbcSplitPickerMenu, WorkbenchChatModel, useWbcEffect, useWbcRef, useWbcState, wbcErrorText, wbcMergeChronologicalMessages, wbcNormalizePermissionMode, wbcPreserveLiveTimelineAnchors, wbcT } from "../../workbench-chat.jsx"
import { ensurePickerItems, splitPickerButtonProps } from "../chat/split-picker-helpers.mjs"
import { WbcMain, wbcIsLiveAgentRequest } from "../chat/conversation.jsx"
import { isPermissionQuestion } from "../chat/behavior.mjs"
import { WorkbenchChatRuntimes } from "../chat/file-resources.jsx"
import { isSideChatDraft, sideChatDisplayTitle } from "./side-chat-api.jsx"

var SIDE_CHAT_EXCLUDE_COMMANDS = ["side"];

function useSideChatCompletionSync(chatId, runtimeEngine, onFinished, onError) {
  var prevRunningRef = useWbcRef(false);
  useWbcEffect(function () {
    if (!chatId || !runtimeEngine || !runtimeEngine.subscribeSummary) {
      prevRunningRef.current = false;
      return undefined;
    }
    function sync(snapshot) {
      var active = Boolean(snapshot && snapshot[chatId]);
      var wasRunning = prevRunningRef.current;
      prevRunningRef.current = active;
      if (wasRunning && !active) {
        var failure = runtimeEngine.getFailure ? runtimeEngine.getFailure(chatId) : null;
        if (failure && onError) onError(wbcErrorText(failure));
        if (onFinished) onFinished(chatId);
      }
    }
    sync(runtimeEngine.snapshot());
    return runtimeEngine.subscribeSummary(sync);
  }, [chatId, runtimeEngine]);
}

function wbcSideChatPickerItems(sideChat, sideChats) {
  return ensurePickerItems(sideChats, sideChat, function (item) {
    return String(item && item.id || "").trim();
  });
}

function WbcSideChatHeader({ sideChat, sideChats, onSelect, onCreateNew, onDelete }) {
  var [pickerOpen, setPickerOpen] = useWbcState(false);
  var headerRef = useWbcRef(null);
  var items = wbcSideChatPickerItems(sideChat, sideChats);
  var title = sideChatDisplayTitle(sideChat);

  useWbcEffect(function () {
    if (!pickerOpen) return undefined;
    function close(event) {
      if (headerRef.current && !headerRef.current.contains(event.target)) setPickerOpen(false);
    }
    document.addEventListener("pointerdown", close);
    return function () { document.removeEventListener("pointerdown", close); };
  }, [pickerOpen]);

  return (
    <header className="wbc-side-agent-split-head wbc-side-chat-head" ref={headerRef}>
      <button type="button" {...splitPickerButtonProps(items.length > 0, pickerOpen, setPickerOpen)}>
        <span className="wbc-side-agent-split-title">
          <span>{wbcT("workbenchChat.sideChat.tab", "Side chat")}</span>
          <b title={title}>{title}</b>
        </span>
        <span className="wbc-side-agent-split-picker-chevron" aria-hidden="true">{WBC_ICONS.chevronRight || WBC_ICONS.chevronDown}</span>
      </button>
      <div className="wbc-browser-header-actions wbc-side-chat-header-actions">
        {onCreateNew && (
          <button
            type="button"
            className="wbc-browser-split-action wbc-side-chat-action"
            onClick={function () { setPickerOpen(false); onCreateNew(); }}
            title={wbcT("workbenchChat.sideChat.new", "New side chat")}
            aria-label={wbcT("workbenchChat.sideChat.new", "New side chat")}
          >{WBC_ICONS.plus}</button>
        )}
        {onDelete && sideChat && (
          <button
            type="button"
            className="wbc-browser-split-action wbc-browser-close-btn wbc-side-chat-action danger"
            onClick={function () { setPickerOpen(false); onDelete(sideChat.id); }}
            title={wbcT("workbenchChat.sideChat.delete", "Delete side chat")}
            aria-label={wbcT("workbenchChat.sideChat.delete", "Delete side chat")}
          >{WBC_ICONS.trash || WBC_ICONS.x}</button>
        )}
      </div>
      <WbcSplitPickerMenu open={pickerOpen} className="wbc-side-agent-split-menu wbc-side-chat-menu" role="listbox" aria-label={wbcT("workbenchChat.sideChat.list", "Side chats")}>
        {items.map(function (item, index) {
          var selected = item.id === (sideChat && sideChat.id);
          return (
            <button
              type="button"
              key={item.id}
              className={selected ? "active" : ""}
              role="option"
              aria-selected={selected}
              onClick={function () { setPickerOpen(false); if (onSelect) onSelect(item.id); }}
            >
              <span>{String(index + 1).padStart(2, "0")}</span>
              <b>{sideChatDisplayTitle(item)}</b>
            </button>
          );
        })}
      </WbcSplitPickerMenu>
    </header>
  );
}

function WbcSideChatQuoteAction({ onRemove }) {
  if (!onRemove) {
    return <span className="wbc-attach-x wbc-side-chat-quote-chevron" aria-hidden="true">{WBC_ICONS.chevronDown}</span>;
  }
  return (
    <button
      type="button"
      className="wbc-attach-x"
      onClick={function (event) { event.stopPropagation(); onRemove(); }}
      aria-label={wbcT("workbenchChat.removeAttachment", "Remove attachment")}
    >{WBC_ICONS.x}</button>
  );
}

function WbcSideChatQuote({ quote, inComposer, onRemove }) {
  var cleaned = String(quote || "").trim();
  var [expanded, setExpanded] = useWbcState(false);
  if (!cleaned) return null;
  var preview = cleaned.replace(/\s+/g, " ");
  var label = wbcT("workbenchChat.sideChat.quote", "Quoted");
  var toggleLabel = expanded ? wbcT("workbenchChat.sideChat.collapseQuote", "Collapse quote") : label;
  var cls = "wbc-side-chat-quote" + (inComposer ? " is-in-composer" : "") + (expanded ? " is-expanded" : "");
  return (
    <div className={cls}>
      <div className="wbc-attach-card file wbc-side-chat-quote-card">
        <button
          type="button"
          className="wbc-side-chat-quote-trigger"
          onClick={function () { setExpanded(function (open) { return !open; }); }}
          aria-expanded={expanded}
          aria-label={toggleLabel}
          title={expanded ? undefined : cleaned}
        >
          <span className="wbc-composer-file-visual" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              <path d="M10 11H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h3a1 1 0 0 1 1 1v5c0 3-1.5 5-4 6" />
              <path d="M20 11h-4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h3a1 1 0 0 1 1 1v5c0 3-1.5 5-4 6" />
            </svg>
          </span>
          <span className="wbc-attach-file-meta">
            <b>{preview}</b>
            <small>{label}</small>
          </span>
        </button>
        <WbcSideChatQuoteAction onRemove={onRemove} />
      </div>
      <div className={"wbc-activity-group-collapse" + (expanded ? " open" : "")} aria-hidden={!expanded}>
        <div className="wbc-activity-group-collapse-inner">
          <div className="wbc-side-chat-quote-body">
            <p>{cleaned}</p>
          </div>
        </div>
      </div>
    </div>
  );
}

function payloadSelections(payload) {
  return payload && Array.isArray(payload.viewerSelections) ? payload.viewerSelections : [];
}

function makeOptimisticSideUserMessage(question, attachments, viewerSelections) {
  var msg = {
    id: "side_pending_" + Date.now(), role: "user", content: question, attachments: attachments,
    createdAt: new Date().toISOString(), optimistic: true,
  };
  if (viewerSelections.length) msg.viewerSelections = viewerSelections;
  return msg;
}

function buildSideChatSendPayload(chat, payload) {
  var selections = payloadSelections(payload);
  var base = {
    message: String(payload && payload.message || "").trim(),
    attachments: payload && Array.isArray(payload.attachments) ? payload.attachments : [],
    mode: wbcNormalizePermissionMode(payload && payload.mode, chat && chat.permissionMode || "default"),
    model: String((payload && payload.model) || (chat && chat.modelSelectionId) || ""),
    reasoningEffort: String((payload && payload.reasoningEffort) || (chat && chat.reasoningEffort) || ""),
  };
  if (selections.length) base.viewerSelections = selections;
  if (payload && typeof payload.boost === "boolean") base.boost = payload.boost;
  return base;
}

function useSideChatHydration(sideChat, runtimeEngine, onUpdate, setError, setLoading) {
  var chatId = String(sideChat && sideChat.id || "");
  var draft = isSideChatDraft(sideChat);
  var hasMessages = !!(sideChat && Array.isArray(sideChat.messages));
  var refresh = useWbcRef(null);
  refresh.current = function (targetId, silent) {
    if (!targetId || String(targetId).indexOf("side_draft_") === 0) return Promise.resolve(null);
    if (!silent) setLoading(true);
    return WorkbenchChatModel.getChat(targetId, { toast: false }).then(function (fresh) {
      var reconciled = wbcPreserveLiveTimelineAnchors(null, fresh, runtimeEngine.get(targetId));
      if (onUpdate) onUpdate(reconciled);
      setLoading(false);
      if (reconciled && reconciled.status === "running" && !runtimeEngine.isRunning(targetId)) {
        runtimeEngine.reconnect(targetId, WorkbenchChatModel);
      }
      return reconciled;
    }).catch(function (err) {
      setLoading(false);
      if (setError) setError(wbcErrorText(err));
      return null;
    });
  };
  useWbcEffect(function () {
    if (!chatId || draft) { setLoading(false); return; }
    if (!hasMessages) refresh.current(chatId, false);
    else if (sideChat.status === "running" && !runtimeEngine.isRunning(chatId)) {
      runtimeEngine.reconnect(chatId, WorkbenchChatModel);
    }
  }, [chatId, draft, hasMessages]);
  return refresh;
}

function buildAgentRequestResponse(pending, optionText) {
  if (String(pending.kind || "") === "permission.requested") {
    return { type: "option", optionId: String(optionText || "") };
  }
  if (optionText && typeof optionText === "object" && optionText.__agentForm === true) {
    return { type: "form", form: optionText.values || {} };
  }
  return { type: "text", text: String(optionText || "") };
}

function sideChatEmptyHeading(sideChat) {
  return sideChat && sideChat.sourceQuote
    ? wbcT("workbenchChat.sideChat.askTitle", "Ask about this passage")
    : wbcT("workbenchChat.sideChat.emptyTitle", "New side chat");
}

function sideChatComposerPlaceholder(sideChat) {
  return sideChat && sideChat.sourceQuote
    ? wbcT("workbenchChat.sideChat.placeholderQuote", "Ask about the selected text…")
    : wbcT("workbenchChat.sideChat.placeholder", "Ask in this branch…");
}

function sideChatComposerKey(sideChat) {
  var id = sideChat && (sideChat.clientKey || sideChat.id);
  return String(id || "");
}

function useSideChatActions(ctx) {
  function isCurrentRunning(current) {
    return Boolean(current && !isSideChatDraft(current) && ctx.runtimeEngine.isRunning(current.id));
  }
  function submit(payload) {
    var current = ctx.chatRef.current;
    var question = String(payload && payload.message || "").trim();
    var attachments = payload && Array.isArray(payload.attachments) ? payload.attachments : [];
    var viewerSelections = payloadSelections(payload);
    if ((!question && !attachments.length && !viewerSelections.length) || !current || isCurrentRunning(current)) return;
    ctx.setError("");
    var sendPayload = buildSideChatSendPayload(current, payload);
    if (isSideChatDraft(current)) {
      var hasOptimistic = Array.isArray(current.messages) && current.messages.some(function (m) { return m && m.optimistic; });
      if (!hasOptimistic) {
        var optimistic = makeOptimisticSideUserMessage(question, attachments, viewerSelections);
        ctx.onUpdate(Object.assign({}, current, { status: "running", messages: (current.messages || []).concat([optimistic]) }));
      }
      ctx.onEnsurePersisted(current).then(function (persisted) {
        if (!persisted || !persisted.id) return;
        var clean = Object.assign({}, persisted, {
          messages: (Array.isArray(persisted.messages) ? persisted.messages : []).filter(function (m) { return m && !m.optimistic; }),
        });
        ctx.chatRef.current = clean;
        var started = ctx.runtimeEngine.start(persisted.id, sendPayload, WorkbenchChatModel);
        ctx.onUpdate(clean);
        return started;
      }).catch(function (err) {
        ctx.onUpdate(Object.assign({}, current, { status: "idle" }));
        ctx.setError(wbcErrorText(err));
      });
      return;
    }
    ctx.runtimeEngine.start(current.id, sendPayload, WorkbenchChatModel);
  }
  function guide(message, attachments, viewerSelections) {
    var current = ctx.chatRef.current;
    var text = String(message || "").trim();
    var selections = Array.isArray(viewerSelections) ? viewerSelections : [];
    if (!current || !isCurrentRunning(current) || (!text && !(attachments || []).length && !selections.length)) return Promise.resolve(null);
    return WorkbenchChatModel.sendGuidance(current.id, text, "guide_" + Date.now(), attachments || [], selections).then(function (res) {
      if (res && res.userMessage) ctx.onUpdate(Object.assign({}, current, { messages: wbcMergeChronologicalMessages(current.messages || [], [res.userMessage]) }));
      return res;
    }).catch(function (err) { ctx.setError(wbcErrorText(err)); throw err; });
  }
  function answer(questionId, optionText, resumeMode) {
    var current = ctx.chatRef.current;
    if (!current || isSideChatDraft(current) || !questionId) return;
    var runtime = ctx.runtimeEngine.get(current.id);
    var pending = (runtime && runtime.pendingQuestion) || current.pendingQuestion || null;
    if (wbcIsLiveAgentRequest(pending)) {
      var response = buildAgentRequestResponse(pending, optionText);
      ctx.runtimeEngine.update(current.id, function (rt) { return rt ? Object.assign({}, rt, { pendingQuestion: null }) : rt; });
      return WorkbenchChatModel.answerAgentRequest(current.id, questionId, response).catch(function (err) { ctx.setError(wbcErrorText(err)); });
    }
    return ctx.runtimeEngine.start(current.id, {
      message: String(optionText || ""),
      questionId: questionId,
      suppressUserMessage: isPermissionQuestion(pending) || String(questionId || "").startsWith("permission_"),
      mode: wbcNormalizePermissionMode(resumeMode, current.permissionMode || "default"),
    }, WorkbenchChatModel);
  }
  function stop() {
    var current = ctx.chatRef.current;
    if (!current || !isCurrentRunning(current)) return;
    ctx.runtimeEngine.interrupt(current.id, WorkbenchChatModel).catch(function (err) { ctx.setError(wbcErrorText(err)); });
  }
  return { submit: submit, guide: guide, answer: answer, stop: stop };
}

function sideChatHasMessages(sideChat, draft, chatId, runtimeEngine) {
  if (sideChat && Array.isArray(sideChat.messages) && sideChat.messages.length > 0) return true;
  return Boolean(!draft && chatId && runtimeEngine.isRunning && runtimeEngine.isRunning(chatId));
}

function buildSideChatSurface({ sideChat, sideChats, draft, chatId, composerKey, runtimeEngine, autoFocus, onSelect, onCreateNew, onDelete, onUpdate }) {
  var hasMessages = sideChatHasMessages(sideChat, draft, chatId, runtimeEngine);
  var sourceQuote = sideChat ? sideChat.sourceQuote : "";
  var header = (
    <>
      <WbcSideChatHeader sideChat={sideChat} sideChats={sideChats} onSelect={onSelect} onCreateNew={onCreateNew} onDelete={onDelete} />
      {hasMessages ? <WbcSideChatQuote quote={sourceQuote} /> : null}
    </>
  );
  var removeQuote = draft && onUpdate ? function () {
    onUpdate(Object.assign({}, sideChat, { sourceQuote: "", sourceMessageId: "" }));
  } : undefined;
  return {
    className: "wbc-side-chat-pane",
    ariaLabel: wbcT("workbenchChat.sideChat.conversation", "Side chat"),
    header: header,
    emptyTitle: sideChatEmptyHeading(sideChat),
    emptyBody: wbcT("workbenchChat.sideChat.emptyBody", "Branched from the current conversation context. Follow-up turns stay in this branch."),
    composerKey: "side-chat-composer:" + composerKey,
    composerDraftNamespace: "side-chat:",
    composerExcludeClientCommands: SIDE_CHAT_EXCLUDE_COMMANDS,
    composerAutoFocus: autoFocus !== false,
    composerPlaceholder: sideChatComposerPlaceholder(sideChat),
    composerLeadingAttachment: !hasMessages && sourceQuote ? (
      <WbcSideChatQuote quote={sourceQuote} inComposer={true} onRemove={removeQuote} />
    ) : null,
  };
}

function scheduleAfterPaneSwap(callback) {
  var isSwapping = typeof document !== "undefined" && Boolean(document.querySelector(".wbc-page[data-pane-swapping]"));
  if (!isSwapping) {
    callback();
    return function () {};
  }
  var done = false;
  var timer = 0;
  function run() {
    if (done) return;
    done = true;
    window.clearTimeout(timer);
    window.removeEventListener("workbench:browser-layout", onSwapEvent);
    callback();
  }
  function onSwapEvent(event) {
    if (event && event.detail && event.detail.force) run();
  }
  window.addEventListener("workbench:browser-layout", onSwapEvent);
  timer = window.setTimeout(run, 420);
  return function () {
    done = true;
    window.clearTimeout(timer);
    window.removeEventListener("workbench:browser-layout", onSwapEvent);
  };
}

function WbcSideChatPane({ sideChat, sideChats, project, runtimeEngine, initialSubmission, onConsumeInitialSubmission, onEnsurePersisted, onOpenFile, onOpenBoost, onSelect, onCreateNew, onDelete, onUpdate }) {
  runtimeEngine = runtimeEngine || WorkbenchChatRuntimes;
  var chatRef = useWbcRef(sideChat);
  chatRef.current = sideChat;
  var chatId = sideChat ? String(sideChat.id || "") : "";
  var draft = isSideChatDraft(sideChat);
  var [loading, setLoading] = useWbcState(false);
  var [error, setError] = useWbcState("");
  var consumedRef = useWbcRef("");
  var refreshRef = useSideChatHydration(sideChat, runtimeEngine, onUpdate, setError, setLoading);
  useSideChatCompletionSync(draft ? "" : chatId, runtimeEngine, function (id) { refreshRef.current(id, true); }, setError);
  var composerKey = sideChatComposerKey(sideChat);
  var actions = useSideChatActions({ chatRef: chatRef, runtimeEngine: runtimeEngine, setError: setError, onUpdate: onUpdate, onEnsurePersisted: onEnsurePersisted });
  var actionsRef = useWbcRef(actions);
  actionsRef.current = actions;
  var pendingSubmitCancelRef = useWbcRef(null);

  useWbcEffect(function () {
    return function () {
      if (pendingSubmitCancelRef.current) {
        pendingSubmitCancelRef.current();
        pendingSubmitCancelRef.current = null;
      }
    };
  }, []);

  useWbcEffect(function () {
    if (!initialSubmission || consumedRef.current === chatId) return;
    consumedRef.current = chatId;
    var payload = initialSubmission;
    if (onConsumeInitialSubmission) onConsumeInitialSubmission(composerKey);
    pendingSubmitCancelRef.current = scheduleAfterPaneSwap(function () {
      pendingSubmitCancelRef.current = null;
      actionsRef.current.submit(payload);
    });
  }, [chatId, initialSubmission]);

  var surface = buildSideChatSurface({ sideChat, sideChats, draft, chatId, composerKey, runtimeEngine, autoFocus: !initialSubmission, onSelect, onCreateNew, onDelete, onUpdate });

  return (
    <WbcMain
      project={project}
      chat={sideChat}
      chatSummary={sideChat}
      loading={loading}
      runtimeEngine={runtimeEngine}
      error={error}
      errorKind="message"
      onRetry={function () { refreshRef.current(chatId, false); }}
      onSend={actions.submit}
      onGuidance={actions.guide}
      onInterrupt={actions.stop}
      onAnswer={actions.answer}
      onOpenFile={onOpenFile}
      onOpenBoost={onOpenBoost}
      surface={surface}
    />
  );
}

export { WbcSideChatHeader, WbcSideChatPane, WbcSideChatQuote, wbcSideChatPickerItems }
