const terminalState = { failed: 'error', error: 'error', cancelled: 'stopped', stopped: 'stopped', interrupted: 'stopped' };
const runStatus = chat => chat?.runStatus || chat?.status;

function settledTimelineState(status, completion) {
  if (terminalState[status]) return terminalState[status];
  if (status === 'completed' || status === 'idle') return completion ? 'done' : 'idle';
  if (status === 'waiting' || status === 'awaiting_user') return 'waiting';
  return null;
}

function liveRuntimeState(runtime) {
  const activities = (runtime.activities || []).filter(item => !item.timelineClosed);
  const messages = (runtime.timeline?.messages || []).filter(item => item.status === 'running');
  const tools = runtime.timeline ? messages.flatMap(item => item.trace || [])
    : [...(runtime.progress || []), ...activities.flatMap(item => item.progress || [])];
  if (tools.some(item => (item.kind === 'tool' || item.toolCallId) && item.status === 'running')) return 'tool';
  if (runtime.timeline) return messages.some(item => item.role === 'assistant' && !item.activityCard && !item.notificationCard && !item.questionPrompt) && !runtime.finalizing ? 'replying' : 'thinking';
  if (runtime.replying && !runtime.streamDone && !runtime.finalizing) return 'replying';
  return 'thinking';
}

function runtimeActivityState(runtime, completion) {
  // A transport can outlive its run. Settled timeline records must never
  // restart a work animation while the stream is closing or reconnecting.
  const settled = settledTimelineState(runtime.timeline?.status, completion);
  if (settled) return settled;
  if (runtime.pendingQuestion) return 'waiting';
  if (runtime.reconnecting) return 'reconnecting';
  return liveRuntimeState(runtime);
}

function mergeDuplexActivity(base, duplexHint) {
  if (!duplexHint) return base;
  if (['error', 'waiting', 'reconnecting', 'replying', 'tool', 'thinking'].includes(base)) return base;
  if (base === 'done') return duplexHint === 'waiting' ? 'waiting' : base;
  return duplexHint;
}

function baseCyreneActivityState({ runtime, chat, failure, completion = false }) {
  if (runtime) return runtimeActivityState(runtime, completion);
  const status = runStatus(chat);
  if (failure || terminalState[status] === 'error') return 'error';
  if (chat?.pendingQuestion || status === 'awaiting_user') return 'waiting';
  if (terminalState[status]) return terminalState[status];
  if (status === 'running') return 'thinking';
  return completion ? 'done' : 'idle';
}

export function cyreneActivityState({ runtime, chat, failure, completion = false, duplexHint = null }) {
  return mergeDuplexActivity(baseCyreneActivityState({ runtime, chat, failure, completion }), duplexHint);
}

function subscribeDuplexActivity(target, sessionId, onHint) {
  const cached = target?.__cyreneDuplexHints?.[sessionId] || null;
  if (cached) onHint(cached);
  function onDuplex(event) {
    const detail = event.detail || {};
    if (String(detail.sessionId || '') !== sessionId) return;
    onHint(detail.hint || null);
  }
  target.addEventListener('cyrene:duplex-activity', onDuplex);
  return () => target.removeEventListener('cyrene:duplex-activity', onDuplex);
}

// Dock and grip share one server reconciliation and runtime subscription.
const activityObservers = new WeakMap();
export function observeCyreneActivity(options) {
  const { sessionId, engine, model, onState, target = window } = options;
  let entries = activityObservers.get(target);
  if (!entries) { entries = new Set(); activityObservers.set(target, entries); }
  let entry = [...entries].find(item => item.sessionId === sessionId && item.engine === engine && item.model === model);
  if (!entry) {
    entry = { sessionId, engine, model, listeners: new Set(), state: null };
    entries.add(entry);
    entry.stop = createActivityObserver({ ...options, target, onState: state => {
      entry.state = state;
      entry.listeners.forEach(listener => listener(state));
    } });
  }
  // A subscription is independent even when callers reuse the same callback.
  const listener = state => onState(state);
  entry.listeners.add(listener);
  if (entry.state !== null) onState(entry.state);
  return () => {
    entry.listeners.delete(listener);
    if (!entry.listeners.size) { entry.stop(); entries.delete(entry); }
  };
}

function createActivityObserver({ sessionId, engine, model, onState, target }) {
  let disposed = false, chat = null, terminal = '', completion = false, duplexHint = null;
  let lastState = '', generation = '', revision = 0, pending = false, refreshAgain = false;
  let pollTimer, completionTimer;
  const getRuntime = () => engine.get(sessionId);
  const emit = state => { if (!disposed && state !== lastState) { lastState = state; onState(state); } };
  function render() {
    const runtime = getRuntime();
    const nextGeneration = runtime && String(runtime.streamGeneration || runtime.startedAt || 'active');
    if (nextGeneration && nextGeneration !== generation) {
      generation = nextGeneration; revision++; terminal = ''; completion = false;
      target.clearTimeout(completionTimer);
      chat = { ...chat, status: 'running', runStatus: 'running', pendingQuestion: null };
    }
    const timelineStatus = runtime?.timeline?.status;
    if (!terminal && (terminalState[timelineStatus] || timelineStatus === 'completed' || timelineStatus === 'idle')) {
      terminal = timelineStatus; revision++;
      chat = { ...chat, status: terminal, runStatus: terminal, pendingQuestion: null };
    }
    emit(cyreneActivityState({ runtime: terminal ? null : runtime, chat: terminal ? { ...chat, status: terminal, runStatus: terminal, pendingQuestion: null } : chat,
      failure: !runtime && engine.getFailure?.(sessionId), completion, duplexHint }));
  }
  function complete() {
    completion = true;
    target.clearTimeout(completionTimer);
    completionTimer = target.setTimeout(() => { completion = false; render(); }, 2400);
  }
  function acceptChat(next) {
    const wasRunning = runStatus(chat) === 'running';
    const status = runStatus(next);
    // Fresh server state can replace the old outcome once its stream ends.
    if (!getRuntime()) terminal = '';
    if (!['idle', 'completed'].includes(status) || next?.pendingQuestion) {
      completion = false;
      target.clearTimeout(completionTimer);
    }
    chat = next;
    const completed = status === 'completed' || (!next?.runStatus && status === 'idle');
    if (wasRunning && !getRuntime() && completed && !next.pendingQuestion) complete();
    render();
  }
  function scheduleNextRefresh() {
    pending = false;
    if (!disposed && !target.document?.hidden) {
      target.clearTimeout(pollTimer);
      const quiet = getRuntime() || terminal || ['idle', 'completed'].includes(runStatus(chat));
      pollTimer = target.setTimeout(refresh, refreshAgain ? 0 : quiet ? 15000 : 3000);
      refreshAgain = false;
    }
  }
  async function refresh() {
    if (disposed || target.document?.hidden) return;
    if (pending) { refreshAgain = true; return; }
    pending = true;
    const requestRevision = revision;
    try {
      const next = await (model.getChatStatus || model.getChat).call(model, sessionId);
      if (!disposed && requestRevision === revision) {
        // Revision guards reject requests started before a lifecycle event.
        acceptChat(next);
      }
    } catch (_) {
      if (!disposed && !getRuntime() && !terminal && requestRevision === revision) emit('reconnecting');
    } finally {
      scheduleNextRefresh();
    }
  }
  function onLifecycle(event) {
    const detail = event.detail || {};
    if (String(detail.chatId || detail.sessionId || '') !== sessionId) return;
    const runtime = getRuntime();
    if (detail.runId && runtime?.runId && detail.runId !== runtime.runId) return;
    const status = detail.status;
    if (status === 'refresh') { revision++; refresh(); return; }
    if (!['completed', 'failed', 'cancelled', 'stopped', 'awaiting_user', 'running'].includes(status)) return;
    revision++;
    terminal = ['completed', 'failed', 'cancelled', 'stopped'].includes(status) ? status : '';
    chat = { ...chat, status, runStatus: status, pendingQuestion: status === 'awaiting_user' ? chat?.pendingQuestion : null };
    if (status === 'completed') complete();
    else { completion = false; target.clearTimeout(completionTimer); }
    render();
  }
  if (!sessionId) { emit('idle'); return () => { disposed = true; }; }
  const visibilityChanged = () => { target.clearTimeout(pollTimer); if (!target.document.hidden) refresh(); };
  target.document?.addEventListener('visibilitychange', visibilityChanged);
  const unsubscribe = engine.subscribe(render);
  target.addEventListener('cyrene:wbc-chat-lifecycle', onLifecycle);
  const unsubscribeDuplex = subscribeDuplexActivity(target, sessionId, hint => { duplexHint = hint; render(); });
  render(); refresh();
  return () => {
    disposed = true; unsubscribe(); unsubscribeDuplex();
    target.clearTimeout(pollTimer); target.clearTimeout(completionTimer);
    target.removeEventListener('cyrene:wbc-chat-lifecycle', onLifecycle);
    target.document?.removeEventListener('visibilitychange', visibilityChanged);
  };
}
