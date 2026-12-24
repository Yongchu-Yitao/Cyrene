import { WbcVoice, wbcErrorText } from "../../workbench-chat.jsx"
import { wbcArtifactFileKey } from "./split-pane.jsx"

function wbcSelectArtifact(context, file) {
  var chatId = String(context.activeChatIdRef.current || "");
  var key = wbcArtifactFileKey(file);
  if (!chatId || !key) return;
  context.splitSelection.select(chatId, "artifact", key);
  context.openPaneContent("file", file, { side: "right" });
}

function wbcSelectChange(context, change) {
  var chatId = String(context.activeChatIdRef.current || "");
  if (!chatId || !change || !change.setId || !change.path) return;
  context.splitSelection.select(chatId, "change", change);
  context.openPaneContent("change", change, { side: "right" });
}

function wbcSelectResourceSplit(context, type, payload, skipPane) {
  var chatId = String(context.activeChatIdRef.current || "");
  if (!chatId || !type) return;
  context.splitSelection.select(chatId, "resource", { type: type, payload: payload });
  if (!skipPane) context.openPaneContent(type, payload, { side: "right" });
}

function wbcSplitStateSnapshot(context, chatId) {
  return context.splitSelection.snapshot(chatId);
}

function wbcRestoreSplitState(context, chatId, snapshot) {
  context.splitSelection.restore(chatId, snapshot);
}

function wbcCloseNamedSplit(context, kind) {
  context.setFloatingConversationPanelOpen(false);
  if (context.restoreFloatingPanelSplit()) return;
  var chatId = String(context.activeChatIdRef.current || "");
  if (chatId) context.splitSelection.close(chatId, kind);
}

function wbcCloseResourceSplit(context) {
  context.setFloatingConversationPanelOpen(false);
  if (context.restoreFloatingPanelSplit()) return;
  var chatId = String(context.activeChatIdRef.current || "");
  if (!chatId) return;
  var closingViewer = !!(context.resourceSplitByChat[chatId]
    && context.resourceSplitByChat[chatId].type === "viewer");
  context.splitSelection.close(chatId, "resource");
  if (closingViewer) {
    context.setViewerFile(null);
    context.setSideTab(function (current) { return current === "viewer" ? "" : current; });
  }
}

function wbcCloseMainConversationSplit(context) {
  context.setFloatingConversationPanelOpen(false);
  var sourceChatId = String(context.activeChatIdRef.current || "");
  var targetChatId = String(context.splitChatId || "");
  if (!sourceChatId || !targetChatId || sourceChatId === targetChatId) {
    context.closeActiveSplit();
    return;
  }
  context.splitSelection.close(sourceChatId, "resource");
  context.selectChat(targetChatId);
}

function wbcCloseActiveSplit(context) {
  context.setFloatingConversationPanelOpen(false);
  if (context.restoreFloatingPanelSplit()) return;
  wbcCloseNamedSplit(context, "side-agent");
  wbcCloseNamedSplit(context, "artifact");
  wbcCloseNamedSplit(context, "change");
  wbcCloseResourceSplit(context);
}

export {
  wbcCloseActiveSplit, wbcCloseMainConversationSplit, wbcCloseNamedSplit,
  wbcCloseResourceSplit, wbcRestoreSplitState,
  wbcSelectArtifact, wbcSelectChange, wbcSelectResourceSplit,
  wbcSplitStateSnapshot,
}
