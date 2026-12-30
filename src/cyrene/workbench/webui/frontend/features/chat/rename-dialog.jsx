import { workbenchServices } from "../../shared/runtime/services.jsx"
import { WbModalHeader } from "../../shared/feedback/modal-parts.jsx"
import { WBC_AGENT_CHAT_FLOW_EVENT, WBC_ICONS, WorkbenchChatModel, useWbcEffect, useWbcLayoutEffect, useWbcMemo, useWbcRef, useWbcState, wbcBuildRailCardDragPreview, wbcErrorText, wbcFileViewKind, wbcFormatTime, wbcHasChatDrag, wbcHasChatRailDrag, wbcHideNativeDragImage, wbcNotifyAgentChatFlow, wbcSetChatDrag, wbcSetChatGroupDrag, wbcSetResourceDrag, wbcT } from "../../workbench-chat.jsx"
import { wbcPermissionOptionLabel, wbcPermissionQuestionText, wbcQuestionOptionValue } from "./conversation.jsx"
import { wbcStartFileDrag } from "./file-resources.jsx"

import { moveChatOrderBlock } from "./behavior.mjs"

function renameEntityConfig(entity) {
  if (entity === "group") {
    return {
      kind: "group",
      title: wbcT("workbenchChat.groupRename", "Rename group"),
      label: wbcT("workbenchChat.groupTitleLabel", "Group title"),
      placeholder: wbcT("workbenchChat.groupRenamePlaceholder", "Enter a group title"),
      success: wbcT("workbenchChat.groupRenameSuccess", "Chat group renamed"),
      icon: <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4.6l2 2H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" /></svg>,
    };
  }
  if (entity === "terminal") {
    return {
      kind: "terminal",
      title: wbcT("terminal.rename", "Rename terminal"),
      label: wbcT("terminal.titleLabel", "Terminal title"),
      placeholder: wbcT("workbenchChat.renamePlaceholder", "Enter a chat title"),
      success: wbcT("terminal.renameSuccess", "Terminal renamed"),
      icon: <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="4.5" width="18" height="15" rx="2.5" /><path d="m7.5 10 3 2.5-3 2.5M12.5 15h4" /></svg>,
    };
  }
  return {
    kind: "chat",
    title: wbcT("workbenchChat.rename", "Rename chat"),
    label: wbcT("workbenchChat.titleLabel", "Chat title"),
    placeholder: wbcT("workbenchChat.renamePlaceholder", "Enter a chat title"),
    success: wbcT("workbenchChat.renameSuccess", "Chat renamed"),
    icon: <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"><path d="M21 12a8.5 8.5 0 0 1-12.6 7.4L3 21l1.6-5.2A8.5 8.5 0 1 1 21 12Z" /><path d="M8.5 11.5h7M8.5 14.5h4.5" /></svg>,
  };
}

// Workbench chat rail and project navigation.
function WbcRenameDialog({ chat, onClose, onRename, entity }) {
  var [draft, setDraft] = useWbcState(chat ? chat.title || "" : "");
  var [saving, setSaving] = useWbcState(false);
  var [error, setError] = useWbcState("");
  var inputRef = useWbcRef(null);
  var originalTitle = String((chat && chat.title) || "");
  var nextTitle = String(draft || "").trim();
  var canSave = !!nextTitle && nextTitle !== originalTitle && !saving;
  var cfg = renameEntityConfig(entity);
  var notice = error || (!nextTitle ? wbcT("workbenchChat.renameRequired", "The title cannot be empty") : "");

  useWbcEffect(function () {
    setDraft(originalTitle);
    setError("");
    setSaving(false);
    requestAnimationFrame(function () {
      if (inputRef.current) {
        inputRef.current.focus();
        inputRef.current.select();
      }
    });
  }, [chat && chat.id]);

  function close() {
    if (!saving && onClose) onClose();
  }

  function submit(e) {
    if (e) e.preventDefault();
    if (!canSave || !chat || !onRename) return;
    setSaving(true);
    setError("");
    onRename(chat.id, nextTitle).then(function () {
      workbenchServices.feedback().showToast(cfg.success, "success");
      if (onClose) onClose();
    }).catch(function (err) {
      setError(wbcErrorText(err));
      setSaving(false);
    });
  }

  useWbcEffect(function () {
    if (!chat) return undefined;
    var overlays = typeof window !== "undefined" && window.CyreneUI && window.CyreneUI.browserOverlays;
    if (!overlays || typeof overlays.adjust !== "function") return undefined;
    overlays.adjust(1);
    return function () { overlays.adjust(-1); };
  }, [Boolean(chat)]);

  if (!chat) return null;
  return window.ReactDOM.createPortal(
    <div
      className="wbc-rename-scrim"
      onMouseDown={function (e) { if (e.target === e.currentTarget) close(); }}
      onKeyDown={function (e) { if (e.key === "Escape") close(); }}
    >
      <form
        className="wbc-rename-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="wbc-rename-title"
        onSubmit={submit}
      >
        <WbModalHeader
          titleId="wbc-rename-title"
          title={cfg.title}
          tone={cfg.kind === "group" ? "violet" : cfg.kind === "terminal" ? "green" : "blue"}
          icon={cfg.icon}
          closeLabel={wbcT("common.close", "Close")}
          closeDisabled={saving}
          onClose={close}
        />
        <div className="wb-modal-surface wbc-rename-body">
          <div className="wbc-rename-label-row">
            <label htmlFor="wbc-rename-input">{cfg.label}</label>
            <span className="wbc-rename-counter">{String(draft || "").length} / 60</span>
          </div>
          <input
            id="wbc-rename-input"
            ref={inputRef}
            value={draft}
            maxLength={60}
            disabled={saving}
            onChange={function (e) {
              setDraft(e.target.value);
              if (error) setError("");
            }}
            placeholder={cfg.placeholder}
          />
          {notice ? (
            <div className="wbc-rename-meta">
              <span className={error ? "is-error" : ""} role={error ? "alert" : undefined}>{notice}</span>
            </div>
          ) : null}
        </div>
        <div className="wb-modal-foot">
          <button type="button" className="wb-btn ghost" disabled={saving} onClick={close}>
            {wbcT("common.cancel", "Cancel")}
          </button>
          <button type="submit" className="wb-btn primary" data-cyrene-risk="R2" disabled={!canSave}>
            {saving ? wbcT("common.saving", "Saving...") : wbcT("common.save", "Save")}
          </button>
        </div>
      </form>
    </div>,
    document.querySelector(".workbench-shell") || document.body
  );
}


export { WbcRenameDialog }
