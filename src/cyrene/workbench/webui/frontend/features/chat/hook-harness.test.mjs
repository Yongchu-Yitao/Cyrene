import vm from 'node:vm'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import { createLruRecord } from '../../shared/runtime/lru-cache.mjs'

// Run effects, dependency changes and cleanup in order, with batched rerenders.
// Storage/network are controlled boundaries; the Hook code is the real module.
export function harness(file, extras = {}) {
  const slots = [], pending = [], listeners = new Map(), timers = new Map();
  let index = 0, dirty = false, nextTimer = 0, render, result;
  const eventTarget = {
    addEventListener(name, fn) { listeners.set(name, fn); },
    removeEventListener(name, fn) { if (listeners.get(name) === fn) listeners.delete(name); },
    setTimeout(fn) { timers.set(++nextTimer, fn); return nextTimer; },
    clearTimeout(id) { timers.delete(id); },
  };
  const dependencies = {
    createLruRecord,
    useWbcState(initial) {
      const i = index++;
      if (!slots[i]) slots[i] = {value: typeof initial === 'function' ? initial() : initial};
      slots[i].setter ||= update => {
        const value = typeof update === 'function' ? update(slots[i].value) : update;
        if (!Object.is(value, slots[i].value)) { slots[i].value = value; dirty = true; }
      };
      return [slots[i].value, slots[i].setter];
    },
    useWbcMemo(factory, deps) {
      const i=index++, old=slots[i];
      if (!old || deps.some((v,j)=>!Object.is(v,old.deps[j]))) slots[i]={deps,value:factory()};
      return slots[i].value;
    },
    useWbcRef(current) { const i = index++; return slots[i] ||= {current}; },
    useWbcEffect(effect, deps) {
      const i = index++, old = slots[i];
      if (!old || !deps || deps.some((v, j) => !Object.is(v, old.deps?.[j]))) {
        pending.push(() => { old?.cleanup?.(); slots[i] = {deps, cleanup: effect()}; });
      }
    },
    wbcT: (_key, fallback) => fallback,
    ...extras,
  };
  dependencies.useWbcCallback = (callback, deps) => dependencies.useWbcMemo(() => callback, deps);
  dependencies.useWbcLayoutEffect ||= dependencies.useWbcEffect;
  const context = {module:{exports:{}}, require: () => dependencies, window:eventTarget, React:extras.React,
    document:{...eventTarget, visibilityState:'visible'}, AbortController, localStorage:extras.localStorage};
  if (!dependencies.isPermissionQuestion) {
    const behaviorContext = {...context, module:{exports:{}}};
    const behaviorSrc = readFileSync(new URL("./behavior.mjs", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(behaviorSrc, {loader:"js", format:"cjs"}).code, behaviorContext);
    dependencies.PERMISSION_QUESTION_KINDS = behaviorContext.module.exports.PERMISSION_QUESTION_KINDS;
    dependencies.isPermissionQuestionKind = behaviorContext.module.exports.isPermissionQuestionKind;
    dependencies.isPermissionQuestion = behaviorContext.module.exports.isPermissionQuestion;
  }
  if (!dependencies.wbcDisplayReasoningText) {
    const timelineContext = {...context, module:{exports:{}}};
    const timelineSrc = readFileSync(new URL("./trace-timeline.mjs", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(timelineSrc, {loader:"js", format:"cjs"}).code, timelineContext);
    dependencies.wbcDisplayReasoningText = timelineContext.module.exports.wbcDisplayReasoningText;
    if (!dependencies.wbcTraceTimelineItems) dependencies.wbcTraceTimelineItems = timelineContext.module.exports.wbcTraceTimelineItems;
  }
  if (!dependencies.ensurePickerItems) {
    const pickerContext = {...context, module:{exports:{}}};
    const pickerSrc = readFileSync(new URL("./split-picker-helpers.mjs", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(pickerSrc, {loader:"js", format:"cjs"}).code, pickerContext);
    Object.assign(dependencies, pickerContext.module.exports);
  }
  if (file.endsWith("assistant-chat.jsx") && !dependencies.useHistoryWindow) {
    const historyContext = {...context, module:{exports:{}}};
    const source = readFileSync(new URL("./history-window.jsx", import.meta.url), "utf8");
    dependencies.CHAT_HISTORY_PAGE_SIZE = 64;
    vm.runInNewContext(transformSync(source, {loader:"jsx", format:"cjs"}).code, historyContext);
    dependencies.useHistoryWindow = historyContext.module.exports.useHistoryWindow;
  }
  if (file.endsWith("assistant-duplex-voice.jsx") && !dependencies.createAdaptiveSpeechDetector) {
    const vadContext = {...context, module:{exports:{}}};
    const vadSrc = readFileSync(new URL("./assistant-duplex-vad.mjs", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(vadSrc, {loader:"js", format:"cjs"}).code, vadContext);
    Object.assign(dependencies, vadContext.module.exports);
  }
  if (file.endsWith("assistant-chat.jsx") && !dependencies.useAssistantDuplex) {
    if (!dependencies.WbcVoice) dependencies.WbcVoice = { subscribe: () => () => {}, stop: () => {} };
    if (!dependencies.wbLiveStatus) dependencies.wbLiveStatus = { acquire: () => () => {} };
    if (!dependencies.WBC_ICONS) dependencies.WBC_ICONS = { copy: null, check: null, x: null };
    if (!dependencies.wbcFormatTime) dependencies.wbcFormatTime = () => "";
    if (!dependencies.wbcRenderMarkdown) dependencies.wbcRenderMarkdown = (text) => String(text || "");
    const stateContext = {...context, module:{exports:{}}};
    const stateSrc = readFileSync(new URL("./assistant-duplex-state.mjs", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(stateSrc, {loader:"js", format:"cjs"}).code, stateContext);
    Object.assign(dependencies, stateContext.module.exports);
    const vadContext = {...context, module:{exports:{}}};
    const vadSrc = readFileSync(new URL("./assistant-duplex-vad.mjs", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(vadSrc, {loader:"js", format:"cjs"}).code, vadContext);
    Object.assign(dependencies, vadContext.module.exports);
    const voiceContext = {...context, module:{exports:{}}};
    const voiceSrc = readFileSync(new URL("./assistant-duplex-voice.jsx", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(voiceSrc, {loader:"jsx", format:"cjs"}).code, voiceContext);
    Object.assign(dependencies, voiceContext.module.exports);
    const duplexContext = {...context, module:{exports:{}}};
    const duplexSrc = readFileSync(new URL("./assistant-duplex.jsx", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(duplexSrc, {loader:"jsx", format:"cjs"}).code, duplexContext);
    dependencies.useAssistantDuplex = duplexContext.module.exports.useAssistantDuplex;
    dependencies.AssistantDuplexSideReplies = duplexContext.module.exports.AssistantDuplexSideReplies;
    dependencies.AssistantDuplexVoiceButton = duplexContext.module.exports.AssistantDuplexVoiceButton;
  }
  if (file.endsWith("assistant-chat.jsx") && !dependencies.useWbcMessageActionsController) {
    if (context.React && typeof context.React.createContext !== "function") {
      context.React.createContext = (defaultValue) => ({ Provider: "MessageActionsProvider", _defaultValue: defaultValue });
    }
    if (context.React && typeof context.React.useContext !== "function") {
      context.React.useContext = (ctx) => ctx?._defaultValue;
    }
    if (!dependencies.WbcMessageAttachment) dependencies.WbcMessageAttachment = "WbcMessageAttachment";
    if (!dependencies.useChatSkillReminder) {
      dependencies.useChatSkillReminder = () => ({
        canSaveSkill: false,
        onRequestSaveSkill: () => {},
        onDismissSkillReminder: () => {},
        isSkillReminderEligible: () => false,
        saveSkillModal: null,
      });
    }
    if (!dependencies.clampMenuPosition) {
      const fcmContext = {...context, module:{exports:{}}};
      const fcmSrc = readFileSync(new URL("../../shared/file-context-menu/model.mjs", import.meta.url), "utf8");
      vm.runInNewContext(transformSync(fcmSrc, {loader:"js", format:"cjs"}).code, fcmContext);
      Object.assign(dependencies, fcmContext.module.exports);
    }
    const actionsContext = {...context, module:{exports:{}}};
    const actionsSrc = readFileSync(new URL("./message-actions.jsx", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(actionsSrc, {loader:"jsx", format:"cjs"}).code, actionsContext);
    dependencies.WbcMessageActionsContext = actionsContext.module.exports.WbcMessageActionsContext;
    dependencies.useWbcMessageActionsController = actionsContext.module.exports.useWbcMessageActionsController;
  }
  if ((file.endsWith("split-pane.jsx") || file.endsWith("context-panel.jsx") || file.endsWith("conversation-panel-ui.jsx")) && !dependencies.wbcContextRingColors) {
    const indicatorContext = {...context, module:{exports:{}}};
    const indicatorSrc = readFileSync(new URL("./context-indicator.mjs", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(indicatorSrc, {loader:"js", format:"cjs"}).code, indicatorContext);
    Object.assign(dependencies, indicatorContext.module.exports);
  }
  if ((file.endsWith("split-pane.jsx") || file.endsWith("context-panel.jsx")) && !dependencies.useWbcAnimatedPresence) {
    const panelUiContext = {...context, module:{exports:{}}};
    const panelUiSrc = readFileSync(new URL("./conversation-panel-ui.jsx", import.meta.url), "utf8");
    vm.runInNewContext(transformSync(panelUiSrc, {loader:"jsx", format:"cjs"}).code, panelUiContext);
    Object.assign(dependencies, panelUiContext.module.exports);
  }
  vm.runInNewContext(transformSync(readFileSync(new URL(file, import.meta.url),'utf8'),{loader:'jsx',format:'cjs'}).code,context);
  function flush() {
    for(let turn=0;turn<30;turn++) {
      dirty=false; index=0; result=render(context.module.exports, dependencies);
      for(const effect of pending.splice(0)) effect();
      if(!dirty) return result;
    }
    throw Error('Hook did not settle');
  }
  return {run(fn) { render=fn; return flush(); }, flush, timers, listeners, context,
    unmount() { for(const slot of slots) slot?.cleanup?.(); },
    get value() { return result; },
  };
}
