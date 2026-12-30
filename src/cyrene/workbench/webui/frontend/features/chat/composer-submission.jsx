import { wbcNormalizeContextActivations } from "./composer-settings.jsx"
import { getSideChatClientCommand } from "../side-chat/side-chat-api.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"
import { pluginLocalizedField } from "../../platform/plugins.jsx"

export function wbcAvailableContextIds(items) {
  return new Set((items || []).filter(function (item) {
    return item && item.available === true;
  }).map(function (item) { return String(item.id || ""); }).filter(Boolean));
}

export function wbcParseSlashCommandText(text, commands) {
  var source = String(text || "").trim();
  if (source.indexOf("/") !== 0) return null;
  var match = source.match(/^\/([^\s]+)(?:\s+([\s\S]*))?$/);
  if (!match) return null;
  var id = match[1];
  var command = (commands || []).find(function (item) { return item.id === id; });
  return command ? { command: command, message: String(match[2] || "").trim() } : null;
}

export function wbcMatchClientSlashCommand(text, commandId, clientCommands) {
  var pool = Array.isArray(clientCommands) ? clientCommands : [];
  if (!pool.length) return null;
  if (commandId) {
    var selected = pool.find(function (item) { return item && item.id === commandId; });
    if (selected) return { command: selected, message: String(text || "").trim() };
  }
  return wbcParseSlashCommandText(text, pool);
}

export function wbcFilterComposerSlashCommands({ draft, running, slashPool, clientCommands, slashDismissedDraft }) {
  var query = draft.indexOf("/") === 0 ? draft.slice(1).toLowerCase() : "";
  var activePool = running ? (clientCommands || []) : (slashPool || []);
  var items = activePool.filter(function (c) {
    return !query || c.id.indexOf(query) !== -1 || String(c.label || "").toLowerCase().indexOf(query) !== -1;
  });
  var slashDraftOpen = draft.indexOf("/") === 0 && !/\s/.test(draft) && items.length > 0 && slashDismissedDraft !== draft;
  return { slashQuery: query, slashItems: items, slashDraftOpen: slashDraftOpen };
}

function readPluginClientSlashCommands(excluded) {
  try {
    var snap = workbenchServices.plugins().snapshot();
    var list = Array.isArray(snap && snap.workbenchSlashCommands) ? snap.workbenchSlashCommands : [];
    return list.filter(function (cmd) {
      return cmd && cmd.id && cmd.client_action && cmd.client_action !== "open_side_chat" && !excluded.has(cmd.id);
    }).map(function (cmd) {
      return {
        ...cmd,
        label: pluginLocalizedField(cmd, "title") || cmd.label || "/" + cmd.id,
        desc: pluginLocalizedField(cmd, "description") || cmd.description || "",
        execution: "client",
      };
    });
  } catch (error) {
    return [];
  }
}

export function wbcBuildClientCommands(translatedCommands, sideChatAvailable, excludeClientCommands) {
  var excluded = new Set(Array.isArray(excludeClientCommands) ? excludeClientCommands : []);
  var result = (translatedCommands || []).filter(function (item) {
    return item && item.execution === "client" && !excluded.has(item.id);
  });
  if (sideChatAvailable && !excluded.has("side") && !result.some(function (item) { return item.id === "side"; })) {
    result = result.concat([getSideChatClientCommand()]);
  }
  result.forEach(function (item) { excluded.add(item.id); });
  return result.concat(readPluginClientSlashCommands(excluded));
}

export function wbcNonClientSlashCommands(translatedCommands) {
  return (translatedCommands || []).filter(function (item) { return !item || item.execution !== "client"; });
}

export function wbcSubmitAwaitingAnswer({ text, canAnswerInComposer, chat, onAnswer, onSend, draftRef, setDraft, persistCurrentDraft }) {
  if (!text || !canAnswerInComposer) return;
  draftRef.current = "";
  setDraft("");
  persistCurrentDraft();
  Promise.resolve(onAnswer ? onAnswer(chat.pendingQuestion.id, text) : onSend({ message: text })).catch(function () {
    draftRef.current = text;
    setDraft(text);
  });
}

export function wbcMergeSlashPool(slashCommandsCapabilityDriven, agentSlashCommands, translatedCommands, clientCommands) {
  var base = slashCommandsCapabilityDriven
    ? agentSlashCommands.map(function (declared) {
        var builtin = translatedCommands.find(function (item) { return item.id === declared.id; });
        return builtin || { id: declared.id, label: declared.label || declared.id, desc: declared.description || declared.inputHint || "", external: true };
      })
    : translatedCommands;
  return wbcNonClientSlashCommands(base).concat(clientCommands || []);
}

function isPluginCommand(item) {
  return item.pack_id && item.client_action && item.client_action !== "open_side_chat";
}

export function wbcTryClientCommand(text, command, clientCommands, attachments, onClientCommand, clearComposer, context) {
  var matched = wbcMatchClientSlashCommand(text, command, clientCommands);
  if (!matched) return false;
  if (isPluginCommand(matched.command)) {
    // A recognized client command must never fall through to an agent turn.
    if (workbenchServices.pluginContributions().runClientSlashCommand(matched.command, matched.message, context)) clearComposer();
    return true;
  }
  if (!onClientCommand) return false;
  clearComposer();
  onClientCommand(matched.command, { message: matched.message, attachments: attachments });
  return true;
}

export function wbcApplyClientSlashChoice(item, trigger, attachments, handlers) {
  if (!item || item.execution !== "client" || (!handlers.onClientCommand && !isPluginCommand(item))) return false;
  handlers.setToolsOpen(false);
  handlers.setSlashDismissedDraft("");
  if (trigger === "tab") {
    var nextDraft = "/" + item.id + " ";
    handlers.draftRef.current = nextDraft;
    handlers.setDraft(nextDraft);
  } else {
    wbcTryClientCommand("", item.id, [item], attachments, handlers.onClientCommand, handlers.clearAll, handlers.context);
  }
  if (handlers.taRef.current) handlers.taRef.current.focus();
  return true;
}

export function wbcSubmitRunningGuidance({ text, attachments, viewerSelections, capSteer, onGuidance, attachmentBlocked, chatId, draftNs, draftRef, setDraft, persistCurrentDraft, setAttachments, clearViewerSelections, restoreViewerSelections, prevChatIdRef, saveDraft, loadDraft, saveAttachments, loadAttachments }) {
  var selections = Array.isArray(viewerSelections) ? viewerSelections : [];
  if ((!text && !attachments.length && !selections.length) || !capSteer || !onGuidance || attachmentBlocked) return;
  draftRef.current = "";
  setDraft("");
  persistCurrentDraft();
  setAttachments([]);
  var clearedSelections = clearViewerSelections ? clearViewerSelections() : [];
  onGuidance(text, attachments, clearedSelections).catch(function () {
    if (prevChatIdRef.current !== chatId) {
      saveDraft(chatId, [text, loadDraft(chatId, draftNs)].filter(Boolean).join("\n\n"), draftNs);
      saveAttachments(chatId, attachments.concat(loadAttachments(chatId, draftNs)), draftNs);
      if (restoreViewerSelections) restoreViewerSelections(clearedSelections, chatId);
      return;
    }
    setDraft(function (current) { return [text, current].filter(Boolean).join("\n\n"); });
    setAttachments(function (current) { return attachments.concat(current); });
    if (restoreViewerSelections) restoreViewerSelections(clearedSelections, chatId);
  });
}

function isEmptyComposerSubmission(text, attachments, viewerSelections, command) {
  return !text && !attachments.length && !viewerSelections.length && !command;
}

export function prepareComposerSubmission(text, options, activateContext) {
    if (options.attachmentBlocked) return null;
    var { command, slashPool, attachments } = options;
    var viewerSelections = Array.isArray(options.viewerSelections) ? options.viewerSelections : [];
    var parsedSlash = !command ? wbcParseSlashCommandText(text, slashPool) : null;
    var submittedCommand = command || (parsedSlash && parsedSlash.command.id) || "";
    var submittedDescriptor = command
      ? slashPool.find(function (item) { return item.id === command; })
      : parsedSlash && parsedSlash.command;
    if (parsedSlash) text = parsedSlash.message;
    if (isEmptyComposerSubmission(text, attachments, viewerSelections, submittedCommand)) return null;
    var submittedContextActivations = prepareSubmissionContext(options, submittedDescriptor, activateContext);
    return submissionPayload(options, text, submittedCommand, submittedContextActivations);
}

function prepareSubmissionContext(options, submittedDescriptor, activateContext) {
    var { contextActivationsRef, mcpAvailable, skillsAvailable, pluginPacksAvailable, contextCatalog } = options;
    var submittedContextActivations = wbcNormalizeContextActivations(contextActivationsRef.current);
    if (!mcpAvailable) submittedContextActivations.mcpServers = [];
    if (!skillsAvailable) submittedContextActivations.skills = [];
    if (!pluginPacksAvailable) submittedContextActivations.pluginPacks = [];
    if (submittedDescriptor && submittedDescriptor.activation) {
      var activationKind = String(submittedDescriptor.activation.kind || "");
      var activationId = String(submittedDescriptor.activation.id || "");
      var activationOwnerAvailable = (activationKind === "mcpServers" && mcpAvailable)
        || (activationKind === "skills" && skillsAvailable)
        || (activationKind === "pluginPacks" && pluginPacksAvailable);
      if (activationOwnerAvailable
          && wbcAvailableContextIds(contextCatalog[activationKind]).has(activationId)
          && submittedContextActivations[activationKind]
          && activationId
          && submittedContextActivations[activationKind].indexOf(activationId) < 0) {
        submittedContextActivations[activationKind] = submittedContextActivations[activationKind].concat([activationId]);
        activateContext(submittedContextActivations);
      }
    }
    return submittedContextActivations;
}

function submissionPayload(options, text, submittedCommand, submittedContextActivations) {
    var { attachments, viewerSelections, mode, agentManagedModels, selectedModelId, reasoningEffort, boostSupported, boostActive, boostAllowExternal, soulAvailable, personaOn, workspaceAvailable, workspaceOverride, workspaceOn, memoryAvailable, shortTermMemoryOn, projectMemoryOn, composerContextAvailable, remoteAvailable, remoteDeviceIdsRef } = options;
    var payload = {
      message: text,
      attachments: attachments,
      mode: mode,
      command: submittedCommand,
      model: agentManagedModels ? "" : selectedModelId,
      reasoningEffort: agentManagedModels ? "" : reasoningEffort,
    };
    if (Array.isArray(viewerSelections) && viewerSelections.length) {
      payload.viewerSelections = viewerSelections;
    }
    if (boostSupported) payload.boost = Boolean(boostActive);
    else if (boostActive) payload.boost = true;
    if (boostActive || typeof boostAllowExternal === "boolean") {
      payload.boostAllowExternalAgents = Boolean(boostAllowExternal);
    }
    if (soulAvailable) payload.soulActive = personaOn;
    if (workspaceAvailable) {
      payload.workspaceOverride = workspaceOverride;
      payload.workspaceActive = workspaceOn;
    }
    if (memoryAvailable) {
      payload.shortTermMemoryActive = shortTermMemoryOn;
      payload.projectMemoryActive = projectMemoryOn;
    }
    if (composerContextAvailable) {
      payload.remoteDeviceIds = remoteAvailable ? remoteDeviceIdsRef.current.slice() : [];
      payload.contextActivations = submittedContextActivations;
    }
    return payload;
}
