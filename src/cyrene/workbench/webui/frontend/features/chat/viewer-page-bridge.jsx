import { useWbcEffect, useWbcRef, wbcT } from "../../workbench-chat.jsx"
import { wbcViewerSelectionSummaryText } from "./viewer-selection-model.mjs"

function emitChangedWorkspaceFiles(model, chatId, projectId, seenSetRef) {
  if (!model || !chatId || typeof model.getChatChanges !== "function") return;
  model.getChatChanges(chatId).then(function (data) {
    var sets = Array.isArray(data && data.changeSets) ? data.changeSets : [];
    var latest = sets[0];
    if (!latest || !latest.id || seenSetRef.current === latest.id) return;
    seenSetRef.current = latest.id;
    var files = Array.isArray(latest.files) ? latest.files : [];
    files.forEach(function (entry) {
      var relPath = String(entry && (entry.path || entry.filePath) || "").trim();
      if (!relPath) return;
      window.dispatchEvent(new CustomEvent("cyrene:workspace-file-changed", {
        detail: { projectId: projectId || "", path: relPath, source: "run_complete" },
      }));
    });
  }).catch(function () {});
}

function WbcViewerPageBridge(props) {
  var latestRef = useWbcRef(props);
  latestRef.current = props;
  var wasRunningRef = useWbcRef(false);
  var lastChangeSetRef = useWbcRef("");

  useWbcEffect(function () {
    function onRequestEdit(event) {
      var detail = event && event.detail || {};
      var selection = detail.selection;
      if (!selection) return;
      var cur = latestRef.current;
      if (cur.active === false) return;
      var targetChatId = detail.chatId || (cur.activeChatIdRef && cur.activeChatIdRef.current) || "";
      var message = String(detail.message || "").trim();
      if (targetChatId && cur.runtimeEngine && cur.runtimeEngine.isRunning(targetChatId) && cur.handleGuidance) {
        cur.handleGuidance(message, [], [selection]);
        return;
      }
      if (cur.handleSend) {
        cur.handleSend({
          message: message,
          attachments: [],
          viewerSelections: [selection],
        });
      }
    }

    function onAnalyzeSelection(event) {
      var detail = event && event.detail || {};
      var selection = detail.selection;
      if (!selection) return;
      var cur = latestRef.current;
      if (cur.active === false) return;
      var quote = String(selection.selectedText || "").trim() || wbcViewerSelectionSummaryText(selection, wbcT);
      var prompt = wbcT("workbenchChat.viewerSelect.analyzePrompt", "Please analyze the selected content.");
      var initialSubmission = {
        message: prompt,
        attachments: [],
        viewerSelections: [selection],
      };
      if (cur.sideChatAvailable && cur.sideChatController && typeof cur.sideChatController.openNewSideChat === "function") {
        cur.sideChatController.openNewSideChat({
          quote: quote,
          initialSubmission: initialSubmission,
        });
        return;
      }
      if (cur.handleSend) cur.handleSend(initialSubmission);
    }

    window.addEventListener("cyrene:viewer-request-edit", onRequestEdit);
    window.addEventListener("cyrene:viewer-analyze-selection", onAnalyzeSelection);
    return function () {
      window.removeEventListener("cyrene:viewer-request-edit", onRequestEdit);
      window.removeEventListener("cyrene:viewer-analyze-selection", onAnalyzeSelection);
    };
  }, []);

  useWbcEffect(function () {
    var chatId = props.activeChatId || "";
    var engine = props.runtimeEngine;
    if (!chatId || !engine || typeof engine.subscribe !== "function") return undefined;
    wasRunningRef.current = Boolean(engine.isRunning && engine.isRunning(chatId));
    return engine.subscribe(chatId, function (rt) {
      var isRunning = Boolean(rt && rt.running);
      if (wasRunningRef.current && !isRunning) {
        emitChangedWorkspaceFiles(latestRef.current.model, chatId, latestRef.current.projectId, lastChangeSetRef);
      }
      wasRunningRef.current = isRunning;
    });
  }, [props.activeChatId, props.runtimeEngine]);

  return null;
}

export { WbcViewerPageBridge }
