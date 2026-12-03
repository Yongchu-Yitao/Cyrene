import { workbenchServices } from "../../shared/runtime/services.jsx";
import { useWbcState, useWbcRef, useWbcMemo, useWbcLayoutEffect, wbcT } from "../../workbench-chat.jsx";

const EMPTY = [];

// Keep a neighbouring page on each side of the reader. A fresh live page may
// move while history is open, so keep the cursors with their original rows.
export function useHistoryWindow(chat, scrollRef) {
  const key = JSON.stringify([chat?.id, chat?.messageGeneration || 0]);
  const [state, setState] = useWbcState(null);
  const request = useWbcRef(null);
  const adjustedTop = useWbcRef(null);
  const restore = useWbcRef(null);
  const current = state?.key === key ? state : null;
  const pages = current?.pages;
  const first = pages?.[0] || chat;
  const last = pages?.[pages.length - 1] || chat;
  const messages = useWbcMemo(() => {
    if (!pages) return chat?.messages || EMPTY;
    const known = new Set();
    return pages.flatMap(page => (page.messages || EMPTY).filter(message => message.id !== page.historyAnchorId || !message.id)).filter(message => {
      if (!message.id) return true;
      if (known.has(message.id)) return false;
      known.add(message.id);
      return true;
    });
  }, [pages, chat?.messages]);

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
    setState({...current, key, busy:true});
    try {
      const page = await workbenchServices.chat().Model.getChatPage(chat.id,
        older ? cursor : null, undefined, older ? null : cursor);
      if (request.current !== ticket) return;
      if ((page.messageGeneration || 0) !== (chat.messageGeneration || 0)) {
        latest();
        return;
      }
      const thread = scrollRef?.current;
      if (thread) {
        const top = thread.getBoundingClientRect().top;
        const anchor = [...thread.querySelectorAll("[data-wbc-thread-item]")].find(
          node => node.getBoundingClientRect().bottom > top);
        restore.current = {key, anchor, y:anchor?.getBoundingClientRect().top};
      }
      const previous = pages || [chat];
      const next = older ? [page, ...previous.slice(0, 2)] : [...previous.slice(-2), page];
      setState({key, pages:next});
    } catch (error) {
      if (request.current === ticket) setState({...current, key, error:error.message});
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
    if (direction < 0 && thread.scrollTop <= 120) load(true);
    if (direction > 0 && pages && thread.scrollHeight - thread.clientHeight - thread.scrollTop <= 120) {
      if (last.historyAfter != null) load(false);
      else latest();
    }
  };
  const canBrowse = chat?.historyBefore != null || !!pages;
  useWbcLayoutEffect(() => {
    const thread = scrollRef?.current;
    if (!thread || !canBrowse) return;
    let top = thread.scrollTop;
    function scroll() {
      const previous = top;
      top = thread.scrollTop;
      const adjusted = adjustedTop.current;
      adjustedTop.current = null;
      if (top !== adjusted) handlers.current(thread, top - previous);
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
  const control = first?.historyBefore == null && !pages && !current?.error ? null : <nav>
    {first?.historyBefore != null && <button type="button" disabled={current?.busy} onClick={() => load(true)}>{wbcT("workbenchChat.earlierMessages", "Earlier messages")}</button>}
    {pages && last.historyAfter != null && <button type="button" disabled={current?.busy} onClick={() => load(false)}>{wbcT("workbenchChat.newerMessages", "Newer messages")}</button>}
    {pages && <button type="button" onClick={latest}>{wbcT("workbenchChat.latestMessages", "Latest messages")}</button>}
    {current?.error && <span role="status">{current.error}</span>}
  </nav>;
  return {messages, control, browsing:!!pages, latest};
}
