import { WBC_ICONS, useWbcEffect, useWbcLayoutEffect, useWbcMemo, useWbcRef, useWbcState, wbcFormatTime, wbcT } from "../../workbench-chat.jsx"
import { clampMenuPosition, detectContextMenuResourceTarget } from "../../shared/file-context-menu/model.mjs"
import { WbcMessageAttachment } from "./message-attachments.jsx"
import { WbcPluginMenuItems } from "./plugin-chat-extensions.jsx"
import { useChatSkillReminder } from "../memory/skill-learning/chat-skill-hook.jsx"

var SKILL_SPARKLE_ICON = (
  <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round">
    <path d="M12 3.6 14 9.4 20 11l-6 1.6L12 18l-2-5.4L4 11l6-1.6Z" />
  </svg>
);

var WbcMessageActionsContext = React.createContext({ enabled: false });

var NON_SELECTABLE_FLAGS = [
  "activityGroup", "pluginView", "runtimeContinuation", "runtimeHeartbeat",
  "modelStatusCard", "notificationCard", "runtimeNotification", "boostGroup",
];

var TRUNCATE_ICON = (
  <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.85" strokeLinecap="round" strokeLinejoin="round">
    <path d="M3 6h18" />
    <path d="M7 12h10" />
    <path d="M10 18h4" />
  </svg>
);

function useWbcMessageActions() {
  return React.useContext(WbcMessageActionsContext) || { enabled: false };
}

function isSelectableAssistantMessage(msg) {
  if (msg.activityCard || msg.runtimeActivity || msg.status === "running") return false;
  var hasText = Boolean(String(msg.content || "").trim());
  var hasAtts = Array.isArray(msg.attachments) && msg.attachments.length > 0;
  return hasText || hasAtts || Boolean(msg.assistantCard);
}

function isSelectableDisplayMessage(msg) {
  if (!msg || typeof msg !== "object" || !msg.id) return false;
  if (NON_SELECTABLE_FLAGS.some(function (flag) { return Boolean(msg[flag]); })) return false;
  if (msg.role === "user") return !msg.optimistic;
  return msg.role === "assistant" ? isSelectableAssistantMessage(msg) : false;
}

function computeVisibleMessageOrder(displayMessages) {
  var ids = [];
  var byId = {};
  (Array.isArray(displayMessages) ? displayMessages : []).forEach(function (msg) {
    if (!isSelectableDisplayMessage(msg)) return;
    var id = String(msg.id);
    ids.push(id);
    byId[id] = msg;
  });
  return { ids: ids, byId: byId };
}

function messagePreviewText(msg) {
  var text = String(msg && msg.content || "").replace(/\s+/g, " ").trim();
  if (text) return text.length > 96 ? text.slice(0, 93) + "…" : text;
  var atts = Array.isArray(msg && msg.attachments) ? msg.attachments : [];
  return atts.length ? String(atts[0].name || atts[0].path || "Attachment") : "";
}

function useMessageActionListeners(openMenuId, pendingDelete, selecting, closeAll) {
  useWbcEffect(function () {
    if (!openMenuId && !pendingDelete && !selecting) return undefined;
    function onDocClick() { if (openMenuId) closeAll("menu"); }
    function onKeyDown(event) {
      if (event.key !== "Escape") return;
      if (pendingDelete) closeAll("modal");
      else if (openMenuId) closeAll("menu");
      else if (selecting) closeAll("select");
    }
    document.addEventListener("click", onDocClick);
    window.addEventListener("keydown", onKeyDown);
    return function () {
      document.removeEventListener("click", onDocClick);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [openMenuId, pendingDelete, selecting, closeAll]);
}

function buildDeleteConfirmPayload(mode, targetMsg, selectedIds, order) {
  if (mode === "batch") {
    var batchIds = order.ids.filter(function (id) { return selectedIds.has(id); });
    if (!batchIds.length) return null;
    return { mode: "batch", ids: batchIds, count: batchIds.length, preview: messagePreviewText(order.byId[batchIds[0]]) };
  }
  var id = String(targetMsg && targetMsg.id || "");
  var idx = order.ids.indexOf(id);
  if (idx < 0) return null;
  var count = mode === "from_here" ? (order.ids.length - idx) : 1;
  return { mode: mode === "from_here" ? "from_here" : "single", ids: [id], count: count, preview: messagePreviewText(targetMsg) };
}

function buildMessageActionsContext(opts) {
  var order = opts.order;
  return {
    chatId: opts.chatId, projectId: opts.projectId,
    enabled: Boolean(opts.canDelete || opts.forkEnabled || opts.quoteEnabled),
    running: Boolean(opts.running),
    canDelete: opts.canDelete,
    canFork: opts.forkEnabled,
    canQuote: opts.quoteEnabled,
    selecting: opts.selecting,
    selectedSet: opts.selectedSet,
    openMenu: opts.openMenu,
    openMenuId: opts.openMenuId,
    setOpenMenuId: opts.setOpenMenuId,
    openContextMenu: opts.openContextMenu,
    toggleSelect: opts.toggleSelect,
    enterSelectMode: opts.enterSelectMode,
    requestDelete: opts.requestDelete,
    selectAll: opts.selectAll,
    clearSelection: opts.clearSelection,
    exitSelectMode: opts.exitSelectMode,
    onForkFromMessage: opts.onForkFromMessage,
    onQuoteMessage: function (msg) {
      if (opts.onAskSelection && msg && msg.content) opts.onAskSelection(String(msg.content));
    },
    canSaveSkill: Boolean(opts.canSaveSkill),
    onRequestSaveSkill: opts.onRequestSaveSkill,
    isSkillReminderEligible: opts.isSkillReminderEligible,
    getSkillReminderReason: opts.getSkillReminderReason,
    onDismissSkillReminder: opts.onDismissSkillReminder,
    afterCount: function (id) {
      var idx = order.ids.indexOf(String(id || ""));
      return idx < 0 ? 0 : Math.max(0, order.ids.length - 1 - idx);
    },
    isLatest: function (id) {
      return order.ids.length > 0 && order.ids[order.ids.length - 1] === String(id || "");
    },
    isLastForFlip: function (id) {
      return order.ids.length > 1 && order.ids[order.ids.length - 1] === String(id || "");
    },
    totalSelectable: order.ids.length,
  };
}

function useWbcMessageActionsController({
  chatId, projectId, displayMessages, running, canFork, onDeleteMessages, onForkFromMessage, onAskSelection,
}) {
  var [selecting, setSelecting] = useWbcState(false);
  var [selectedList, setSelectedList] = useWbcState([]);
  var [openMenu, setOpenMenu] = useWbcState(null);
  var [pendingDelete, setPendingDelete] = useWbcState(null);

  var openMenuId = openMenu ? openMenu.id : "";
  var order = useWbcMemo(function () { return computeVisibleMessageOrder(displayMessages); }, [displayMessages]);
  var selectedSet = useWbcMemo(function () { return new Set(selectedList); }, [selectedList]);
  var skillReminder = useChatSkillReminder({ chatId, projectId, displayMessages, running, setOpenMenu });

  useWbcEffect(function () {
    setSelecting(false); setSelectedList([]); setOpenMenu(null); setPendingDelete(null);
  }, [chatId, running]);

  function setOpenMenuId(id) {
    var next = String(id || "");
    setOpenMenu(next ? { id: next, mode: "popover", x: 0, y: 0 } : null);
  }
  function openContextMenu(id, x, y) {
    var next = String(id || "");
    setOpenMenu(next ? { id: next, mode: "context", x: Number(x) || 8, y: Number(y) || 8 } : null);
  }
  function closeAll(kind) {
    if (kind === "menu") setOpenMenu(null);
    else if (kind === "modal") setPendingDelete(null);
    else if (kind === "select") { setSelecting(false); setSelectedList([]); }
  }
  useMessageActionListeners(openMenuId, pendingDelete, selecting, closeAll);

  var canDelete = !running && typeof onDeleteMessages === "function";
  var forkEnabled = !running && Boolean(canFork) && typeof onForkFromMessage === "function";
  var quoteEnabled = typeof onAskSelection === "function";

  function toggleSelect(id) {
    var key = String(id || "");
    if (!key) return;
    setSelectedList(function (prev) {
      return prev.includes(key) ? prev.filter(function (x) { return x !== key; }) : prev.concat([key]);
    });
  }
  function enterSelectMode(id) { setOpenMenu(null); setSelecting(true); setSelectedList(id ? [String(id)] : []); }
  function requestDelete(mode, msg) {
    setOpenMenu(null);
    var payload = buildDeleteConfirmPayload(mode, msg, selectedSet, order);
    if (payload) setPendingDelete(payload);
  }
  function confirmDelete() {
    if (!pendingDelete || !onDeleteMessages) return;
    var req = pendingDelete;
    setPendingDelete(null);
    Promise.resolve(onDeleteMessages(req.ids, req.mode)).then(function () {
      if (req.mode === "batch") { setSelecting(false); setSelectedList([]); }
    });
  }

  var ctxValue = useWbcMemo(function () {
    return buildMessageActionsContext({
      chatId, projectId, canDelete, forkEnabled, quoteEnabled,
      canSaveSkill: skillReminder.canSaveSkill, running, selecting, selectedSet, openMenu, openMenuId, setOpenMenuId, openContextMenu,
      toggleSelect, enterSelectMode, requestDelete, order, onForkFromMessage, onAskSelection,
      onRequestSaveSkill: skillReminder.onRequestSaveSkill,
      isSkillReminderEligible: skillReminder.isSkillReminderEligible,
      getSkillReminderReason: skillReminder.getSkillReminderReason,
      onDismissSkillReminder: skillReminder.onDismissSkillReminder,
      selectAll: function () { setSelectedList(order.ids.slice()); },
      clearSelection: function () { setSelectedList([]); },
      exitSelectMode: function () { setSelecting(false); setSelectedList([]); },
    });
  }, [chatId, projectId, canDelete, forkEnabled, quoteEnabled, skillReminder, running, selecting, selectedSet, openMenu, openMenuId, order, onDeleteMessages, onForkFromMessage, onAskSelection]);

  return {
    value: ctxValue,
    batchBar: selecting ? <WbcMessageBatchBar actions={ctxValue} /> : null,
    deleteModal: pendingDelete ? <WbcMessageDeleteModal pending={pendingDelete} onCancel={function () { setPendingDelete(null); }} onConfirm={confirmDelete} /> : null,
    saveSkillModal: skillReminder.saveSkillModal,
  };
}

function WbcMessageActionsProvider(props) {
  var controller = useWbcMessageActionsController(props);
  return (
    <WbcMessageActionsContext.Provider value={controller.value}>
      {props.children}
      {controller.batchBar}
      {controller.deleteModal}
      {controller.saveSkillModal}
    </WbcMessageActionsContext.Provider>
  );
}

function WbcMessageCheckSlot({ msgId, actions, hidden }) {
  if (hidden || !actions || !actions.enabled) return null;
  var checked = actions.selectedSet && actions.selectedSet.has(String(msgId || ""));
  return (
    <span className="wbc-msg-check-slot" aria-hidden={!actions.selecting}>
      <span className={"wbc-msg-checkbox" + (checked ? " is-checked" : "")}>
        {checked ? WBC_ICONS.check : null}
      </span>
    </span>
  );
}

function WbcMenuRow({ icon, label, count, danger, onClick }) {
  return (
    <button type="button" className={"wbc-msg-menu-item" + (danger ? " is-danger" : "")} role="menuitem" onClick={onClick}>
      <span className="wbc-msg-menu-item-lead">{icon}<span>{label}</span></span>
      {count ? <span className="wbc-msg-menu-count">{count}</span> : null}
    </button>
  );
}

function WbcMessageMenuDeleteSection({ msg, actions }) {
  if (!actions.canDelete) return null;
  var after = actions.afterCount(msg.id);
  return (
    <>
      <div className="wbc-msg-menu-sep" role="separator" />
      <WbcMenuRow icon={WBC_ICONS.trash} label={wbcT("workbenchChat.msg.deleteSingle", "Delete message")} danger={true} onClick={function () { actions.requestDelete("single", msg); }} />
      {after > 0 ? (
        <WbcMenuRow
          icon={TRUNCATE_ICON}
          label={wbcT("workbenchChat.msg.deleteFromHere", "Delete from here")}
          count={wbcT("workbenchChat.msg.countItems", "{count} items", { count: after + 1 })}
          danger={true}
          onClick={function () { actions.requestDelete("from_here", msg); }}
        />
      ) : null}
    </>
  );
}

function WbcMessageMenuSecondaryItems({ msg, actions }) {
  return (
    <>
      {actions.canFork ? <WbcMenuRow icon={WBC_ICONS.fork} label={wbcT("workbenchChat.msg.forkFromHere", "Fork from here")} onClick={function () { actions.setOpenMenuId(""); actions.onForkFromMessage(msg.id); }} /> : null}
      {actions.canQuote && msg.content ? <WbcMenuRow icon={WBC_ICONS.chat} label={wbcT("workbenchChat.msg.quoteToSideChat", "Quote to side chat")} onClick={function () { actions.setOpenMenuId(""); actions.onQuoteMessage(msg); }} /> : null}
      {actions.canSaveSkill && msg && msg.role === "assistant" && typeof actions.onRequestSaveSkill === "function" ? (
        <WbcMenuRow
          icon={SKILL_SPARKLE_ICON}
          label={wbcT("memory.skillLearning.saveAsSkill", "Save as skill")}
          onClick={function () { actions.onRequestSaveSkill(msg); }}
        />
      ) : null}
      {actions.canDelete ? <WbcMenuRow icon={WBC_ICONS.checklist} label={wbcT("workbenchChat.msg.multiSelect", "Select messages")} onClick={function () { actions.enterSelectMode(msg.id); }} /> : null}
    </>
  );
}

var MSG_PORTAL_THEME_VARS = [
  "--wb-surface", "--wb-card-bg", "--wb-card-bg-strong", "--wb-line", "--wb-line-2",
  "--wb-text", "--wb-muted", "--wb-faint", "--wb-control-hover-bg", "--wb-row-hover-bg",
  "--wb-flyout-bg", "--wb-flyout-border", "--wb-flyout-radius", "--wb-flyout-shadow",
  "--wb-red", "--wb-accent", "--wb-ui-font-scale", "--wb-font", "--sans", "--mono",
];

function readMsgPortalTheme() {
  var theme = {};
  if (typeof document === "undefined" || typeof getComputedStyle !== "function") return theme;
  var source = document.querySelector(".workbench-shell") || document.documentElement;
  if (!source) return theme;
  var computed = getComputedStyle(source);
  MSG_PORTAL_THEME_VARS.forEach(function (name) { theme[name] = computed.getPropertyValue(name); });
  theme.fontFamily = computed.fontFamily;
  return theme;
}

function useContextMenuDismiss(onClose) {
  useWbcEffect(function () {
    if (typeof window === "undefined") return undefined;
    function onScroll(event) {
      var target = event && event.target;
      if (target && target.nodeType === 1 && target.closest && target.closest(".wbc-msg-context-layer")) return;
      onClose();
    }
    window.addEventListener("resize", onClose);
    window.addEventListener("scroll", onScroll, true);
    return function () {
      window.removeEventListener("resize", onClose);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [onClose]);
}

function WbcMessageContextMenuPortal({ x, y, onClose, children }) {
  var menuRef = useWbcRef(null);
  var [pos, setPos] = useWbcState(function () {
    var vw = typeof window !== "undefined" ? window.innerWidth : 1024;
    var vh = typeof window !== "undefined" ? window.innerHeight : 768;
    return clampMenuPosition(x, y, 212, 220, vw, vh);
  });
  useWbcLayoutEffect(function () {
    var node = menuRef.current;
    var vw = typeof window !== "undefined" ? window.innerWidth : 1024;
    var vh = typeof window !== "undefined" ? window.innerHeight : 768;
    setPos(clampMenuPosition(x, y, node ? node.offsetWidth : 212, node ? node.offsetHeight : 220, vw, vh));
  }, [x, y]);
  useContextMenuDismiss(onClose);
  useWbcEffect(function () {
    var overlays = typeof window !== "undefined" && window.CyreneUI && window.CyreneUI.browserOverlays;
    if (!overlays || typeof overlays.adjust !== "function") return undefined;
    overlays.adjust(1);
    return function () { overlays.adjust(-1); };
  }, []);
  var portalTheme = useWbcMemo(readMsgPortalTheme, []);
  var layer = (
    <div className="wbc-msg-context-layer" style={portalTheme} data-cyrene-context-menu="true">
      <div
        className="wbc-msg-context-scrim"
        onPointerDown={onClose}
        onContextMenu={function (e) { e.preventDefault(); onClose(); }}
      />
      <div
        ref={menuRef}
        className="wbc-msg-popover is-context"
        role="menu"
        style={Object.assign({}, portalTheme, { left: pos.left + "px", top: pos.top + "px" })}
        onClick={function (e) { e.stopPropagation(); }}
        onContextMenu={function (e) { e.preventDefault(); }}
      >
        {children}
      </div>
    </div>
  );
  if (typeof ReactDOM !== "undefined" && typeof ReactDOM.createPortal === "function" && typeof document !== "undefined" && document.body) {
    return ReactDOM.createPortal(layer, document.body);
  }
  return layer;
}

function WbcMessageMenuItems({ msg, isUser, onCopy, onStartEdit, canEdit, actions }) {
  var copyLabel = isUser ? wbcT("workbenchChat.msg.copyContent", "Copy text") : wbcT("workbenchChat.msg.copyMarkdown", "Copy Markdown");
  var showEdit = isUser && canEdit && Boolean(onStartEdit);
  return (
    <>
      <WbcMenuRow icon={WBC_ICONS.copy} label={copyLabel} onClick={function () { actions.setOpenMenuId(""); onCopy(); }} />
      {showEdit ? <WbcMenuRow icon={WBC_ICONS.edit} label={wbcT("workbenchChat.msg.edit", "Edit message")} onClick={function (e) { actions.setOpenMenuId(""); onStartEdit(e); }} /> : null}
      <WbcMessageMenuSecondaryItems msg={msg} actions={actions} />
      <WbcPluginMenuItems location="message_actions" context={{ messageId: msg.id, role: msg.role, content: msg.content }} onClose={function () { actions.setOpenMenuId(""); }} />
      <WbcMessageMenuDeleteSection msg={msg} actions={actions} />
    </>
  );
}

function WbcMessageMoreMenu({ msg, role, onCopy, onStartEdit, canEdit, actions }) {
  if (!actions || !msg || actions.openMenuId !== String(msg.id || "")) return null;
  var isUser = role === "user";
  var items = <WbcMessageMenuItems msg={msg} isUser={isUser} onCopy={onCopy} onStartEdit={onStartEdit} canEdit={canEdit} actions={actions} />;
  if (actions.openMenu && actions.openMenu.mode === "context") {
    return (
      <WbcMessageContextMenuPortal x={actions.openMenu.x} y={actions.openMenu.y} onClose={function () { actions.setOpenMenuId(""); }}>
        {items}
      </WbcMessageContextMenuPortal>
    );
  }
  var cls = "wbc-msg-popover" + (isUser ? " align-right" : " align-left") + (actions.isLastForFlip(msg.id) ? " open-up" : " open-down");
  return (
    <div className={cls} role="menu" onClick={function (e) { e.stopPropagation(); }}>
      {items}
    </div>
  );
}

function WbcEditModeSwitch({ isFork, canFork, setEditMode }) {
  if (!canFork) return <span />;
  return (
    <div className="wbc-edit-seg" role="radiogroup">
      <button type="button" className={"wbc-edit-seg-btn" + (!isFork ? " is-active" : "")} onClick={function () { setEditMode("inplace"); }}>
        <span>{wbcT("workbenchChat.msg.editModeInPlace", "This chat")}</span>
      </button>
      <button type="button" className={"wbc-edit-seg-btn" + (isFork ? " is-active" : "")} onClick={function () { setEditMode("fork"); }}>
        {WBC_ICONS.fork}
        <span>{wbcT("workbenchChat.msg.editModeFork", "New branch")}</span>
      </button>
    </div>
  );
}

function WbcEditBarActions({ isFork, canSave, onCancel, onSave }) {
  var submitLabel = isFork
    ? wbcT("workbenchChat.msg.editBranchSend", "Branch & send")
    : wbcT("workbenchChat.msg.editResend", "Resend");
  return (
    <div className="wbc-edit-bar-actions">
      <button type="button" className="wbc-edit-cancel" onClick={onCancel}>
        <span>{wbcT("common.cancel", "Cancel")}</span>
      </button>
      <button type="button" className="wbc-edit-submit" onClick={onSave} disabled={!canSave}>
        {isFork ? WBC_ICONS.fork : WBC_ICONS.send}
        <span>{submitLabel}</span>
      </button>
    </div>
  );
}

function WbcUserMessageInlineEditor({
  draft, setDraft, editMode, setEditMode, onCancel, onSave, onKeyDown, taRef, hasAttachments, attachments, onOpenFile, canFork, afterCount,
}) {
  var isFork = editMode === "fork" && canFork;
  var showTruncateHint = !isFork && afterCount > 0;
  function handleChange(e) {
    setDraft(e.target.value);
    if (!taRef || !taRef.current) return;
    taRef.current.style.height = "auto";
    taRef.current.style.height = Math.min(taRef.current.scrollHeight, 240) + "px";
  }
  return (
    <div className="wbc-edit-card" onClick={function (e) { e.stopPropagation(); }}>
      {hasAttachments ? (
        <div className="wbc-edit-card-attachments">
          {attachments.map(function (file, i) {
            return <WbcMessageAttachment key={file.id || file.url || i} file={file} onOpenFile={onOpenFile} />;
          })}
        </div>
      ) : null}
      <textarea ref={taRef} className="wbc-edit-textarea" rows={1} value={draft} onChange={handleChange} onKeyDown={onKeyDown} placeholder={wbcT("workbenchChat.editPlaceholder", "Edit your message...")} />
      {showTruncateHint ? (
        <div className="wbc-edit-hint is-warn">
          {WBC_ICONS.infoCircle}
          <span>{wbcT("workbenchChat.msg.editTruncateHint", "Will remove {count} following messages and resend from here", { count: afterCount })}</span>
        </div>
      ) : null}
      <div className="wbc-edit-bar">
        <WbcEditModeSwitch isFork={isFork} canFork={canFork} setEditMode={setEditMode} />
        <WbcEditBarActions isFork={isFork} canSave={Boolean(String(draft || "").trim())} onCancel={onCancel} onSave={onSave} />
      </div>
    </div>
  );
}

function WbcUserPrimaryButtons({ msg, copied, onCopy, canEdit, onStartEdit, onRetryMessage }) {
  var copyTitle = copied ? wbcT("workbenchChat.msg.copied", "Copied") : wbcT("workbenchChat.copy", "Copy");
  return (
    <>
      {msg && msg.content ? (
        <button type="button" className={"wbc-msg-action" + (copied ? " is-ok" : "")} onClick={onCopy} title={copyTitle}>
          {copied ? WBC_ICONS.check : WBC_ICONS.copy}
        </button>
      ) : null}
      {canEdit && onStartEdit ? (
        <button type="button" className="wbc-msg-action wbc-edit-btn" onClick={onStartEdit} title={wbcT("workbenchChat.msg.edit", "Edit message")}>
          {WBC_ICONS.edit}
        </button>
      ) : null}
      {onRetryMessage ? (
        <button type="button" data-tour="chat_retry" className="wbc-msg-action" onClick={function () { onRetryMessage(msg.id); }} title={wbcT("workbenchChat.retryUserMessage", "Retry message")}>
          {WBC_ICONS.retry}
        </button>
      ) : null}
    </>
  );
}

function WbcMessageExtraControls({ msg, role, onCopy, onStartEdit, canEdit, actions }) {
  if (!actions || !actions.enabled || !msg || !msg.id) return null;
  var msgId = String(msg.id);
  var popoverOpen = actions.openMenuId === msgId && (!actions.openMenu || actions.openMenu.mode !== "context");
  return (
    <>
      {actions.canDelete ? (
        <button type="button" className="wbc-msg-action is-danger" onClick={function () { actions.requestDelete("single", msg); }} title={wbcT("workbenchChat.msg.deleteSingle", "Delete message")}>
          {WBC_ICONS.trash}
        </button>
      ) : null}
      <button type="button" className={"wbc-msg-action" + (popoverOpen ? " is-active" : "")} onClick={function (e) { e.stopPropagation(); actions.setOpenMenuId(popoverOpen ? "" : msgId); }} title={wbcT("workbenchChat.msg.moreActions", "More actions")}>
        {WBC_ICONS.dots}
      </button>
      <WbcMessageMoreMenu msg={msg} role={role} onCopy={onCopy} onStartEdit={onStartEdit} canEdit={canEdit} actions={actions} />
    </>
  );
}

function WbcUserMessageFooter({ msg, copied, onCopy, canEdit, onStartEdit, onRetryMessage, actions }) {
  return (
    <div className="wbc-msg-foot wbc-user-foot">
      <span className="wbc-msg-actions">
        <WbcUserPrimaryButtons msg={msg} copied={copied} onCopy={onCopy} canEdit={canEdit} onStartEdit={onStartEdit} onRetryMessage={onRetryMessage} />
        <WbcMessageExtraControls msg={msg} role="user" onCopy={onCopy} onStartEdit={onStartEdit} canEdit={canEdit} actions={actions} />
      </span>
      {msg && msg.createdAt ? <time className="wbc-msg-time">{wbcFormatTime(msg.createdAt)}</time> : null}
    </div>
  );
}

function WbcAssistantVoiceButton({ msg, voiceSnapshot, BrowserIcon, onSpeak }) {
  if (!voiceSnapshot || !voiceSnapshot.status || !voiceSnapshot.status.tts_ready) return null;
  var key = "message:" + String(msg && msg.id || "");
  var speaking = voiceSnapshot.activeKey === key;
  var title = speaking
    ? wbcT("workbenchChat.voicePlaybackStop", "Stop reading")
    : wbcT("workbenchChat.voicePlayback", "Read aloud");
  return (
    <button type="button" className={"wbc-msg-action" + (speaking ? " is-speaking" : "")} onClick={function () { onSpeak(msg.content, key); }} title={title} aria-label={title}>
      {BrowserIcon ? <BrowserIcon name={speaking ? "muted" : "volume"} size={14} /> : null}
    </button>
  );
}

function WbcSkillReminderPill({ msg, actions }) {
  if (!actions || typeof actions.isSkillReminderEligible !== "function" || !actions.isSkillReminderEligible(msg)) return null;
  var reason = typeof actions.getSkillReminderReason === "function" ? actions.getSkillReminderReason(msg) : "";
  var title = reason || wbcT("memory.skillLearning.saveAsSkillHint", "Distill this workflow into a reusable SKILL.md");
  return (
    <span className="wbc-skill-reminder-pill">
      <button type="button" className="wbc-skill-reminder-btn" onClick={function () { actions.onRequestSaveSkill(msg); }} title={title}>
        <span>{wbcT("memory.skillLearning.saveAsSkill", "Save as skill")}</span>
      </button>
      <button
        type="button"
        className="wbc-skill-reminder-dismiss"
        onClick={function () { actions.onDismissSkillReminder(msg.id); }}
        title={wbcT("common.dismiss", "Dismiss")}
        aria-label={wbcT("common.dismiss", "Dismiss")}
      >
        ×
      </button>
    </span>
  );
}

function WbcAssistantActionControls({ copied, msg, onCopy, onRetryMessage, voiceSnapshot, BrowserIcon, onSpeak, actions }) {
  var copyTitle = copied ? wbcT("workbenchChat.msg.copied", "Copied") : wbcT("workbenchChat.copy", "Copy");
  return (
    <>
      <WbcSkillReminderPill msg={msg} actions={actions} />
      <span className="wbc-msg-actions">
        <WbcAssistantVoiceButton msg={msg} voiceSnapshot={voiceSnapshot} BrowserIcon={BrowserIcon} onSpeak={onSpeak} />
        <button type="button" className={"wbc-msg-action" + (copied ? " is-ok" : "")} onClick={onCopy} title={copyTitle}>
          {copied ? WBC_ICONS.check : WBC_ICONS.copy}
        </button>
        {onRetryMessage ? (
          <button type="button" data-tour="chat_retry" className="wbc-msg-action" onClick={function () { onRetryMessage(msg.id); }} title={wbcT("workbenchChat.regenerate", "Regenerate")}>
            {WBC_ICONS.retry}
          </button>
        ) : null}
        <WbcMessageExtraControls msg={msg} role="assistant" onCopy={onCopy} actions={actions} />
      </span>
    </>
  );
}

function useBatchBarBottomReserve(wrapRef) {
  useWbcEffect(function () {
    var wrap = wrapRef.current;
    if (!wrap || typeof wrap.closest !== "function") return undefined;
    var host = wrap.closest(".wbc-main, .wbc-side-chat-pane");
    if (!host) return undefined;
    var thread = host.querySelector(".wbc-thread");
    var wasAtBottom = Boolean(thread && (thread.scrollHeight - thread.scrollTop - thread.clientHeight) <= 36);
    function syncReserve(liftIfBottom) {
      var bar = wrap.firstElementChild || wrap;
      var height = Math.ceil(bar.getBoundingClientRect ? bar.getBoundingClientRect().height : (bar.offsetHeight || 48));
      var reserve = Math.max(56, height + 12);
      host.style.setProperty("--wbc-batch-bar-reserve", reserve + "px");
      if (liftIfBottom && wasAtBottom && thread) {
        thread.scrollTop = thread.scrollHeight;
      }
    }
    syncReserve(true);
    var observer = typeof ResizeObserver === "function" ? new ResizeObserver(function () { syncReserve(false); }) : null;
    if (observer && wrap.firstElementChild) observer.observe(wrap.firstElementChild);
    return function () {
      if (observer) observer.disconnect();
      host.style.removeProperty("--wbc-batch-bar-reserve");
    };
  }, []);
}

function WbcMessageBatchBar({ actions }) {
  var wrapRef = useWbcRef(null);
  useBatchBarBottomReserve(wrapRef);
  var count = actions.selectedSet.size;
  return (
    <div ref={wrapRef} className="wbc-batch-bar-wrap" role="region" aria-label={wbcT("workbenchChat.msg.multiSelect", "Select messages")}>
      <div className="wbc-batch-bar">
        <div className="wbc-batch-bar-left">
          <strong className="wbc-batch-count">{wbcT("workbenchChat.msg.batchSelected", "{count} selected", { count: count })}</strong>
          <button type="button" className="wbc-batch-btn" onClick={actions.selectAll}>
            <span>{wbcT("workbenchChat.msg.selectAll", "Select all")}</span>
          </button>
          {count > 0 ? (
            <button type="button" className="wbc-batch-btn is-faint" onClick={actions.clearSelection}>
              <span>{wbcT("workbenchChat.msg.clearSelection", "Clear")}</span>
            </button>
          ) : null}
        </div>
        <div className="wbc-batch-bar-right">
          <button type="button" className="wbc-batch-btn" onClick={actions.exitSelectMode}>
            <span>{wbcT("common.cancel", "Cancel")}</span>
          </button>
          <button type="button" className="wbc-batch-btn is-danger" disabled={count === 0} onClick={function () { actions.requestDelete("batch"); }}>
            <span>{wbcT("workbenchChat.msg.deleteSelected", "Delete selected")}</span>
          </button>
        </div>
      </div>
    </div>
  );
}

function deleteModalCopy(pending) {
  if (pending.mode === "from_here") {
    return {
      title: wbcT("workbenchChat.msg.confirmDeleteFromHereTitle", "Delete this message and following ({count} total)?", { count: pending.count }),
      desc: wbcT("workbenchChat.msg.confirmDeleteFromHereDesc", "The conversation will rewind before this message and clear subsequent replies and tool traces from context."),
    };
  }
  if (pending.mode === "batch") {
    return {
      title: wbcT("workbenchChat.msg.confirmDeleteBatchTitle", "Delete {count} selected messages?", { count: pending.count }),
      desc: wbcT("workbenchChat.msg.confirmDeleteBatchDesc", "Selected messages will be removed from conversation history and AI context."),
    };
  }
  return {
    title: wbcT("workbenchChat.msg.confirmDeleteSingleTitle", "Delete this message?"),
    desc: wbcT("workbenchChat.msg.confirmDeleteSingleDesc", "This message will be removed from conversation history and AI context."),
  };
}

function WbcMessageDeleteModal({ pending, onCancel, onConfirm }) {
  useWbcEffect(function () {
    var overlays = typeof window !== "undefined" && window.CyreneUI && window.CyreneUI.browserOverlays;
    if (!overlays || typeof overlays.adjust !== "function") return undefined;
    overlays.adjust(1);
    return function () { overlays.adjust(-1); };
  }, []);
  var copy = deleteModalCopy(pending);
  return (
    <div className="wbc-delete-modal-scrim" role="dialog" aria-modal="true" aria-label={copy.title} onClick={onCancel}>
      <div className="wbc-delete-modal" onClick={function (e) { e.stopPropagation(); }}>
        <div className="wbc-delete-modal-head">
          <span className="wbc-delete-modal-icon" aria-hidden="true">{WBC_ICONS.trash}</span>
          <h3>{copy.title}</h3>
        </div>
        <p className="wbc-delete-modal-desc">{copy.desc}</p>
        {pending.preview ? <div className="wbc-delete-modal-preview">{pending.preview}</div> : null}
        <div className="wbc-delete-modal-actions">
          <button type="button" className="wbc-delete-modal-cancel" onClick={onCancel}>
            <span>{wbcT("common.cancel", "Cancel")}</span>
          </button>
          <button type="button" className="wbc-delete-modal-confirm" onClick={onConfirm}>
            <span>{wbcT("workbenchChat.msg.confirmDeleteBtn", "Delete")}</span>
          </button>
        </div>
      </div>
    </div>
  );
}

function buildRowClassName(baseRole, id, actions) {
  var selected = actions.selectedSet && actions.selectedSet.has(id);
  var flags = [
    "wbc-msg-row-shell",
    baseRole,
    "wbc-msg-interactive",
    actions.selecting ? "is-selecting" : "",
    selected ? "is-selected" : "",
    actions.openMenuId === id ? "is-menu-open" : "",
    actions.isLatest(id) ? "is-latest" : "",
  ];
  return flags.filter(Boolean).join(" ");
}

var MESSAGE_CONTEXT_MENU_SKIP_SELECTOR = [
  "a",
  "button",
  "input",
  "textarea",
  "select",
  "label",
  "img",
  "video",
  "audio",
  "[contenteditable='true']",
  "[data-cyrene-context-menu]",
  "[role='button']",
  "[role='link']",
  "[role='menu']",
  "[role='dialog']",
  ".wbc-msg-popover",
  ".wbc-edit-card",
  ".wbc-attach-file",
  ".wbc-inline-image",
  ".wbc-inline-media",
].join(",");

function hasActiveTextSelection() {
  if (typeof window === "undefined" || !window.getSelection) return false;
  return Boolean(String(window.getSelection().toString() || "").trim());
}

function shouldSkipMessageContextMenu(event) {
  if (!event || event.defaultPrevented || hasActiveTextSelection()) return true;
  var target = event.target;
  var el = target && target.nodeType === 1 ? target : (target && target.parentElement);
  if (el && typeof el.closest === "function" && el.closest(MESSAGE_CONTEXT_MENU_SKIP_SELECTOR)) return true;
  var origin = typeof window !== "undefined" && window.location ? window.location.origin : "";
  return Boolean(typeof detectContextMenuResourceTarget === "function" && detectContextMenuResourceTarget(event, origin));
}

function wbcMessageRowInteractionProps(msg, actions, disabled, baseRole) {
  var fallback = { className: "wbc-msg-row-shell " + (baseRole || ""), onClick: undefined, onContextMenu: undefined };
  if (disabled || !actions || !actions.enabled || !msg || !msg.id) return fallback;
  var id = String(msg.id);
  return {
    className: buildRowClassName(baseRole || "", id, actions),
    onClick: function (event) {
      if (!actions.selecting) return;
      event.preventDefault();
      event.stopPropagation();
      actions.toggleSelect(id);
    },
    onContextMenu: function (event) {
      if (actions.selecting || shouldSkipMessageContextMenu(event)) {
        if (actions.openMenuId) actions.setOpenMenuId("");
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      if (typeof actions.openContextMenu === "function") {
        actions.openContextMenu(id, event.clientX, event.clientY);
      } else {
        actions.setOpenMenuId(id);
      }
    },
  };
}

export {
  WbcAssistantActionControls,
  WbcMessageActionsContext,
  WbcMessageActionsProvider,
  WbcMessageCheckSlot,
  WbcUserMessageFooter,
  WbcUserMessageInlineEditor,
  useWbcMessageActions,
  useWbcMessageActionsController,
  wbcMessageRowInteractionProps,
}
