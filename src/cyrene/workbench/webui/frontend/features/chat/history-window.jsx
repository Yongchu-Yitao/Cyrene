import { workbenchServices } from "../../shared/runtime/services.jsx";
import { useWbcState, useWbcRef, useWbcMemo, useWbcLayoutEffect, useWbcEffect, wbcT } from "../../workbench-chat.jsx";

const EMPTY = [];

function mergeHistoryPages(pages, fallback) {
  if (!pages) return fallback || EMPTY;
  const known = new Set();
  return pages
    .flatMap(page => (page.messages || EMPTY).filter(message => message.id !== page.historyAnchorId || !message.id))
    .filter(message => {
      if (!message.id) return true;
      if (known.has(message.id)) return false;
      known.add(message.id);
      return true;
    });
}

function captureAnchor(thread, key) {
  if (!thread) return null;
  const top = thread.getBoundingClientRect().top;
  const anchor = [...thread.querySelectorAll("[data-wbc-thread-item]")].find(
    node => node.getBoundingClientRect().bottom > top);
  return {key, anchor, y:anchor?.getBoundingClientRect().top};
}

function renderHistoryControl(hasEarlier, busy, error, onLoadEarlier) {
  if (!hasEarlier && !error) return null;
  const label = wbcT("workbenchChat.earlierMessages", "Load earlier messages");
  const errorNode = error ? <span className="wbc-history-error" role="status">{error}</span> : null;
  if (!hasEarlier) return <div className="wbc-history-control">{errorNode}</div>;
  return (
    <nav className="wbc-history-control" aria-label={label}>
      <button type="button" className="wbc-history-load-btn" disabled={busy} onClick={onLoadEarlier}>
        {label}
      </button>
      {errorNode}
    </nav>
  );
}

// Keep a neighbouring page on each side of the reader. A fresh live page may
// move while history is open, so keep the cursors with their original rows.
export function useHistoryWindow(chat, scrollRef) {
  const key = JSON.stringify([chat?.id, chat?.messageGeneration || 0]);
  const [state, setState] = useWbcState(null);
  const request = useWbcRef(null);
  const adjustedTop = useWbcRef(null);
  const restore = useWbcRef(null);
  const prefetched = useWbcRef(null);
  const current = state?.key === key ? state : null;
  const pages = current?.pages;
  const first = pages?.[0] || chat;
  const last = pages?.[pages.length - 1] || chat;
  const messages = useWbcMemo(() => mergeHistoryPages(pages, chat?.messages), [pages, chat?.messages]);

  function olderPage(cursor) {
    const cached = prefetched.current;
    if (cached?.key === key && cached.cursor === cursor) return cached.promise;
    const promise = workbenchServices.chat().Model.getChatPage(chat.id, cursor);
    prefetched.current = {key, cursor, promise};
    promise.catch(() => {
      if (prefetched.current?.promise === promise) prefetched.current = null;
    });
    return promise;
  }
  useWbcEffect(() => {
    if (first?.historyBefore != null) olderPage(first.historyBefore);
    else prefetched.current = null;
  }, [key, first?.historyBefore]);

  function latest() {
    request.current = null;
    restore.current = {key, bottom:true};
    setState(null);
  }
  async function load(older) {
    const cursor = older ? first?.historyBefore : last?.historyAfter;
    if (cursor == null || request.current?.key === key) return;
    const ticket = {key};
    request.current = ticket;
    setState({...current, key, busy:true, error:null});
    try {
      const page = await (older ? olderPage(cursor) :
        workbenchServices.chat().Model.getChatPage(chat.id, null, undefined, cursor));
      if (request.current !== ticket) return;
      if ((page.messageGeneration || 0) !== (chat.messageGeneration || 0)) {
        latest();
        return;
      }
      restore.current = captureAnchor(scrollRef?.current, key);
      const previous = pages || [chat];
      const next = older ? [page, ...previous.slice(0, 2)] : [...previous.slice(-2), page];
      setState({key, pages:next});
    } catch (error) {
      if (request.current === ticket) setState({...current, key, busy:false, error:error.message});
    } finally {
      if (request.current === ticket) request.current = null;
    }
  }
  useWbcLayoutEffect(() => {
    const entry = restore.current;
    const thread = scrollRef?.current;
    restore.current = null;
    if (!thread || entry?.key !== key) return;
    if (entry.bottom) thread.scrollTop = thread.scrollHeight;
    else if (entry.anchor?.isConnected) thread.scrollTop += entry.anchor.getBoundingClientRect().top - entry.y;
    adjustedTop.current = thread.scrollTop;
  }, [pages, key]);
  const handlers = useWbcRef(null);
  handlers.current = (thread, direction) => {
    const threshold = Math.max(320, (thread.clientHeight || 0) * 1.5);
    if (direction < 0 && thread.scrollTop <= threshold) load(true);
    if (direction > 0 && pages && thread.scrollHeight - thread.clientHeight - thread.scrollTop <= threshold) {
      if (last.historyAfter != null) load(false);
      else if (thread.scrollHeight - thread.clientHeight - thread.scrollTop <= 1) latest();
    }
  };
  const canBrowse = chat?.historyBefore != null || !!pages;
  useWbcLayoutEffect(() => {
    const thread = scrollRef?.current;
    if (!thread || !canBrowse) return;
    let top = thread.scrollTop;
    function scroll() {
      // A page prepend and the next wheel step can share one scroll event.
      // Measure the reader's motion from the restored anchor in that case.
      const previous = adjustedTop.current ?? top;
      adjustedTop.current = null;
      top = thread.scrollTop;
      if (top !== previous) handlers.current(thread, top - previous);
    }
    function wheel(event) { handlers.current(thread, event.deltaY); }
    thread.addEventListener("scroll", scroll, {passive:true});
    thread.addEventListener("wheel", wheel, {passive:true});
    return () => {
      request.current = null;
      thread.removeEventListener("scroll", scroll);
      thread.removeEventListener("wheel", wheel);
    };
  }, [key, scrollRef, canBrowse]);
  const control = renderHistoryControl(first?.historyBefore != null, Boolean(current?.busy), current?.error, () => load(true));
  return {messages, control, browsing:!!pages, latest};
}
