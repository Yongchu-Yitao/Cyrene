import { WBC_ICONS, wbcT } from "../../workbench-chat.jsx"
import { isSideChatDraft, sideChatDisplayTitle } from "./side-chat-api.jsx"

function WbcSideChatsPanel({ sideChats, activeSideChatId, loading, onSelect, onCreateNew, onDelete }) {
  var items = Array.isArray(sideChats) ? sideChats : [];

  if (loading && !items.length) {
    return (
      <div className="wbc-side-chat-panel-state" role="status">
        <span className="wbc-spinner" aria-hidden="true" />
        <span>{wbcT("workbenchChat.sideChat.loading", "Loading side chats…")}</span>
      </div>
    );
  }

  return (
    <div className="wbc-side-chats-panel">
      {onCreateNew && (
        <div className="wbc-side-chat-panel-head">
          <button type="button" className="wbc-side-chat-new-btn" onClick={onCreateNew}>
            <span aria-hidden="true">{WBC_ICONS.plus}</span>
            <span>{wbcT("workbenchChat.sideChat.new", "New side chat")}</span>
          </button>
        </div>
      )}
      {!items.length ? (
        <div className="wbc-side-chat-panel-state">
          <b>{wbcT("workbenchChat.sideChat.empty", "No side chats")}</b>
          <span>{wbcT("workbenchChat.sideChat.emptyHint", "Select text or type /side to start one.")}</span>
        </div>
      ) : (
        <div className="wbc-side-chat-list" role="list" aria-label={wbcT("workbenchChat.sideChat.list", "Side chats")}>
          {items.map(function (item, index) {
            var selected = item.id === activeSideChatId;
            var preview = sideChatDisplayTitle(item);
            var running = item.status === "running";
            var draft = isSideChatDraft(item);
            return (
              <div key={item.id} className={"wbc-side-chat-row" + (selected ? " active" : "")} role="listitem">
                <button
                  type="button"
                  className="wbc-side-chat-row-select"
                  onClick={function () { if (onSelect) onSelect(item.id); }}
                  aria-current={selected ? "true" : undefined}
                  title={preview}
                >
                  <span className="wbc-side-chat-row-number">{String(index + 1).padStart(2, "0")}</span>
                  <span className="wbc-side-chat-row-copy">
                    <b>{preview}</b>
                    <small>{running
                      ? wbcT("workbenchChat.sideChat.thinking", "Thinking…")
                      : (draft ? wbcT("workbenchChat.sideChat.draft", "Draft") : wbcT("workbenchChat.sideChat.ready", "Ready"))}</small>
                  </span>
                </button>
                <button
                  type="button"
                  className="wbc-side-chat-row-close"
                  onClick={function () { if (onDelete) onDelete(item.id); }}
                  title={wbcT("workbenchChat.sideChat.delete", "Delete side chat")}
                  aria-label={wbcT("workbenchChat.sideChat.delete", "Delete side chat")}
                >×</button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export { WbcSideChatsPanel }
