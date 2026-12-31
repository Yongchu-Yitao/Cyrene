import {workbenchServices} from "../../shared/runtime/services.jsx";
import {useWbcEffect, useWbcLayoutEffect, useWbcMemo, useWbcRef, useWbcState} from "./core.jsx";
import {CHAT_HISTORY_PAGE_SIZE} from "./model-api.jsx";
import {wbcTruncateMessagesAfterUser} from "./runtime-timeline.jsx";

const EMPTY = [];
const MAX_JUMP_PAGE_SIZE = 200;

function appendLoadedPages(current, key, pages) {
  if (current.key !== key || !current.tail || !pages.length) return current;
  let nextPast = current.past;
  for (const page of pages) {
    const addition = clipBefore(page, current.tail);
    if (!addition || nextPast.some(item => addition.start < item.end && addition.end > item.start)) continue;
    nextPast = nextPast === current.past ? [...current.past, addition] : [...nextPast, addition];
  }
  if (nextPast === current.past) return current;
  return {...current, past:nextPast.sort((a, b) => a.start - b.start)};
}

async function fetchPagesUntil(chat, startCursor, targetOrdinal, signal) {
  let cursor = startCursor;
  const pages = [];
  while (cursor > 0 && cursor > targetOrdinal) {
    const limit = Math.min(MAX_JUMP_PAGE_SIZE, Math.max(CHAT_HISTORY_PAGE_SIZE, cursor - targetOrdinal + 16));
    const result = await workbenchServices.chat().Model.getChatPage(chat.id, cursor, {signal, toast:true}, limit);
    if (signal.aborted || (result.messageGeneration ?? 0) !== (chat.messageGeneration ?? 0)) {
      return {pages, completed:false};
    }
    const page = messagePage(result);
    if (!page || page.end <= page.start || page.end > cursor) break;
    pages.push(page);
    cursor = page.start;
  }
  return {pages, completed:true};
}

async function fetchVisiblePage(chat, cursor, limit, signal, stick) {
  let page;
  let end;
  do {
    const result = await workbenchServices.chat().Model.getChatPage(chat.id, cursor, {signal, toast:true}, limit);
    if (signal.aborted || (result.messageGeneration ?? 0) !== (chat.messageGeneration ?? 0)) return null;
    page = messagePage(result);
    if (!page || page.end <= page.start || page.end > cursor) return null;
    end ??= page.end;
    cursor = page.start;
    // A page consisting entirely of hidden protocol records has no row
    // to scroll past. Continue the same reading gesture across it.
  } while (!page.rows.length && cursor && !limit && !stick.current);
  return page.end === end ? page : {...page, end};
}

function messagePage(chat) {
  if (!chat || !Object.hasOwn(chat, "historyBefore")) return null;
  return {
    start:chat.historyBefore ?? 0,
    end:chat.historyEnd ?? (chat.historyAfter != null ? chat.historyAfter + 1 : chat.messageCount),
    rows:chat.messages || EMPTY,
    borrowedId:chat.historyAnchorId,
    positioned:chat.historyEnd != null,
  };
}

// Refreshes own the entire latest interval, including deletions and retries.
// Keep only the part of a previously read page that falls before that interval.
function clipBefore(page, tail) {
  if (page.start >= tail.start || page.start >= page.end) return null;
  const end = Math.min(page.end, tail.start);
  let rows = page.rows;
  if (page.positioned) {
    const retained = row => !row.optimistic && ((row.historyOrdinal != null && row.historyOrdinal < end) ||
      (row.id && row.id === page.borrowedId));
    if (rows.some(row => !retained(row))) rows = rows.filter(retained);
  } else if (end < page.end) {
    // An older server supplies row IDs and cursors without projection ordinals.
    const boundaryId = tail.rows.find(row => row.id !== tail.borrowedId)?.id;
    const boundary = boundaryId ? page.rows.findIndex(row => row.id === boundaryId) : -1;
    if (boundary < 0) return null;
    rows = rows.slice(0, boundary);
  }
  return page.end === end && rows === page.rows ? page : {...page, end, rows};
}

function updateTail(previous, key, tail, following) {
  let past = EMPTY;
  if (tail && previous?.key === key && previous.tail) {
    if (previous.tail.start === tail.start) past = previous.past;
    else if (previous.past.length || !following) {
      past = [...previous.past, previous.tail].map(page => clipBefore(page, tail)).filter(Boolean);
    }
  }
  return {key, tail, past};
}

function joinedRows(past, tail) {
  if (!past.length) return tail.rows;
  const rows = [];
  const indices = new Map();
  const borrowed = new Map();
  for (const page of [...past, tail]) {
    for (const row of page.rows) {
      if (row.id && row.id === page.borrowedId) borrowed.set(row.id, row);
      else if (row.id && indices.has(row.id)) rows[indices.get(row.id)] = row;
      else {
        if (row.id) indices.set(row.id, rows.length);
        rows.push(row);
      }
    }
  }
  // A tool-heavy turn can borrow its initiating user row from outside the
  // window. Keep it until its actual page arrives, then use the real row once.
  for (const [id, anchor] of borrowed) {
    if (indices.has(id)) continue;
    const index = rows.findIndex(row => row.historyOrdinal >= anchor.historyOrdinal);
    rows.splice(index < 0 && anchor.historyOrdinal != null ? rows.length : Math.max(0, index), 0, anchor);
  }
  return rows;
}

function missingInterval(past, tail) {
  let before = tail?.start;
  for (let i = past.length - 1; i >= 0; i--) {
    if (past[i].end < before) return {before, limit:Math.min(CHAT_HISTORY_PAGE_SIZE, before - past[i].end)};
    before = past[i].start;
  }
  return null;
}

function capturePosition(thread) {
  if (!thread) return null;
  const viewport = thread.getBoundingClientRect();
  const anchors = [];
  for (const node of thread.children) {
    const rect = node.getBoundingClientRect();
    if (rect.bottom <= viewport.top) continue;
    anchors.push({node, y:rect.top});
    if (rect.top > viewport.bottom) break;
  }
  return {anchors, height:thread.scrollHeight, top:thread.scrollTop};
}

function restorePosition(thread, position) {
  const anchor = position.anchors.find(({node}) => node.parentElement === thread);
  if (anchor) thread.scrollTop += anchor.node.getBoundingClientRect().top - anchor.y;
  else thread.scrollTop = position.top + thread.scrollHeight - position.height;
}

function observeReading(thread, stick, observedTop, readEarlier) {
  observedTop.current = thread.scrollTop;
  let touchY = null;
  function earlier() {
    if (thread.wbcResizeActive) return;
    stick.current = false;
    readEarlier(thread);
  }
  function scroll() {
    const top = thread.scrollTop;
    if (!thread.wbcResizeActive && !thread.wbcDisclosureActive) {
      if (top < observedTop.current && thread.scrollHeight - thread.clientHeight > top) earlier();
      if (top > observedTop.current && thread.scrollHeight - thread.clientHeight - top <= 1) stick.current = true;
    }
    observedTop.current = top;
  }
  function wheel(event) {
    if (!event.ctrlKey && event.deltaY < 0 && Math.abs(event.deltaX || 0) < -event.deltaY) earlier();
  }
  function keydown(event) {
    if (event.target === thread && ["ArrowUp", "PageUp", "Home"].includes(event.key)) earlier();
  }
  function touchstart(event) { touchY = event.touches.length === 1 ? event.touches[0].clientY : null; }
  function touchmove(event) {
    const y = event.touches.length === 1 ? event.touches[0].clientY : null;
    if (y != null && touchY != null && y > touchY + 2) earlier();
    touchY = y;
  }
  const events = {scroll, wheel, keydown, touchstart, touchmove};
  for (const [name, listener] of Object.entries(events)) thread.addEventListener(name, listener, {passive:true});
  return () => {
    for (const [name, listener] of Object.entries(events)) thread.removeEventListener(name, listener);
  };
}

// Each mounted transcript owns its requested history. Its live tail continues
// to come from the normal sync/stream path while the reader scrolls elsewhere.
export function useHistoryWindow(chat, scrollRef, stick, retryAfter) {
  const key = JSON.stringify([chat?.id, chat?.messageGeneration ?? 0]);
  const tail = useWbcMemo(() => messagePage(chat), [key, chat?.messages, chat?.historyBefore, chat?.historyEnd, chat?.historyAnchorId, chat?.messageCount]);
  const [stored, setStored] = useWbcState(null);
  let history = stored;
  if (stored?.key !== key || stored.tail !== tail) {
    history = updateTail(stored, key, tail, stick.current);
    setStored(history);
  }
  const {past} = history;
  const messages = useWbcMemo(() => {
    const rows = tail ? joinedRows(past, tail) : chat?.messages || EMPTY;
    return retryAfter && past.length ? wbcTruncateMessagesAfterUser(rows, retryAfter) : rows;
  }, [past, tail, chat?.messages, retryAfter]);
  const before = past[0]?.start ?? tail?.start;
  const gap = useWbcMemo(() => missingInterval(past, tail), [past, tail]);
  const request = useWbcRef(null);
  const restore = useWbcRef(null);
  const loadRef = useWbcRef(null);
  const beforeRef = useWbcRef(before);
  beforeRef.current = before;
  const observedTop = useWbcRef(0);

  async function load(cursor, limit) {
    if (!cursor || request.current || restore.current?.cursor === cursor) return;
    const controller = new AbortController();
    request.current = controller;
    try {
      const page = await fetchVisiblePage(chat, cursor, limit, controller.signal, stick);
      if (!page) return;
      restore.current = {key, cursor, start:page.start, position:stick.current ? null : capturePosition(scrollRef.current)};
      setStored(current => appendLoadedPages(current, key, [page]));
    } catch {
      // The shared API reports the failure. The next upward gesture retries
      // the same cursor and leaves the visible transcript in place.
    } finally {
      if (request.current === controller) request.current = null;
    }
  }
  async function loadUntil(targetOrdinal) {
    const target = Number(targetOrdinal);
    if (!chat?.id || !Number.isFinite(target)) return false;
    const startCursor = beforeRef.current;
    if (!startCursor || target >= startCursor) return true;
    stick.current = false;
    request.current?.abort();
    restore.current = null;
    const controller = new AbortController();
    request.current = controller;
    try {
      const outcome = await fetchPagesUntil(chat, startCursor, target, controller.signal);
      if (!outcome.completed || controller.signal.aborted) return false;
      if (outcome.pages.length) setStored(current => appendLoadedPages(current, key, outcome.pages));
      return true;
    } catch {
      return false;
    } finally {
      if (request.current === controller) request.current = null;
    }
  }
  loadRef.current = thread => {
    if (gap) load(gap.before, gap.limit);
    else if (thread.scrollTop <= Math.max(240, thread.clientHeight * 0.75)) load(before);
  };
  useWbcEffect(() => {
    if (gap) load(gap.before, gap.limit);
  }, [key, past, gap?.before, gap?.limit]);

  useWbcLayoutEffect(() => {
    const entry = restore.current;
    restore.current = null;
    const thread = scrollRef.current;
    if (!thread || entry?.key !== key || !past.some(page => page.start === entry.start)) return;
    if (stick.current) thread.scrollTop = thread.scrollHeight;
    else if (entry.position) restorePosition(thread, entry.position);
    observedTop.current = thread.scrollTop;
  }, [key, past]);

  useWbcLayoutEffect(() => {
    const thread = scrollRef.current;
    if (!thread || !chat?.id) return;
    return observeReading(thread, stick, observedTop, viewport => loadRef.current(viewport));
  }, [key, scrollRef, stick]);

  useWbcLayoutEffect(() => () => {
    request.current?.abort();
    request.current = null;
    restore.current = null;
  }, [key]);

  function followLatest() {
    stick.current = true;
    const thread = scrollRef.current;
    if (thread) {
      thread.scrollTop = thread.scrollHeight;
      observedTop.current = thread.scrollTop;
    }
  }
  return {messages, followLatest, before:before ?? null, hasEarlier:Boolean(before), loadUntil};
}
