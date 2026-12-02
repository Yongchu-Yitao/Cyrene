import { workbenchServices } from "../../shared/runtime/services.jsx";
import { useWbcState, useWbcRef, wbcT } from "../../workbench-chat.jsx";

export function useHistoryWindow(chat) {
  const key = JSON.stringify([chat?.id, chat?.messageGeneration || 0]);
  const [state, setState] = useWbcState(null);
  const request = useWbcRef(null);
  const current = state?.key === key ? state : null;
  const page = current?.page || chat;
  function latest() {
    request.current = null;
    setState(null);
  }
  async function load(older) {
    const cursor = older ? page?.historyBefore : page?.historyAfter;
    if (cursor == null || request.current?.key === key) return;
    const ticket = {key};
    request.current = ticket;
    setState({...current, key, busy: true});
    try {
      const result = await workbenchServices.chat().Model.getChatPage(
        chat.id, older ? cursor : null, undefined, older ? null : cursor
      );
      if (request.current === ticket) {
        // Return to the live transcript as soon as navigation reaches the end.
        setState(result.historyAfter == null ? null : {key, page: result});
      }
    } catch (error) {
      if (request.current === ticket) setState({...current, key, error: error.message});
    } finally {
      if (request.current === ticket) request.current = null;
    }
  }
  const control = page?.historyBefore == null && !current?.page && !current?.error ? null : <nav>
    {page?.historyBefore != null && <button type="button" disabled={current?.busy} onClick={() => load(true)}>{wbcT("workbenchChat.earlierMessages", "Earlier messages")}</button>}
    {page?.historyAfter != null && <button type="button" disabled={current?.busy} onClick={() => load(false)}>{wbcT("workbenchChat.newerMessages", "Newer messages")}</button>}
    {current?.page && <button type="button" onClick={latest}>{wbcT("workbenchChat.latestMessages", "Latest messages")}</button>}
    {current?.error && <span role="status">{current.error}</span>}
  </nav>;
  return {messages: page?.messages || [], control};
}
