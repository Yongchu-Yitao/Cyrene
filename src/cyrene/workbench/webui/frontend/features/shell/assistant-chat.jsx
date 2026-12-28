import { AssistantHomeTranscript } from "../chat/assistant-home-transcript.jsx"
import { AssistantDuplexSideReplies, AssistantDuplexVoiceButton, useAssistantDuplex } from "../chat/assistant-duplex.jsx"
import { useHistoryWindow } from "../chat/history-window.jsx"
import { useMainTranscriptResize } from "../chat/transcript-resize-hooks.jsx"
import { WbcErrorNotice } from "../chat/messages.jsx"
import { WbcScrollToBottomButton, useWbcComposerReserveHeight, wbcScrollThreadToBottom, wbcShouldStickToConversationBottom } from "../chat/conversation.jsx"
import { wbcMergeChatSummary } from "../chat/runtime-page-hooks.jsx"
import { wbcMergeSavedAssistantMessages, wbcReconcileLiveUserMessages, wbcTruncateMessagesAfterUser } from "../chat/runtime-timeline.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"
import { CyreneIcon } from "./cyrene-icon.jsx"
import { AssistantGripLogo } from "./assistant-grip-logo.jsx"

const EMPTY_PERMISSION_REQUESTS = [];

function assistantSavedChat(chat, sessionId, messages, event, runtime) {
  var pending = event.type === "awaiting_user" ? event.pendingQuestion || event.pending_question : null;
  var runStatus = pending ? "awaiting_user" : "completed";
  var current = wbcMergeChatSummary(chat || { id: sessionId }, event.chatSummary, runStatus);
  var history = current.messages || [];
  if (event.retry) history = wbcTruncateMessagesAfterUser(history, event.truncateAfterMessageId);
  var users = (runtime?.userMessages || []).filter(message => !message.optimistic);
  if (event.userMessage) users.push(event.userMessage);
  history = wbcReconcileLiveUserMessages(history, users);
  var saved = messages.filter(message => message && message.id);
  // Some saved events omit message details. The terminal timeline is already
  // available in that case, until the next detail request supplies the history.
  var records = saved.length ? saved : runtime?.timeline?.messages;
  return wbcMergeSavedAssistantMessages({
    ...current, messages: history, pendingQuestion: pending || null, status: "idle", runStatus,
  }, records);
}

function reconnectAssistantChat(next, sessionId, engine, model) {
  if ((next?.runStatus || next?.status) === "running" && !next.pendingQuestion && !engine.get(sessionId)) {
    engine.reconnect(sessionId, model);
  }
}

function observeAssistantChatSync({
  sessionId, model, engine, active, cache, answeredIds, stick,
  live, refreshRef, setChat, setRuntime, setRefreshError,
}) {
  var cancelled = false, timer, inFlight = false, dirty = false, savedRevision = 0;
  var revision = "", lastRefreshed = null;
  live.current = true;
  function applyRefresh(next) {
    if (next?.pendingQuestion && answeredIds.current.has(next.pendingQuestion.id)) {
      next = { ...next, pendingQuestion: null };
    }
    if (cache) cache.details[sessionId] = next;
    lastRefreshed = next;
    setChat(function (current) {
      return JSON.stringify(current) === JSON.stringify(next) ? current : next;
    });
    setRefreshError("");
    reconnectAssistantChat(next, sessionId, engine, model);
  }
  function visible() { return active && !document.hidden; }
  function isCurrent(requestRevision) { return !cancelled && requestRevision === savedRevision; }
  function applyResponse(result) {
    revision = result.revision || "";
    if (result.unchanged) {
      setRefreshError("");
      reconnectAssistantChat(lastRefreshed, sessionId, engine, model);
    } else applyRefresh(result.chat);
  }
  function finishRefresh() {
    inFlight = false;
    if (!cancelled && visible()) {
      var forceNext = dirty;
      timer = setTimeout(function () { refresh(forceNext); }, dirty ? 0 : 2000);
    }
    dirty = false;
  }
  async function refresh(force = true) {
    if (cancelled) return;
    if (!force && !visible()) return;
    if (force) revision = "";
    if (inFlight) { dirty = true; return; }
    // The attached stream delivers messages, questions and terminal state.
    // Resume the normal poll on disconnect or when the run is cleared.
    if (!force && lastRefreshed) {
      const current = engine.get(sessionId);
      if (current?.runId && !current.reconnecting && !current.pendingQuestion) {
        finishRefresh();
        return;
      }
    }
    inFlight = true;
    clearTimeout(timer);
    var requestRevision = savedRevision;
    try {
      var result = model.syncChat
        ? await model.syncChat(sessionId, force ? "" : revision)
        : { chat: await model.getChat(sessionId) };
      if (isCurrent(requestRevision)) applyResponse(result);
    } catch (err) {
      if (isCurrent(requestRevision)) {
        revision = "";
        setRefreshError("连接中断，正在尝试重新连接。已显示的内容仍然保留。");
      }
    } finally {
      finishRefresh();
    }
  }
  refreshRef.current = refresh;
  function cardSubmitted(event) {
    if (event.detail?.session_id === sessionId && active) { stick.current = true; refresh(); }
  }
  window.addEventListener('cyrene:card-submitted', cardSubmitted);
  function visibilityChanged() {
    clearTimeout(timer);
    if (active && !document.hidden) refresh();
  }
  document.addEventListener('visibilitychange', visibilityChanged);
  window.addEventListener('online', visibilityChanged);
  if (active && !document.hidden) refresh();
  var unsubscribeSaved = engine.subscribeSaved(sessionId, function (messages, event, runtime) {
    // Persisted replies and questions arrive before the live transcript is
    // removed. Reject polls started before either authoritative transition.
    savedRevision++;
    revision = "";
    function merge(current) { return assistantSavedChat(current, sessionId, messages, event, runtime); }
    if (cache) cache.details[sessionId] = merge(cache.details[sessionId]);
    setChat(merge);
  });
  var previous = engine.get(sessionId);
  var unsubscribe = engine.subscribe(function (snapshot) {
    var next = snapshot[sessionId] || null;
    if (!cancelled) {
      setRuntime(next);
      if (previous && !next) refresh();
      previous = next;
    }
  });
  return function () {
    cancelled = true; live.current = false; clearTimeout(timer);
    unsubscribeSaved(); unsubscribe();
    window.removeEventListener('cyrene:card-submitted', cardSubmitted);
    document.removeEventListener('visibilitychange', visibilityChanged);
    window.removeEventListener('online', visibilityChanged);
  };
}

function useAssistantChatSync({ sessionId, model, engine, active, personalAssistant, cache, answeredIds, stick, onDuplexSideChange }) {
  var [chat, setChat] = React.useState(function () { return cache && cache.details[sessionId] || null; });
  var [runtime, setRuntime] = React.useState(function () { return engine.get(sessionId); });
  var [refreshError, setRefreshError] = React.useState("");
  var refreshRef = React.useRef(function () {});
  var live = React.useRef(true);
  var duplex = useAssistantDuplex({
    sessionId,
    enabled: Boolean(personalAssistant && sessionId === "assistant_global"),
    runtime,
    engine,
    setChat,
  });
  var hasExternalDuplexHost = useDuplexSideSync(personalAssistant, onDuplexSideChange, duplex);
  React.useEffect(() => observeAssistantChatSync({
    sessionId, model, engine, active, cache, answeredIds, stick,
    live, refreshRef, setChat, setRuntime, setRefreshError,
  }), [sessionId, model, engine, active, cache, answeredIds, stick]);
  return { chat, setChat, runtime, refreshError, refreshRef, live, duplex, hasExternalDuplexHost };
}

// A conversation surface, not a pane workspace. The shared engine owns streams
// across navigation; subscribing here must never replace its global hooks.
function assistantGripVisible(personalAssistant, chat) {
  return personalAssistant || !chat;
}

function AssistantWelcome({ personalAssistant, welcomeRef }) {
  return <section className="assistant-chat-welcome">
          <div className="assistant-chat-brand">
            <div ref={welcomeRef} className="assistant-chat-avatar">{!personalAssistant && <CyreneIcon />}</div>
            <span className={personalAssistant ? "assistant-chat-brand-name is-portalled" : "assistant-chat-brand-name"}>Cyrene</span>
          </div>
          <h1>需要我做什么？</h1>
        </section>;
}

function assistantConversationState(chat, runtime, answeredIds, answering, sending) {
  var visible = Array.isArray(chat?.messages) ? chat.messages : [];
  var candidate = runtime?.pendingQuestion || chat?.pendingQuestion;
  var pending = candidate && !answeredIds.has(candidate.id) ? candidate : null;
  var running = !pending && (answering || sending || !!runtime || (chat?.runStatus || chat?.status) === "running");
  return { visible, pending, running };
}

function useDuplexSideSync(personalAssistant, onDuplexSideChange, duplex) {
  var external = personalAssistant && typeof onDuplexSideChange === "function";
  React.useEffect(function () {
    if (!external) return;
    if (!duplex.state.sideReplies.length) { onDuplexSideChange(null); return; }
    onDuplexSideChange({
      id: "duplex-side",
      kind: "duplex-side",
      onClose: duplex.clearSideReplies,
      content: <AssistantDuplexSideReplies sideReplies={duplex.state.sideReplies} onDismissSideReply={duplex.dismissSideReply} />,
    });
  }, [external, onDuplexSideChange, duplex.state.sideReplies]);
  React.useEffect(function () {
    return function () { if (external) onDuplexSideChange(null); };
  }, [external, onDuplexSideChange]);
  return external;
}

function AssistantChat({ sessionId, project, title, onOpenFile, onOpenResult, onOpenBoost, permissionRequests = EMPTY_PERMISSION_REQUESTS, active = true, personalAssistant = false, cache, gripActions, onDuplexSideChange }) {
  var chatService = workbenchServices.chat();
  var model = chatService.Model;
  var engine = chatService.Runtimes;
  var [error, setError] = React.useState("");
  var [answering, setAnswering] = React.useState(false);
  var [sending, setSending] = React.useState(false);
  var [showScrollToBottom, setShowScrollToBottom] = React.useState(false);
  var answeredIds = React.useRef(new Set());
  var answerInFlight = React.useRef(false);
  var mainRef = React.useRef(null);
  var welcomeRef = React.useRef(null);
  var scrollRef = React.useRef(null);
  var stick = React.useRef(true);
  var lastScrollTop = React.useRef(null);
  var resizeRestored = useMainTranscriptResize(scrollRef, mainRef, stick, sessionId);
  resizeRestored.current = function () {
    if (scrollRef.current) lastScrollTop.current = scrollRef.current.scrollTop;
  };
  var { chat, setChat, runtime, refreshError, refreshRef, live, duplex, hasExternalDuplexHost } = useAssistantChatSync({ sessionId, model, engine, active, personalAssistant, cache, answeredIds, stick, onDuplexSideChange });
  useWbcComposerReserveHeight(mainRef, chat?.id, true);
  const history = useHistoryWindow(chat, scrollRef, stick, runtime?.retryTruncateAfterMessageId);
  const visible = history.messages;
  var { pending, running } = assistantConversationState(chat, runtime, answeredIds.current, answering, sending);
  React.useEffect(function () {
    var thread = scrollRef.current;
    if (stick.current && thread && !thread.wbcResizeActive) {
      thread.scrollTop = thread.scrollHeight;
      lastScrollTop.current = thread.scrollTop;
      setShowScrollToBottom(false);
    }
  }, [chat, runtime, pending, permissionRequests]);

  function onScroll(event) {
    var thread = event.currentTarget;
    // Frozen history temporarily changes scroll geometry. Preserve the reader's
    // intent until the shared resize owner has restored the viewport.
    if (thread.wbcResizeActive) return;
    stick.current = wbcShouldStickToConversationBottom(
      stick.current, lastScrollTop.current, thread.scrollTop, thread.scrollHeight, thread.clientHeight
    );
    lastScrollTop.current = thread.scrollTop;
    setShowScrollToBottom(!stick.current);
  }

  function scrollToBottom() {
    var thread = scrollRef.current;
    if (!thread) return;
    stick.current = true;
    lastScrollTop.current = thread.scrollTop;
    setShowScrollToBottom(false);
    wbcScrollThreadToBottom(thread);
  }

  function fail(err) { if (live.current) setError(err && err.message || "操作失败，请重试。"); }
  async function send(input) {
    if (running || !chat) return;
    if (pending && input && input.message && !(input.attachments || []).length) {
      return answer(pending.id, input.message, input.mode);
    }
    history.followLatest();
    setShowScrollToBottom(false);
    setError(""); setSending(true);
    var requestId = "assistant_ui_" + Date.now() + "_" + Math.random().toString(36).slice(2);
    try { await engine.start(sessionId, Object.assign({}, input, {clientRequestId: requestId}), model); }
    catch (err) { fail(err); }
    finally {
      if (live.current) setSending(false);
    }
  }
  async function interrupt() {
    try { await engine.interrupt(sessionId, model); }
    catch (err) { fail(err); }
    refreshRef.current();
  }
  async function guidance(text, attachments) {
    history.followLatest();
    setShowScrollToBottom(false);
    try { return await duplex.submitGuidance(text, attachments, (requestId) => model.sendGuidance(sessionId, text, requestId, attachments)); }
    catch (err) { fail(err); throw err; }
  }
  async function answer(questionId, value, mode) {
    if (answerInFlight.current || answeredIds.current.has(questionId)) return;
    answerInFlight.current = true;
    answeredIds.current.add(questionId);
    history.followLatest();
    setShowScrollToBottom(false);
    setAnswering(true); setError("");
    setChat(function (current) { return current ? { ...current, pendingQuestion: null, status: "running" } : current; });
    try {
      await engine.start(sessionId, { message: value, questionId: questionId,
        mode: mode || chat && chat.permissionMode || "default" }, model);
      if (engine.getFailure && engine.getFailure(sessionId)) answeredIds.current.delete(questionId);
    }
    catch (err) { answeredIds.current.delete(questionId); fail(err); }
    finally {
      answerInFlight.current = false;
      if (live.current) { setAnswering(false); refreshRef.current(); }
    }
  }

  var failure = engine.getFailure && engine.getFailure(sessionId);
  var displayError = error || (failure && failure.message) || "";
  var showGrip = assistantGripVisible(personalAssistant, chat);
  var showWelcome = !!chat && !visible.length && !running && !pending;
  return <section ref={mainRef} className={"wbc-main assistant-chat" + (personalAssistant && !hasExternalDuplexHost && duplex.state.sideReplies.length ? " has-duplex-side-pane" : "")} data-cyrene-personal-composer={personalAssistant && active ? "true" : undefined} aria-label={title || "Cyrene 个人助理"} aria-busy={!chat}>
    {showGrip ? <AssistantGripLogo shared={personalAssistant} loading={!chat} welcome={personalAssistant && showWelcome} welcomeRef={welcomeRef} surfaceRef={mainRef} sessionId={sessionId} gripActions={gripActions} /> : null}
    {refreshError && <p className="wbc-card-notice" role="status">{refreshError}</p>}
    {displayError && <WbcErrorNotice message={displayError} kind={chat ? "message" : "load"} />}
    <div className="wbc-thread-stage">
      <div className={"wbc-thread" + (visible.length || runtime ? " wbc-thread-messages" : "")} ref={scrollRef} tabIndex={0} onScroll={onScroll}>
        {showWelcome && <AssistantWelcome personalAssistant={personalAssistant} welcomeRef={welcomeRef} />}
        {personalAssistant && chat
          ? <AssistantHomeTranscript key={sessionId} Transcript={chatService.Transcript} messages={visible} runtime={runtime}
              sessionId={sessionId} active={active} deferDisplay={running || !!pending} onOpenResult={onOpenResult} onOpenFile={onOpenFile} onOpenBoost={onOpenBoost} />
          : React.createElement(chatService.Transcript, { messages: visible, runtime, chatId: sessionId, onOpenFile: onOpenFile, onOpenBoost: onOpenBoost })}
        {permissionRequests.map(function (task) {
          return <AssistantTaskPermission key={task.session_id + ":" + task.pending_question.id} task={task} />;
        })}
        {pending && React.createElement(chatService.QuestionPrompt, { pending: pending, onAnswer: answer, busy: answering })}
      </div>
    </div>
    {personalAssistant && !hasExternalDuplexHost && <AssistantDuplexSideReplies sideReplies={duplex.state.sideReplies} onDismissSideReply={duplex.dismissSideReply} onClearSideReplies={duplex.clearSideReplies} />}
    {chat && React.createElement(chatService.Composer, {
      chat: { ...chat, pendingQuestion: pending }, project, runtime, running,
      onSend: send, onAnswer: answer, onGuidance: guidance, onInterrupt: interrupt,
      draftNamespace: "personal-assistant:", hideToolsButton: true, error: displayError, errorKind: "message",
      duplexVoiceButton: personalAssistant && duplex.voice.ready ? <AssistantDuplexVoiceButton voice={duplex.voice} disabled={Boolean(pending)} /> : null,
      topOverlay: showScrollToBottom ? <WbcScrollToBottomButton onClick={scrollToBottom} /> : null,
    })}
  </section>;
}
// A human answers the original task request. Never route this through the Agent's
// session_answer_question tool or change the main assistant's permission mode.
function AssistantTaskPermission({ task }) {
  var service = workbenchServices.chat();
  var [state, setState] = React.useState("pending");
  var [error, setError] = React.useState("");
  var inFlight = React.useRef(false);
  var live = React.useRef(true);
  React.useEffect(function () { live.current = true; return function () { live.current = false; }; }, []);
  async function answer(questionId, value, mode) {
    if (inFlight.current || questionId !== task.pending_question.id) return;
    inFlight.current = true;
    setState("submitting"); setError("");
    try {
      await service.Runtimes.start(task.session_id, {questionId: questionId, message: value, mode: mode}, service.Model);
      var failure = service.Runtimes.getFailure && service.Runtimes.getFailure(task.session_id);
      if (failure) throw new Error(failure.message || "授权提交失败，请重试。");
      if (live.current) setState("answered");
    } catch (err) {
      inFlight.current = false;
      if (live.current) { setState("pending"); setError(err.message || "授权提交失败，请重试。"); }
    }
  }
  if (state === "answered") return null;
  return <section className="assistant-task-permission" aria-label={"任务授权：" + task.title}>
    <p>{task.title}</p>
    {error && <p role="alert">{error}</p>}
    {state === "submitting" ? <p role="status">正在提交授权决定…</p>
      : React.createElement(service.QuestionPrompt, {pending: task.pending_question, onAnswer: answer, busy: false})}
  </section>;
}
export { AssistantChat, AssistantTaskPermission }
