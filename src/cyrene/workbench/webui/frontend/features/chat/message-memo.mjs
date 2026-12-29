// Snapshot ordinary completed messages, including the flat metadata records
// emitted by runtime_model_message_fields. Complex/live records still render.
const metadataFields = new Set(['usage', 'latestRequestUsage', 'modelIdentity', 'speakerAgent']);
const emptyArrayFields = new Set(['trace', 'referenceAttachments', 'reference_attachments']);

function scalar(value) {
  return value === null || value === undefined || typeof value === 'string'
    || typeof value === 'number' || typeof value === 'boolean';
}

function isPlainEmptyArray(value) {
  return Array.isArray(value) && Object.getPrototypeOf(value) === Array.prototype && value.length === 0;
}

function snapshotFieldValue(key, value, allowNested, allowAttachments) {
  if (scalar(value)) return { ok: true, value };
  if (!allowNested) return { ok: false, value: null };
  if (emptyArrayFields.has(key) && isPlainEmptyArray(value)) return { ok: true, value: [] };
  if (allowAttachments && key === 'attachments') return snapshotAttachments(value);
  if (!metadataFields.has(key)) return { ok: false, value: null };
  const nested = snapshotRecord(value, false, false);
  return nested ? { ok: true, value: nested } : { ok: false, value: null };
}

function snapshotAttachments(list) {
  if (!Array.isArray(list) || Object.getPrototypeOf(list) !== Array.prototype) return { ok: false, value: null };
  const out = [];
  for (let i = 0; i < list.length; i++) {
    const slot = Object.getOwnPropertyDescriptor(list, String(i));
    if (!slot || !slot.enumerable || !Object.prototype.hasOwnProperty.call(slot, 'value')) return { ok: false, value: null };
    const item = snapshotRecord(slot.value, false, false);
    if (!item) return { ok: false, value: null };
    out.push(item);
  }
  return { ok: true, value: out };
}

function snapshotRecord(record, allowNested, allowAttachments = false) {
  if (!record || typeof record !== 'object') return null;
  const prototype = Object.getPrototypeOf(record);
  if (prototype !== Object.prototype && prototype !== null) return null;
  // Build without inherited setters, then restore the ordinary source prototype.
  const snapshot = Object.create(null);
  for (const key of Reflect.ownKeys(record)) {
    if (typeof key !== 'string') return null;
    const field = Object.getOwnPropertyDescriptor(record, key);
    if (!field || !field.enumerable || !Object.prototype.hasOwnProperty.call(field, 'value')) return null;
    const snap = snapshotFieldValue(key, field.value, allowNested, allowAttachments);
    if (!snap.ok) return null;
    snapshot[key] = snap.value;
  }
  Object.setPrototypeOf(snapshot, prototype);
  return snapshot;
}

function snapshotStaticMessage(message) {
  const snapshot = snapshotRecord(message, true, false);
  if (!snapshot || snapshot.role !== 'assistant' || snapshot.status === 'running' || snapshot.kind
      || snapshot.activityCard || snapshot.runtimeActivity || snapshot.notificationCard
      || snapshot.modelStatusCard) return null;
  return snapshot;
}

function snapshotStaticUserMessage(message) {
  const snapshot = snapshotRecord(message, true, true);
  if (!snapshot || snapshot.role !== 'user' || snapshot.voiceState) return null;
  return snapshot;
}

function shallowEqual(left, right) {
  const keys = Object.keys(left);
  return Object.getPrototypeOf(left) === Object.getPrototypeOf(right)
    && keys.length === Object.keys(right).length && keys.every(key =>
      Object.prototype.hasOwnProperty.call(right, key) && Object.is(left[key], right[key]));
}

function equalAttachments(left, right) {
  return Array.isArray(left) && Array.isArray(right) && left.length === right.length
    && left.every((item, index) => shallowEqual(item, right[index]));
}

function equalFieldValues(key, a, b) {
  if (Object.is(a, b)) return true;
  if (emptyArrayFields.has(key)) return isPlainEmptyArray(a) && isPlainEmptyArray(b);
  if (key === 'attachments') return equalAttachments(a, b);
  return metadataFields.has(key) && a && b && typeof a === 'object' && typeof b === 'object' && shallowEqual(a, b);
}

function equalMessages(left, right) {
  const keys = Object.keys(left);
  return Object.getPrototypeOf(left) === Object.getPrototypeOf(right)
    && keys.length === Object.keys(right).length && keys.every(key =>
      Object.prototype.hasOwnProperty.call(right, key) && equalFieldValues(key, left[key], right[key]));
}

function equalAssistantProps(previous, next) {
  if (!previous.staticMessage || !next.staticMessage || previous.liveRuntime || next.liveRuntime) return false;
  const { msg: oldMessage, ...oldProps } = previous;
  const { msg: newMessage, ...newProps } = next;
  return shallowEqual(oldProps, newProps) && equalMessages(oldMessage, newMessage);
}

function equalUserProps(previous, next) {
  if (!previous.staticMessage || !next.staticMessage) return false;
  const { msg: oldMessage, ...oldProps } = previous;
  const { msg: newMessage, ...newProps } = next;
  return shallowEqual(oldProps, newProps) && equalMessages(oldMessage, newMessage);
}

function isStaticCompletedActivity(item) {
  return Boolean(item && typeof item === 'object' && !item.runtimeActivity && item.status !== 'running');
}

function equalActivityGroupProps(previous, next) {
  const left = previous.group, right = next.group;
  if (!left || !right || left.active || right.active || left.continuing || right.continuing) return false;
  if (previous.languageVersion !== next.languageVersion || !Object.is(previous.onOpenFile, next.onOpenFile) || left.id !== right.id || left.durationMs !== right.durationMs) return false;
  const a = left.activities, b = right.activities;
  return Array.isArray(a) && Array.isArray(b) && a.length === b.length
    && a.every((item, index) => Object.is(item, b[index]) && isStaticCompletedActivity(item));
}

let cachedClockAt = -1, cachedCalendarDay = '', cachedZoneOffset = 0;
function currentMessageRenderEnv(i18n, browser) {
  const nowMs = Date.now();
  if (nowMs < cachedClockAt || nowMs - cachedClockAt >= 1000) {
    const now = new Date(nowMs);
    cachedClockAt = nowMs;
    cachedCalendarDay = now.toDateString();
    cachedZoneOffset = now.getTimezoneOffset();
  }
  return {
    calendarDay: cachedCalendarDay,
    zoneOffset: cachedZoneOffset,
    languageVersion: typeof i18n.getVersion === 'function' ? i18n.getVersion() : i18n.getLang(),
    browserIcon: browser ? browser.Icon : null,
  };
}

export {
  currentMessageRenderEnv,
  equalActivityGroupProps,
  equalAssistantProps,
  equalUserProps,
  snapshotStaticMessage,
  snapshotStaticUserMessage,
};
