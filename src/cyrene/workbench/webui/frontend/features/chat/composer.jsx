import { attachmentSubmissionBlocked, composerSendDisabled, requiresVisionModel } from "./composer-vision.mjs"
import { prepareComposerSubmission, wbcApplyClientSlashChoice, wbcAvailableContextIds, wbcBuildClientCommands, wbcFilterComposerSlashCommands, wbcMergeSlashPool, wbcParseSlashCommandText, wbcSubmitAwaitingAnswer, wbcSubmitRunningGuidance, wbcTryClientCommand } from "./composer-submission.jsx"
import { wbcViewerSelectionVisualImages } from "./viewer-selection-model.mjs"
import { handleComposerKey } from "./composer-keyboard.jsx"
import { listenAssistantDeviceSelection } from "../shell/assistant-device-actions.mjs"
import { useWbcComposerSettings, resolveComposerSettings, wbcNormalizeContextActivations } from "./composer-settings.jsx"
import { useWbcComposerDraft } from "./composer-draft.jsx"
import { useWbcComposerContextResource, useWbcComposerCommandCatalog } from "./composer-resources.jsx"
import { WbcComposerAttachmentView, WbcComposerTopOverlay } from "./composer-attachment-view.jsx"
import { workbenchServices } from "../../shared/runtime/services.jsx"
import { WBC_AGENT_CHAT_FLOW_EVENT, WBC_BUILTIN_AGENT_ID, WBC_BUILTIN_AGENT_INSTALLATION, WBC_COMMANDS, WBC_COMMAND_ICONS, WBC_ICONS, WBC_MODES, WbcVoice, WorkbenchChatModel, useWbcEffect, useWbcRef, useWbcState, wbcAgentAvailability, wbcAgentChatFlowSnapshot, wbcAgentDisplayName, wbcAttachmentTypeLabel, wbcCapabilityEnabled, wbcCapabilityStatus, wbcChatAgent, wbcComposerAgentRow, wbcComposerSlashCommands, wbcCreateComposerVoiceFeedback, wbcCurrentModel, wbcDefaultAgentBinding, wbcErrorText, wbcFriendlyModelName, wbcHasAgentCapabilitySnapshot, wbcIsBuiltinAgent, wbcLocalizedModelDescription, wbcModeMeta, wbcPublishChatModelChanged, wbcReasoningEffortForModel, wbcStartVoiceRecorder, wbcSupportedReasoningEfforts, wbcT, wbcTranscribeVoiceBlob, wbcWorkspaceDisplayName } from "../../workbench-chat.jsx"
import { WBC_NATIVE_FIELD_SIZING, wbcLoadAttachments, wbcLoadDraft, wbcLoadWorkspaceOverride, wbcSaveAttachments, wbcSaveDraft, wbcSaveWorkspaceOverride, wbcSyncLegacyComposerHeight, wbcWorkspaceContextKey } from "./messages.jsx"
import { WbcFileVisual, wbcCommandMeta } from "./file-resources.jsx"
import { WbcVisionModelNotice, useWbcComposerAttachments } from "./composer-attachments.jsx"
import { useWbcComposerAgentFlow } from "./composer-flow.jsx"
import { useWbcComposerAgentCatalog, useWbcComposerAgentConfig, useWbcComposerConfiguredModels, useWbcComposerExecutors, wbcPersistBoostChoice, wbcPersistBoostExternalChoice, wbcPersistEffortChoice, wbcResolveSwitchedBoost } from "./composer-model-state.jsx"
import { useWbcComposerVoice } from "./composer-voice.jsx"
import { WbcComposerContextIndicator } from "./context-indicator.jsx"; import { WbcPluginComposerAbove, WbcPluginComposerItems, usePluginMentions } from "./plugin-chat-extensions.jsx"
import { WBC_MODEL_MENU_ICONS, WbcBoostOnlyControl, WbcModelOptionButton, WbcPermissionModeControl, WbcReasoningEffortSlider } from "./composer-effort-slider.jsx"

var WBC_CONTEXT_ACTIVATION_KEYS = ["mcpServers", "skills", "pluginPacks"];

function wbcAuthoredContextTranslation(item, field) {
  var translations = item && item.i18n && typeof item.i18n === "object" ? item.i18n : {};
  var language = "en";
  try { language = workbenchServices.i18n().getLang() || "en"; } catch (error) {}
  var localized = translations[language] || translations[String(language).split("-")[0]] || {};
  return String(localized && localized[field] || "");
}

function wbcContextCatalogItems(catalog, key) {
  return catalog && typeof catalog === "object" && Array.isArray(catalog[key])
    ? catalog[key] : [];
}

function wbcCommandOptionId(commandId) {
  return "wbc-command-option-" + String(commandId || "").replace(/[^a-zA-Z0-9_-]/g, "-");
}

function wbcTranslateSlashCommand(declared) {
  var builtin = wbcCommandMeta(declared.id);
  if (builtin) return { ...builtin, ...declared, label: builtin.label, desc: builtin.desc, group: declared.group || "workflow" };
  var label = String(declared.label || declared.id || "");
  var desc = String(declared.description || "");
  if (declared.group === "pluginPack" && declared.activation) {
    label = wbcAuthoredContextTranslation(declared, "name")
      || wbcT("toolName." + declared.activation.id, label);
    desc = wbcAuthoredContextTranslation(declared, "description")
      || wbcT("pluginPackDesc." + declared.activation.id, desc);
  } else {
    label = wbcAuthoredContextTranslation(declared, "title") || label;
    desc = wbcAuthoredContextTranslation(declared, "description") || desc;
  }
  return { ...declared, label: label, desc: desc };
}

function wbcComposerBoostState(compact, builtin, agentManaged, modelState) {
  var supported = Boolean(!compact);
  return { supported: supported, active: Boolean(supported && modelState.boostActive) };
}

function useComposerMentions({ draft, compact, running, awaitingAnswer, projectId, chatId }) {
  var [dismissed, setMentionDismissedDraft] = useWbcState("");
  var mentionExecutors = useWbcComposerExecutors(!compact);
  var mentionDraft = !compact && !running && !awaitingAnswer && dismissed !== draft ? draft : "";
  var pluginMentions = usePluginMentions(mentionDraft, projectId, chatId);
  return { mentionExecutors, mentionDraft, pluginMentions, setMentionDismissedDraft };
}

function wbcActiveMentionMatch(draft) {
  var source = String(draft || "");
  var match = source.match(/(?:^|[\s，。、；：！？(（])@([A-Za-z0-9._-]{0,32})$/);
  if (!match) return null;
  var tokenStart = source.length - match[1].length - 1;
  return { query: match[1].toLowerCase(), start: tokenStart, end: source.length };
}

function wbcMentionHandle(executor) {
  var aliases = Array.isArray(executor && executor.aliases) ? executor.aliases : [];
  if (executor && executor.isBuiltin) return "Cyrene";
  var shortAlias = aliases.find(function (a) { return a && a.indexOf("-acp") < 0 && a.indexOf("agent_") !== 0; });
  return shortAlias || String(executor && (executor.executorId || executor.agentId) || "");
}

function wbcMentionAgentIcon(executor) {
  var id = String(executor && (executor.agentId || executor.executorId) || "").toLowerCase();
  if (executor && executor.isBuiltin || id === "cyrene") {
    return (
      <svg viewBox="0 0 32 32" width="15" height="15" fill="none" aria-hidden="true">
        <defs>
          <linearGradient id="wbc-mention-cyrene-grad" x1="4" y1="27" x2="25" y2="6" gradientUnits="userSpaceOnUse">
            <stop stopColor="#0879ff" />
            <stop offset=".5" stopColor="#00b9ec" />
            <stop offset="1" stopColor="#00dfaf" />
          </linearGradient>
        </defs>
        <g transform="translate(1.25 0)">
          <path d="M23.6 8.4a10.75 10.75 0 1 0 0 15.2" stroke="url(#wbc-mention-cyrene-grad)" strokeWidth="4.8" strokeLinecap="round" />
          <g fill="currentColor">
            <rect x="12.15" y="13.1" width="2.2" height="4.5" rx="1.1" />
            <rect x="17.2" y="13.1" width="2.2" height="4.5" rx="1.1" />
          </g>
        </g>
      </svg>
    );
  }
  var providers = typeof window !== "undefined" && window.CyreneIconAssets && window.CyreneIconAssets.providers;
  var providerKey = id.indexOf("opencode") >= 0
    ? "opencode"
    : id.indexOf("codex") >= 0
      ? "openai"
      : id.indexOf("gemini") >= 0
        ? "gemini"
        : "";
  if (providerKey && providers && typeof providers[providerKey] === "string") {
    return <span className={"wbc-mention-brand is-" + providerKey} dangerouslySetInnerHTML={{ __html: providers[providerKey] }} aria-hidden="true" />;
  }
  if (id === "pi" || id.indexOf("pi-") === 0) {
    return (
      <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M5.5 7.5h13" />
        <path d="M9.5 7.5v8.8c0 1.1-.45 1.8-1.35 2.1" />
        <path d="M14.5 7.5v8.3c0 1.4.7 2.2 2 2.2.55 0 1-.15 1.4-.45" />
      </svg>
    );
  }
  return WBC_MODEL_MENU_ICONS.agent;
}

function wbcComposerEffortLabel(boostActive, effort) {
  if (boostActive) return "Boost";
  if (!effort) return "";
  return wbcT("settings.reasoningEffortValue." + effort, effort);
}

function wbcComposerBoxClass(agentFlow, boostActive) {
  var cls = "wbc-composer-box";
  if (agentFlow) cls += " agent-flow agent-flow-" + agentFlow;
  if (boostActive) cls += " boost-flow";
  return cls;
}

function wbcEffortChipClass(boostActive) {
  return boostActive ? "wbc-model-button-effort is-boost" : "wbc-model-button-effort";
}

// Workbench chat feature module with explicit ESM dependencies.
function WbcComposer({ chat, project, runtime, running, onSend, onAnswer, onGuidance, onInterrupt, onClientCommand, excludeClientCommands, draftNamespace, autoFocus, clearOnSend, error, errorKind, compact, hideToolsButton = false, placeholder, runningPlaceholder, topOverlay, leadingAttachment, duplexVoiceButton, draftAgent, onDraftAgentChange, onSwitchAgent, onOpenAgentDetail }) {
  var model = WorkbenchChatModel;
  var dataStore = workbenchServices.data();
  dataStore.useVersion("shell");
  var pluginModules = Array.isArray(dataStore.state.pluginModules)
    ? dataStore.state.pluginModules : [];
  var composerContextAvailable = pluginModules.indexOf("composer_context") >= 0;
  var soulMarkerAvailable = composerContextAvailable && pluginModules.indexOf("soul") >= 0;
  var memoryMarkerAvailable = composerContextAvailable && pluginModules.indexOf("memory") >= 0;
  var agentsAvailable = pluginModules.indexOf("agents") >= 0;
  var remoteMarkerAvailable = composerContextAvailable && pluginModules.indexOf("remote") >= 0;
  var mcpMarkerAvailable = composerContextAvailable && pluginModules.indexOf("mcp") >= 0;
  var skillsMarkerAvailable = composerContextAvailable && pluginModules.indexOf("skills") >= 0;
  var sideChatAvailable = pluginModules.indexOf("side_chat") >= 0;
  var chatId = chat ? chat.id : "";
  var awaitingAnswer = !!(chat && chat.pendingQuestion && chat.pendingQuestion.id);
  // External permission requests require protocol option IDs, not free text.
  var canAnswerInComposer = (!!onAnswer || !wbcChatAgent(chat) || wbcIsBuiltinAgent(wbcChatAgent(chat))) && !(awaitingAnswer
    && chat.pendingQuestion.kind === "permission.requested");
  var projectId = (project && project.id) || "";
  var projectWorkspacePath = (project && project.workspacePath) || "";
  // Surface-scoped storage prefix (empty for the main chat). The quick-chat
  // window passes one so its draft/attachments never overwrite the main
  // window's for the same chat id.
  var draftNs = draftNamespace || "";
  var agentPickerEnabled = agentsAvailable && typeof onDraftAgentChange === "function";
  var shouldClearOnSend = clearOnSend !== false;
  var workspaceContextKey = wbcWorkspaceContextKey(chatId, projectId);
  var draftState = useWbcComposerDraft(chatId, draftNs);
  var { draft, setDraft, draftRef, prevChatIdRef, persistCurrentDraft, viewerSelections, updateViewerSelectionNote, removeViewerSelection, clearViewerSelections, restoreViewerSelections } = draftState;
  var composerSettings = useWbcComposerSettings(chat);
  var { mode, soulActive, workspaceActive, shortTermMemoryActive, projectMemoryActive, contextActivations } = composerSettings.settings;
  var { setMode, setSoulActive, setWorkspaceActive, setShortTermMemoryActive, setProjectMemoryActive, setContextActivations } = composerSettings.actions;
  var [command, setCommand] = useWbcState("");
  var [slashActiveIndex, setSlashActiveIndex] = useWbcState(0);
  var [slashDismissedDraft, setSlashDismissedDraft] = useWbcState("");
  var [mentionActiveIndex, setMentionActiveIndex] = useWbcState(0);
  var [toolsOpen, setToolsOpen] = useWbcState(false);
  var [modelOpen, setModelOpen] = useWbcState(false);
  var [modelPanel, setModelPanel] = useWbcState("root");
  var agentCatalog = useWbcComposerAgentCatalog(agentPickerEnabled);
  var agentOptions = agentCatalog.options;
  var agentOptionsLoaded = agentCatalog.loaded;
  var contextResource = useWbcComposerContextResource(projectId, projectWorkspacePath, composerContextAvailable);
  var { contextState, contextCatalogLoading, contextCatalogLoaded } = contextResource;
  var contextCatalogPayload = contextState && contextState.catalog && typeof contextState.catalog === "object"
    ? contextState.catalog : null;
  var contextOptions = contextState && contextState.options && typeof contextState.options === "object"
    ? contextState.options : null;
  var contextResponseAvailable = composerContextAvailable && !!contextCatalogPayload && !!contextOptions;
  var soulAvailable = soulMarkerAvailable && contextResponseAvailable
    && contextOptions.soul && contextOptions.soul.available === true;
  var workspaceAvailable = contextResponseAvailable
    && contextOptions.workspace && contextOptions.workspace.available === true;
  var remoteAvailable = remoteMarkerAvailable && contextResponseAvailable
    && contextOptions.remoteDevices && contextOptions.remoteDevices.available === true;
  var mcpAvailable = mcpMarkerAvailable && contextResponseAvailable
    && Array.isArray(contextCatalogPayload.mcpServers);
  var skillsAvailable = skillsMarkerAvailable && contextResponseAvailable
    && Array.isArray(contextCatalogPayload.skills);
  var pluginPacksAvailable = contextResponseAvailable
    && Array.isArray(contextCatalogPayload.pluginPacks);
  var contextCatalog = {
    mcpServers: mcpAvailable ? wbcContextCatalogItems(contextCatalogPayload, "mcpServers") : [],
    skills: skillsAvailable ? wbcContextCatalogItems(contextCatalogPayload, "skills") : [],
    pluginPacks: pluginPacksAvailable ? wbcContextCatalogItems(contextCatalogPayload, "pluginPacks") : [],
  };
  var remoteDevices = remoteAvailable
    ? wbcContextCatalogItems(contextCatalogPayload, "remoteDevices") : [];
  var [workspaceOverride, setWorkspaceOverride] = useWbcState(function () {
    return String(chat && chat.workspaceOverride || "").trim()
      || wbcLoadWorkspaceOverride(workspaceContextKey, draftNs);
  });
  var [remoteDeviceIds, setRemoteDeviceIds] = useWbcState(function () {
    return chat && Array.isArray(chat.remoteDeviceIds) ? chat.remoteDeviceIds.slice() : [];
  });
  var [contextCatalogPanel, setContextCatalogPanel] = useWbcState("");
  var taRef = useWbcRef(null);
  var composerBoxRef = useWbcRef(null);
  var sendButtonRef = useWbcRef(null);
  var toolsPickerRef = useWbcRef(null);
  var modelPickerRef = useWbcRef(null);
  var workspaceOverrideRef = useWbcRef(workspaceOverride);
  var remoteDeviceIdsRef = useWbcRef(remoteDeviceIds);
  var contextActivationsRef = useWbcRef(contextActivations);
  var prevWorkspaceContextKeyRef = useWbcRef(workspaceContextKey);
  var modelSelectionRequestRef = useWbcRef(0);
  // Last payload snapshot for optimistic clear with restore on error
  var lastSentRef = useWbcRef(null);
  var prevRunningRef = useWbcRef(running);
  var ComposerBrowserIcon = workbenchServices.browser().Icon;
  var agentFlow = useWbcComposerAgentFlow(chatId);
  // Effective Agent identity: an existing chat carries its locked binding; an
  // empty draft carries the composer's draft selection; otherwise the built-in
  // Cyrene Agent is the default.
  var boundAgent = wbcChatAgent(chat);
  var draftAgentIdentity = draftAgent && draftAgent.agent && typeof draftAgent.agent === "object"
    ? draftAgent.agent
    : draftAgent;
  var effectiveAgent = boundAgent || draftAgentIdentity || { installationId: WBC_BUILTIN_AGENT_INSTALLATION, agentId: WBC_BUILTIN_AGENT_ID, displayName: "Cyrene", builtin: true };
  var effectiveCatalogAgent = agentOptions.find(function (agent) {
    return String(agent && agent.installationId || "") === String(effectiveAgent.installationId || "");
  }) || null;
  var effectiveAgentName = wbcAgentDisplayName(effectiveCatalogAgent || effectiveAgent);
  var builtinContextCapabilities = wbcIsBuiltinAgent(effectiveAgent);
  var memoryAvailable = memoryMarkerAvailable && builtinContextCapabilities;
  // Probe/auth/settings changes refresh the installed catalog. Overlay that
  // current snapshot so an open composer is never gated by stale capabilities
  // captured when the chat was first created.
  var capabilitySource = (!wbcIsBuiltinAgent(effectiveAgent) && effectiveCatalogAgent)
    ? { capabilities: effectiveCatalogAgent.capabilities || {} }
    : chat;
  var agentBindingLocked = !!(chat && ((chat.agent && chat.agent.bindingLocked) || (chat.messages && chat.messages.length > 0)));
  function pickAgentBinding(binding) {
    var targetId = String(binding && binding.agent && binding.agent.installationId || WBC_BUILTIN_AGENT_INSTALLATION);
    if (targetId === String(effectiveAgent.installationId || WBC_BUILTIN_AGENT_INSTALLATION)) return;
    // Persisted empty chats are safely rebound in place by the backend. Chats
    // with messages ask before creating a new Agent-bound conversation.
    if (chat && chat.id && onSwitchAgent) onSwitchAgent(binding);
    else onDraftAgentChange(binding);
  }
  var chatCapabilitySnapshot = wbcHasAgentCapabilitySnapshot(capabilitySource);
  var capText = wbcCapabilityEnabled(capabilitySource, "input", "text", { strictUnknown: true });
  var capImage = wbcCapabilityEnabled(capabilitySource, "input", "image", { strictUnknown: true });
  var capFile = wbcCapabilityEnabled(capabilitySource, "input", "file", { strictUnknown: true });
  var capSteer = wbcCapabilityEnabled(capabilitySource, "interaction", "steer", { strictUnknown: true });
  var capCancel = wbcCapabilityEnabled(capabilitySource, "interaction", "cancel", { strictUnknown: true });
  var capReasoningEffort = wbcCapabilityEnabled(capabilitySource, "model", "reasoningEffort");
  var capSwitchModel = wbcCapabilityEnabled(capabilitySource, "model", "switchDuringSession", { strictUnknown: true });
  var {
    attachRef, attachments, failedImagePreviews, fileRef, onFilePick, onPaste, pickFiles, picking,
    setAttachments, setFailedImagePreviews, uploading,
  } = useWbcComposerAttachments({
    awaitingAnswer: awaitingAnswer || (running && !capSteer),
    canAttachFiles: capFile,
    canAttachImages: capImage,
    chatId: chatId,
    composerBoxRef: composerBoxRef,
    draftNamespace: draftNs,
    model: model,
    previousChatIdRef: prevChatIdRef,
    setDraft: setDraft,
  });
  var effectiveModelAccess = (effectiveCatalogAgent && effectiveCatalogAgent.modelAccess)
    || (draftAgent && draftAgent.modelAccess)
    || (chat && chat.modelAccess)
    || {};
  var agentManagedModels = effectiveModelAccess.mode === "agent_managed";
  var configuredModelState = useWbcComposerConfiguredModels(chatId, chat, agentManagedModels);
  var configuredModels = configuredModelState.models;
  var reasoningEffort = configuredModelState.reasoningEffort;
  var boostView = wbcComposerBoostState(compact, builtinContextCapabilities, agentManagedModels, configuredModelState);
  var boostSupported = boostView.supported;
  var effectiveBoostActive = boostView.active;
  var setBoostActive = configuredModelState.setBoostActive;
  var effectiveBoostAllowExternal = Boolean(agentManagedModels || configuredModelState.boostAllowExternal);
  var setBoostAllowExternal = configuredModelState.setBoostAllowExternal;
  var selectedModelId = configuredModelState.selectedId;
  var setReasoningEffort = configuredModelState.setReasoningEffort;
  var setSelectedModelId = configuredModelState.setSelectedId;
  var agentConfigState = useWbcComposerAgentConfig(chatId, chat, agentManagedModels);
  var agentConfigLoading = agentConfigState.loading;
  var agentConfigOptions = agentConfigState.options;
  var agentConfigValues = agentConfigState.values;
  var setAgentConfigOptions = agentConfigState.setOptions;
  var setAgentConfigValues = agentConfigState.setValues;
  var permissionCapability = chatCapabilitySnapshot
    ? wbcCapabilityStatus(capabilitySource, "interaction", "permission")
    : "supported";
  var permissionAgentDefined = chatCapabilitySnapshot
    && permissionCapability === "agent_defined";
  var permissionModeVisible = permissionCapability === "supported" || permissionAgentDefined;
  var commandSource = {
    ...(chat || {}),
    agent: effectiveAgent,
    capabilities: capabilitySource && capabilitySource.capabilities,
  };
  var agentSlashCommands = wbcComposerSlashCommands(commandSource);
  var slashCommandsCapabilityDriven = agentSlashCommands !== null;
  var commandCatalog = useWbcComposerCommandCatalog({ builtinContextCapabilities, draft, toolsOpen, projectId, command, setCommand });
  var { slashCommandCatalog, slashCommandCatalogLoading } = commandCatalog;

  useWbcEffect(function () { workspaceOverrideRef.current = workspaceOverride; });
  useWbcEffect(function () { remoteDeviceIdsRef.current = remoteDeviceIds; });
  useWbcEffect(function () { contextActivationsRef.current = contextActivations; });

  useWbcEffect(function () {
    if (!composerContextAvailable) {
      setToolsOpen(false);
      setCommand("");
    }
  }, [composerContextAvailable]);

  useWbcEffect(function () {
    if (!soulAvailable) {
      setSoulActive(false);
      return;
    }
    setSoulActive(chat && typeof chat.soulActive === "boolean"
      ? chat.soulActive : contextOptions.soul.selected === true);
  }, [soulAvailable, chatId, contextState]);

  useWbcEffect(function () {
    var next = wbcNormalizeContextActivations(chat && chat.contextActivations);
    WBC_CONTEXT_ACTIVATION_KEYS.forEach(function (key) {
      var allowed = wbcAvailableContextIds(contextCatalog[key]);
      next[key] = next[key].filter(function (identity) { return allowed.has(identity); });
    });
    contextActivationsRef.current = next;
    setContextActivations(next);
    var allowedRemoteIds = wbcAvailableContextIds(remoteDevices);
    var requestedRemoteIds = chat && Array.isArray(chat.remoteDeviceIds)
      ? chat.remoteDeviceIds
      : contextOptions && contextOptions.remoteDevices && Array.isArray(contextOptions.remoteDevices.selectedIds)
        ? contextOptions.remoteDevices.selectedIds : [];
    var nextRemoteIds = remoteAvailable
      ? requestedRemoteIds.map(function (item) { return String(item || ""); })
          .filter(function (identity) { return allowedRemoteIds.has(identity); })
      : [];
    remoteDeviceIdsRef.current = nextRemoteIds;
    setRemoteDeviceIds(nextRemoteIds);
    if (!workspaceAvailable) {
      setWorkspaceActive(false);
      setWorkspaceOverride("");
    } else {
      setWorkspaceActive(chat && typeof chat.workspaceActive === "boolean"
        ? chat.workspaceActive : contextOptions.workspace.selected === true);
      setWorkspaceOverride(String(chat && chat.workspaceOverride || "").trim()
        || wbcLoadWorkspaceOverride(workspaceContextKey, draftNs));
    }
    if ((!mcpAvailable && !skillsAvailable && !pluginPacksAvailable) ||
        (contextCatalogPanel === "mcpServers" && !mcpAvailable) ||
        (contextCatalogPanel === "skills" && !skillsAvailable) ||
        (contextCatalogPanel === "pluginPacks" && !pluginPacksAvailable)) {
      setContextCatalogPanel("");
    }
  }, [chatId, contextState, workspaceAvailable, remoteAvailable, mcpAvailable, skillsAvailable, pluginPacksAvailable]);

  useWbcEffect(function () {
    if (builtinContextCapabilities) return;
    var empty = wbcNormalizeContextActivations(null);
    contextActivationsRef.current = empty;
    setContextActivations(empty);
    setContextCatalogPanel("");
  }, [builtinContextCapabilities]);

  useWbcEffect(function () {
    function invalidateComposerContext() {
      contextResource.invalidate();
      setContextCatalogPanel("");
      commandCatalog.invalidate();
    }
    function onPlatformEvent(event) {
      if (event && event.type === "remote_devices_changed") invalidateComposerContext();
    }
    var unsubscribe;
    try { unsubscribe = workbenchServices.events().subscribe(onPlatformEvent); } catch (error) {}
    window.addEventListener("cyrene:skills-updated", invalidateComposerContext);
    window.addEventListener("cyrene:plugins-changed", invalidateComposerContext);
    window.addEventListener("cyrene:remote-devices-changed", invalidateComposerContext);
    return function () {
      window.removeEventListener("cyrene:skills-updated", invalidateComposerContext);
      window.removeEventListener("cyrene:plugins-changed", invalidateComposerContext);
      window.removeEventListener("cyrene:remote-devices-changed", invalidateComposerContext);
      if (unsubscribe) unsubscribe();
    };
  }, [projectId]);

  useWbcEffect(function () {
    if (!modelOpen) return undefined;
    var overlays;
    try { overlays = workbenchServices.browserOverlays(); } catch (e) {}
    if (!overlays || typeof overlays.adjust !== "function") return undefined;
    overlays.adjust(1);
    return function () { overlays.adjust(-1); };
  }, [modelOpen]);

  useWbcEffect(function () {
    if (prevWorkspaceContextKeyRef.current === workspaceContextKey) {
      wbcSaveWorkspaceOverride(workspaceContextKey, workspaceOverride, draftNs);
    }
  }, [workspaceOverride]);

  useWbcEffect(function () {
    if (!WBC_NATIVE_FIELD_SIZING) {
      wbcSyncLegacyComposerHeight(taRef.current, draft, compact);
    }
  }, [draft, compact]);

  // Focus the textarea on mount when the host surface asks for it (the quick
  // chat window opens straight into typing).
  useWbcEffect(function () {
    if (autoFocus && taRef.current) {
      taRef.current.focus();
    }
  }, []);

  useWbcEffect(function () {
    if (!toolsOpen) return undefined;
    function closeToolsMenu(event) {
      if (toolsPickerRef.current && !toolsPickerRef.current.contains(event.target)) {
        setToolsOpen(false);
      }
    }
    document.addEventListener("pointerdown", closeToolsMenu);
    return function () { document.removeEventListener("pointerdown", closeToolsMenu); };
  }, [toolsOpen]);

  useWbcEffect(function () {
    if (!modelOpen) return undefined;
    function closeModelPicker(event) {
      if (modelPickerRef.current && !modelPickerRef.current.contains(event.target)) {
        setModelOpen(false);
        setModelPanel("root");
      }
    }
    document.addEventListener("pointerdown", closeModelPicker);
    return function () { document.removeEventListener("pointerdown", closeModelPicker); };
  }, [modelOpen]);

  useWbcEffect(function () {
    var prev = prevChatIdRef.current;
    if (prev !== chatId) {
      draftState.switchChat(chatId);
      wbcSaveAttachments(prev, attachRef.current, draftNs);
      setAttachments(wbcLoadAttachments(chatId, draftNs));
      var nextSettings = resolveComposerSettings(chat, {
        soulAvailable, workspaceAvailable, mcpAvailable, skillsAvailable, pluginPacksAvailable, contextOptions,
      });
      composerSettings.actions.restore(nextSettings);
      setReasoningEffort(String(chat && chat.reasoningEffort || "").trim().toLowerCase());
      setBoostActive(wbcResolveSwitchedBoost(prev, chat, lastSentRef.current));
      contextActivationsRef.current = nextSettings.contextActivations;
      setContextCatalogPanel("");
      setFailedImagePreviews({});
      prevChatIdRef.current = chatId;
    }
      setCommand("");
      setToolsOpen(false);
      setModelOpen(false);
      setModelPanel("root");
  }, [chatId]);

  useWbcEffect(function () {
    var prevKey = prevWorkspaceContextKeyRef.current;
    if (prevKey === workspaceContextKey) return;
    var currentOverride = workspaceOverrideRef.current;
    if (workspaceAvailable) wbcSaveWorkspaceOverride(prevKey, currentOverride, draftNs);
    var nextOverride = workspaceAvailable ? (String(chat && chat.workspaceOverride || "").trim()
      || wbcLoadWorkspaceOverride(workspaceContextKey, draftNs)) : "";
    setWorkspaceOverride(nextOverride);
    workspaceOverrideRef.current = nextOverride;
    prevWorkspaceContextKeyRef.current = workspaceContextKey;
  }, [workspaceContextKey, workspaceAvailable]);

  // Track running→false transitions where an error occurred to restore the draft
  // that was optimistically cleared in submit() — only for the main chat surface
  // (shouldClearOnSend is true) and only for message-kind errors.
  useWbcEffect(function () {
    var wasRunning = prevRunningRef.current;
    prevRunningRef.current = running;
    if (wasRunning && !running && lastSentRef.current && shouldClearOnSend) {
      var isSendError = error && (errorKind === "message" || errorKind === "load");
      if (isSendError) {
        var saved = lastSentRef.current;
        setDraft(saved.message || "");
        setAttachments(saved.attachments || []);
        if (saved.viewerSelections) restoreViewerSelections(saved.viewerSelections, chatId);
        if (saved.command) setCommand(saved.command);
      }
      lastSentRef.current = null;
    }
  }, [running, error, errorKind]);

  function clearForClientCommand() {
    draftRef.current = ""; setDraft(""); persistCurrentDraft(); setAttachments([]); setCommand(""); setToolsOpen(false);
  }
  function submit(messageOverride) {
    var text = String(typeof messageOverride === "string" ? messageOverride : draft).trim();
    if (wbcTryClientCommand(text, command, clientCommands, attachments, onClientCommand, clearForClientCommand, { projectId, chatId })) return;
    if (awaitingAnswer) {
      wbcSubmitAwaitingAnswer({ text, canAnswerInComposer, chat, onAnswer, onSend, draftRef, setDraft, persistCurrentDraft });
      return;
    }
    if (running) {
      wbcSubmitRunningGuidance({
        text, attachments, viewerSelections, capSteer, onGuidance, attachmentBlocked, chatId, draftNs,
        draftRef, setDraft, persistCurrentDraft, setAttachments, clearViewerSelections, restoreViewerSelections,
        prevChatIdRef, saveDraft: wbcSaveDraft, loadDraft: wbcLoadDraft, saveAttachments: wbcSaveAttachments, loadAttachments: wbcLoadAttachments,
      });
      return;
    }
    var payload = prepareComposerSubmission(text, { command, slashPool, attachments, viewerSelections, attachmentBlocked, contextActivationsRef, mcpAvailable, skillsAvailable, pluginPacksAvailable, contextCatalog, mode, agentManagedModels, selectedModelId, reasoningEffort, boostSupported: boostSupported, boostActive: effectiveBoostActive, boostAllowExternal: effectiveBoostAllowExternal, soulAvailable, personaOn, workspaceAvailable, workspaceOverride, workspaceOn, memoryAvailable, shortTermMemoryOn, projectMemoryOn, composerContextAvailable, remoteAvailable, remoteDeviceIdsRef }, function (activations) {
      contextActivationsRef.current = activations;
      setContextActivations(activations);
    });
    if (!payload) return;
    // Optimistically clear on send; restored in the running-transition effect
    // if the send fails (error). The quick-chat surface passes clearOnSend=false
    // and manages its own draft lifecycle.
    if (shouldClearOnSend) {
      lastSentRef.current = payload;
      draftRef.current = "";
      setDraft("");
      persistCurrentDraft();
      setAttachments([]);
      clearViewerSelections();
      setCommand("");
    }
    onSend(payload);
  }

  var composerVoice = useWbcComposerVoice({
    awaitingAnswer: awaitingAnswer,
    chatId: chatId,
    draftRef: draftRef,
    setDraft: setDraft,
    setModelOpen: setModelOpen,
    setModelPanel: setModelPanel,
    setToolsOpen: setToolsOpen,
    submit: submit,
    textAreaRef: taRef,
  });
  var voicePhase = composerVoice.voicePhase;
  var voiceSnapshot = composerVoice.voiceSnapshot;
  var toggleVoiceInput = composerVoice.toggleVoiceInput;

  var { mentionExecutors, mentionDraft, pluginMentions, setMentionDismissedDraft } =
    useComposerMentions({ draft, compact, running, awaitingAnswer, projectId, chatId });
  var mentionMatch = wbcActiveMentionMatch(mentionDraft);
  var mentionItems = mentionMatch
    ? mentionExecutors.filter(function (ex) {
        if (!ex || ex.available === false) return false;
        var q = mentionMatch.query;
        if (!q) return true;
        var hay = [ex.executorId, ex.agentId, ex.displayName, wbcMentionHandle(ex)].concat(ex.aliases || []).join(" ").toLowerCase();
        return hay.indexOf(q) >= 0;
      }).map(function (ex) {
        return { ...ex, insertText: "@" + wbcMentionHandle(ex), start: mentionMatch.start };
      })
    : [];
  mentionItems = mentionItems.concat(pluginMentions);
  var mentionDraftOpen = mentionItems.length > 0;
  var safeMentionActiveIndex = mentionItems.length > 0
    ? Math.min(mentionActiveIndex, mentionItems.length - 1)
    : 0;

  function chooseMentionAgent(executor) {
    if (!executor) return;
    var nextDraft = draft.slice(0, executor.start) + executor.insertText + " ";
    draftRef.current = nextDraft;
    setDraft(nextDraft);
    setMentionDismissedDraft("");
    setMentionActiveIndex(0);
    if (taRef.current) taRef.current.focus();
  }

  function onKeyDown(event) {
    return handleComposerKey(event, {
      slashDraftOpen, slashItems, slashActiveIndex,
      mentionDraftOpen, mentionItems, mentionActiveIndex,
      draft,
      setSlashActiveIndex, chooseSlashCommand, setSlashDismissedDraft,
      setMentionActiveIndex, chooseMentionAgent, setMentionDismissedDraft,
      submit, setToolsOpen, setModelOpen, setModelPanel,
    });
  }

  function chooseSlashCommand(item, trigger) {
    if (!item) return;
    if (wbcApplyClientSlashChoice(item, trigger, attachments, { context: { projectId, chatId }, onClientCommand, setToolsOpen, setSlashDismissedDraft, draftRef, setDraft, taRef, clearAll: clearForClientCommand })) return;
    setCommand(item.id);
    setToolsOpen(false);
    draftRef.current = "";
    setDraft("");
    setSlashDismissedDraft("");
    if (taRef.current) taRef.current.focus();
  }

  var translatedCommands = (slashCommandCatalog.length ? slashCommandCatalog : WBC_COMMANDS).map(wbcTranslateSlashCommand).filter(function (item) {
    return !!item.id && (item.group !== "pluginPack" || pluginPacksAvailable);
  });
  var translatedModes = WBC_MODES.map(function (m) { return wbcModeMeta(m.id); });
  var clientCommands = wbcBuildClientCommands(translatedCommands, sideChatAvailable, excludeClientCommands);
  var slashPool = wbcMergeSlashPool(slashCommandsCapabilityDriven, agentSlashCommands, translatedCommands, clientCommands);
  var { slashQuery, slashItems, slashDraftOpen } = wbcFilterComposerSlashCommands({ draft, running, slashPool, clientCommands, slashDismissedDraft });
  function slashCommandIcon(item) {
    if (WBC_COMMAND_ICONS[item.id]) return WBC_COMMAND_ICONS[item.id];
    if (item.group === "skill") return WBC_ICONS.book;
    if (item.group === "mcp") return WBC_ICONS.layers;
    if (item.group === "pluginPack") return WBC_ICONS.tool;
    if (item.group === "customTool") return WBC_ICONS.code;
    if (item.group === "plugin") return WBC_ICONS.phase;
    return WBC_ICONS.slash;
  }
  var showToolsMenu = ((toolsOpen && !running) || slashDraftOpen) && !awaitingAnswer;
  var activeCommand = command ? (slashPool.find(function (item) { return item.id === command; }) || wbcCommandMeta(command) || { id: command, label: command, desc: "" }) : null;
  var currentMode = wbcModeMeta(mode);
  var personaOn = soulAvailable && soulActive !== false;
  var workspaceOn = workspaceAvailable && workspaceActive !== false;
  var shortTermMemoryOn = memoryAvailable && shortTermMemoryActive !== false;
  var projectMemoryOn = memoryAvailable && projectMemoryActive !== false;
  var activeContextCapabilityCount = WBC_CONTEXT_ACTIVATION_KEYS.reduce(function (count, key) {
    return count + contextActivations[key].length;
  }, 0);
  var enabledContentCount = (personaOn ? 1 : 0) + (workspaceOn ? 1 : 0)
    + (shortTermMemoryOn ? 1 : 0) + (projectMemoryOn ? 1 : 0)
    + remoteDeviceIds.length + activeContextCapabilityCount;
  var contextCapabilityCategories = [
    mcpAvailable && { key: "mcpServers", label: wbcT("workbenchChat.contextMcp", "MCP servers"), icon: WBC_ICONS.layers, items: contextCatalog.mcpServers },
    skillsAvailable && { key: "skills", label: wbcT("workbenchChat.contextSkills", "Skills"), icon: WBC_ICONS.book, items: contextCatalog.skills },
    pluginPacksAvailable && { key: "pluginPacks", label: wbcT("workbenchChat.contextPluginPacks", "Plugin packs"), icon: WBC_ICONS.tool, items: contextCatalog.pluginPacks },
  ].filter(Boolean);

  useWbcEffect(function () {
    setSlashActiveIndex(function (current) {
      return slashItems.length ? Math.min(current, slashItems.length - 1) : 0;
    });
  }, [slashQuery, slashItems.length]);

  useWbcEffect(function () {
    if (!slashCommandsCapabilityDriven || !command) return;
    if (!slashPool.some(function (item) { return item.id === command; })) setCommand("");
  }, [slashCommandsCapabilityDriven, slashPool.map(function (item) { return item.id; }).join("|"), command]);
  // Follow the active project's workspace by default. A directory explicitly
  // chosen from the composer remains selected when the user switches projects.
  var wsDir = workspaceOverride || projectWorkspacePath || (contextState && contextState.workspace_dir) || "";
  var wsHistory = (contextState && Array.isArray(contextState.workspace_history)) ? contextState.workspace_history : [];
  var workspaceOptions = [];
  [wsDir, projectWorkspacePath].concat(wsHistory).forEach(function (path) {
    var normalized = String(path || "").trim();
    if (!normalized || workspaceOptions.some(function (item) { return item.path === normalized; })) return;
    workspaceOptions.push({ path: normalized, isDefault: normalized === projectWorkspacePath });
  });
  var selectedModel = configuredModels.find(function (item) {
    return String(item.id || item.model || "") === String(selectedModelId || "");
  });
  var imageModelBlocked = requiresVisionModel(attachments.concat(wbcViewerSelectionVisualImages(viewerSelections)), selectedModel, builtinContextCapabilities);
  var attachmentBlocked = attachmentSubmissionBlocked(imageModelBlocked, uploading);
  var agentModelConfig = agentConfigOptions.find(function (option) {
    return String(option.category || "") === "model";
  }) || agentConfigOptions.find(function (option) {
    return String(option.id || "").toLowerCase() === "model";
  });
  var agentModelValue = String(
    agentModelConfig && Object.prototype.hasOwnProperty.call(agentConfigValues, agentModelConfig.id)
      ? agentConfigValues[agentModelConfig.id]
      : agentModelConfig && agentModelConfig.currentValue || ""
  );
  var agentSelectedModel = agentModelConfig && (agentModelConfig.options || []).find(function (item) {
    return String(item.value || "") === agentModelValue;
  });
  var agentReasoningConfig = agentConfigOptions.find(function (option) {
    return String(option.category || "") === "thought_level";
  }) || agentConfigOptions.find(function (option) {
    return ["reasoning_effort", "reasoning-effort"].indexOf(String(option.id || "").toLowerCase()) >= 0;
  });
  var agentReasoningValue = String(
    agentReasoningConfig && Object.prototype.hasOwnProperty.call(agentConfigValues, agentReasoningConfig.id)
      ? agentConfigValues[agentReasoningConfig.id]
      : agentReasoningConfig && agentReasoningConfig.currentValue || ""
  );
  var modelLocked = agentManagedModels
    ? agentConfigLoading || !agentModelConfig || !(agentModelConfig.options || []).length
    : agentBindingLocked && !capSwitchModel;
  var modelName = wbcCurrentModel(chat, project, runtime, null);
  modelName = wbcFriendlyModelName(selectedModel, modelName);
  if (agentManagedModels) {
    modelName = agentSelectedModel && (agentSelectedModel.name || agentSelectedModel.value)
      || agentModelValue
      || (agentConfigLoading
        ? wbcT("workbenchChat.agentModelLoading", "Loading Agent models…")
        : wbcT("workbenchChat.agentModelUnavailable", "Agent did not provide model choices"));
  }
  var effectiveReasoningEffort = agentManagedModels ? agentReasoningValue : reasoningEffort;
  var effortLabel = wbcComposerEffortLabel(effectiveBoostActive, effectiveReasoningEffort);
  var modelButtonLabel = wbcT("workbenchChat.chooseModel", "Choose model")
    + ": " + modelName + (effortLabel ? " · " + effortLabel : "");
  var supportedReasoningEfforts = agentManagedModels
    ? (agentReasoningConfig && agentReasoningConfig.options || []).map(function (item) {
        return String(item.value || "");
      }).filter(Boolean)
    : wbcSupportedReasoningEfforts(selectedModel);

  function commitBoostChange(nextActive) {
    wbcPersistBoostChoice(model, chatId, chat, nextActive, effectiveBoostActive, setBoostActive);
  }
  function commitBoostExternalChange(nextAllow) {
    wbcPersistBoostExternalChoice(model, chatId, chat, nextAllow, effectiveBoostAllowExternal, setBoostAllowExternal);
  }
  function commitEffortChange(effort) {
    wbcPersistEffortChoice({ model, chatId, chat, agentManagedModels, agentReasoningConfig, agentConfigValues, setAgentConfigValues, setReasoningEffort, effectiveBoostActive, setBoostActive }, effort);
  }

  function wbcTogglePersona() {
    if (!soulAvailable) return;
    var previous = personaOn;
    var next = !previous;
    setSoulActive(next);
    if (!chatId) return;
    model.updateChatPreferences(chatId, { soulActive: next }).then(function (nextChat) {
      if (chat && nextChat) Object.assign(chat, nextChat);
    }, function (err) {
        setSoulActive(previous);
        workbenchServices.api().toastError(err, wbcT("workbenchChat.personaFailed", "Failed to toggle persona: "));
      }).catch(function () {});
  }

  function wbcToggleMemoryPreference(field, active, setter) {
    if (!memoryAvailable) return;
    var next = !active;
    setter(next);
    if (!chatId) return;
    model.updateChatPreferences(chatId, { [field]: next }).then(function (nextChat) {
      if (chat && nextChat) Object.assign(chat, nextChat);
    }, function (err) {
      setter(active);
      workbenchServices.api().toastError(err, wbcT("workbenchChat.memoryInjectionFailed", "Failed to update memory injection: "));
    }).catch(function () {});
  }

  function pickAgentModelOption(item, id) {
    var nextValues = Object.assign({}, agentConfigValues, { [agentModelConfig.id]: id });
    setAgentConfigValues(nextValues);
    wbcPublishChatModelChanged(chatId, item, { refresh: false });
    model.updateAgentConfigValues(chatId, { [agentModelConfig.id]: id }).then(function (nextChat) {
      if (nextChat && nextChat.agentConfigValues) setAgentConfigValues(nextChat.agentConfigValues);
      wbcPublishChatModelChanged(chatId, Object.assign({}, item, {
        model: nextChat && nextChat.model || item.name || item.value,
      }));
      return model.getAgentConfigOptions(chatId);
    }).then(function (payload) {
      if (!payload) return;
      setAgentConfigOptions(Array.isArray(payload.configOptions) ? payload.configOptions : []);
      setAgentConfigValues(payload.values && typeof payload.values === "object" ? payload.values : {});
    }).catch(function () {
      setAgentConfigValues(agentConfigValues);
      wbcPublishChatModelChanged(chatId, {}, { refresh: true });
    });
  }

  function pickCyreneModelOption(item, id) {
                              var selectionRequest = modelSelectionRequestRef.current + 1;
                              modelSelectionRequestRef.current = selectionRequest;
                              var nextEffort = wbcReasoningEffortForModel(item, "");
                              if (chatId) {
                                model.updateChatPreferences(chatId, { model: id, reasoningEffort: nextEffort }).then(function (nextChat) {
                                  if (modelSelectionRequestRef.current !== selectionRequest) return;
                                  var confirmedId = String(nextChat && (nextChat.modelSelectionId || nextChat.model) || "").trim();
                                  var confirmedEffort = String(nextChat && nextChat.reasoningEffort || nextEffort).trim().toLowerCase();
                                  if (chat && nextChat) Object.assign(chat, nextChat);
                                  setSelectedModelId(confirmedId);
                                  setReasoningEffort(confirmedEffort);
                                  wbcPublishChatModelChanged(chatId, Object.assign({}, item, {
                                    model: nextChat && nextChat.model || item.model || item.name,
                                  }));
                                }).catch(function () {
                                  if (modelSelectionRequestRef.current !== selectionRequest) return;
                                  wbcPublishChatModelChanged(chatId, {}, { refresh: true });
                                });
                              } else {
                                setSelectedModelId(id);
                                setReasoningEffort(nextEffort);
                              }
  }

  function commitModelChoice(item, id) {
    if (agentManagedModels) pickAgentModelOption(item, id);
    else pickCyreneModelOption(item, id);
    setModelPanel("root");
  }

  function wbcAddWorkspace(path) {
    if (!workspaceAvailable) return;
    var selectedPath = String(path || "").trim();
    var previousOverride = workspaceOverride;
    var previousActive = workspaceOn;
    setWorkspaceOverride(selectedPath && selectedPath !== projectWorkspacePath ? selectedPath : "");
    setWorkspaceActive(true);
    contextResource.selectWorkspace(selectedPath);
    if (!chatId) return;
    model.updateChatPreferences(chatId, {
      workspaceActive: true,
      workspaceOverride: selectedPath && selectedPath !== projectWorkspacePath ? selectedPath : "",
    }).then(function (nextChat) {
      if (chat && nextChat) Object.assign(chat, nextChat);
    }, function (err) {
      setWorkspaceOverride(previousOverride);
      setWorkspaceActive(previousActive);
      workbenchServices.api().toastError(err, wbcT("workbenchChat.workspaceAddFailed", "Failed to add workspace: "));
    }).catch(function () {});
  }

  function wbcRemoveWorkspace() {
    if (!workspaceAvailable) return;
    var previous = workspaceOn;
    setWorkspaceActive(false);
    if (!chatId) return;
    model.updateChatPreferences(chatId, { workspaceActive: false })
      .then(function (nextChat) {
        if (chat && nextChat) Object.assign(chat, nextChat);
      }, function (err) {
        setWorkspaceActive(previous);
        workbenchServices.api().toastError(err, wbcT("workbenchChat.workspaceRemoveFailed", "Failed to remove workspace: "));
      }).catch(function () {});
  }

  function wbcPickWorkspace() {
    if (!workspaceAvailable) return;
    setToolsOpen(false);
    if (
      window.cyrene &&
      typeof window.cyrene.pickDirectory === "function"
    ) {
      window.cyrene.pickDirectory().then(function (data) {
        if (data && data.path) wbcAddWorkspace(data.path);
      }).catch(function (err) {
        workbenchServices.api().toastError(err, wbcT("workbenchChat.pickDirFailed", "Failed to open directory picker: "));
      });
      return;
    }
    workbenchServices.api().fetch("/api/context/pick-directory", { method: "POST" })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (data) { if (data && data.path) wbcAddWorkspace(data.path); })
      .catch(function (err) {
        workbenchServices.api().toastError(err, wbcT("workbenchChat.pickDirFailed", "Failed to open directory picker: "));
      });
  }

  function wbcSaveRemoteContext(targetChatId, nextDeviceIds) {
    if (!remoteAvailable) {
      remoteDeviceIdsRef.current = [];
      setRemoteDeviceIds([]);
      return Promise.resolve();
    }
    var allowed = wbcAvailableContextIds(remoteDevices);
    var normalized = Array.from(new Set((nextDeviceIds || []).map(function (item) {
      return String(item || "");
    }).filter(function (identity) { return allowed.has(identity); })));
    remoteDeviceIdsRef.current = normalized;
    setRemoteDeviceIds(normalized);
    if (!targetChatId) {
      return Promise.resolve();
    }
    return model.updateChatPreferences(targetChatId, { remoteDeviceIds: normalized }).then(function (nextChat) {
      if (chat && chat.id === targetChatId && nextChat) Object.assign(chat, nextChat);
    }, function (err) {
      workbenchServices.api().toastError(err, wbcT("workbenchChat.remoteContextFailed", "Failed to update remote context: "));
      throw err;
    });
  }

  function wbcToggleRemoteDevice(deviceId) {
    var previousIds = remoteDeviceIds.slice();
    var selected = remoteDeviceIds.indexOf(deviceId) >= 0;
    var nextIds = selected
      ? remoteDeviceIds.filter(function (item) { return item !== deviceId; })
      : remoteDeviceIds.concat([deviceId]);
    wbcSaveRemoteContext(chatId, nextIds).catch(function () {
      remoteDeviceIdsRef.current = previousIds;
      setRemoteDeviceIds(previousIds);
    });
  }

  useWbcEffect(function subscribeToWorkDeviceSelection() {
    return listenAssistantDeviceSelection(chatId, function syncWorkDeviceSelection(ids) {
      remoteDeviceIdsRef.current = ids;
      setRemoteDeviceIds(ids);
      if (chat && chat.id === chatId) chat.remoteDeviceIds = ids;
      contextResource.invalidate();
    });
  }, [chatId, chat]);

  function wbcToggleContextActivation(kind, identity) {
    if (WBC_CONTEXT_ACTIVATION_KEYS.indexOf(kind) < 0 || !identity) return;
    if ((kind === "mcpServers" && !mcpAvailable)
        || (kind === "skills" && !skillsAvailable)
        || (kind === "pluginPacks" && !pluginPacksAvailable)) return;
    if (!wbcAvailableContextIds(contextCatalog[kind]).has(identity)) return;
    var previous = wbcNormalizeContextActivations(contextActivationsRef.current);
    var next = wbcNormalizeContextActivations(previous);
    var active = next[kind].indexOf(identity) >= 0;
    next[kind] = active
      ? next[kind].filter(function (item) { return item !== identity; })
      : next[kind].concat([identity]);
    contextActivationsRef.current = next;
    setContextActivations(next);
    if (!chatId) return;
    model.updateChatPreferences(chatId, { contextActivations: next }).then(function (nextChat) {
      if (chat && nextChat) Object.assign(chat, nextChat);
    }, function (err) {
      contextActivationsRef.current = previous;
      setContextActivations(previous);
      workbenchServices.api().toastError(err, wbcT("workbenchChat.contextCapabilitiesSaveFailed", "Failed to update context capabilities: "));
    }).catch(function () {});
  }
  // Steer is capability-driven: an Agent that cannot steer mid-run only offers
  // stop, so the running composer never fabricates a guidance send path.
  var canSteerWhileRunning = !running || capSteer;
  var hasRuntimeGuidance = running && (!!draft.trim() || attachments.length > 0 || uploading);
  if (running && viewerSelections.length > 0) hasRuntimeGuidance = true;
  if (!capSteer) hasRuntimeGuidance = false;
  var cancelUnsupported = running && !capCancel;
  // An Agent without interaction.cancel never shows a misleading Stop action;
  // the composer waits (read-only) until the Agent finishes (handoff §13).
  var waitingForAgent = running && !capCancel && !hasRuntimeGuidance;
  var showStopButton = !awaitingAnswer && running && !hasRuntimeGuidance && capCancel;
  var sendDisabled = awaitingAnswer ? (!canAnswerInComposer || !draft.trim()) : (running
    ? waitingForAgent
    : (!draft.trim() && attachments.length === 0 && viewerSelections.length === 0 && !command) || (!!draft.trim() && !capText));
  sendDisabled = composerSendDisabled(sendDisabled, awaitingAnswer, showStopButton, attachmentBlocked);
  // Self-management may prepare text in the current visible composer. Submit
  // is an explicit stable R2 action, so it is never inherited from the generic
  // DOM projection and always passes exact local-user delegation review.
  useWbcEffect(function () {
    if (!window.CyreneUI.has("uiSurface")) return undefined;
    var uiSurface = workbenchServices.uiSurface();
    var unregister = [];
    unregister.push(uiSurface.register({
      node_id: "chat_composer_input",
      parent_id: "root",
      scope: "main",
      get_element: function () { return taRef.current; },
      get_highlight_element: function () { return composerBoxRef.current; },
      get_node: function () {
        if ((compact && running) || (chat && chat.pendingQuestion)) return null;
        var currentDraft = String(draftRef.current || "");
        return {
          role: "textbox",
          name: wbcT("workbenchChat.placeholder", "Message Cyrene..."),
          value_summary: currentDraft ? "Draft present" : "Empty draft",
          state: {
            session_id: String(chatId || ""),
            session_kind: "chat",
            draft_empty: !currentDraft,
            draft_length: currentDraft.length,
            running: running === true,
            submit_exposed: !sendDisabled,
          },
        };
      },
      actions: [{
        action_id: "set_value",
        kind: "set_value",
        risk: "R1",
        gesture_aliases: ["text_input"],
        input_schema: { value: "text<=20000" },
      }, {
        action_id: "clear_value",
        kind: "set_value",
        risk: "R1",
        gesture_aliases: ["semantic_clear"],
        input_schema: { expected_value: "text<=20000" },
      }],
      handlers: {
        set_value: function (input) {
          var currentDraft = String(draftRef.current || "");
          var nextDraft = String(input.value || "");
          if (currentDraft && currentDraft !== nextDraft) {
            throw new Error("composer draft is not empty");
          }
          draftRef.current = nextDraft;
          setDraft(nextDraft);
          return { draft_length: nextDraft.length, submitted: false };
        },
        clear_value: function (input) {
          var currentDraft = String(draftRef.current || "");
          if (currentDraft !== String(input.expected_value || "")) {
            throw new Error("composer draft changed");
          }
          draftRef.current = "";
          setDraft("");
          return { draft_length: 0, cleared: true, submitted: false };
        },
      },
    }));
    var submitMode = running && !hasRuntimeGuidance ? "interrupt" : (running ? "guidance" : "send");
    var submitRisk = submitMode === "interrupt" ? "R1" : "R2";
    var submitActionId = submitMode === "interrupt" ? "interrupt" : "submit";
    unregister.push(uiSurface.register({
      node_id: "chat_composer_submit",
      parent_id: "root",
      scope: "main",
      get_element: function () { return sendButtonRef.current; },
      get_node: function () {
        if ((compact && running) || (chat && chat.pendingQuestion)) return null;
        return {
          role: "button",
          name: submitMode === "interrupt"
            ? wbcT("workbenchChat.stop", "Stop")
            : submitMode === "guidance"
              ? wbcT("workbenchChat.sendGuidance", "Send guidance")
              : wbcT("workbenchChat.send", "Send"),
          state: {
            session_id: String(chatId || ""),
            session_kind: "chat",
            mode: submitMode,
            disabled: !!sendDisabled,
          },
        };
      },
      actions: sendDisabled ? [] : [{
        action_id: submitActionId,
        kind: "invoke",
        risk: submitRisk,
        gesture_aliases: ["press", "keyboard"],
        outcome: {
          effect: submitMode === "interrupt" ? "interrupts_current_run" : "submits_current_composer",
          target_scope: "chat",
          inspect_after: true,
        },
      }],
      handlers: {
        interrupt: function () {
          var button = sendButtonRef.current;
          if (!button || button.disabled) throw new Error("composer interrupt is unavailable");
          button.click();
        },
        submit: function () {
          var button = sendButtonRef.current;
          if (!button || button.disabled) throw new Error("composer submit is unavailable");
          button.click();
        },
      },
    }));
    return function () { unregister.forEach(function (remove) { remove(); }); };
  }, [chatId, compact, running, chat && chat.pendingQuestion, hasRuntimeGuidance, sendDisabled]);

  return (
    <div className={"wbc-composer" + (compact ? " compact" : "")} data-tour="chat_composer" data-composer-chat-id={chatId || ""} data-composer-draft-ns={draftNs || ""}>
      {activeCommand && (
        <div className="wbc-command-row">
          <span className="wbc-command-chip">
            {WBC_ICONS.slash}
            {activeCommand.label}
            <button type="button" disabled={awaitingAnswer} onClick={function () { setCommand(""); }} aria-label={wbcT("workbenchChat.removeCommand", "Remove command")}>{WBC_ICONS.x}</button>
          </span>
        </div>
      )}
      <WbcPluginComposerAbove projectId={projectId} chatId={chatId} /><WbcComposerTopOverlay>{topOverlay}</WbcComposerTopOverlay>
      <div
        ref={composerBoxRef}
        className={wbcComposerBoxClass(agentFlow, effectiveBoostActive)}
        data-agent-flow={agentFlow || undefined}
      >
        <WbcVisionModelNotice blocked={imageModelBlocked} />
        {mentionDraftOpen ? (
          <div className="wbc-mention-pop" role="listbox" aria-label={wbcT("workbenchChat.mentionAgent", "选择 Agent")}>
            <div className="wbc-mention-head">
              <span>{wbcT("workbenchChat.mentionAgent", "选择 Agent")}</span>
              <span className="wbc-mention-keys" aria-hidden="true">
                <kbd>↑↓</kbd>
                <kbd>↵</kbd>
              </span>
            </div>
            <div className="wbc-mention-list">
              {mentionItems.map(function (ex, idx) {
                var active = idx === safeMentionActiveIndex;
                var isBuiltin = Boolean(ex && ex.isBuiltin);
                return (
                  <button
                    key={ex.executorId}
                    type="button"
                    role="option"
                    aria-selected={active}
                    className={"wbc-mention-opt" + (active ? " active" : "")}
                    onMouseEnter={setMentionActiveIndex.bind(null, idx)}
                    onMouseDown={function (ev) { ev.preventDefault(); chooseMentionAgent(ex); }}
                  >
                    <span className={"wbc-mention-ico" + (isBuiltin ? " is-builtin" : "")} aria-hidden="true">
                      {wbcMentionAgentIcon(ex)}
                    </span>
                    <span className="wbc-mention-name">{ex.displayName}</span>
                    <span className="wbc-mention-handle">{ex.insertText}</span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}
        <WbcComposerAttachmentView attachments={attachments} failedImagePreviews={failedImagePreviews} setFailedImagePreviews={setFailedImagePreviews} setAttachments={setAttachments} awaitingAnswer={awaitingAnswer} leadingAttachment={leadingAttachment} viewerSelections={viewerSelections} onUpdateViewerSelectionNote={updateViewerSelectionNote} onRemoveViewerSelection={removeViewerSelection} />
        <textarea
          ref={taRef}
          className="wbc-composer-textarea"
          aria-label={capText ? (running
            ? (runningPlaceholder || wbcT("workbenchChat.placeholderRunning", "Send guidance to the running agent..."))
            : (placeholder || wbcT("workbenchChat.placeholder", "Message Cyrene...")))
            : wbcT("workbenchChat.capability.noText", "This Agent does not support text input")}
          value={draft}
          rows={compact ? 1 : 2}
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={slashDraftOpen}
          aria-controls={slashDraftOpen ? "wbc-command-listbox" : undefined}
          aria-activedescendant={slashDraftOpen && slashItems[slashActiveIndex] ? wbcCommandOptionId(slashItems[slashActiveIndex].id) : undefined}
          disabled={(awaitingAnswer && !canAnswerInComposer) || !capText || (!awaitingAnswer && ((running && !capSteer) || cancelUnsupported))}
          onChange={function (e) {
            draftRef.current = e.target.value;
            setDraft(e.target.value);
            setSlashDismissedDraft("");
            setSlashActiveIndex(0);
            setMentionDismissedDraft("");
            setMentionActiveIndex(0);
          }}
          onBlur={persistCurrentDraft}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          placeholder={!capText
            ? wbcT("workbenchChat.capability.noText", "This Agent does not support text input")
            : cancelUnsupported
              ? wbcT("workbenchChat.capability.waitForAgent", "Waiting for the Agent to finish…")
              : running
                ? (capSteer ? (runningPlaceholder || wbcT("workbenchChat.placeholderRunning", "Send guidance to the running agent...")) : wbcT("workbenchChat.capability.waitForAgent", "Waiting for the Agent to finish…"))
                : (placeholder || wbcT("workbenchChat.placeholder", "Message Cyrene..."))}
        />
        <div className="wbc-composer-actions"><WbcPluginComposerItems projectId={projectId} chatId={chatId} draftRef={draftRef} setDraft={setDraft} taRef={taRef} />
          <input ref={fileRef} type="file" multiple accept={!capFile && capImage ? "image/*" : undefined} style={{ display: "none" }} onChange={onFilePick} />
          {(capFile || capImage) && (
            <button type="button" data-tour="chat_attach" className={"wbc-composer-icon" + (picking ? " active" : "")} title={uploading ? wbcT("workbenchChat.uploading", "Uploading...") : wbcT("workbenchChat.addAttachment", "Add attachment")} disabled={uploading || !canSteerWhileRunning || awaitingAnswer} onClick={pickFiles}>
              {uploading ? <span className="wb-spinner small" /> : WBC_ICONS.attach}
            </button>
          )}
          {!compact && (
            <span className="wbc-pop-anchor wbc-tools-anchor" ref={toolsPickerRef}>
              {composerContextAvailable && !hideToolsButton ? <button
                type="button"
                data-tour="chat_tools"
                className={"wbc-composer-icon wbc-tools-trigger" + (enabledContentCount > 0 ? " has-content" : "") + (showToolsMenu ? " active" : "")}
                title={wbcT("workbenchChat.toolsCount", "Tools · {count} enabled", { count: enabledContentCount })}
                aria-label={wbcT("workbenchChat.toolsCount", "Tools · {count} enabled", { count: enabledContentCount })}
                aria-haspopup="menu"
                aria-expanded={showToolsMenu}
                disabled={running || awaitingAnswer}
                onClick={function () {
                  setToolsOpen(!toolsOpen);
                  setModelOpen(false);
                }}
              >
                <span className="wbc-tools-trigger-icon" aria-hidden="true">{WBC_ICONS.layers}</span>
                {enabledContentCount > 0 ? <span className="wbc-tools-trigger-count" aria-hidden="true">{enabledContentCount}</span> : null}
              </button> : null}
              {showToolsMenu && (
                <div className="wbc-popmenu wbc-tools-menu" role={toolsOpen ? "menu" : "presentation"}>
                  {toolsOpen && !running && <>
                  <section
                    className="wbc-tools-section"
                    aria-label={wbcT("workbenchChat.contentItems", "Content")}
                  >
                    <div className="wbc-tools-section-title">
                      {wbcT("workbenchChat.contentItems", "Content")}
                    </div>
                    <div className="wbc-tools-content-list">
                      {soulAvailable ? <button type="button" className={"wbc-tools-enabled-row" + (personaOn ? " active" : "")} role="menuitemcheckbox" aria-checked={personaOn} onClick={wbcTogglePersona}>
                        <span className="wbc-tools-row-icon">{WBC_ICONS.spark}</span>
                        <span className="wbc-tools-row-copy">
                          <span>{wbcT("workbenchChat.persona", "Persona")}</span>
                          <small>{wbcT("workbenchChat.personaDescription", "Cyrene persona settings")}</small>
                        </span>
                        {personaOn ? <span className="wbc-tools-row-check">{WBC_ICONS.check}</span> : null}
                      </button> : null}
                      {memoryAvailable ? <button type="button" className={"wbc-tools-enabled-row" + (shortTermMemoryOn ? " active" : "")} role="menuitemcheckbox" aria-checked={shortTermMemoryOn} onClick={function () { wbcToggleMemoryPreference("shortTermMemoryActive", shortTermMemoryOn, setShortTermMemoryActive); }}>
                        <span className="wbc-tools-row-icon">{WBC_ICONS.brain}</span>
                        <span className="wbc-tools-row-copy">
                          <span>{wbcT("workbenchChat.shortTermMemory", "Short-term memory")}</span>
                          <small>{wbcT("workbenchChat.shortTermMemoryDescription", "Recent context carried across conversations")}</small>
                        </span>
                        {shortTermMemoryOn ? <span className="wbc-tools-row-check">{WBC_ICONS.check}</span> : null}
                      </button> : null}
                      {memoryAvailable ? <button type="button" className={"wbc-tools-enabled-row" + (projectMemoryOn ? " active" : "")} role="menuitemcheckbox" aria-checked={projectMemoryOn} onClick={function () { wbcToggleMemoryPreference("projectMemoryActive", projectMemoryOn, setProjectMemoryActive); }}>
                        <span className="wbc-tools-row-icon">{WBC_ICONS.database}</span>
                        <span className="wbc-tools-row-copy">
                          <span>{wbcT("workbenchChat.projectMemory", "Project memory")}</span>
                          <small>{wbcT("workbenchChat.projectMemoryDescription", "Durable memories for this project")}</small>
                        </span>
                        {projectMemoryOn ? <span className="wbc-tools-row-check">{WBC_ICONS.check}</span> : null}
                      </button> : null}
                      {workspaceAvailable && workspaceOptions.map(function (option) {
                        var selected = workspaceOn && option.path === wsDir;
                        return (
                          <button key={option.path} type="button" className={"wbc-tools-enabled-row" + (selected ? " active" : "")} role="menuitemcheckbox" aria-checked={selected} onClick={function () {
                            if (selected) wbcRemoveWorkspace();
                            else wbcAddWorkspace(option.path);
                          }}>
                            <span className="wbc-tools-row-icon">{WBC_ICONS.folder}</span>
                            <span className="wbc-tools-row-copy">
                              <span>{option.isDefault ? wbcT("workbenchChat.defaultWorkspace", "Default workspace") : (wbcWorkspaceDisplayName(option.path) || wbcT("workbenchChat.workspacePath", "Workspace path"))}</span>
                              <small title={option.path}>{option.path}</small>
                            </span>
                            {selected ? <span className="wbc-tools-row-check">{WBC_ICONS.check}</span> : null}
                          </button>
                        );
                      })}
                      {workspaceAvailable ? <button type="button" className="wbc-tools-enabled-row wbc-tools-choose-row" role="menuitem" onClick={wbcPickWorkspace}>
                        <span className="wbc-tools-row-icon">{WBC_ICONS.plus}</span>
                        <span className="wbc-tools-row-copy"><span>{wbcT("workbenchChat.chooseDirectory", "Choose directory…")}</span></span>
                      </button> : null}
                      {remoteAvailable && remoteDevices.map(function (device) {
                        var deviceId = String(device.id || "");
                        var selected = remoteDeviceIds.indexOf(deviceId) >= 0;
                        var eligible = device.available === true;
                        var stateLabel = eligible
                          ? wbcT("workbenchChat.remoteDeviceHint", "{count} granted capabilities", { count: (device.capabilities || []).length })
                          : wbcT("workbenchChat.contextCapabilityDisabled", "Disabled in settings");
                        return (
                          <button key={deviceId} type="button" disabled={!eligible} className={"wbc-tools-enabled-row" + (selected ? " active" : "")} role="menuitemcheckbox" aria-checked={selected} onClick={function () { wbcToggleRemoteDevice(deviceId); }}>
                            <span className="wbc-tools-row-icon">{WBC_ICONS.device}</span>
                            <span className="wbc-tools-row-copy">
                              <span>{device.name || deviceId}</span>
                              <small>{stateLabel}</small>
                            </span>
                            {selected ? <span className="wbc-tools-row-check">{WBC_ICONS.check}</span> : null}
                          </button>
                        );
                      })}
                    </div>
                  </section>
                  {composerContextAvailable ? <section className="wbc-tools-section wbc-tools-context-capabilities" aria-label={wbcT("workbenchChat.contextCapabilities", "Context capabilities")}>
                    <div className="wbc-tools-section-title">
                      {wbcT("workbenchChat.contextCapabilities", "Context capabilities")}
                    </div>
                    {!builtinContextCapabilities ? (
                      <div className="wbc-tools-empty">{wbcT("workbenchChat.contextCapabilitiesBuiltinOnly", "Context capabilities are available with the built-in Cyrene Agent.")}</div>
                    ) : contextCatalogLoading && !contextCatalogLoaded ? (
                      <div className="wbc-tools-context-loading" role="status"><span className="wb-spinner small" />{wbcT("workbenchChat.contextCapabilitiesLoading", "Loading capabilities…")}</div>
                    ) : !contextResponseAvailable ? (
                      <div className="wbc-tools-empty">{wbcT("workbenchChat.contextCapabilitiesEmpty", "Nothing available in this category.")}</div>
                    ) : (
                      <div className="wbc-tools-context-categories">
                        {contextCapabilityCategories.map(function (category) {
                          var activeCount = contextActivations[category.key].length;
                          var availableCount = category.items.filter(function (item) { return item && item.available === true; }).length;
                          var expanded = contextCatalogPanel === category.key;
                          return (
                            <div className="wbc-tools-context-category" key={category.key}>
                              <button type="button" className={"wbc-tools-enabled-row wbc-tools-context-category-button" + (activeCount ? " active" : "")} aria-expanded={expanded} aria-controls={"wbc-context-category-" + category.key} onClick={function () { setContextCatalogPanel(expanded ? "" : category.key); }}>
                                <span className="wbc-tools-row-icon">{category.icon}</span>
                                <span className="wbc-tools-row-copy">
                                  <span>{category.label}</span>
                                  <small>{activeCount
                                    ? wbcT("workbenchChat.contextCapabilitiesActive", "{count} active", { count: activeCount })
                                    : wbcT("workbenchChat.contextCapabilitiesAvailable", "{count} available", { count: availableCount })}</small>
                                </span>
                                <span className="wbc-tools-context-chevron" aria-hidden="true">{expanded ? WBC_ICONS.chevronDown : WBC_ICONS.chevronRight}</span>
                              </button>
                              {expanded && (
                                <div className="wbc-tools-context-options" id={"wbc-context-category-" + category.key} role="group" aria-label={category.label}>
                                  {category.items.length ? category.items.map(function (item) {
                                    var identity = String(item.id || "");
                                    var selected = contextActivations[category.key].indexOf(identity) >= 0;
                                    var itemLabel = category.key === "pluginPacks"
                                      ? wbcAuthoredContextTranslation(item, "name") || wbcT("toolName." + identity, item.name || identity)
                                      : String(item.name || identity);
                                    var itemDescription = category.key === "pluginPacks"
                                      ? wbcAuthoredContextTranslation(item, "description") || wbcT("pluginPackDesc." + identity, item.description || "")
                                      : String(item.description || item.status || "");
                                    return (
                                      <button key={identity} type="button" disabled={item.available !== true} className={"wbc-tools-enabled-row wbc-tools-context-option" + (selected ? " active" : "")} role="menuitemcheckbox" aria-checked={selected} title={itemDescription} onClick={function () { wbcToggleContextActivation(category.key, identity); }}>
                                        <span className="wbc-tools-row-icon">{category.icon}</span>
                                        <span className="wbc-tools-row-copy"><span>{itemLabel}</span><small>{itemDescription || (item.available !== true ? wbcT("workbenchChat.contextCapabilityDisabled", "Disabled in settings") : identity)}</small></span>
                                        {selected ? <span className="wbc-tools-row-check">{WBC_ICONS.check}</span> : null}
                                      </button>
                                    );
                                  }) : <div className="wbc-tools-empty">{wbcT("workbenchChat.contextCapabilitiesEmpty", "Nothing available in this category.")}</div>}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </section> : null}
                  </>}
                  <section
                    className="wbc-tools-section wbc-tools-commands"
                    aria-label={wbcT("workbenchChat.composer.commandMenu", "Commands")}
                  >
                    <div className="wbc-tools-section-title wbc-tools-command-title">
                      <span>{wbcT("workbenchChat.commands", "Commands")}</span>
                      {slashCommandCatalogLoading ? <span className="wb-spinner small" role="status" aria-label={wbcT("workbenchChat.contextCapabilitiesLoading", "Loading capabilities…")} /> : null}
                    </div>
                    <div className="wbc-tools-command-grid" id="wbc-command-listbox" role="listbox" aria-label={wbcT("workbenchChat.composer.commandMenu", "Commands")}>
                      {slashItems.map(function (c) {
                        var on = command === c.id;
                        var keyboardActive = slashDraftOpen && slashItems[slashActiveIndex] && slashItems[slashActiveIndex].id === c.id;
                        return (
                          <button id={wbcCommandOptionId(c.id)} key={c.id} type="button" title={c.desc} aria-label={c.label + ": " + c.desc} className={"wbc-tools-command" + (on ? " active" : "") + (keyboardActive ? " keyboard-active" : "")} role="option" aria-selected={on || keyboardActive} onMouseEnter={function () { setSlashActiveIndex(slashItems.indexOf(c)); }} onClick={function () {
                            if (on) setCommand("");
                            else chooseSlashCommand(c);
                          }}>
                            <span className="wbc-tools-command-icon">{slashCommandIcon(c)}</span>
                            <span className="wbc-tools-command-copy"><span>{c.label}</span>{c.group && c.group !== "workflow" ? <small>/{c.id}</small> : null}</span>
                            {on ? <span className="wbc-tools-command-check">{WBC_ICONS.check}</span> : null}
                          </button>
                        );
                      })}
                    </div>
                  </section>
                </div>
              )}
            </span>
          )}
          <span className="wbc-composer-spacer" />{!compact && chatId ? <WbcComposerContextIndicator chat={chat} runtime={runtime} running={running} /> : null}
          {!compact && modelName ? (
            <span className="wbc-pop-anchor wbc-model-anchor" ref={modelPickerRef}>
              <button
                type="button"
                data-tour="chat_model_picker"
                className={"wbc-model-button" + (modelOpen ? " active" : "")}
                title={modelButtonLabel}
                aria-label={modelButtonLabel}
                aria-haspopup="menu"
                aria-expanded={modelOpen}
                disabled={running || awaitingAnswer}
                onClick={function () {
                  setModelOpen(!modelOpen);
                  setModelPanel("root");
                  setToolsOpen(false);
                }}
              >
                <span className="wbc-model-button-icon" aria-hidden="true">{WBC_ICONS.model}</span>
                <span className="wbc-model-button-name">{modelName}</span>
                {!agentManagedModels && effortLabel ? <span className={wbcEffortChipClass(effectiveBoostActive)}>{effortLabel}</span> : null}
                <span className="wbc-model-button-chevron">{WBC_ICONS.chevronDown}</span>
              </button>
              {modelOpen && !awaitingAnswer && (
                <div className="wbc-popmenu wbc-model-menu" role="menu">
                  {agentPickerEnabled && (
                    <div className={"wbc-model-acc" + (modelPanel === "agents" ? " open" : "")}>
                      <button type="button" className="wbc-model-menu-row" aria-expanded={modelPanel === "agents"} onClick={function () { setModelPanel(modelPanel === "agents" ? "root" : "agents"); }}>
                        <span className="wbc-model-menu-key"><span className="wbc-model-key-ico">{WBC_MODEL_MENU_ICONS.agent}</span><span>{wbcT("workbenchChat.agent", "Agent")}</span></span>
                        <span className="wbc-model-menu-value wbc-model-menu-agent-name">{effectiveAgentName}</span>
                        <span className="wbc-model-menu-chevron">{WBC_ICONS.chevronRight}</span>
                      </button>
                      <div className="wbc-model-acc-collapse"><div className="wbc-model-acc-inner"><div className="wbc-model-acc-list">
                        {agentBindingLocked ? (
                          <div className="wbc-agent-menu-note" role="status">
                            {wbcT("workbenchChat.agentLockedNote", "This conversation is bound to its Agent. Choose another Agent to continue in a new chat.")}
                          </div>
                        ) : null}
                        <div className="wbc-agent-menu-group">
                          <div className="wbc-agent-menu-group-title">{wbcT("workbenchChat.agentGroup.builtin", "Cyrene built-in")}</div>
                          {wbcComposerAgentRow({
                            key: "builtin",
                            agent: { installationId: WBC_BUILTIN_AGENT_INSTALLATION, agentId: WBC_BUILTIN_AGENT_ID, displayName: "Cyrene", builtin: true, installState: "installed", authState: "connected", runtimeState: "ready" },
                            active: effectiveAgent.installationId === WBC_BUILTIN_AGENT_INSTALLATION,
                            locked: false,
                            canPick: true,
                            onPick: function () {
                              var binding = wbcDefaultAgentBinding();
                              pickAgentBinding(binding);
                              setModelOpen(false); setModelPanel("root");
                            },
                            onOpen: onOpenAgentDetail,
                          })}
                        </div>
                        <div className="wbc-agent-menu-group">
                          <div className="wbc-agent-menu-group-title">{wbcT("workbenchChat.agentGroup.installed", "Installed Agents")}</div>
                          {agentOptions.filter(function (agent) { return !wbcIsBuiltinAgent(agent); }).map(function (agent) {
                            var availability = wbcAgentAvailability(agent);
                            var active = String(effectiveAgent.installationId || "") === String(agent.installationId || "");
                            return wbcComposerAgentRow({
                              key: String(agent.installationId || agent.agentId || ""),
                              agent: agent,
                              active: active,
                              locked: false,
                              availability: availability,
                              canPick: availability.state === "available",
                              onPick: function () {
                                var binding = {
                                  agent: { installationId: String(agent.installationId || "") },
                                  modelAccess: { mode: "agent_managed" },
                                };
                                pickAgentBinding(binding);
                                setModelOpen(false); setModelPanel("root");
                              },
                              onOpen: onOpenAgentDetail,
                            });
                          })}
                          {agentOptionsLoaded && agentOptions.filter(function (agent) { return !wbcIsBuiltinAgent(agent); }).length === 0 ? (
                            <div className="wbc-agent-menu-empty">{wbcT("workbenchChat.agentGroup.installedEmpty", "No installed Agents yet — install one from Extensions.")}</div>
                          ) : null}
                        </div>
                      </div></div></div>
                    </div>
                  )}
                  <div className={"wbc-model-acc" + (modelPanel === "models" && !modelLocked ? " open" : "")}>
                    <button type="button" className={"wbc-model-menu-row" + (modelLocked ? " locked" : "")} disabled={modelLocked} aria-disabled={modelLocked ? "true" : undefined} aria-expanded={modelPanel === "models" && !modelLocked} onClick={modelLocked ? undefined : function () { setModelPanel(modelPanel === "models" ? "root" : "models"); }}>
                      <span className="wbc-model-menu-key"><span className="wbc-model-key-ico">{WBC_MODEL_MENU_ICONS.model}</span><span>{wbcT("workbenchChat.model", "Model")}</span></span>
                      <span className="wbc-model-menu-value">{modelName}</span>
                      {!modelLocked ? <span className="wbc-model-menu-chevron">{WBC_ICONS.chevronRight}</span> : null}
                    </button>
                    <div className="wbc-model-acc-collapse"><div className="wbc-model-acc-inner"><div className="wbc-model-acc-list">
                      {modelLocked ? (
                        <div className="wbc-agent-menu-note" role="status">
                          {wbcT("workbenchChat.modelLockedNote", "This Agent does not support switching models after the first message.")}
                        </div>
                      ) : null}
                      {(agentManagedModels ? (agentModelConfig && agentModelConfig.options || []) : configuredModels).map(function (item) {
                        var id = String(agentManagedModels ? item.value || "" : item.id || item.model || "");
                        return (
                          <WbcModelOptionButton
                            key={id}
                            item={item}
                            agentManaged={agentManagedModels}
                            activeId={agentManagedModels ? agentModelValue : selectedModelId}
                            locked={modelLocked}
                            describe={wbcLocalizedModelDescription}
                            onSelect={commitModelChoice}
                          />
                        );
                      })}
                      {agentManagedModels && !agentConfigLoading && (!agentModelConfig || !(agentModelConfig.options || []).length) ? (
                        <div className="wbc-agent-menu-empty">{wbcT("workbenchChat.agentModelUnavailable", "This Agent did not provide model choices.")}</div>
                      ) : null}
                    </div></div></div>
                  </div>
                  {capReasoningEffort && supportedReasoningEfforts.length > 0 ? (
                    <WbcReasoningEffortSlider
                      efforts={supportedReasoningEfforts} chat={chat}
                      value={effectiveReasoningEffort}
                      boostEnabled={boostSupported}
                      boostActive={effectiveBoostActive}
                      boostAllowExternal={effectiveBoostAllowExternal}
                      onBoostChange={commitBoostChange}
                      onBoostExternalChange={!agentManagedModels ? commitBoostExternalChange : undefined}
                      onChange={commitEffortChange}
                    />
                  ) : (
                    <WbcBoostOnlyControl
                      boostEnabled={boostSupported}
                      boostActive={effectiveBoostActive}
                      boostAllowExternal={effectiveBoostAllowExternal}
                      onBoostChange={commitBoostChange}
                      onBoostExternalChange={!agentManagedModels ? commitBoostExternalChange : undefined}
                    />
                  )}
                  {permissionModeVisible && (
                    <WbcPermissionModeControl
                      agentDefined={permissionAgentDefined}
                      modes={translatedModes}
                      mode={mode}
                      currentMode={currentMode}
                      onChange={function (nextMode) { setMode(nextMode); }}
                    />
                  )}
                </div>
              )}
            </span>
          ) : null}
          {!compact && capText && !duplexVoiceButton && voiceSnapshot.status.asr_ready ? (
            <button
              type="button"
              data-tour="chat_voice"
              className={"wbc-composer-icon wbc-voice-input" + (voicePhase ? " " + voicePhase : "")}
              onClick={toggleVoiceInput}
              disabled={awaitingAnswer || voicePhase === "starting" || voicePhase === "transcribing"}
              title={voicePhase === "recording"
                ? (voiceSnapshot.status.auto_stop_on_silence !== false
                    ? wbcT("workbenchChat.voiceInputAutoStop", "Recording · pauses automatically start recognition")
                    : wbcT("workbenchChat.voiceInputStop", "Stop recording"))
                : voicePhase === "starting"
                  ? wbcT("workbenchChat.voiceInputStarting", "Accessing microphone…")
                  : voicePhase === "transcribing"
                  ? wbcT("workbenchChat.voiceTranscribing", "Recognizing speech…")
                  : wbcT("workbenchChat.voiceInputStart", "Voice input")}
              aria-label={voicePhase === "recording"
                ? wbcT("workbenchChat.voiceInputStop", "Stop recording")
                : wbcT("workbenchChat.voiceInputStart", "Voice input")}
              aria-pressed={voicePhase === "recording"}
              aria-busy={voicePhase === "starting" || voicePhase === "transcribing"}
            >
              {voicePhase === "starting" || voicePhase === "transcribing"
                ? <span className="wb-spinner small" />
                : ComposerBrowserIcon ? <ComposerBrowserIcon name="microphone" size={16} /> : null}
            </button>
          ) : null}
          {!compact && duplexVoiceButton ? duplexVoiceButton : null}
          <button
            ref={sendButtonRef}
            type="button"
            className={"wbc-send" + (showStopButton ? " stop" : "")}
            onClick={running && !hasRuntimeGuidance ? onInterrupt : submit}
            disabled={sendDisabled}
            title={running
              ? (hasRuntimeGuidance
                  ? wbcT("workbenchChat.sendGuidance", "Send guidance")
                  : showStopButton
                    ? wbcT("workbenchChat.stop", "Stop")
                    : wbcT("workbenchChat.capability.waitForAgent", "Waiting for the Agent to finish…"))
              : wbcT("workbenchChat.send", "Send")}
            aria-label={running
              ? (hasRuntimeGuidance
                  ? wbcT("workbenchChat.sendGuidance", "Send guidance")
                  : showStopButton
                    ? wbcT("workbenchChat.stop", "Stop")
                    : wbcT("workbenchChat.capability.waitForAgent", "Waiting for the Agent to finish…"))
              : wbcT("workbenchChat.send", "Send")}
          >
            {showStopButton ? WBC_ICONS.stop : WBC_ICONS.send}
          </button>
        </div>
      </div>
    </div>
  );
}

// Shared with the quick-chat surface (workbench-quick-chat.jsx), which renders
// the exact same composer (attachments, commands, permission mode, IME-safe
// send) rather than forking a second input box.
// Also shared with the quick-chat surface so its transcript renders with the
// exact same message cards (tool-call traces, agent files, attachments, the live
// "thinking/calling tools" card) as the main conversation instead of a
// simplified text bubble. They are self-contained (only module-level helpers +
// optional callbacks), so the quick-chat window can mount them standalone.
// Clears a persisted draft + attachments for one chat in a given namespace.
// The quick-chat window keeps its draft on a failed send (clearOnSend=false),
// so it calls this on success to wipe the namespaced draft before remounting.
function wbcClearComposerDraft(chatId, ns) {
  wbcSaveDraft(chatId, "", ns);
  wbcSaveAttachments(chatId, [], ns);
}

// Context picker popup controls now live directly in WbcComposer's single tools menu.

// ---------------------------------------------------------------------------
// Branch tree (fork lineage navigator)
// ---------------------------------------------------------------------------

// Resolve the fork lineage the active chat belongs to. Walks up
// forkedFromChatId to the lineage root, then confirms the lineage spans more
// than one chat (a lone conversation has no branches to show). Returns
// { root, byId, children } or null when there's nothing to draw.
function wbcBranchLineage(chats, activeChatId) {
  if (!activeChatId || !Array.isArray(chats) || !chats.length) return null;
  var byId = {};
  chats.forEach(function (c) { if (c && c.id) byId[c.id] = c; });
  var active = byId[activeChatId];
  if (!active) return null;
  var children = {};
  chats.forEach(function (c) {
    var parent = c && c.forkedFromChatId;
    if (parent && byId[parent]) (children[parent] = children[parent] || []).push(c);
  });
  Object.keys(children).forEach(function (key) {
    children[key].sort(function (a, b) {
      return String(a.createdAt || "").localeCompare(String(b.createdAt || ""));
    });
  });
  // Climb to the lineage root (a missing/deleted parent terminates the walk).
  var root = active;
  var guard = 0;
  while (root.forkedFromChatId && byId[root.forkedFromChatId] && guard < 500) {
    root = byId[root.forkedFromChatId];
    guard += 1;
  }
  var size = 0;
  (function count(node) {
    size += 1;
    (children[node.id] || []).forEach(count);
  })(root);
  if (size < 2) return null;
  return { root: root, byId: byId, children: children };
}

// Flatten a lineage into render rows via DFS. Each chat is a vertical lane at
// its depth: a head row (root start or fork divergence) and, once it has a
// reply, a tip row (its latest message). Children nest between the two at
// depth+1. Per-row line flags drive the connectors so the lane stays unbroken:
//   lineDown — own column runs from the dot to the row bottom (head with more
//              below it); lineUp — own column runs from the top into the dot
//              (tip closing the lane); elbow — horizontal join from the parent
//              column (only a fork head taps its parent's trunk).
function wbcBranchRows(lineage) {
  if (!lineage) return [];
  var rows = [];
  (function walk(chat, depth, isRoot) {
    var children = lineage.children[chat.id] || [];
    var head = isRoot
      ? String(chat.firstMessage || chat.preview || "")
      : String(chat.forkMessage || chat.firstMessage || chat.preview || "");
    var tip = String(chat.preview || "");
    // A branch with no reply yet has tip === head; render only the head node.
    var hasTip = !!(tip && tip !== head);
    var hasKids = children.length > 0;
    rows.push({
      chatId: chat.id, kind: isRoot ? "root" : "fork", depth: depth,
      text: head, title: chat.title, isHead: true,
      lineUp: false, lineDown: hasTip || hasKids, elbow: depth > 0,
    });
    children.forEach(function (child) { walk(child, depth + 1, false); });
    if (hasTip) {
      rows.push({
        chatId: chat.id, kind: "tip", depth: depth,
        text: tip, title: chat.title, isHead: false,
        lineUp: true, lineDown: false, elbow: false,
      });
    }
  })(lineage.root, 0, true);
  return rows;
}

// Connector segments for one compact Git-style row. Each depth gets a narrow
// lane; the root lane uses the source-control blue while nested lanes use the
// Workbench accent. Keeping the tone on each segment lets a fork stay readable
// without adding cards, badges, or other decoration around the row.
function wbcBranchConnectors(row) {
  var U = 14, CY = 28, BASE = 14, CURVE_W = 14, CURVE_H = 24, d = row.depth;
  function cx(col) { return col * U + BASE; }
  function tone(col) { return col === 0 ? "main-lane" : "fork-lane"; }
  var segs = [];
  for (var c = 0; c < d; c += 1) {
    segs.push({ cls: "v " + tone(c), style: { left: cx(c) + "px", top: 0, bottom: 0 } });
  }
  if (row.lineDown) segs.push({ cls: "v " + tone(d), style: { left: cx(d) + "px", top: CY + "px", bottom: 0 } });
  if (row.lineUp) segs.push({ cls: "v " + tone(d), style: { left: cx(d) + "px", top: 0, height: CY + "px" } });
  if (row.elbow) {
    var nodeX = cx(d), parentX = cx(d - 1);
    var curveWidth = Math.min(CURVE_W, nodeX - parentX);
    var straightWidth = nodeX - curveWidth - parentX;
    if (straightWidth > 0) {
      segs.push({ cls: "h fork-lane", style: { left: parentX + "px", top: (CY - CURVE_H) + "px", width: (straightWidth + 1) + "px" } });
    }
    segs.push({
      cls: "arc fork-lane",
      style: {
        left: (nodeX - curveWidth) + "px",
        top: (CY - CURVE_H) + "px",
        width: curveWidth + "px",
        height: CURVE_H + "px",
      },
    });
  }
  return segs;
}

function wbcBranchKindLabel(kind) {
  if (kind === "root") return wbcT("workbenchChat.branchStart", "Start");
  if (kind === "tip") return wbcT("workbenchChat.branchEnd", "Latest");
  return wbcT("workbenchChat.branchFork", "Branch");
}

function wbcBrowserStateForChat(chatId) {
  var id = String(chatId || "").trim();
  if (!id) return {};
  var dataState = workbenchServices.data().state;
  var byChat = dataState.browserByChat || {};
  if (byChat[id]) return byChat[id];
  var browser = dataState.browser || {};
  var browserSessionId = String(browser.sessionId || browser.chatId || "").trim();
  return browserSessionId && browserSessionId === id ? browser : {};
}

// Right-panel tab rendering the fork lineage as a node-and-line tree. Clicking
// a node switches to that branch; the active chat's nodes stay highlighted.

export { WbcComposer, wbcBranchConnectors, wbcBranchKindLabel, wbcBranchLineage, wbcBranchRows, wbcBrowserStateForChat, wbcClearComposerDraft, wbcNormalizeContextActivations, wbcParseSlashCommandText }
