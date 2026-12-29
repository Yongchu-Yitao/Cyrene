// Cyrene Workbench platform data store.
// Loads real data from the FastAPI backend before the React tree mounts.
// Static fallback values keep the UI usable if the backend is unreachable.

const APP_VERSION = "—";

const DATA = {
  user: { name: "loading…", handle: "loading", initials: "…", avatar: "", avatar_emoji: "", avatar_color: "", bio: "" },
  assistantName: "Cyrene",
  localDeviceName: "",
  appVersion: APP_VERSION,
  pluginModules: [],
  dashboard: {
    today: { learned: [], learned_count: 0, memory_count: 0, archive_days: 0 },
    soul: { path: "", updated_at: "", recent_items: [], section_count: 0 },
    topic_cloud: [],
    usage: { requests: 0, tokens: "—", spend: "—", spend_cny: 0, spend_usd: 0, prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, cache_hit_tokens: 0, cache_miss_tokens: 0, timeline: [] },
    reminders: [],
    recent_memories: [],
    recent_archive: [],
    activity_heatmap: { days: [], rows: [] },
  },

  sessions: [],

  status: {
    metrics: [
      { label: "Subagents",    value: "—", unit: "", sub: "—", delta: null },
      { label: "Session msgs", value: "—", unit: "", sub: "—", delta: null },
      { label: "Short-term",   value: "—", unit: "", sub: "—", delta: null },
      { label: "Scheduled",    value: "—", unit: "", sub: "—", delta: null },
    ],
    sparkData: [1, 2, 3, 2, 3, 4, 3, 4, 5, 4, 5, 6, 5, 6, 7, 6, 7, 8, 7, 8],
    workers: [],
    logs: [],
    services: [],
  },

  browserByChat: {},

  onboarding: {
    needsOnboarding: false,
    isAbsoluteFreshStart: false,
    hasExistingData: false,
    activeStep: "done",
    completedAt: "",
    llm: {
      configured: false,
      hasApiKey: false,
      baseUrl: "https://api.deepseek.com/v1",
      model: "deepseek-chat",
      completedAt: "",
    },
    personality: {
      configured: false,
      completedAt: "",
      mode: "",
      label: "",
      isDefaultSoul: true,
      path: "",
      currentContent: "",
    },
  },

  settings: {
    sections: [
      { id: "general", label: "General" },
      { id: "models", label: "Models" },
      { id: "agents", label: "Agent flow" },
      { id: "tools", label: "Tools" },
      { id: "search", label: "Search" },
      { id: "keys", label: "API keys" },
      { id: "appearance", label: "Appearance" },
      { id: "danger", label: "Danger zone" },
    ],
    models: [],
  },
};

// Force a React re-render when fresh data lands, scoped by optional data slice.
let __dataVersion = 0;
const __dataSubscribers = new Set();
const __sliceVersions = { shell: 0, browser: 0, "shell+browser": 0, sessions: 0, status: 0, dashboard: 0, map: 0 };
const __sliceSubscribers = {
  shell: new Set(), browser: new Set(), "shell+browser": new Set(),
  sessions: new Set(), status: new Set(), dashboard: new Set(), map: new Set(),
};

function notifySlice(name) {
  __sliceVersions[name] += 1;
  const version = __sliceVersions[name];
  __sliceSubscribers[name].forEach((fn) => fn(version));
}

function bumpData(slice) {
  __dataVersion += 1;
  __dataSubscribers.forEach((fn) => fn(__dataVersion));
  if (!slice) {
    Object.keys(__sliceVersions).forEach(notifySlice);
    return;
  }
  if (__sliceSubscribers[slice]) notifySlice(slice);
  if (slice === "shell" || slice === "browser") notifySlice("shell+browser");
}

function useDataVersion(slice) {
  const bucket = slice && __sliceSubscribers[slice] ? __sliceSubscribers[slice] : __dataSubscribers;
  const initial = slice && __sliceSubscribers[slice] ? __sliceVersions[slice] : __dataVersion;
  const [v, setV] = React.useState(initial);
  React.useEffect(() => {
    bucket.add(setV);
    return () => bucket.delete(setV);
  }, [bucket]);
  return v;
}

function browserEventChatId(data) {
  return String((data && (data.session_id || data.chat_id || data.chatId)) || "").trim();
}

function updateBrowserForChat(chatId, apply) {
  const id = String(chatId || "").trim();
  if (!id) return null;
  DATA.browserByChat = DATA.browserByChat || {};
  const next = { ...(DATA.browserByChat[id] || {}) };
  apply(next);
  next.sessionId = id;
  DATA.browserByChat[id] = next;
  return next;
}

const SUPPORTED_TIMEZONES = [
  "Pacific/Honolulu", "America/Los_Angeles", "America/Denver",
  "America/Chicago", "America/New_York", "America/Sao_Paulo",
  "UTC", "Europe/London", "Europe/Paris", "Africa/Cairo",
  "Asia/Dubai", "Asia/Kolkata", "Asia/Bangkok", "Asia/Shanghai",
  "Asia/Tokyo", "Australia/Sydney", "Pacific/Auckland",
];

function readStoredTimezone() {
  try {
    const stored = localStorage.getItem("cyrene-timezone") || "";
    if (SUPPORTED_TIMEZONES.includes(stored)) return stored;
  } catch (error) {}
  return "Asia/Shanghai";
}

function applyBootstrapSettings(settings, fallbackTz) {
  if (!settings || typeof settings !== "object") return fallbackTz;
  if (window.CyreneUI && window.CyreneUI.performanceMode && typeof window.CyreneUI.performanceMode.apply === "function") {
    window.CyreneUI.performanceMode.apply(settings.performance_mode === true);
  }
  const savedTimezone = String(settings.timezone || "");
  if (!SUPPORTED_TIMEZONES.includes(savedTimezone)) return fallbackTz;
  try { localStorage.setItem("cyrene-timezone", savedTimezone); } catch (error) {}
  return savedTimezone;
}

function applyBootstrapPayload(fresh) {
  if (fresh.user) DATA.user = fresh.user;
  if (fresh.assistantName) DATA.assistantName = fresh.assistantName;
  if (fresh.localDeviceName) DATA.localDeviceName = fresh.localDeviceName;
  if (fresh.appVersion) DATA.appVersion = fresh.appVersion;
  if (Array.isArray(fresh.pluginModules)) DATA.pluginModules = fresh.pluginModules.slice();
  if (fresh.dashboard) DATA.dashboard = fresh.dashboard;
  if (Array.isArray(fresh.sessions)) DATA.sessions = fresh.sessions;
  if (fresh.status) DATA.status = fresh.status;
  if (fresh.settings) DATA.settings = { ...DATA.settings, ...fresh.settings };
  if (fresh.onboarding) DATA.onboarding = fresh.onboarding;
}

async function bootstrapData() {
  try {
    const initialTz = readStoredTimezone();
    const [settingsResponse, initialUiResponse] = await Promise.all([
      fetch("/api/settings/config").catch(() => null),
      fetch("/api/ui-data?tz=" + encodeURIComponent(initialTz)),
    ]);
    let resolvedTz = initialTz;
    if (settingsResponse && settingsResponse.ok) {
      const settings = await settingsResponse.json().catch(() => null);
      resolvedTz = applyBootstrapSettings(settings, initialTz);
    }
    const r = resolvedTz === initialTz
      ? initialUiResponse
      : await fetch("/api/ui-data?tz=" + encodeURIComponent(resolvedTz));
    if (!r.ok) throw new Error("ui-data fetch failed: " + r.status);
    applyBootstrapPayload(await r.json());
    bumpData();
  } catch (e) {
    console.warn("Cyrene: failed to load /api/ui-data, using fallback data", e);
  }
}

let __sessionsRequestSeq = 0;
let __statusRequestSeq = 0;
let __sessionsRequestController = null;
let __statusRequestController = null;
let __refreshTimer = null;

function sessionsFingerprint(sessions) {
  if (!Array.isArray(sessions)) return "";
  return sessions.map(function (s) {
    var pendingQuestion = s.pendingQuestion || {};
    var subagents = Array.isArray(s.subagents) ? s.subagents : [];
    return [
      s.id || "",
      s.title || "",
      s.status || "",
      s.runStatus || "",
      s.preview || "",
      s.updatedAt || "",
      s.messageCount || 0,
      (s.summary && s.summary.total_tokens) || 0,
      pendingQuestion.id || "",
      (s.usedPluginPacks || []).join(","),
      (s.usedStandalonePlugins || []).join(","),
      subagents.map(function (agent) { return [agent.id, agent.status, agent.updatedAt].join(":"); }).join(","),
    ].join("|");
  }).join(",");
}

function beginSessionsRequest(includeStatus) {
  const seq = ++__sessionsRequestSeq;
  // A shared request may still own a current status refresh. Let that part
  // finish when only sessions are superseded; sequence guards reject old data.
  if (__sessionsRequestController && (includeStatus || __sessionsRequestController !== __statusRequestController)) __sessionsRequestController.abort();
  const controller = new AbortController();
  __sessionsRequestController = controller;
  const statusSeq = includeStatus ? ++__statusRequestSeq : 0;
  if (includeStatus) {
    if (__statusRequestController) __statusRequestController.abort();
    __statusRequestController = controller;
  }
  return { seq, statusSeq, controller };
}

async function refreshSessions(includeStatus = false) {
  const { seq, statusSeq, controller } = beginSessionsRequest(includeStatus);
  try {
    const r = await fetch("/api/workbench/sessions" + (includeStatus ? "?include_status=true" : ""), { signal: controller.signal });
    if (!r.ok && !includeStatus) return;
    const { sessions, status } = await r.json();
    const statusChanged = r.ok && includeStatus && status && statusSeq === __statusRequestSeq
      ? applyStatus(status) : false;
    var changed = statusChanged;
    if (seq === __sessionsRequestSeq && Array.isArray(sessions)) {
      var prev = sessionsFingerprint(DATA.sessions);
      var next = sessionsFingerprint(sessions);
      DATA.sessions = sessions;
      if (prev !== next) changed = true;
    }
    if (changed) bumpData("sessions");
  } catch (e) { /* swallow */ } finally {
    if (__sessionsRequestController === controller) __sessionsRequestController = null;
    if (__statusRequestController === controller) __statusRequestController = null;
  }
}

function applyStatus(status) {
  var changed = JSON.stringify(DATA.status) !== JSON.stringify(status);
  DATA.status = status;
  return changed;
}

async function refreshStatus() {
  const seq = ++__statusRequestSeq;
  if (__statusRequestController && __statusRequestController !== __sessionsRequestController) __statusRequestController.abort();
  const controller = new AbortController();
  __statusRequestController = controller;
  try {
    const r = await fetch("/api/status", { signal: controller.signal });
    if (!r.ok) return;
    const status = await r.json();
    if (seq !== __statusRequestSeq) return;
    if (applyStatus(status)) bumpData("status");
  } catch (e) { /* swallow */ } finally {
    if (__statusRequestController === controller) __statusRequestController = null;
  }
}

let __dashboardRequestSeq = 0;
let __dashboardRequestController = null;
let __dashboardRefreshTimer = null;
async function refreshDashboard() {
  const seq = ++__dashboardRequestSeq;
  if (__dashboardRequestController) __dashboardRequestController.abort();
  const controller = new AbortController();
  __dashboardRequestController = controller;
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
    const r = await fetch("/api/dashboard?tz=" + encodeURIComponent(tz), { signal: controller.signal });
    if (!r.ok) return;
    const dashboard = await r.json();
    if (seq !== __dashboardRequestSeq) return;
    if (dashboard) {
      const prev = JSON.stringify(DATA.dashboard);
      DATA.dashboard = dashboard;
      if (prev !== JSON.stringify(dashboard)) bumpData("dashboard");
    }
  } catch (e) { /* swallow */ } finally {
    if (__dashboardRequestController === controller) __dashboardRequestController = null;
  }
}
function scheduleDashboardRefresh() {
  if (__dashboardRefreshTimer) return;
  __dashboardRefreshTimer = window.setTimeout(() => {
    __dashboardRefreshTimer = null;
    void refreshDashboard();
  }, 8000);
}

let __realtimeRefreshRunning = false;
let __realtimeRefreshPending = false;
function scheduleRealtimeRefresh() {
  if (__eventsClosed) return;
  if (__realtimeRefreshRunning) { __realtimeRefreshPending = true; return; }
  if (__refreshTimer) return;
  __refreshTimer = window.setTimeout(() => {
    __refreshTimer = null;
    __realtimeRefreshRunning = true;
    void refreshSessions(true).finally(() => {
      __realtimeRefreshRunning = false;
      if (__realtimeRefreshPending) {
        __realtimeRefreshPending = false;
        scheduleRealtimeRefresh();
      }
    });
  }, 80);
}

// ── Global SSE event bus for real-time chat progress ──
// The explicit platform event bridge owns subscribers and the recent ring.
const UI_EVENTS = window.CyreneUI.require("events");

// Subscribe to SSE so live events bump UI state.
let _retryDelay = 1000;
let __eventReconnectTimer = null;
let __eventsClosed = false;

function scheduleEventReconnect() {
  if (
    __eventsClosed
    || (window.CyrenePageLifecycle && window.CyrenePageLifecycle.isInvalidated())
  ) return;
  window.clearTimeout(__eventReconnectTimer);
  __eventReconnectTimer = window.setTimeout(function () {
    __eventReconnectTimer = null;
    connectEvents();
  }, _retryDelay);
  _retryDelay = Math.min(_retryDelay * 2, 15000);
}

function handleDesktopNotification(data) {
  if (data.type !== "notification" || !data.title || !data.body) return false;
  try {
    const enabled = localStorage.getItem("cyrene-desktop-notifications") === "1";
    if (!enabled) return true;
    const isElectron = navigator.userAgent.includes("Electron");
    if (isElectron && window.cyrene && window.cyrene.showNotification) {
      window.cyrene.showNotification({ title: data.title, body: data.body });
    } else if ("Notification" in window && Notification.permission === "granted") {
      new Notification(data.title, { body: data.body });
    }
  } catch (e) { /* best-effort */ }
  return false;
}

const REALTIME_REFRESH_EVENTS = new Set([
  "chat_message", "guidance_acknowledged", "user_question", "user_question_answered",
  "tool_call", "llm_call", "phase_transition", "subagent_update", "session_update",
  "shell_update", "round_guidance_update", "agent_comm", "agent_chat_user_message",
  "assistant_message", "entity_created", "entity_updated", "entity_deleted",
]);

function applyMapEvent(data) {
  if (data.type !== "map_pin") return;
  DATA.map = DATA.map || {};
  DATA.map.pins = data.pins || [];
  DATA.map.routes = data.routes || [];
  bumpData("map");
}

function applyBrowserFrameEvent(data) {
  if (data.type !== "browser_frame") return;
  const chatId = browserEventChatId(data);
  DATA.browser = DATA.browser || {};
  Object.assign(DATA.browser, {
    active: true,
    url: data.url || DATA.browser.url || "",
    title: data.title || "",
    action: data.action || "",
    target: data.target || null,
    box: data.box || null,
    sessionId: chatId || DATA.browser.sessionId || "",
    roundId: data.round_id || "",
    userWindow: false,
  });
  updateBrowserForChat(chatId, function (state) {
    Object.assign(state, {
      active: true, url: data.url || state.url || "", title: data.title || "",
      action: data.action || "", target: data.target || null, box: data.box || null,
      roundId: data.round_id || "", userWindow: false,
    });
  });
  bumpData("browser");
}

function applyBrowserTakeoverEvent(data) {
  if (data.type === "browser_takeover_request") {
    const chatId = browserEventChatId(data);
    const takeover = {
      pending: true, url: data.url || "", reason: data.reason || "",
      questionId: data.question_id || data.questionId || "",
    };
    DATA.browser = DATA.browser || {};
    Object.assign(DATA.browser, {
      active: true, url: data.url || DATA.browser.url || "",
      sessionId: chatId || DATA.browser.sessionId || "", roundId: data.round_id || "", takeover: takeover,
    });
    updateBrowserForChat(chatId, function (state) {
      Object.assign(state, { active: true, url: data.url || state.url || "", roundId: data.round_id || "", takeover: takeover });
    });
    bumpData("browser");
  } else if (data.type === "browser_takeover_cancelled" && DATA.browser) {
    const chatId = browserEventChatId(data);
    DATA.browser.takeover = { pending: false };
    DATA.browser.userWindow = false;
    updateBrowserForChat(chatId, function (state) {
      state.takeover = { pending: false };
      state.userWindow = false;
    });
    bumpData("browser");
  }
}

function isCompactDataSurface() {
  try {
    const s = new URLSearchParams((window.location && window.location.search) || "").get("surface");
    return s === "quick-chat" || s === "detached-pane";
  } catch (e) {
    return false;
  }
}

let __hiddenSessionsDeferred = false;
let __hiddenDashboardDeferred = false;
function flushHiddenRefreshes() {
  if (__eventsClosed || (typeof document !== "undefined" && document.hidden)) return;
  if (__hiddenSessionsDeferred) {
    __hiddenSessionsDeferred = false;
    scheduleRealtimeRefresh();
  }
  if (__hiddenDashboardDeferred) {
    __hiddenDashboardDeferred = false;
    scheduleDashboardRefresh();
  }
}
if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
  document.addEventListener("visibilitychange", flushHiddenRefreshes);
}

function triggerBackgroundRefreshes() {
  const hidden = typeof document !== "undefined" && document.hidden === true;
  const compact = isCompactDataSurface();
  if (hidden) {
    __hiddenSessionsDeferred = true;
    if (!compact) __hiddenDashboardDeferred = true;
    return;
  }
  scheduleRealtimeRefresh();
  if (!compact) scheduleDashboardRefresh();
}

function handleUiEventMessage(ev) {
  try {
    const data = JSON.parse(ev.data);
    if (data.type === "heartbeat" || handleDesktopNotification(data)) return;
    if (!UI_EVENTS.publish(data)) return;
    if (REALTIME_REFRESH_EVENTS.has(data.type)) {
      triggerBackgroundRefreshes();
    }
    applyMapEvent(data);
    applyBrowserFrameEvent(data);
    applyBrowserTakeoverEvent(data);
  } catch (e) {
    console.warn("Cyrene: failed to process UI event", e);
  }
}

function handleUiEventError(es) {
  es.close();
  if (__eventsClosed) return;
  // EventSource hides the HTTP status. Probe one authenticated endpoint so an
  // obsolete Electron token invalidates the renderer instead of reconnecting forever.
  fetch("/api/health", { cache: "no-store" })
    .then(scheduleEventReconnect)
    .catch(scheduleEventReconnect);
}

function connectEvents() {
  if (
    __eventsClosed
    || (window.CyrenePageLifecycle && window.CyrenePageLifecycle.isInvalidated())
  ) return;
  try {
    // Close any existing EventSource before creating a new one.
    const es = new EventSource("/api/events");
    UI_EVENTS.setSource(es);
    es.onmessage = handleUiEventMessage;
    es.onerror = () => { handleUiEventError(es); };
    es.onopen = () => { _retryDelay = 1000; };
  } catch (e) {
    console.warn("SSE connection failed", e);
    scheduleEventReconnect();
  }
}

var DATA_STORE = {
  state: DATA,
  bump: bumpData,
  useVersion: useDataVersion,
  reload: bootstrapData,
  refreshSessions: refreshSessions,
  refreshStatus: refreshStatus,
  refreshDashboard: refreshDashboard,
  connectEvents: connectEvents,
  ready: null,
  dispose: disposeDataStore,
};
window.CyreneUI.data = window.CyreneUI.register("data", DATA_STORE);
DATA_STORE.ready = bootstrapData().then(function () {
  connectEvents();
});

function disposeDataStore() {
  if (__eventsClosed) return;
  __eventsClosed = true;
  window.clearTimeout(__refreshTimer);
  window.clearTimeout(__dashboardRefreshTimer);
  window.clearTimeout(__eventReconnectTimer);
  if (__sessionsRequestController) __sessionsRequestController.abort();
  if (__statusRequestController) __statusRequestController.abort();
  if (__dashboardRequestController) __dashboardRequestController.abort();
  UI_EVENTS.close();
}

function disposePageData() {
  if (typeof document !== "undefined" && typeof document.removeEventListener === "function") {
    document.removeEventListener("visibilitychange", flushHiddenRefreshes);
  }
  disposeDataStore();
}
window.addEventListener("beforeunload", disposePageData, { once: true });
window.addEventListener("pagehide", disposePageData, { once: true });
window.addEventListener("unload", disposePageData, { once: true });

export { DATA }
