import { workbenchServices } from "../../shared/runtime/services.jsx"
import { createLruRecord } from "../../shared/runtime/lru-cache.mjs"
import { useWbcEffect, useWbcState, wbcT } from "./core.jsx"
import { wbcAgentEventPayload } from "./agent-events.jsx"

function wbcCreateChatCache() {
  return { lists: createLruRecord(16), details: createLruRecord(8), subagents: createLruRecord(8) };
}
var wbcChatCacheState = wbcCreateChatCache();
var wbcLastChatByProject = {};
function wbcChatCache() { return wbcChatCacheState; }
wbcChatCache.create = wbcCreateChatCache;

function wbcRenderMarkdown(text, options) {
  return workbenchServices.markdown().renderRich(text, options);
}

function wbcRenderMapMarkdown(text) {
  var source = String(text == null ? "" : text).replace(/\\r\\n|\\n|\\r/g, "\n");
  var html = wbcRenderMarkdown(source);
  if (html && !(source.indexOf("**") >= 0 && html.indexOf("**") >= 0)) return html;
  // Leaflet can initialize before the full Markdown parser on a cold desktop
  // load. Keep map notes readable in that short fallback window as well.
  var markdown = workbenchServices.markdown();
  var safe = markdown.escapeHtml(source)
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
    .replace(/\n/g, "<br>");
  return markdown.sanitizeHtml(safe);
}

function wbcClampSideSplitWidth(value, availableWidth, viewportWidth, railWidth) {
  var available = Math.max(0, Number(availableWidth) || Number(window.innerWidth) || 0);
  var viewport = Math.max(0, Number(viewportWidth) || Number(window.innerWidth) || available);
  // Both conversation panes use the same 380px floor. At exceptionally compact
  // widths, reduce that floor symmetrically so neither anchored side wins the
  // remaining space merely because it happens to be the split track.
  var rail = Math.max(0, Number(railWidth) || (viewport <= 980 ? 220 : 230));
  var paneMin = Math.min(380, Math.max(0, (available - rail) / 2));
  // A split on the left side hides the right panel track (grid column 4 is 0),
  // so both anchored sides reserve the same room for the conversation lane.
  var maxWidth = Math.min(900, Math.max(paneMin, available - rail - paneMin));
  return Math.round(Math.max(paneMin, Math.min(maxWidth, Number(value) || 520)));
}

function wbcClampSideSplitWidthForPage(value, page) {
  var available = 0;
  var rail = 0;
  if (page) {
    var rect = page.getBoundingClientRect ? page.getBoundingClientRect() : null;
    available = Math.round((rect && rect.width) || page.clientWidth || 0);
    try {
      rail = parseFloat(window.getComputedStyle(page).getPropertyValue("--wbc-rail-width")) || 0;
    } catch (e) {}
  }
  return wbcClampSideSplitWidth(value, available, window.innerWidth, rail);
}

function WbcSplitPickerMenu({ open, className, children, ...props }) {
  var hasChildren = React.Children.count(children) > 0;
  var isOpen = Boolean(open && hasChildren);
  var [mounted, setMounted] = useWbcState(isOpen);
  useWbcEffect(function () {
    if (isOpen) {
      setMounted(true);
      return undefined;
    }
    var timer = setTimeout(function () { setMounted(false); }, 260);
    return function () { clearTimeout(timer); };
  }, [isOpen]);
  if (!mounted || !hasChildren) return null;
  return <div {...props} className={(className || "wbc-side-agent-split-menu") + (isOpen ? " open" : " closing")}>{children}</div>;
}

function wbcFormatTime(value) {
  if (!value) return "";
  try {
    var date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    var now = new Date();
    var dayMs = 24 * 3600 * 1000;
    var startOfDay = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    if (date >= startOfDay) {
      return workbenchServices.i18n().formatDate(date, { hour: "2-digit", minute: "2-digit" });
    }
    if (date >= new Date(startOfDay.getTime() - dayMs)) return wbcT("workbenchChat.time.yesterday", "Yesterday");
    var days = Math.floor((startOfDay.getTime() - date.getTime()) / dayMs) + 1;
    if (days <= 7) return wbcT("workbenchChat.time.daysAgo", "{n}d ago", { n: days });
    return workbenchServices.i18n().formatDate(date, { month: "2-digit", day: "2-digit" });
  } catch (e) {
    return "";
  }
}

function wbcFormatProcessingDuration(value) {
  var milliseconds = Number(value);
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return "";
  if (milliseconds < 100) return "<0.1s";
  if (milliseconds < 1000) {
    return (Math.round(milliseconds / 100) / 10).toFixed(1) + "s";
  }
  var totalSeconds = Math.max(1, Math.round(milliseconds / 1000));
  var hours = Math.floor(totalSeconds / 3600);
  var minutes = Math.floor((totalSeconds % 3600) / 60);
  var seconds = totalSeconds % 60;
  if (hours > 0) return hours + "h " + minutes + "m";
  if (minutes > 0) return minutes + "m " + seconds + "s";
  return seconds + "s";
}

function wbcConfirmOptimisticMessage(previous, confirmed) {
  var prior = previous || {};
  var next = { ...prior, ...(confirmed || {}), optimistic: false };
  // Keep client timestamp stable during live render; durable reload uses server time.
  if (prior.optimistic && prior.createdAt) {
    next.serverCreatedAt = String((confirmed && (confirmed.createdAt || confirmed.created_at)) || "");
    next.createdAt = prior.createdAt;
  }
  return next;
}

function wbcReconcileLiveUserMessages(messages, liveUserMessages) {
  var merged = Array.isArray(messages) ? messages.slice() : [];
  (Array.isArray(liveUserMessages) ? liveUserMessages : []).forEach(function (liveMessage) {
    if (!liveMessage || liveMessage.role !== "user") return;
    var liveId = String(liveMessage.id || "");
    var liveRequestId = String(liveMessage.clientRequestId || "");
    var liveQuestionId = String(liveMessage.answerToQuestionId || "");
    var matchIndex = -1;
    for (var i = 0; i < merged.length; i++) {
      var current = merged[i];
      if (!current || current.role !== "user") continue;
      var sameRequest = liveRequestId
        && String(current.clientRequestId || "") === liveRequestId;
      var sameMessage = liveId && String(current.id || "") === liveId;
      // Correlate pending-question answers through answerToQuestionId.
      var sameQuestionAnswer = liveQuestionId
        && String(current.answerToQuestionId || "") === liveQuestionId;
      if (sameRequest || sameMessage || sameQuestionAnswer) {
        matchIndex = i;
        break;
      }
    }
    if (matchIndex < 0) {
      merged = wbcMergeChronologicalMessages(merged, [liveMessage]);
      return;
    }
    var matched = merged[matchIndex] || {};
    if (liveMessage.optimistic && !matched.optimistic) {
      merged[matchIndex] = wbcConfirmOptimisticMessage(liveMessage, matched);
    } else if (matched.optimistic && !liveMessage.optimistic) {
      merged[matchIndex] = wbcConfirmOptimisticMessage(matched, liveMessage);
    } else {
      merged[matchIndex] = {
        ...matched,
        ...liveMessage,
        createdAt: liveMessage.createdAt || matched.createdAt,
      };
    }
  });
  return merged;
}

function wbcIsPermAnswer(item) {
  return String(item?.answerToQuestionId ?? "").startsWith("permission_");
}

function wbcRetryTurnSelection(chat, messageId) {
  var messages = Array.isArray(chat?.messages) ? chat.messages : [];
  var targetId = String(messageId ?? "");
  var targetIndex = targetId ? messages.findIndex(function (item) { return String(item?.id ?? "") === targetId; }) : -1;
  if (targetIndex < 0) targetIndex = messages.length - 1;
  var userIndex = -1;
  for (var i = targetIndex; i >= 0; i--) {
    if (messages[i] && messages[i].role === "user" && !wbcIsPermAnswer(messages[i])) { userIndex = i; break; }
  }
  if (userIndex < 0) return { userIndex: -1, endIndex: -1, truncateAfterMessageId: "", outputIds: [] };
  var endIndex = messages.length;
  for (var nextIndex = userIndex + 1; nextIndex < messages.length; nextIndex++) {
    if (messages[nextIndex] && messages[nextIndex].role === "user" && !wbcIsPermAnswer(messages[nextIndex])) { endIndex = nextIndex; break; }
  }
  return {
    userIndex: userIndex,
    endIndex: endIndex,
    truncateAfterMessageId: String(messages[userIndex]?.id ?? ""),
    outputIds: messages.slice(userIndex + 1, endIndex).map(function (item) {
      return String(item?.id ?? "");
    }).filter(Boolean),
  };
}

function wbcTruncateMessagesAfterUser(messages, truncateAfterMessageId) {
  var list = Array.isArray(messages) ? messages : [];
  var afterId = String(truncateAfterMessageId || "");
  if (!afterId) return list;
  var userIndex = list.findIndex(function (item) {
    return String(item && item.id || "") === afterId && item && item.role === "user";
  });
  if (userIndex < 0) return list;
  var endIndex = list.length;
  for (var index = userIndex + 1; index < list.length; index += 1) {
    if (list[index] && list[index].role === "user") {
      endIndex = index;
      break;
    }
  }
  if (endIndex === userIndex + 1) return list;
  return list.slice(0, userIndex + 1).concat(list.slice(endIndex));
}

function wbcClearModelOutputForRetry(chat, messageId) {
  if (!chat || !Array.isArray(chat.messages)) return chat;
  var selection = wbcRetryTurnSelection(chat, messageId);
  if (selection.userIndex < 0) return chat;
  return {
    ...chat,
    messages: chat.messages.slice(0, selection.userIndex + 1).concat(chat.messages.slice(selection.endIndex)),
    pendingQuestion: selection.endIndex === chat.messages.length ? null : chat.pendingQuestion,
  };
}

function wbcPreserveLiveTimelineAnchors(previousChat, hydratedChat, runtime) {
  if (!hydratedChat || !runtime) return hydratedChat;
  var hydratedMessages = Array.isArray(hydratedChat.messages) ? hydratedChat.messages : [];
  var messages = wbcTruncateMessagesAfterUser(
    hydratedMessages,
    runtime.retryTruncateAfterMessageId
  );
  var liveUserMessages = Array.isArray(runtime.userMessages) ? runtime.userMessages : [];
  if (liveUserMessages.length) {
    messages = wbcReconcileLiveUserMessages(messages, liveUserMessages);
  }
  if (messages === hydratedMessages) return hydratedChat;
  return {
    ...hydratedChat,
    messages: messages,
  };
}

function wbcMergeChronologicalMessages(messages, additions) {
  // Merge independent runtime and persisted streams chronologically.
  var timeCache = wbcMergeChronologicalMessages._timeCache
    || (wbcMergeChronologicalMessages._timeCache = typeof WeakMap === "function" ? new WeakMap() : null);
  function timeMs(entry) {
    if (!entry || typeof entry !== "object") return NaN;
    var at = entry.createdAt || entry.created_at || "";
    if (timeCache) {
      var cached = timeCache.get(entry);
      if (cached && cached.at === at) return cached.ms;
    }
    var ms = at ? wbcParseIsoMs(String(at)) : NaN;
    if (timeCache) timeCache.set(entry, { at: at, ms: ms });
    return ms;
  }
  var merged = Array.isArray(messages) ? messages.slice() : [];
  var known = new Set();
  merged.forEach(function (item) {
    var id = String(item && item.id || "");
    if (id) known.add(id);
  });
  (additions || []).forEach(function (item) {
    if (!item) return;
    var id = String(item.id || "");
    if (id && known.has(id)) return;
    var answerToQuestionId = String(item.answerToQuestionId || "");
    if (item.role === "user" && answerToQuestionId) {
      for (var answerIndex = 0; answerIndex < merged.length; answerIndex++) {
        var priorAnswer = merged[answerIndex] || {};
        if (priorAnswer.role !== "user"
          || String(priorAnswer.answerToQuestionId || "") !== answerToQuestionId) continue;
        var priorAnswerId = String(priorAnswer.id || "");
        if (priorAnswer.optimistic && !item.optimistic) {
          merged[answerIndex] = wbcConfirmOptimisticMessage(priorAnswer, item);
        } else if (!priorAnswer.optimistic && item.optimistic) {
          merged[answerIndex] = priorAnswer;
        } else {
          merged[answerIndex] = { ...priorAnswer, ...item };
        }
        if (priorAnswerId) known.delete(priorAnswerId);
        var mergedAnswerId = String(merged[answerIndex] && merged[answerIndex].id || "");
        if (mergedAnswerId) known.add(mergedAnswerId);
        return;
      }
    }
    var clientRequestId = String(item.clientRequestId || "");
    if (clientRequestId) {
      for (var requestIndex = 0; requestIndex < merged.length; requestIndex++) {
        if (String(merged[requestIndex] && merged[requestIndex].clientRequestId || "") !== clientRequestId) continue;
        var previousId = String(merged[requestIndex] && merged[requestIndex].id || "");
        merged[requestIndex] = wbcConfirmOptimisticMessage(merged[requestIndex], item);
        if (previousId) known.delete(previousId);
        if (id) known.add(id);
        return;
      }
    }
    var atMs = timeMs(item);
    var index = merged.length;
    if (Number.isFinite(atMs) && merged.length > 0) {
      // Fast path: live items almost always append chronologically at the tail.
      var lastMs = timeMs(merged[merged.length - 1]);
      if (!Number.isFinite(lastMs) || atMs < lastMs) {
        for (var i = 0; i < merged.length; i++) {
          var currentAtMs = timeMs(merged[i]);
          if (Number.isFinite(currentAtMs) && currentAtMs > atMs) { index = i; break; }
        }
      }
    }
    if (index === merged.length) merged.push(item);
    else merged.splice(index, 0, item);
    if (id) known.add(id);
  });
  return merged;
}

function wbcMergeSavedAssistantMessages(chat, assistantMessages) {
  if (!chat) return chat;
  var updates = new Map((assistantMessages || []).filter(Boolean).map(function (message) { return [message.id, message]; }));
  var current = (chat.messages || []).map(function (message) {
    var update = updates.get(message.id);
    updates.delete(message.id);
    return update ? { ...message, ...update } : message;
  });
  return { ...chat, status: "idle", liveAgentArtifacts: [],
    messages: wbcMergeProjectedMessages(current, Array.from(updates.values())) };
}

function wbcActivityDedupeKeys(message) {
  if (!message) return [];
  var activity = message.runtimeActivity && typeof message.runtimeActivity === "object"
    ? message.runtimeActivity
    : (message.activityCard ? message : null);
  if (!activity) return [];
  var keys = new Set();
  [message.id, activity.id].forEach(function (value) {
    var id = String(value || "");
    // Older clients wrapped the server activity id in a UI-only ``runtime_``
    // prefix. Treat both representations as the same durable timeline record.
    if (id.startsWith("runtime_")) id = id.slice("runtime_".length);
    if (id) keys.add("activity:" + id);
  });
  var entries = Array.isArray(activity.progress)
    ? activity.progress
    : (Array.isArray(activity.trace) ? activity.trace : (Array.isArray(message.trace) ? message.trace : []));
  entries.forEach(function (entry) {
    var toolCallId = String(entry && (entry.toolCallId || entry.tool_call_id) || "");
    var bash = entry && (entry.tool === "Bash" || entry.text === "Bash");
    if (toolCallId) keys.add((bash ? "bash:" : "tool:") + toolCallId);
  });
  return Array.from(keys);
}

function wbcLiveActivityIndex(messages) {
  var index = new Map();
  messages.forEach(function (message) {
    wbcActivityDedupeKeys(message).forEach(function (key) {
      if (!index.has(key)) index.set(key, []);
      index.get(key).push(message);
    });
  });
  return index;
}

function wbcActivityOverlapsLive(message, liveIndex) {
  if (!liveIndex.size) return false;
  return wbcActivityDedupeKeys(message).some(function (key) {
    var matches = liveIndex.get(key);
    if (!matches) return false;
    if (!key.startsWith("bash:")) return true;
    var saved = message.runtimeActivity || message;
    return matches.some(function (match) {
      var live = match.runtimeActivity || match;
      if (saved.sourceId && live.sourceId) return saved.sourceId === live.sourceId;
      var savedRun = saved.runId || message.runId;
      var liveRun = live.runId || match.runId;
      return !savedRun || !liveRun || savedRun === liveRun;
    });
  });
}

function wbcProjectRuntimeTranscript(messages, additions) {
  var runtimeMessages = Array.isArray(additions) ? additions.filter(Boolean) : [];
  var liveActivityIndex = wbcLiveActivityIndex(runtimeMessages);
  var durable = (Array.isArray(messages) ? messages : []).filter(function (message) {
    return !wbcActivityOverlapsLive(message, liveActivityIndex);
  });
  // Run status is a trailing UI row, not a chronological transcript record.
  // A later checkpoint/segment must never place it between activity cards.
  var statusRows = runtimeMessages.filter(function (message) { return message.runtimeContinuation; });
  return wbcMergeProjectedMessages(durable, runtimeMessages.filter(function (message) {
    return !message.runtimeContinuation;
  })).concat(statusRows);
}

// One projection for all surfaces. Server identities survive hydration and save.
function wbcApplyTimeline(runtime, patch) {
  if (!patch || (patch.version !== 1 && patch.version !== 2)) return runtime;
  var current = runtime || {};
  if (current.timeline && current.timeline.runId === patch.runId && current.timeline.revision >= patch.revision) return current;
  function applyUpdate(previous, update) {
    if (!previous || Number(previous.timelineRevision || 0) !== update.baseRevision) {
      throw new Error("Timeline text update is missing its base revision");
    }
    var message = { ...previous, ...update.set };
    var append = update.append;
    if (append) {
      var fields = Object.keys(append);
      for (var f = 0; f < fields.length; f++) {
        var field = fields[f];
        message[field] = String(previous[field] || "") + append[field];
      }
    }
    var unset = update.unset;
    if (unset && unset.length) {
      for (var u = 0; u < unset.length; u++) delete message[unset[u]];
    }
    return message;
  }
  var prior = !patch.snapshot && current.timeline && current.timeline.runId === patch.runId ? current.timeline.messages : [];
  var messages;
  var activitiesTouched = true;
  if (
    prior && prior.length
    && !(patch.messages && patch.messages.length)
    && !(patch.removedMessageIds && patch.removedMessageIds.length)
    && Array.isArray(patch.updates) && patch.updates.length > 0
  ) {
    // Delta fast path: update matching records in place without Map/sort/Date.parse rebuilds.
    messages = prior.slice();
    var needsSort = false;
    activitiesTouched = false;
    for (var ui = 0; ui < patch.updates.length; ui++) {
      var upd = patch.updates[ui];
      var foundIndex = -1;
      for (var mi = messages.length - 1; mi >= 0; mi--) {
        if (messages[mi].id === upd.id) { foundIndex = mi; break; }
      }
      var previous = foundIndex >= 0 ? messages[foundIndex] : null;
      var updated = applyUpdate(previous, upd);
      if (updated.timelineOrder !== previous.timelineOrder) needsSort = true;
      if (previous.activityCard || updated.activityCard) activitiesTouched = true;
      messages[foundIndex] = updated;
    }
    if (needsSort) {
      messages.sort(function (a, b) { return a.timelineOrder - b.timelineOrder; });
    }
  } else {
    var byId = new Map((prior || []).map(function (message) { return [message.id, message]; }));
    (patch.messages || []).forEach(function (message) { byId.set(message.id, message); });
    (patch.removedMessageIds || []).forEach(function (id) { byId.delete(id); });
    (patch.updates || []).forEach(function (update) {
      byId.set(update.id, applyUpdate(byId.get(update.id), update));
    });
    messages = Array.from(byId.values()).sort(function (a, b) { return a.timelineOrder - b.timelineOrder; });
  }
  var lastReply = null;
  for (var ri = messages.length - 1; ri >= 0; ri--) {
    var candidate = messages[ri];
    if (!candidate.activityCard && !candidate.intermediate && !candidate.notificationCard) {
      lastReply = candidate;
      break;
    }
  }
  var activities = (!activitiesTouched && Array.isArray(current.activities))
    ? current.activities
    : messages.filter(function (message) { return message.activityCard; }).map(function (message) {
      return { ...message, progress: message.trace, createdAt: Date.parse(message.createdAt) };
    });
  // These are read-only summaries for the composer/browser/resource shelf.
  // The transcript itself is rendered exclusively from timeline.messages.
  return { ...current, reconnecting: false,
    text: lastReply ? lastReply.content : "", streamDone: !lastReply || lastReply.status !== "running",
    artifacts: lastReply && lastReply.attachments || [],
    activities: activities,
    timeline: { ...patch, messages: messages } };
}

var wbcIsoTimeCache = new Map();
function wbcParseIsoMs(raw) {
  if (!raw) return NaN;
  var cached = wbcIsoTimeCache.get(raw);
  if (cached !== undefined) return cached;
  var ms = Date.parse(raw);
  if (wbcIsoTimeCache.size >= 4096) wbcIsoTimeCache.clear();
  wbcIsoTimeCache.set(raw, ms);
  return ms;
}

// Private fast path for the final projection of ordinary JSON message data.
// Preserve the legacy merge for correlation, unusual records and small inputs.
// No sorting, mutation, cross-render cache, or changes to message identity.
function wbcTryMergeOrderedMessages(messages, additions) {
  if (!Array.isArray(messages) || !Array.isArray(additions)) return null;
  if (additions.length < 8) return null;
  if (additions.length * (messages.length + additions.length) < 4096) return null;
  for (const list of [messages, additions]) {
    if (Object.getPrototypeOf(list) !== Array.prototype) return null;
    for (const key of ['slice', 'forEach', 'constructor', Symbol.iterator]) {
      if (Object.getOwnPropertyDescriptor(list, key)) return null;
    }
  }
  const invalid = Symbol('unsupported field');
  function field(item, name) {
    const descriptor = Object.getOwnPropertyDescriptor(item, name);
    if (!descriptor) return name in item ? invalid : undefined;
    if (!Object.prototype.hasOwnProperty.call(descriptor, 'value')) return invalid;
    return descriptor.value;
  }
  function times(list, isAddition) {
    const result = new Float64Array(list.length);
    for (let i = 0; i < list.length; i++) {
      // Descriptor check rejects holes and accessor indices without invoking them.
      const slot = Object.getOwnPropertyDescriptor(list, String(i));
      if (!slot || !Object.prototype.hasOwnProperty.call(slot, 'value')) return null;
      const item = slot.value;
      if (!item || typeof item !== 'object') return null;
      const proto = Object.getPrototypeOf(item);
      if (proto !== Object.prototype && proto !== null) return null;
      const id = field(item, 'id');
      const at = field(item, 'createdAt');
      const legacyAt = field(item, 'created_at');
      if (id !== undefined && typeof id !== 'string') return null;
      if (at !== undefined && typeof at !== 'string') return null;
      if (legacyAt !== undefined && typeof legacyAt !== 'string') return null;
      if (isAddition) {
        // Keep optimistic/user/question/correlation behavior wholly in legacy.
        if (field(item, 'role') !== 'assistant') return null;
        for (const name of ['clientRequestId', 'answerToQuestionId', 'optimistic']) {
          const value = field(item, name);
          if (value === invalid || (value !== undefined && value !== '' && value !== false && value !== null)) return null;
        }
      }
      const parsed = wbcParseIsoMs(at || legacyAt || '');
      if (!Number.isFinite(parsed) || (i && parsed < result[i - 1])) return null;
      result[i] = parsed;
    }
    return result;
  }
  // Check the smaller/special-case side before scanning a potentially long history.
  const addTimes = times(additions, true);
  if (!addTimes) return null;
  const baseTimes = times(messages, false);
  if (!baseTimes) return null;
  const known = new Set();
  for (let i = 0; i < messages.length; i++) {
    if (messages[i].id) known.add(messages[i].id);
  }
  const merged = [];
  let cursor = 0;
  for (let j = 0; j < additions.length; j++) {
    const item = additions[j];
    const id = item.id || '';
    if (id && known.has(id)) continue;
    while (cursor < messages.length && baseTimes[cursor] <= addTimes[j]) merged.push(messages[cursor++]);
    merged.push(item);
    if (id) known.add(id);
  }
  while (cursor < messages.length) merged.push(messages[cursor++]);
  return merged;
}

// Merge uses event time to interleave independent streams. A run record can
// never precede the user turn that started it, even across different clocks.
function wbcRespectTurnAnchors(messages) {
  var laterUsers = new Set();
  var early = new Map();
  for (var i = messages.length - 1; i >= 0; i--) {
    var message = messages[i];
    if (!message) continue;
    var anchor = message.turnUserMessageId;
    if (anchor && laterUsers.has(anchor)) {
      if (!early.has(anchor)) early.set(anchor, []);
      early.get(anchor).push(message);
    }
    if (message.role === "user") laterUsers.add(message.id);
  }
  if (!early.size) return messages;
  var moved = new Set(Array.from(early.values()).flat());
  var result = [];
  for (var item of messages) {
    if (moved.has(item)) continue;
    result.push(item);
    if (early.has(item?.id)) {
      for (var record of early.get(item.id).reverse()) result.push(record);
    }
  }
  return result;
}

function wbcMergeProjectedMessages(messages, additions) {
  var ordered = wbcTryMergeOrderedMessages(messages, additions);
  return wbcRespectTurnAnchors(ordered === null ? wbcMergeChronologicalMessages(messages, additions) : ordered);
}

function wbcShowInitialProcessing(runtime) {
  return runtime.startedAt && !runtime.finalizing && !runtime.pendingQuestion && !runtime.reconnecting
    && !runtime.text && !(runtime.activities || []).length && !(runtime.segments || []).length;
}

function wbcIndexMessagesById(list) {
  var map = new Map();
  for (var i = 0; i < list.length; i++) map.set(list[i].id, list[i]);
  return map;
}

function wbcProjectTranscript(messages, runtime) {
  var durable = wbcReconcileLiveUserMessages(messages || [], runtime && runtime.userMessages);
  if (!runtime) return wbcRespectTurnAnchors(durable);
  if (!runtime.timeline) {
    if (wbcShowInitialProcessing(runtime)) {
      durable.push({ id: "runtime_continuation_" + String(runtime.chatId || "chat"),
        role: "assistant", runtimeContinuation: true, runtimeInitial: true });
    }
    return wbcRespectTurnAnchors(durable);
  }
  var patch = runtime.timeline;
  var liveIds = new Set(patch.messages.map(function (message) { return message.id; }));
  (patch.removedMessageIds || []).forEach(function (id) { liveIds.add(id); });
  var liveActivityIndex = wbcLiveActivityIndex(patch.messages);
  var saved = wbcIndexMessagesById(durable);
  var records = patch.messages.map(function (message) {
    var historical = saved.get(message.id);
    if (!historical) return message;
    return Number(historical.timelineRevision || 0) > Number(message.timelineRevision || 0) ? historical : { ...historical, ...message };
  });
  var merged = wbcMergeProjectedMessages(durable.filter(function (message) {
    if (liveIds.has(message.id)) return false;
    return !wbcActivityOverlapsLive(message, liveActivityIndex);
  }), records);
  // Use reconciled rendered records; continuation is only for quiet running gaps.
  var busy = records.some(function (message) {
    return message.status === "running" && (message.activityCard || String(message.content || "").trim().length > 0);
  });
  // Re-evaluate fallback when guidance, intermediate reply, or activity arrives.
  var last = records[records.length - 1];
  var hasCompletedReply = last && last.role === "assistant" && last.status === "completed"
    && !last.intermediate && !last.activityCard && !last.notificationCard
    && (String(last.content || "").trim() || (last.attachments || []).length);
  if (patch.status === "running" && !busy && !hasCompletedReply && !runtime.finalizing && !runtime.pendingQuestion && !runtime.reconnecting) {
    merged.push({ id: patch.runId + ":continuation", runId: patch.runId, role: "assistant",
      runtimeContinuation: true, runtimeInitial: records.length === 0 });
  }
  return merged;
}

function wbcRuntimeSegmentMessages(runtime) {
  var segments = runtime && Array.isArray(runtime.segments) ? runtime.segments : [];
  var hasLiveActivities = !!(runtime && Array.isArray(runtime.activities) && runtime.activities.length);
  return segments.map(function (segment) {
    var message = segment && segment.message ? segment.message : {};
    return {
      ...message,
      id: String(message.id || segment.id || ""),
      role: "assistant",
      // While the run is active, per-LLM activity cards own the live tool trace.
      // Hiding the segment copy prevents the same calls from appearing twice.
      trace: hasLiveActivities ? [] : (Array.isArray(segment.progress) ? segment.progress : (message.trace || [])),
      runtimeSegment: true,
    };
  });
}

function wbcRuntimeTimelineMessages(runtime, options) {
  if (!runtime) return [];
  var showReasoningPlaceholder = !options || options.showReasoningPlaceholder !== false;
  var startedAt = Number(runtime.startedAt || Date.now());
  var runtimeActivities = Array.isArray(runtime.activities) ? runtime.activities : [];
  var activities = runtimeActivities.length
    ? runtimeActivities
    : (showReasoningPlaceholder ? [{ id: "activity_1", reasoning: "", progress: [] }] : []);
  var items = [{
    id: "runtime_heartbeat_" + String(runtime.chatId || "chat"),
    role: "assistant",
    createdAt: new Date(startedAt + 1).toISOString(),
    runtimeHeartbeat: true,
    runtimeFinalizing: !!runtime.finalizing,
  }];
  activities.forEach(function (activity, index) {
    items.push({
      // Activity ids originate on the server and must remain stable across the
      // live -> checkpointed transition. A UI-only prefix creates a second
      // identity and causes the same card to be rendered twice after hydration.
      id: String(activity.id || ("runtime_activity_" + index)),
      runId: activity.runId || runtime.runId,
      role: "assistant",
      createdAt: new Date(Number(activity.createdAt || startedAt + index + 2)).toISOString(),
      runtimeActivity: activity,
      runtimeActivityActive: !runtime.finalizing && index === activities.length - 1,
      runtimeActivityHasReplyText: !!runtime.text,
    });
  });
  (Array.isArray(runtime.notifications) ? runtime.notifications : []).forEach(function (notice, index) {
    items.push({
      id: String(notice.id || ("runtime_notice_" + index)),
      role: "assistant",
      createdAt: new Date(Number(notice.createdAt || startedAt + index + 2)).toISOString(),
      runtimeNotification: true,
      notification: notice,
    });
  });
  // Match the legacy renderer's liveness, rather than just tool completion:
  // its latest activity can still show a spinner after a tool has finished.
  var busy = items.some(function (message) {
    return message.runtimeActivity && (message.runtimeActivityActive
      || (message.runtimeActivity.progress || []).some(function (entry) {
        return String(entry && entry.status || "").trim().toLowerCase() === "running";
      }));
  }) || !!runtime.text || !!(runtime.artifacts && runtime.artifacts.length);
  if (!runtime.finalizing && !busy && !runtime.pendingQuestion && !runtime.reconnecting) {
    var continuationAt = items.reduce(function (latest, item) {
      var timestamp = Date.parse(String(item && item.createdAt || ""));
      return Number.isFinite(timestamp) ? Math.max(latest, timestamp) : latest;
    }, Math.max(startedAt, Number(runtime.lastEventAt || 0))) + 1;
    items.push({
      id: "runtime_continuation_" + String(runtime.chatId || "chat"),
      role: "assistant",
      createdAt: new Date(continuationAt).toISOString(),
      runtimeContinuation: true,
      runtimeInitial: !runtimeActivities.length && !(runtime.segments || []).length,
    });
  }
  return wbcMergeChronologicalMessages([], items);
}

function wbcFinalizeRuntime(runtime) {
  var current = runtime || {};
  function settle(items) {
    return (Array.isArray(items) ? items : []).map(function (entry) {
      if (!entry || entry.kind !== "tool" || entry.status !== "running") return entry;
      return { ...entry, status: "completed", inferredCompletion: true };
    });
  }
  return {
    ...current,
    finalizing: true,
    replying: false,
    progress: settle(current.progress),
    activities: (Array.isArray(current.activities) ? current.activities : []).map(function (activity) {
      return {
        ...activity,
        reasoningActive: false,
        timelineClosed: true,
        progress: settle(activity && activity.progress),
      };
    }),
  };
}

function wbcCreateDetachedRuntime(startedAt) {
  var now = Number(startedAt || Date.now());
  return {
    text: "",
    streamDone: false,
    activities: [],
    activitySeq: 0,
    notifications: [],
    artifacts: [],
    startedAt: now,
    lastEventAt: now,
    finalizing: false,
  };
}

function wbcToolExitCodeFields(tool) {
  return Number.isInteger(tool.exitCode) ? { exitCode: tool.exitCode } : {};
}

function wbcImageObsFields(incoming, current) { var obs = incoming?.imageObservation ?? current?.imageObservation; return obs && typeof obs === "object" ? { imageObservation: obs } : {}; }
function wbcDetachedToolDetails(tool) {
  return { preview: String(tool.outputSummary || tool.inputSummary || ""), ...wbcToolExitCodeFields(tool), input: tool.input, output: tool.output, presentation: tool.presentation && typeof tool.presentation === "object" ? tool.presentation : {}, ...wbcImageObsFields(tool, null) };
}

function wbcDetachedToolEntry(value) {
  var tool = value && typeof value === "object" ? value : {};
  var toolCallId = String(tool.toolCallId || tool.tool_call_id || "");
  var status = String(tool.status || "running").toLowerCase();
  var terminal = status === "completed" || status === "failed" || tool.terminal === true;
  var entry = {
    kind: "tool",
    toolCallId: toolCallId,
    text: String(tool.name || tool.tool || tool.title || "tool"),
    status: terminal ? "completed" : "running",
    failed: !!tool.failed || status === "failed",
    ...wbcDetachedToolDetails(tool),
  };
  return { entry, terminal };
}

function wbcReduceDetachedRuntime(runtime, action, value, sourceEvent) {
  var current = runtime || wbcCreateDetachedRuntime();
  if (action === "timeline") return wbcApplyTimeline(current, value);
  var now = Date.now();
  function withActivity(updater) {
    var activities = Array.isArray(current.activities) ? current.activities.slice() : [];
    if (!activities.length || activities[activities.length - 1].timelineClosed) {
      var seq = Number(current.activitySeq || 0) + 1;
      activities.push({ id: "activity_" + seq, reasoning: "", reasoningActive: false, progress: [], createdAt: now });
      current = { ...current, activitySeq: seq };
    }
    var index = activities.length - 1;
    activities[index] = updater(activities[index] || {});
    return { ...current, activities: activities, lastEventAt: now };
  }
  if (action === "reply_start") return { ...current, text: "", streamDone: false, lastEventAt: now };
  if (action === "reply_delta") return { ...current, text: String(current.text || "") + String(value || ""), streamDone: false, lastEventAt: now };
  if (action === "reply_done") return { ...current, text: String(value || current.text || ""), streamDone: true, lastEventAt: now };
  if (action === "finalizing") return { ...wbcFinalizeRuntime(current), lastEventAt: now };
  if (action === "reasoning_start") return withActivity(function (activity) {
    return { ...activity, reasoningActive: true };
  });
  if (action === "reasoning_delta") return withActivity(function (activity) {
    return { ...activity, reasoning: String(activity.reasoning || "") + String(value || ""), reasoningActive: true };
  });
  if (action === "reasoning_done") return withActivity(function (activity) {
    return { ...activity, reasoning: String(value || activity.reasoning || ""), reasoningActive: false };
  });
  if (action === "tool") {
    var { entry, terminal } = wbcDetachedToolEntry(value);
    return withActivity(function (activity) {
      var progress = Array.isArray(activity.progress) ? activity.progress.slice() : [];
      var merged = wbcMergeToolOccurrence(progress, entry, terminal);
      progress = merged.items;
      if (!merged.matched) progress.push({
        ...entry,
        reasoningOffset: String(activity.reasoning || "").length,
        startedAt: now,
      });
      return { ...activity, progress: progress.slice(-40) };
    });
  }
  if (action === "notification") {
    var notice = value && typeof value === "object" ? value : {};
    if (!notice.message) return current;
    var notifications = Array.isArray(current.notifications) ? current.notifications.slice() : [];
    var noticeKey = String(notice.id || (notice.category + "\n" + notice.message));
    if (!notifications.some(function (item) { return String(item.id || (item.category + "\n" + item.message)) === noticeKey; })) notifications.push(notice);
    return { ...current, notifications: notifications, lastEventAt: now };
  }
  if (action === "artifact") {
    var payload = wbcAgentEventPayload(sourceEvent || value || {});
    var attachment = payload.attachment && typeof payload.attachment === "object" ? payload.attachment : null;
    if (!attachment && (payload.uri || payload.url)) {
      attachment = {
        id: String(payload.artifactId || payload.id || payload.uri || payload.url || ""),
        name: String(payload.title || payload.name || "artifact"),
        content_type: String(payload.mimeType || payload.content_type || "application/octet-stream"),
        kind: String(payload.kind || "file"),
        url: String(payload.uri || payload.url || ""),
        size: Number(payload.size || 0),
      };
    }
    if (!attachment) return current;
    var artifacts = Array.isArray(current.artifacts) ? current.artifacts.slice() : [];
    var artifactId = String(payload.artifactId || attachment.id || attachment.url || "");
    var artifactIndex = artifacts.findIndex(function (item) { return String(item && (item.artifactId || item.id || item.url) || "") === artifactId; });
    var artifact = { ...attachment, artifactId: artifactId };
    if (artifactIndex >= 0) artifacts[artifactIndex] = { ...artifacts[artifactIndex], ...artifact };
    else artifacts.push(artifact);
    return { ...current, artifacts: artifacts, lastEventAt: now };
  }
  return current;
}

function wbcPreserveBashInput(current, incoming) {
  return current.text === "Bash"
    && typeof current.input?.command === "string"
    && typeof incoming.input?.command !== "string";
}

function wbcMergeToolLifecycleEntry(current, incoming, terminalOnly) {
  var keepBashInput = wbcPreserveBashInput(current, incoming);
  var nextInput = keepBashInput || incoming.input == null ? current.input : incoming.input;
  if (!terminalOnly) return {
    ...current,
    ...incoming,
    text: incoming.text || current.text,
    input: nextInput,
  };
  // The concrete executor may already have replaced a progressive package name
  // with the resolved capability. A gateway terminal event owns lifecycle only;
  // it must not regress that richer identity back to the package name.
  return {
    ...current,
    status: incoming.status,
    failed: incoming.failed,
    ...wbcToolExitCodeFields(incoming),
    preview: current.preview || incoming.preview,
    input: nextInput,
    output: incoming.output != null ? incoming.output : current.output,
    presentation: incoming.presentation && Object.keys(incoming.presentation).length ? incoming.presentation : current.presentation,
    ...wbcImageObsFields(incoming, current),
  };
}

function wbcToolEntryIsTerminal(entry) {
  var status = String(entry && entry.status || "").trim().toLowerCase();
  return ["completed", "failed", "error", "failure", "expired", "cancelled"].indexOf(status) >= 0;
}

function wbcToolOccurrenceIndex(items, toolCallId, incomingTerminal) {
  var list = Array.isArray(items) ? items : [];
  var latestMatching = -1;
  for (var index = list.length - 1; index >= 0; index--) {
    var item = list[index];
    if (String(item && item.toolCallId || "") !== String(toolCallId || "")) continue;
    if (latestMatching < 0) latestMatching = index;
    if (!wbcToolEntryIsTerminal(item)) return index;
  }
  // A new running event after a completed occurrence is a new invocation even
  // when an Agent incorrectly reuses the same toolCallId. A duplicate terminal
  // event may still update the latest completed occurrence in place.
  return incomingTerminal ? latestMatching : -1;
}

function wbcMergeToolOccurrence(items, incoming, incomingTerminal) {
  var list = Array.isArray(items) ? items.slice() : [];
  var index = incoming && incoming.toolCallId
    ? wbcToolOccurrenceIndex(list, incoming.toolCallId, incomingTerminal)
    : -1;
  if (index < 0) return { items: list, matched: false };
  list[index] = wbcMergeToolLifecycleEntry(list[index], incoming, incomingTerminal);
  return { items: list, matched: true };
}

// The client's live tool trace (assembled from SSE tool events) is the
// authoritative execution history. On save we upload it so the completed
// conversation matches what ran live — the backend's transcript extraction can
// drop mid-run tool calls (compaction / retry) and drops runtime status fields.
var WBC_DURABLE_TRACE_FIELDS = [
  "kind", "toolCallId", "text", "tool", "preview", "status", "failed",
  "progress", "progressCurrent", "progressTotal", "startedAt", "reasoningOffset",
  "detailKey", "detailParams", "presentation", "imageObservation",
];

function wbcCleanDurableTraceEntry(entry) {
  if (!entry || typeof entry !== "object") return null;
  var out = {};
  WBC_DURABLE_TRACE_FIELDS.forEach(function (key) {
    var value = entry[key];
    if (value === undefined || value === null) return;
    if (typeof value === "string") value = String(value).slice(0, 400);
    else if (typeof value === "number" && !Number.isFinite(value)) return;
    else if (typeof value === "boolean") { /* keep */ }
    else if (typeof value === "object") {
      try {
        value = JSON.stringify(value).slice(0, 2000);
      } catch (e) { return; }
    } else return;
    out[key] = value;
  });
  return Object.keys(out).length ? out : null;
}

// Zip the live activities (in execution order) onto the just-saved activity
// cards (also in execution order). Both sides have exactly one entry per
// LLM turn that actually called tools; anything else means the boundaries
// diverged, so skip the upload and keep the backend-extracted trace.
function wbcDurableTracePayload(chatId, runtime, assistantMessages) {
  if (!chatId || !runtime) return null;
  var withTools = (Array.isArray(runtime.activities) ? runtime.activities : []).filter(function (activity) {
    return Array.isArray(activity && activity.progress) && activity.progress.length;
  });
  if (!withTools.length) return null;
  var savedCards = (Array.isArray(assistantMessages) ? assistantMessages : []).filter(function (message) {
    return message && message.activityCard && Array.isArray(message.trace) && message.trace.length;
  });
  if (!savedCards.length || savedCards.length !== withTools.length) return null;
  var messageIds = [];
  var traces = [];
  for (var index = 0; index < withTools.length; index += 1) {
    var progress = withTools[index].progress.map(function (entry) {
      var status = String(entry && entry.status || "").toLowerCase();
      if (status === "running" || status === "resumed") {
        entry = { ...entry, status: "completed", inferredCompletion: true };
      }
      return wbcCleanDurableTraceEntry(entry);
    }).filter(Boolean);
    if (!progress.length) return null;
    messageIds.push(String(savedCards[index].id || ""));
    traces.push(progress);
  }
  if (!messageIds.some(Boolean)) return null;
  return { messageIds: messageIds, traces: traces };
}

function wbcPersistDurableTrace(chatId, payload) {
  if (!chatId || !payload) return;
  try {
    fetch("/api/workbench/chats/" + encodeURIComponent(chatId) + "/trace", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }).catch(function () {});
  } catch (e) {}
}

export { wbcApplyTimeline, wbcProjectTranscript, wbcProjectRuntimeTranscript, wbcChatCacheState, wbcLastChatByProject, wbcChatCache, wbcRenderMarkdown, wbcRenderMapMarkdown, wbcClampSideSplitWidth, wbcClampSideSplitWidthForPage, WbcSplitPickerMenu, wbcFormatTime, wbcFormatProcessingDuration, wbcConfirmOptimisticMessage, wbcReconcileLiveUserMessages, wbcRetryTurnSelection, wbcTruncateMessagesAfterUser, wbcClearModelOutputForRetry, wbcPreserveLiveTimelineAnchors, wbcMergeChronologicalMessages, wbcMergeSavedAssistantMessages, wbcRuntimeSegmentMessages, wbcRuntimeTimelineMessages, wbcFinalizeRuntime, wbcCreateDetachedRuntime, wbcReduceDetachedRuntime, wbcMergeToolLifecycleEntry, wbcToolEntryIsTerminal, wbcToolOccurrenceIndex, wbcMergeToolOccurrence, WBC_DURABLE_TRACE_FIELDS, wbcCleanDurableTraceEntry, wbcDurableTracePayload, wbcPersistDurableTrace }
