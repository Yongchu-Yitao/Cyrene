import { legacyCardReply } from "./markdown-card-references.mjs"
import { WbcInlinePluginView } from "./inline-plugin-view.jsx"
import { wbcProjectRuntimeTranscript, wbcProjectTranscript } from "./runtime-timeline.jsx"
import { openDoctor } from "../doctor/doctor.jsx"
import { failureScope } from '../doctor/failure-scope.mjs'
import { presentConversationMessages } from './message-presentation.mjs'
import { workbenchServices } from "../../shared/runtime/services.jsx"
import { WBC_ICONS, WBC_SIDE_TAB_ICONS, useWbcCallback, useWbcEffect, useWbcLayoutEffect, useWbcMemo, useWbcRef, useWbcState, wbcAttachmentTypeLabel, wbcBrowserAvoidancePlan, wbcBrowserFullscreenStatusText, wbcBrowserPageTitle, wbcBrowserTabPickerPayload, wbcBrowserTabPickerToggleIsDebounced, wbcResetBrowserTabPickerDebounce, wbcSyncNativeTabPickerResult, wbcBrowserWindowTitle, wbcCapabilityEnabled, wbcCapabilityStatus, wbcChatAgent, wbcClampBrowserWindowFrame, wbcConversationTabAtPoint, wbcHasAgentCapabilitySnapshot, wbcHasChatDrag, wbcIsBuiltinAgent, wbcKeepBrowserWindowClearOfComposer, wbcLoadBrowserWindowFrame, wbcMergeChronologicalMessages, wbcNotifyBrowserLayoutChanged, wbcNotifyBrowserWindowInteraction, wbcNotifyResourceShelfPointerDrag, wbcSyncResourceShelfPointerDrag, wbcPointInsideResourceShelf, wbcReadChatDrag, wbcReconcileLiveUserMessages, wbcRuntimeSegmentMessages, wbcRuntimeTimelineMessages, wbcSaveBrowserWindowFrame, wbcT, wbcTraceDedupeKey } from "../../workbench-chat.jsx"
import { WbcActivityGroup, WbcActivityGroupBoundary, WbcAgentNotification, WbcAssistantMessage, WbcContinuationIndicator, WbcErrorNotice, WbcLiveActivityCard, WbcLiveMessage, WbcModelStatusMessage, WbcQuestionPrompt, WbcUserMessage, wbcGroupConsecutiveActivityMessages, wbcIsActivityMessage } from "./messages.jsx"
import { WbcMessageActionsProvider } from "./message-actions.jsx"
var WbcHistoryActivityGroup = WbcActivityGroupBoundary || WbcActivityGroup;
import { WbcComposer } from "./composer.jsx"
import { renderBoostTimelineItem, useBoostTimeline } from "../boost/boost-deck.jsx"
import { WbcConversationNavigator } from "./conversation-navigator.jsx"
import { useHistoryWindow } from "./history-window.jsx"
import { useMainTranscriptResize } from "./transcript-resize-hooks.jsx"
import { WbcBrowserRestoreButton, wbcBrowserPictureInPictureAvailable, wbcBrowserPresentationMode, wbcBrowserRestoreIfAvailable, wbcBrowserTitlebarActions, wbcBrowserTitlebarHandlers } from "../../shared/browser/presentation.jsx"

import { WbcSideChatSelectionMenu, useSideChatSelection, wbcSelectionTextRect } from "../side-chat/side-chat-selection.jsx"
import { permissionOptionLabel } from "./behavior.mjs"

export { wbcBrowserPictureInPictureAvailable, wbcBrowserPresentationMode };

function useWbcFullscreenReplyEffects(options) {
  useWbcEffect(function () {
    options.clearFinalReplyTimer();
    options.setDraft("");
    options.setStatusRequested(false);
    options.setSubmitting(false);
    options.setFinalReply("");
    options.replyBaselineRef.current = String(options.latestAssistantReplyId || "");
    return options.clearFinalReplyTimer;
  }, [options.effectiveMode, options.browserSessionId]);

  useWbcEffect(function () {
    if (options.effectiveMode !== "maximized" || !options.statusRequested) return undefined;
    if (options.running || options.submitting || options.finalReply) return undefined;
    var replyId = String(options.latestAssistantReplyId || "");
    var replyText = String(options.latestAssistantReplyText || "").replace(/\s+/g, " ").trim();
    if (replyText && replyId && replyId !== options.replyBaselineRef.current) {
      options.setFinalReply(replyText);
      options.clearFinalReplyTimer();
      options.finalReplyTimerRef.current = setTimeout(function () {
        options.finalReplyTimerRef.current = null;
        options.setFinalReply("");
        options.setStatusRequested(false);
      }, 5000);
      return undefined;
    }
    var settleTimer = setTimeout(function () { options.setStatusRequested(false); }, 1200);
    return function () { clearTimeout(settleTimer); };
  }, [options.effectiveMode, options.running, options.submitting, options.statusRequested, options.finalReply, options.latestAssistantReplyId, options.latestAssistantReplyText]);
}

function wbcNativeChatOverlayColors() {
  var paletteNode = document.querySelector(".workbench-shell") || document.documentElement;
  var rootStyles = getComputedStyle(paletteNode);
  function color(name, fallback) {
    return String(rootStyles.getPropertyValue(name) || "").trim() || fallback;
  }
  return {
    line: color("--wb-line-2", "#d8dce4"),
    panel: color("--wb-card-bg-strong", "#ffffff"),
    text: color("--wb-text", "#17191d"),
    muted: color("--wb-muted", "#6f737b"),
    faint: color("--wb-faint", "#9297a1"),
    accent: color("--wb-accent", "#6d5dfc"),
    "accent-text": color("--wb-accent-text", "#ffffff"),
    green: color("--wb-green", "#1f9d57"),
    red: color("--wb-red", "#d84848"),
  };
}

function useWbcNativeChatOverlayEffects(options) {
  useWbcEffect(function () {
    if (!options.hasNative || typeof options.bridge.onChatOverlayAction !== "function") return undefined;
    return options.bridge.onChatOverlayAction(function (action) {
      if (!action || String(action.sessionId || "") !== String(options.sessionId || "")) return;
      if (options.mode !== "maximized") return;
      if (action.type === "stop") {
        if (options.running && options.onInterrupt) options.onInterrupt();
        return;
      }
      options.sendText(action.text || "");
    });
  }, [options.hasNative, options.sessionId, options.mode, options.running, options.onSend, options.onGuidance, options.onInterrupt]);

  useWbcEffect(function () {
    if (!options.hasNative) return undefined;
    var frameId = 0;
    function refreshTheme() {
      if (frameId) return;
      frameId = requestAnimationFrame(function () {
        frameId = 0;
        options.setThemeRevision(function (value) { return value + 1; });
      });
    }
    var observer = typeof MutationObserver === "function" ? new MutationObserver(refreshTheme) : null;
    if (observer) observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "style"] });
    window.addEventListener("cyrene-tweak-theme-change", refreshTheme);
    window.addEventListener("cyrene-tweak-accent-change", refreshTheme);
    return function () {
      if (frameId) cancelAnimationFrame(frameId);
      if (observer) observer.disconnect();
      window.removeEventListener("cyrene-tweak-theme-change", refreshTheme);
      window.removeEventListener("cyrene-tweak-accent-change", refreshTheme);
    };
  }, [options.hasNative]);

  useWbcEffect(function () {
    if (!options.hasNative) return;
    options.bridge.setChatOverlay({
      sessionId: options.sessionId || "", visible: options.visible && options.mode === "maximized",
      running: !!options.running, showStatus: options.statusVisible, statusText: options.statusText,
      statusComplete: !!options.completedReply,
      placeholder: wbcT("workbenchChat.browserChatPlaceholder", "Tell Agent what to do in the browser…"),
      placeholderRunning: wbcT("workbenchChat.browserChatPlaceholderRunning", "Add an instruction…"),
      sendLabel: wbcT("workbenchChat.send", "Send"), guideLabel: wbcT("workbenchChat.sendGuidance", "Send guidance"),
      stopLabel: wbcT("workbenchChat.stop", "Stop"), colors: wbcNativeChatOverlayColors(),
    }).catch(function () {});
  }, [options.hasNative, options.sessionId, options.visible, options.mode, options.running, options.statusVisible, options.statusText, options.completedReply, options.themeRevision]);

  useWbcEffect(function () {
    if (!options.hasNative) return undefined;
    return function () { options.bridge.setChatOverlay({ sessionId: options.sessionId || "", visible: false }).catch(function () {}); };
  }, [options.hasNative, options.sessionId]);
}

function useWbcFullscreenBrowserChat({ browserBridge, browserSessionId, effectiveMode, hasNativeChatOverlay, latestAssistantReplyId, latestAssistantReplyText, onGuidance, onInterrupt, onSend, running, runtime, visible }) {
  var [draft, setDraft] = useWbcState("");
  var [fullscreenStatusRequested, setFullscreenStatusRequested] = useWbcState(false);
  var [fullscreenSubmitting, setFullscreenSubmitting] = useWbcState(false);
  var [fullscreenFinalReply, setFullscreenFinalReply] = useWbcState("");
  var [themeRevision, setThemeRevision] = useWbcState(0);
  var finalReplyTimerRef = useWbcRef(null);
  var replyBaselineRef = useWbcRef("");
  var savedReply = !running && !fullscreenSubmitting
    && String(latestAssistantReplyId || "")
    && String(latestAssistantReplyId || "") !== replyBaselineRef.current
    ? String(latestAssistantReplyText || "").replace(/\s+/g, " ").trim()
    : "";
  var completedReply = fullscreenFinalReply || savedReply;
  var statusVisible = effectiveMode === "maximized"
    && fullscreenStatusRequested
    && (!!running || fullscreenSubmitting || !!completedReply);
  var statusText = completedReply || wbcBrowserFullscreenStatusText(runtime);

  function clearFinalReplyTimer() {
    if (!finalReplyTimerRef.current) return;
    clearTimeout(finalReplyTimerRef.current);
    finalReplyTimerRef.current = null;
  }

  function sendText(value) {
    var text = String(value || "").trim();
    if (!text) return;
    var wasRunning = !!running;
    clearFinalReplyTimer();
    replyBaselineRef.current = String(latestAssistantReplyId || "");
    setFullscreenFinalReply("");
    setFullscreenStatusRequested(true);
    setFullscreenSubmitting(true);
    var request;
    try {
      request = wasRunning && onGuidance
        ? onGuidance(text)
        : (onSend ? onSend({ message: text, attachments: [], command: "" }) : null);
    } catch (error) {
      if (!hasNativeChatOverlay) setDraft(text);
      setFullscreenStatusRequested(false);
      setFullscreenSubmitting(false);
      return;
    }
    Promise.resolve(request).catch(function () {
      if (!hasNativeChatOverlay) setDraft(text);
      setFullscreenStatusRequested(false);
    }).finally(function () {
      setFullscreenSubmitting(false);
    });
  }

  function submit(event) {
    if (event) event.preventDefault();
    var text = String(draft || "").trim();
    if (!text) {
      if (running && onInterrupt) onInterrupt();
      return;
    }
    setDraft("");
    sendText(text);
  }

  useWbcFullscreenReplyEffects({
    browserSessionId: browserSessionId, clearFinalReplyTimer: clearFinalReplyTimer,
    effectiveMode: effectiveMode, finalReply: fullscreenFinalReply, finalReplyTimerRef: finalReplyTimerRef,
    latestAssistantReplyId: latestAssistantReplyId, latestAssistantReplyText: latestAssistantReplyText,
    replyBaselineRef: replyBaselineRef, running: running, setDraft: setDraft,
    setFinalReply: setFullscreenFinalReply, setStatusRequested: setFullscreenStatusRequested,
    setSubmitting: setFullscreenSubmitting, statusRequested: fullscreenStatusRequested,
    submitting: fullscreenSubmitting,
  });

  useWbcNativeChatOverlayEffects({
    bridge: browserBridge, completedReply: completedReply, hasNative: hasNativeChatOverlay,
    mode: effectiveMode, onGuidance: onGuidance, onInterrupt: onInterrupt, onSend: onSend,
    running: running, sendText: sendText, sessionId: browserSessionId,
    setThemeRevision: setThemeRevision, statusText: statusText, statusVisible: statusVisible,
    themeRevision: themeRevision, visible: visible,
  });

  return {
    completedReply: completedReply,
    draft: draft,
    setDraft: setDraft,
    statusText: statusText,
    statusVisible: statusVisible,
    submit: submit,
  };
}

function useWbcFloatingBrowserTabEffects(options) {
  useWbcEffect(function () {
    var sessionId = String(options.sessionId || "");
    options.setNativeState(null);
    if (!options.visible || !sessionId || !options.bridge || typeof options.bridge.getState !== "function") return undefined;
    options.bridge.getState(sessionId).then(function (next) {
      if (next && String(next.sessionId || "") === sessionId) options.setNativeState(next);
    }).catch(function () {});
    if (typeof options.bridge.onState !== "function") return undefined;
    return options.bridge.onState(function (next) {
      if (next && String(next.sessionId || "") === sessionId) options.setNativeState(next);
    });
  }, [options.visible, options.sessionId]);

  useWbcEffect(function () {
    if (!options.hasNativePicker || typeof options.bridge.onTabPickerAction !== "function") return undefined;
    return options.bridge.onTabPickerAction(function (action) {
      if (!action || String(action.sessionId || "") !== String(options.sessionId || "") || action.variant !== "maximized") return;
      var nextVisible = action.visible === true;
      options.setPickerOpen(nextVisible);
      if (!nextVisible) wbcResetBrowserTabPickerDebounce(options.toggleAtRef);
    });
  }, [options.hasNativePicker, options.sessionId]);

  useWbcEffect(function () {
    if (!options.pickerOpen) return undefined;
    function closeOnOutsidePointer(event) {
      if (options.pickerRef.current && !options.pickerRef.current.contains(event.target)) {
        wbcResetBrowserTabPickerDebounce(options.toggleAtRef);
        options.setPicker(false);
      }
    }
    function closeOnWindowBlur() { wbcResetBrowserTabPickerDebounce(options.toggleAtRef); options.setPicker(false); }
    document.addEventListener("pointerdown", closeOnOutsidePointer);
    if (!options.hasNativePicker) window.addEventListener("blur", closeOnWindowBlur);
    return function () {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      if (!options.hasNativePicker) window.removeEventListener("blur", closeOnWindowBlur);
    };
  }, [options.pickerOpen, options.sessionId, options.hasNativePicker]);

  useWbcEffect(function () {
    if (options.visible && options.mode === "maximized") return undefined;
    options.setPicker(false);
    return undefined;
  }, [options.visible, options.mode, options.sessionId, options.hasNativePicker]);

  useWbcEffect(function () {
    if (!options.hasNativePicker) return undefined;
    return function () { options.bridge.setTabPicker(wbcBrowserTabPickerPayload(options.sessionId, false, "maximized")).catch(function () {}); };
  }, [options.hasNativePicker, options.sessionId]);
}

function useWbcFloatingBrowserTabs({ browserBridge, browserSessionId, effectiveMode, hasNativeTabPicker, visible, toggleAtRef }) {
  var pickerRef = useWbcRef(null);
  var pickerRequestIdRef = useWbcRef(0);
  var [nativeState, setNativeState] = useWbcState(null);
  var [pickerOpen, setPickerOpen] = useWbcState(false);

  function updateState(next) {
    if (next && next.ok !== false && String(next.sessionId || "") === String(browserSessionId || "")) {
      setNativeState(next);
    }
    return next;
  }

  function setMaximizedBrowserPicker(nextOpen) {
    var isVisible = nextOpen === true;
    setPickerOpen(isVisible);
    if (!hasNativeTabPicker) return;
    var anchorEl = pickerRef.current ? pickerRef.current.querySelector(".wbc-browser-maximized-picker") : null;
    wbcSyncNativeTabPickerResult(browserBridge.setTabPicker(wbcBrowserTabPickerPayload(browserSessionId, isVisible, "maximized", anchorEl)), pickerRequestIdRef, isVisible, setPickerOpen, toggleAtRef);
  }

  function selectMaximizedBrowserTab(tab) {
    if (!tab || !tab.id) return;
    setMaximizedBrowserPicker(false);
    if (browserBridge && typeof browserBridge.activateTab === "function") {
      browserBridge.activateTab({ sessionId: browserSessionId, tabId: tab.id }).then(updateState).catch(function () {});
    }
  }

  function refreshMaximizedBrowserTab(tab, event) {
    if (event) { event.preventDefault(); event.stopPropagation(); }
    if (!browserBridge || !tab || !tab.id || typeof browserBridge.reload !== "function") return;
    browserBridge.reload({ sessionId: browserSessionId, tabId: tab.id }).then(updateState).catch(function () {});
  }

  function toggleMaximizedBrowserMute(tab, event) {
    if (event) { event.preventDefault(); event.stopPropagation(); }
    if (!browserBridge || !tab || !tab.id || typeof browserBridge.setMuted !== "function") return;
    browserBridge.setMuted({ sessionId: browserSessionId, tabId: tab.id, muted: !tab.muted }).then(updateState).catch(function () {});
  }

  function closeMaximizedBrowserTab(tab, event) {
    if (event) { event.preventDefault(); event.stopPropagation(); }
    if (!browserBridge || !tab || !tab.id || typeof browserBridge.closeTab !== "function") return;
    browserBridge.closeTab({ sessionId: browserSessionId, tabId: tab.id }).then(function (next) {
      updateState(next);
      if (!next || !Array.isArray(next.tabs) || !next.tabs.length) setMaximizedBrowserPicker(false);
    }).catch(function () {});
  }

  useWbcFloatingBrowserTabEffects({
    bridge: browserBridge, hasNativePicker: hasNativeTabPicker, mode: effectiveMode,
    pickerOpen: pickerOpen, pickerRef: pickerRef, sessionId: browserSessionId,
    setNativeState: setNativeState, setPicker: setMaximizedBrowserPicker,
    setPickerOpen: setPickerOpen, toggleAtRef: toggleAtRef, visible: visible,
  });

  return {
    close: closeMaximizedBrowserTab,
    nativeState: nativeState,
    pickerOpen: pickerOpen,
    pickerRef: pickerRef,
    refresh: refreshMaximizedBrowserTab,
    select: selectMaximizedBrowserTab,
    setPicker: setMaximizedBrowserPicker,
    toggleMute: toggleMaximizedBrowserMute,
  };
}

function wbcMeasureBrowserSurfaceForMode(shellRef, targetMode) {
  var shell = shellRef.current;
  var host = targetMode === "pip" ? document.querySelector(".wbc-browser-movement-region") : shell && shell.parentElement;
  if (!shell || !host) return null;
  var measurementHost = targetMode === "maximized" ? document.body : host;
  var clone = shell.cloneNode(true);
  clone.className = "wbc-browser-window " + targetMode;
  clone.removeAttribute("style");
  clone.setAttribute("aria-hidden", "true");
  clone.style.visibility = "hidden";
  clone.style.pointerEvents = "none";
  clone.style.transition = "none";
  measurementHost.appendChild(clone);
  var surface = clone.querySelector(".browser-native-surface");
  var rect = surface && surface.getBoundingClientRect();
  clone.remove();
  if (!rect || rect.width <= 8 || rect.height <= 8) return null;
  return {
    x: rect.left, y: rect.top, width: rect.width, height: rect.height,
    borderRadius: 0, pageCornerRadius: targetMode === "pip" ? 8 : 0,
  };
}

class WbcBrowserModeTransition {
  constructor(shellRef, effectiveMode, browserBridge, browserSessionId, rafRef, timerRef, readyHandlerRef) {
    this.shellRef = shellRef;
    this.effectiveMode = effectiveMode;
    this.browserBridge = browserBridge;
    this.browserSessionId = browserSessionId;
    this.rafRef = rafRef;
    this.timerRef = timerRef;
    this.readyHandlerRef = readyHandlerRef;
  }

  cancel() {
    if (this.readyHandlerRef.current) {
      window.removeEventListener("workbench:browser-transition-target-ready", this.readyHandlerRef.current);
      this.readyHandlerRef.current = null;
    }
    if (this.rafRef.current) {
      cancelAnimationFrame(this.rafRef.current);
      this.rafRef.current = 0;
    }
    if (this.timerRef.current) {
      clearTimeout(this.timerRef.current);
      this.timerRef.current = null;
    }
  }

  runModeTransition(action, targetMode) {
    if (!action) return;
    this.cancel();
    if (targetMode === "pip" && this.effectiveMode === "maximized") {
      var restoreBounds = wbcMeasureBrowserSurfaceForMode(this.shellRef, "pip");
      var commitRestore = function () { action(); };
      if (window.ReactDOM && typeof window.ReactDOM.flushSync === "function") window.ReactDOM.flushSync(commitRestore);
      else commitRestore();
      if (restoreBounds && this.browserBridge && typeof this.browserBridge.setBounds === "function") {
        this.browserBridge.setBounds({
          ...restoreBounds, sessionId: this.browserSessionId, visible: true, forceVisible: true, zoomEnabled: true,
        }).catch(function () {});
      }
      this.rafRef.current = requestAnimationFrame(function () {
        this.rafRef.current = 0;
        wbcNotifyBrowserLayoutChanged();
        wbcNotifyBrowserWindowInteraction(false, "mode", this.browserSessionId);
      }.bind(this));
      return;
    }
    var started = false;
    var applyModeAfterPreview = function () {
      if (started) return;
      started = true;
      if (this.readyHandlerRef.current) {
        window.removeEventListener("workbench:browser-transition-target-ready", this.readyHandlerRef.current);
        this.readyHandlerRef.current = null;
      }
      if (this.timerRef.current) { clearTimeout(this.timerRef.current); this.timerRef.current = null; }
      var commitModeAndPreview = function () {
        action();
        window.dispatchEvent(new CustomEvent("workbench:browser-transition-commit-preview", { detail: { sessionId: this.browserSessionId } }));
      }.bind(this);
      if (window.ReactDOM && typeof window.ReactDOM.flushSync === "function") window.ReactDOM.flushSync(commitModeAndPreview);
      else commitModeAndPreview();
      this.rafRef.current = requestAnimationFrame(function () {
        this.rafRef.current = requestAnimationFrame(function () {
          this.rafRef.current = 0;
          wbcNotifyBrowserWindowInteraction(false, "mode", this.browserSessionId);
        }.bind(this));
      }.bind(this));
    }.bind(this);
    this.readyHandlerRef.current = function (event) {
      var detail = event && event.detail || {};
      if (String(detail.sessionId || "") !== String(this.browserSessionId || "")) return;
      applyModeAfterPreview();
    }.bind(this);
    window.addEventListener("workbench:browser-transition-target-ready", this.readyHandlerRef.current);
    wbcNotifyBrowserWindowInteraction(true, "mode", this.browserSessionId, {
      targetMode: targetMode || "", targetBounds: wbcMeasureBrowserSurfaceForMode(this.shellRef, targetMode || ""),
    });
    this.timerRef.current = setTimeout(applyModeAfterPreview, 1800);
  }
}

function useWbcBrowserModeTransition(shellRef, effectiveMode, browserBridge, browserSessionId) {
  var rafRef = useWbcRef(0);
  var timerRef = useWbcRef(null);
  var readyHandlerRef = useWbcRef(null);
  var transition = new WbcBrowserModeTransition(
    shellRef, effectiveMode, browserBridge, browserSessionId, rafRef, timerRef, readyHandlerRef
  );
  return {
    cancel: transition.cancel.bind(transition),
    run: transition.runModeTransition.bind(transition),
  };
}

// Workbench chat conversation and interactive prompts.
function measureMaximizedPickerWidth(sizer, btn) {
  if (!sizer) return 0;
  var raw = Math.ceil(sizer.getBoundingClientRect().width);
  if (raw <= 0) return 0;
  var bar = btn && btn.closest ? btn.closest(".wbc-browser-window-bar") : null;
  if (!bar) return Math.min(raw, 460);
  var cs = window.getComputedStyle(bar);
  var padX = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
  var actions = bar.querySelector(".wbc-browser-window-actions");
  var actionsW = actions ? Math.ceil(actions.getBoundingClientRect().width) : 0;
  var avail = Math.max(96, Math.floor(bar.clientWidth - padX - actionsW - 14));
  return Math.min(raw, 460, avail);
}

function WbcBrowserMaximizedPickerButton({ label, title, fullTitle, expanded, onClick }) {
  var btnRef = useWbcRef(null);
  var sizerRef = useWbcRef(null);
  var [pillWidth, setPillWidth] = useWbcState(0);

  useWbcLayoutEffect(function () {
    function measure() {
      var next = measureMaximizedPickerWidth(sizerRef.current, btnRef.current);
      if (next > 0) setPillWidth(function (cur) { return cur === next ? cur : next; });
    }
    measure();
    var ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro && sizerRef.current) ro.observe(sizerRef.current);
    var bar = btnRef.current && btnRef.current.closest ? btnRef.current.closest(".wbc-browser-window-bar") : null;
    if (ro && bar) ro.observe(bar);
    window.addEventListener("resize", measure);
    return function () {
      if (ro) ro.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [label, title]);

  return (
    <span className="wbc-browser-maximized-picker-host">
      <button
        ref={btnRef}
        type="button"
        className={"wbc-browser-maximized-picker" + (pillWidth > 0 ? " is-sized" : "")}
        style={pillWidth > 0 ? { width: pillWidth + "px" } : undefined}
        onClick={onClick}
        aria-expanded={expanded}
      >
        <span className="wbc-browser-window-title">
          <span className="wbc-browser-title-pill">{label}</span>
          <strong title={fullTitle}>{title}</strong>
        </span>
        <span className="wbc-browser-maximized-chevron" aria-hidden="true">{WBC_ICONS.chevronRight}</span>
      </button>
      <span ref={sizerRef} className="wbc-browser-maximized-picker-sizer" aria-hidden="true">
        <span className="wbc-browser-window-title">
          <span className="wbc-browser-title-pill">{label}</span>
          <strong>{title}</strong>
        </span>
        <span className="wbc-browser-maximized-chevron" />
      </span>
    </span>
  );
}

function WbcBrowserFloatingSurface({ browserState, browserSessionId, visible, mode, composerDocked, runtime, running, latestAssistantReplyId, latestAssistantReplyText, onSend, onGuidance, onInterrupt, onMaximize, onRestore, onTakeoverComplete }) {
  var shellRef = useWbcRef(null);
  var minimizedRef = useWbcRef(null);
  var frameRef = useWbcRef(null);
  var frameSessionRef = useWbcRef("");
  var composerDockedRef = useWbcRef(composerDocked === true);
  var preComposerDockFrameRef = useWbcRef(null);
  var composerDockRestoreTimerRef = useWbcRef(null);
  var previousVisibleRef = useWbcRef(visible);
  var pipRestoreGuardUntilRef = useWbcRef(0);
  var pipRestoreTimerRef = useWbcRef(null);
  var minimizedFrameRef = useWbcRef(null);
  var interactionRef = useWbcRef(null);
  var minimizedDragRef = useWbcRef(null);
  var suppressMinimizedClickRef = useWbcRef(false);
  var maximizedPickerToggleAtRef = useWbcRef(0);
  var [frame, setFrame] = useWbcState(null);
  var [minimizedFrame, setMinimizedFrame] = useWbcState(null);
  var browserBridge = window.cyrene && window.cyrene.browser;
  var browserPictureInPictureAvailable = wbcBrowserPictureInPictureAvailable(browserBridge);
  // Retire stale minimized modes; Android has no PiP surface and stays full-screen.
  var effectiveMode = wbcBrowserPresentationMode(mode, browserPictureInPictureAvailable);
  // Enter avoidance synchronously with the collapsed render. On reopening,
  // keep avoidance active through the panel's 500ms grid transition; the
  // effect below releases it only after the composer has finished shrinking.
  if (composerDocked) composerDockedRef.current = true;
  var FloatingBrowserIcon = workbenchServices.browser().Icon;
  var hasNativeChatOverlay = !!(browserBridge && typeof browserBridge.setChatOverlay === "function");
  var hasNativeTabPicker = !!(browserBridge && typeof browserBridge.setTabPicker === "function");
  var modeTransition = useWbcBrowserModeTransition(shellRef, effectiveMode, browserBridge, browserSessionId);

  function browserDragPayload() {
    return {
      kind: "browser",
      ownerSessionId: String(browserSessionId || ""),
      stableRef: String(browserSessionId || ""),
      title: String(displayActiveBrowserTab.title || wbcT("workbenchChat.browserWindowTitle", "Browser")),
      url: String(displayActiveBrowserTab.url || ""),
      tabId: String(displayActiveBrowserTab.id || displayBrowserState.activeTabId || ""),
      favicon: displayBrowserFavicon,
    };
  }

  function updateResourceShelfTarget(interaction, clientX, clientY) {
    if (!interaction || interaction.kind !== "drag") return false;
    interaction.lastClientX = clientX;
    interaction.lastClientY = clientY;
    var overShelf = wbcPointInsideResourceShelf(clientX, clientY);
    wbcSyncResourceShelfPointerDrag(interaction, overShelf);
    var conversationTarget = overShelf
      ? null
      : wbcConversationTabAtPoint(clientX, clientY, browserSessionId);
    var nextNode = conversationTarget && conversationTarget.node;
    if (interaction.targetChatNode !== nextNode) {
      if (interaction.targetChatNode) interaction.targetChatNode.classList.remove("resource-drop-target");
      interaction.targetChatNode = nextNode || null;
      if (interaction.targetChatNode) interaction.targetChatNode.classList.add("resource-drop-target");
    }
    interaction.targetChatId = conversationTarget ? conversationTarget.chatId : "";
    if (interaction.ghost) {
      interaction.ghost.classList.toggle("drop-ready", overShelf || !!interaction.targetChatId);
    }
    return overShelf || !!interaction.targetChatId;
  }

  function clearBrowserPointerDropTarget(interaction) {
    if (interaction && interaction.targetChatNode) {
      interaction.targetChatNode.classList.remove("resource-drop-target");
      interaction.targetChatNode = null;
      interaction.targetChatId = "";
    }
    if (interaction) interaction.shelfDragAnnounced = false;
    wbcNotifyResourceShelfPointerDrag(false, false);
  }

  function pinBrowserFromPointerInteraction(interaction) {
    if (!interaction || interaction.pinned || interaction.delivered) return false;
    if (interaction.targetChatId) {
      interaction.delivered = true;
      try {
        window.dispatchEvent(new CustomEvent("cyrene:copy-browser-to-chat", {
          detail: {
            targetChatId: interaction.targetChatId,
            resource: browserDragPayload(),
          },
        }));
      } catch (e) {}
      return true;
    }
    if (!interaction.overShelf) return false;
    interaction.pinned = true;
    try {
      window.dispatchEvent(new CustomEvent("cyrene:pin-topbar-resource", {
        detail: browserDragPayload(),
      }));
    } catch (e) {}
    return true;
  }

  function measuredFloatingFrame(node) {
    var area = node && node.parentElement;
    if (!node || !area) return null;
    var nodeRect = node.getBoundingClientRect();
    var areaRect = area.getBoundingClientRect();
    return {
      x: nodeRect.left - areaRect.left,
      y: nodeRect.top - areaRect.top,
      width: nodeRect.width,
      height: nodeRect.height,
    };
  }

  function measuredFrame() {
    return measuredFloatingFrame(shellRef.current);
  }

  function browserVerticalOffset(node) {
    if (!node) return 0;
    return parseFloat(node.style.getPropertyValue("--wbc-browser-pip-user-offset-y")) || 0;
  }

  function browserVerticalBounds(host) {
    if (!host) return { minY: 0, maxBottom: 0 };
    var hostRect = host.getBoundingClientRect();
    var maxBottom = host.clientHeight;
    var minY = 0;
    var pane = host.closest && host.closest(".wbc-pane-card");
    if (pane) {
      var paneRect = pane.getBoundingClientRect();
      maxBottom = Math.max(maxBottom, paneRect.bottom - hostRect.top);
      var page = pane.closest && pane.closest(".wbc-page");
      var sideCard = page && page.querySelector(":scope > .wbc-side .wbc-side-card");
      if (sideCard && !page.classList.contains("wbc-side-hidden")) minY = Math.max(0, sideCard.getBoundingClientRect().bottom + 12 - hostRect.top);
    }
    minY = Math.min(minY, maxBottom);
    return { minY: minY, maxBottom: maxBottom };
  }

  function commitFrame(next, area, anchorFrame, anchorOffset, customizeHeight) {
    var host = area || (shellRef.current && shellRef.current.parentElement);
    var node = shellRef.current;
    var measured = measuredFloatingFrame(node);
    if (!host || !node || !measured || !next) return;
    // The context-panel track owns horizontal geometry. User interaction only
    // changes the PiP's vertical position and height, so resizing the panel can
    // continue to update the browser width without fighting an inline frame.
    var verticalBounds = browserVerticalBounds(host);
    var availableHeight = Math.max(0, verticalBounds.maxBottom - verticalBounds.minY);
    var minimumHeight = Math.min(180, availableHeight || 180);
    var nextHeight = Math.min(
      Math.max(minimumHeight, Number(next.height) || measured.height),
      availableHeight || measured.height
    );
    var verticalFrame = {
      x: measured.x,
      y: Math.min(
        Math.max(verticalBounds.minY, Number(next.y) || 0),
        Math.max(verticalBounds.minY, verticalBounds.maxBottom - nextHeight)
      ),
      width: measured.width,
      height: nextHeight,
    };
    var clamped = verticalFrame;
    var constrained = composerDockedRef.current
      ? wbcKeepBrowserWindowClearOfComposer(clamped, host)
      : clamped;
    var anchor = anchorFrame || measured;
    var offset = Number.isFinite(anchorOffset) ? anchorOffset : browserVerticalOffset(node);
    // The CSS shell is bottom-anchored. Express the user's translation as a
    // bottom-edge delta so north resizing keeps the bottom fixed, south
    // resizing keeps the top fixed, and dragging moves both edges together.
    var nextOffset = offset
      + (constrained.y + constrained.height)
      - (anchor.y + anchor.height);
    var heightCustomized = customizeHeight === true || node.dataset.verticalHeightCustomized === "true";
    if (heightCustomized) {
      node.style.setProperty("--wbc-browser-pip-user-height", Math.round(constrained.height) + "px");
      node.dataset.verticalHeightCustomized = "true";
    } else {
      node.style.removeProperty("--wbc-browser-pip-user-height");
      delete node.dataset.verticalHeightCustomized;
    }
    node.style.setProperty("--wbc-browser-pip-user-offset-y", Math.round(nextOffset) + "px");
    node.dataset.verticalCustomized = "true";
    constrained.heightCustomized = heightCustomized;
    frameRef.current = constrained;
    setFrame(constrained);
    wbcNotifyBrowserLayoutChanged();
    var committed = constrained;
    // Collapsing the conversation panel creates a temporary dock above the
    // composer. Do not overwrite the user's saved drag/resize position with
    // that transient frame; reopening the panel must restore it exactly.
    if (committed && !composerDockedRef.current) wbcSaveBrowserWindowFrame(browserSessionId, committed);
  }

  // PiP and minimized mode share the same coordinate system and clamping
  // path. This keeps drag persistence, resize handling, and transcript
  // avoidance in sync instead of maintaining two subtly different movers.
  function commitFloatingFrame(node, next, host, minWidth, minHeight, targetRef, updateState) {
    if (!node || !host || !next) return null;
    var clamped = wbcClampBrowserWindowFrame(
      next,
      host.clientWidth,
      host.clientHeight,
      minWidth,
      minHeight
    );
    targetRef.current = clamped;
    // Keep the DOM shell and Electron's native WebContentsView on the same
    // pointer frame. Waiting for React to commit here makes the page visibly
    // trail the window chrome during a drag or resize.
    node.style.left = clamped.x + "px";
    node.style.top = clamped.y + "px";
    node.style.width = clamped.width + "px";
    node.style.height = clamped.height + "px";
    node.style.right = "auto";
    node.style.bottom = "auto";
    updateState(clamped);
    wbcNotifyBrowserLayoutChanged();
    return clamped;
  }

  function commitMinimizedFrame(next, area) {
    var node = minimizedRef.current;
    var host = area || (node && node.parentElement);
    return commitFloatingFrame(node, next, host, 42, 42, minimizedFrameRef, setMinimizedFrame);
  }

  function removeMinimizedDragGhost(interaction) {
    var ghost = interaction && interaction.ghost;
    if (ghost && ghost.parentNode) ghost.parentNode.removeChild(ghost);
    if (interaction) interaction.ghost = null;
  }

  function ensureMinimizedDragGhost(interaction) {
    if (!interaction || interaction.ghost || !interaction.node) return interaction && interaction.ghost;
    var rect = interaction.node.getBoundingClientRect();
    var ghost = interaction.node.cloneNode(true);
    ghost.removeAttribute("id");
    ghost.removeAttribute("title");
    ghost.setAttribute("aria-hidden", "true");
    ghost.setAttribute("tabindex", "-1");
    ghost.classList.add("dragging", "wbc-browser-drag-ghost");
    // Keep the preview slightly smaller than the resting control so it reads
    // as a lifted drag token instead of merging with header action buttons.
    var ghostInset = 3;
    ghost.style.left = (rect.left + ghostInset) + "px";
    ghost.style.top = (rect.top + ghostInset) + "px";
    ghost.style.width = Math.max(32, rect.width - (ghostInset * 2)) + "px";
    ghost.style.height = Math.max(32, rect.height - (ghostInset * 2)) + "px";
    document.body.appendChild(ghost);
    interaction.ghost = ghost;
    interaction.ghostLeft = rect.left + ghostInset;
    interaction.ghostTop = rect.top + ghostInset;
    interaction.node.classList.add("drag-source-hidden");
    return ghost;
  }

  function finalizeInteraction(interaction) {
    if (!interaction) return;
    if (interaction.previewTimer) clearTimeout(interaction.previewTimer);
    interaction.previewTimer = null;
    if (interactionRef.current === interaction) interactionRef.current = null;
    window.removeEventListener("workbench:browser-window-preview-ready", onBrowserWindowPreviewReady);
    document.body.classList.remove("wbc-browser-window-interacting");
    clearBrowserPointerDropTarget(interaction);
    wbcNotifyBrowserLayoutChanged();
    wbcNotifyBrowserWindowInteraction(false, interaction.kind, browserSessionId);
  }

  function stopInteraction() {
    var event = arguments[0];
    var interaction = interactionRef.current;
    if (interaction && interaction.captureNode && interaction.captureNode.releasePointerCapture) {
      try { interaction.captureNode.releasePointerCapture(interaction.pointerId); } catch (e) {}
    }
    window.removeEventListener("pointermove", onPointerMove);
    window.removeEventListener("pointerup", stopInteraction);
    window.removeEventListener("pointercancel", stopInteraction);
    // A plain click on the title bar never starts a native-view transition.
    // Only finish an interaction after movement crossed the drag threshold.
    if (!interaction || !interaction.started) {
      interactionRef.current = null;
      window.removeEventListener("workbench:browser-window-preview-ready", onBrowserWindowPreviewReady);
      clearBrowserPointerDropTarget(interaction);
      return;
    }
    if (event && event.type === "pointerup" && interaction.kind === "drag") {
      updateResourceShelfTarget(interaction, event.clientX, event.clientY);
      pinBrowserFromPointerInteraction(interaction);
    }
    interaction.pointerReleased = true;
    // A fast flick can release before capturePage resolves. Keep its final
    // delta alive; preview-ready will commit it without exposing an old native
    // frame. The timeout follows the same path if capture IPC ever stalls.
    if (!interaction.previewReady) return;
    finalizeInteraction(interaction);
  }

  function commitInteractionDelta(interaction, dx, dy) {
    if (!interaction) return;
    var start = interaction.frame;
    var next = { x: start.x, y: start.y, width: start.width, height: start.height };
    if (interaction.kind === "drag") {
      next.y = start.y + dy;
    } else {
      var direction = interaction.direction;
      var right = start.x + start.width;
      var bottom = start.y + start.height;
      var minWidth = Math.min(240, interaction.area.clientWidth);
      var verticalBounds = browserVerticalBounds(interaction.area);
      var areaHeight = verticalBounds.maxBottom;
      var minHeight = Math.min(180, Math.max(0, areaHeight - verticalBounds.minY));
      if (direction.indexOf("e") !== -1) right = Math.min(interaction.area.clientWidth, Math.max(start.x + minWidth, right + dx));
      if (direction.indexOf("s") !== -1) bottom = Math.min(areaHeight, Math.max(start.y + minHeight, bottom + dy));
      if (direction.indexOf("w") !== -1) next.x = Math.max(0, Math.min(right - minWidth, start.x + dx));
      if (direction.indexOf("n") !== -1) next.y = Math.max(verticalBounds.minY, Math.min(bottom - minHeight, start.y + dy));
      next.width = right - next.x;
      next.height = bottom - next.y;
    }
    commitFrame(
      next,
      interaction.area,
      interaction.frame,
      interaction.offsetY,
      interaction.kind === "resize"
    );
  }

  function onBrowserWindowPreviewReady(event) {
    var detail = event && event.detail || {};
    if (String(detail.sessionId || "") !== String(browserSessionId || "")) return;
    var interaction = interactionRef.current;
    if (!interaction || !interaction.started) return;
    if (interaction.previewTimer) clearTimeout(interaction.previewTimer);
    interaction.previewTimer = null;
    if (detail.fallback) {
      // The native view was not replaced by a painted proxy. Keep the shell at
      // its original position and cancel this gesture; moving it now would
      // expose the still-visible native view as a second detached rectangle.
      interaction.cancelled = true;
      interaction.previewReady = true;
      if (interaction.pointerReleased) finalizeInteraction(interaction);
      return;
    }
    interaction.previewReady = true;
    commitInteractionDelta(interaction, interaction.pendingDx, interaction.pendingDy);
    if (interaction.pointerReleased) finalizeInteraction(interaction);
  }

  function onPointerMove(event) {
    var interaction = interactionRef.current;
    if (!interaction) return;
    var dx = event.clientX - interaction.clientX;
    var dy = event.clientY - interaction.clientY;
    if (!interaction.started) {
      if ((dx * dx) + (dy * dy) < 9) return;
      interaction.started = true;
      document.body.classList.add("wbc-browser-window-interacting");
      wbcNotifyBrowserWindowInteraction(true, interaction.kind, browserSessionId);
      interaction.previewTimer = setTimeout(function () {
        wbcNotifyBrowserWindowInteraction(false, interaction.kind, browserSessionId);
        onBrowserWindowPreviewReady({ detail: { sessionId: browserSessionId, fallback: true } });
      }, 750);
    }
    updateResourceShelfTarget(interaction, event.clientX, event.clientY);
    interaction.pendingDx = dx;
    interaction.pendingDy = dy;
    if (interaction.cancelled) return;
    // Keep the native page and shell at their original coordinates until the
    // bitmap proxy is committed and Electron confirms the native view hidden.
    // This removes the single exposed background/old-position frame at start.
    if (!interaction.previewReady) return;
    commitInteractionDelta(interaction, dx, dy);
  }

  function beginInteraction(event, kind, direction) {
    if (effectiveMode !== "pip" || event.button !== 0) return;
    if (kind === "drag" && event.target && event.target.closest && event.target.closest("button")) return;
    var node = shellRef.current;
    var area = node && node.parentElement;
    // Width and default 4:3 height can change whenever the context panel is
    // resized, so every gesture must start from the live rendered rectangle.
    var start = measuredFrame();
    if (!node || !area || !start) return;
    event.preventDefault();
    interactionRef.current = {
      kind: kind,
      direction: direction || "",
      clientX: event.clientX,
      clientY: event.clientY,
      frame: start,
      offsetY: browserVerticalOffset(node),
      area: area,
      pointerId: event.pointerId,
      captureNode: event.currentTarget,
      started: false,
      previewReady: false,
      pendingDx: 0,
      pendingDy: 0,
      pointerReleased: false,
      cancelled: false,
      previewTimer: null,
      overShelf: false,
      targetChatId: "",
      targetChatNode: null,
      lastClientX: event.clientX,
      lastClientY: event.clientY,
    };
    if (event.currentTarget && event.currentTarget.setPointerCapture) {
      try { event.currentTarget.setPointerCapture(event.pointerId); } catch (e) {}
    }
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", stopInteraction);
    window.addEventListener("pointercancel", stopInteraction);
    window.addEventListener("workbench:browser-window-preview-ready", onBrowserWindowPreviewReady);
  }

  function finishMinimizedDrag(event) {
    var interaction = minimizedDragRef.current;
    if (!interaction) return;
    minimizedDragRef.current = null;
    window.removeEventListener("pointermove", moveMinimizedDrag);
    window.removeEventListener("pointerup", finishMinimizedDrag);
    window.removeEventListener("pointercancel", finishMinimizedDrag);
    if (interaction.captureNode && interaction.captureNode.releasePointerCapture) {
      try { interaction.captureNode.releasePointerCapture(interaction.pointerId); } catch (e) {}
    }
    if (interaction.node) interaction.node.classList.remove("dragging", "drag-source-hidden");
    removeMinimizedDragGhost(interaction);
    document.body.classList.remove("wbc-browser-window-interacting");
    var handled = false;
    if (event && event.type === "pointerup" && interaction.started) {
      updateResourceShelfTarget(interaction, event.clientX, event.clientY);
      handled = pinBrowserFromPointerInteraction(interaction);
    }
    // A resource drop is an operation on the browser, not a request to move
    // its restore button to the stage boundary. Put the button back where the
    // drag started after pinning/copying; ordinary drags keep their new frame.
    if (handled && interaction.frame) {
      commitMinimizedFrame(interaction.frame, interaction.area);
    } else if (interaction.started) {
      wbcNotifyBrowserLayoutChanged();
    }
    clearBrowserPointerDropTarget(interaction);
    if (interaction.started) {
      suppressMinimizedClickRef.current = true;
      setTimeout(function () { suppressMinimizedClickRef.current = false; }, 0);
    }
  }

  function moveMinimizedDrag(event) {
    var interaction = minimizedDragRef.current;
    if (!interaction) return;
    var dx = event.clientX - interaction.clientX;
    var dy = event.clientY - interaction.clientY;
    if (!interaction.started) {
      if ((dx * dx) + (dy * dy) < 9) return;
      interaction.started = true;
      document.body.classList.add("wbc-browser-window-interacting");
      if (interaction.node) interaction.node.classList.add("dragging");
      ensureMinimizedDragGhost(interaction);
    }
    updateResourceShelfTarget(interaction, event.clientX, event.clientY);
    if (interaction.ghost) {
      interaction.ghost.style.left = (interaction.ghostLeft + dx) + "px";
      interaction.ghost.style.top = (interaction.ghostTop + dy) + "px";
    }
    if (interaction.frame) {
      commitMinimizedFrame({
        x: interaction.frame.x + dx,
        y: interaction.frame.y + dy,
        width: interaction.frame.width,
        height: interaction.frame.height,
      }, interaction.area);
    }
  }

  function beginMinimizedDrag(event) {
    if (event.button !== 0) return;
    var node = event.currentTarget;
    var area = node && node.parentElement;
    var start = minimizedFrameRef.current || measuredFloatingFrame(node);
    if (!node || !area || !start) return;
    event.preventDefault();
    minimizedDragRef.current = {
      kind: "drag",
      clientX: event.clientX,
      clientY: event.clientY,
      lastClientX: event.clientX,
      lastClientY: event.clientY,
      pointerId: event.pointerId,
      captureNode: event.currentTarget,
      node: node,
      area: area,
      frame: start,
      ghost: null,
      started: false,
      overShelf: false,
      targetChatId: "",
      targetChatNode: null,
      pinned: false,
    };
    if (event.currentTarget && event.currentTarget.setPointerCapture) {
      try { event.currentTarget.setPointerCapture(event.pointerId); } catch (e) {}
    }
    window.addEventListener("pointermove", moveMinimizedDrag);
    window.addEventListener("pointerup", finishMinimizedDrag);
    window.addEventListener("pointercancel", finishMinimizedDrag);
  }

  useWbcEffect(function () {
    var savedFrame = wbcLoadBrowserWindowFrame(browserSessionId);
    frameSessionRef.current = String(browserSessionId || "");
    frameRef.current = savedFrame;
    composerDockedRef.current = composerDocked === true;
    preComposerDockFrameRef.current = null;
    minimizedFrameRef.current = null;
    setFrame(savedFrame);
    setMinimizedFrame(null);
  }, [browserSessionId]);

  useWbcEffect(function () {
    if (!visible || effectiveMode !== "pip" || !frameRef.current) return undefined;
    var raf = requestAnimationFrame(function () {
      var node = shellRef.current;
      var area = node && node.parentElement;
      var measured = measuredFloatingFrame(node);
      var saved = frameRef.current;
      if (!node || !area || !measured || !saved) return;
      commitFrame({
        x: measured.x,
        y: saved.y,
        width: measured.width,
        height: saved.height,
      }, area, measured, browserVerticalOffset(node), saved.heightCustomized === true);
    });
    return function () { cancelAnimationFrame(raf); };
  }, [visible, effectiveMode, browserSessionId]);

  useWbcEffect(function () {
    if (!visible || effectiveMode !== "pip") return undefined;
    var node = shellRef.current;
    var area = node && node.parentElement;
    if (!node || !area) return undefined;

    if (composerDocked) {
      if (composerDockRestoreTimerRef.current) {
        clearTimeout(composerDockRestoreTimerRef.current);
        composerDockRestoreTimerRef.current = null;
      }
      if (!preComposerDockFrameRef.current) {
        preComposerDockFrameRef.current = frameRef.current || measuredFrame();
      }
      var original = preComposerDockFrameRef.current;
      if (original) commitFrame(original, area);
      return undefined;
    }

    var restore = preComposerDockFrameRef.current;
    if (!restore) return undefined;
    composerDockRestoreTimerRef.current = setTimeout(function () {
      composerDockRestoreTimerRef.current = null;
      composerDockedRef.current = false;
      preComposerDockFrameRef.current = null;
      commitFrame(restore, area);
      wbcNotifyBrowserLayoutChanged();
    }, 520);
    return function () {
      if (!composerDockRestoreTimerRef.current) return;
      clearTimeout(composerDockRestoreTimerRef.current);
      composerDockRestoreTimerRef.current = null;
    };
  }, [composerDocked, visible, effectiveMode]);

  var fullscreenChat = useWbcFullscreenBrowserChat({
    browserBridge: browserBridge,
    browserSessionId: browserSessionId,
    effectiveMode: effectiveMode,
    hasNativeChatOverlay: hasNativeChatOverlay,
    latestAssistantReplyId: latestAssistantReplyId,
    latestAssistantReplyText: latestAssistantReplyText,
    onGuidance: onGuidance,
    onInterrupt: onInterrupt,
    onSend: onSend,
    running: running,
    runtime: runtime,
    visible: visible,
  });

  var browserTabs = useWbcFloatingBrowserTabs({
    browserBridge: browserBridge,
    browserSessionId: browserSessionId,
    effectiveMode: effectiveMode,
    hasNativeTabPicker: hasNativeTabPicker,
    toggleAtRef: maximizedPickerToggleAtRef,
    visible: visible,
  });
  var displayBrowserState = browserTabs.nativeState || browserState || {};
  var displayBrowserTabs = Array.isArray(displayBrowserState.tabs) ? displayBrowserState.tabs : [];
  var displayActiveBrowserTab = displayBrowserState.activeTab || displayBrowserTabs.find(function (tab) {
    return String(tab && tab.id || "") === String(displayBrowserState.activeTabId || "");
  }) || displayBrowserTabs[0] || {};
  var displayBrowserFavicon = String(displayActiveBrowserTab.favicon || "");
  var hasNoBrowserTabs = Array.isArray(displayBrowserState.tabs) && displayBrowserState.tabs.length === 0;
  var maximizedPickerOpen = browserTabs.pickerOpen;

  useWbcEffect(function () {
    var wasVisible = previousVisibleRef.current;
    previousVisibleRef.current = visible;
    if (!wasVisible && visible && effectiveMode === "pip") {
      // The fixed PiP follows the conversation-panel track. Notify the native
      // browser again after the elastic grid transition has settled.
      if (pipRestoreTimerRef.current) clearTimeout(pipRestoreTimerRef.current);
      pipRestoreTimerRef.current = setTimeout(function () {
        pipRestoreTimerRef.current = null;
        wbcNotifyBrowserLayoutChanged();
      }, 570);
    }
    return function () {
      if (pipRestoreTimerRef.current) {
        clearTimeout(pipRestoreTimerRef.current);
        pipRestoreTimerRef.current = null;
      }
    };
  }, [visible, effectiveMode]);

  useWbcEffect(function () {
    if (!visible || effectiveMode !== "pip") return undefined;
    var node = shellRef.current;
    var area = node && node.parentElement;
    if (!area) return undefined;
    if (typeof ResizeObserver === "undefined") return undefined;
    var observer = new ResizeObserver(function () {
      wbcNotifyBrowserLayoutChanged();
    });
    observer.observe(area);
    var main = area.closest && area.closest(".wbc-main");
    var composer = main && main.querySelector(":scope > .wbc-composer");
    if (composer) observer.observe(composer);
    return function () { observer.disconnect(); };
  }, [visible, effectiveMode]);

  useWbcEffect(function () {
    var raf = requestAnimationFrame(wbcNotifyBrowserLayoutChanged);
    return function () { cancelAnimationFrame(raf); };
  }, [frame && frame.x, frame && frame.y, frame && frame.width, frame && frame.height, minimizedFrame && minimizedFrame.x, minimizedFrame && minimizedFrame.y, effectiveMode, visible]);

  useWbcEffect(function () {
    if (effectiveMode !== "maximized") return undefined;
    function onKeyDown(event) {
      if (event.key !== "Escape") return;
      if (maximizedPickerOpen) browserTabs.setPicker(false);
      else wbcBrowserRestoreIfAvailable(browserPictureInPictureAvailable, onRestore);
    }
    window.addEventListener("keydown", onKeyDown);
    return function () { window.removeEventListener("keydown", onKeyDown); };
  }, [effectiveMode, onRestore, maximizedPickerOpen, browserPictureInPictureAvailable]);

  useWbcEffect(function () {
    return function () {
      stopInteraction();
      finishMinimizedDrag();
      modeTransition.cancel();
      if (composerDockRestoreTimerRef.current) clearTimeout(composerDockRestoreTimerRef.current);
    };
  }, []);

  function maximizeBrowserWindow() {
    return modeTransition.run(onMaximize, "maximized");
  }

  function restoreBrowserWindow() {
    browserTabs.setPicker(false);
    return modeTransition.run(onRestore, "pip");
  }

  useWbcEffect(function () {
    if (!window.CyreneUI.has("uiSurface")) return undefined;
    var uiSurface = workbenchServices.uiSurface();
    var isPresent = visible && !hasNoBrowserTabs && (effectiveMode === "pip" || effectiveMode === "maximized");
    var actions = wbcBrowserTitlebarActions(effectiveMode, browserPictureInPictureAvailable);
    return uiSurface.register({
      node_id: "browser_window_titlebar",
      parent_id: "root",
      get_node: function () {
        return isPresent ? {
          role: "window_titlebar",
          name: wbcT("workbenchChat.browserWindowTitle", "Browser"),
          state: { mode: effectiveMode },
        } : null;
      },
      actions: actions,
      handlers: wbcBrowserTitlebarHandlers(browserPictureInPictureAvailable, maximizeBrowserWindow, restoreBrowserWindow),
    });
  }, [visible, hasNoBrowserTabs, effectiveMode, browserSessionId, onMaximize, onRestore, browserPictureInPictureAvailable]);

  if (!visible) return null;
  if (hasNoBrowserTabs && effectiveMode === "pip") return null;
  var browserWindow = (
    <section
      ref={shellRef}
      className={"wbc-browser-window " + effectiveMode}
      aria-label={wbcT("workbenchChat.browserWindowRegion", "Live browser window")}
    >
      <div ref={effectiveMode === "maximized" ? browserTabs.pickerRef : undefined} className={effectiveMode === "maximized" ? "wbc-resource-split-picker-wrap wbc-browser-maximized-picker-wrap" : "wbc-browser-pip-head-wrap"}>
        <div
          className={"wbc-browser-window-bar" + (effectiveMode === "maximized" ? " wbc-browser-maximized-head" : "")}
          onPointerDown={effectiveMode === "pip" ? function (event) { beginInteraction(event, "drag", ""); } : undefined}
          onDoubleClick={effectiveMode === "pip" ? maximizeBrowserWindow : undefined}
        >
          {effectiveMode === "maximized" ? (
            <WbcBrowserMaximizedPickerButton
              label={wbcT("workbenchChat.browserWindowTitle", "Browser")}
              title={wbcBrowserPageTitle(displayBrowserState) || wbcT("workbenchChat.browserWindowTitle", "Browser")}
              fullTitle={wbcBrowserWindowTitle(displayBrowserState)}
              expanded={maximizedPickerOpen}
              onClick={function () {
                if (wbcBrowserTabPickerToggleIsDebounced(maximizedPickerToggleAtRef)) return;
                browserTabs.setPicker(!maximizedPickerOpen);
              }}
            />
          ) : (
            <span className="wbc-browser-window-title">
              <span className="wbc-browser-title-pill">{wbcT("workbenchChat.browserWindowTitle", "Browser")}</span>
              {wbcBrowserPageTitle(displayBrowserState) && <strong title={wbcBrowserWindowTitle(displayBrowserState)}>{wbcBrowserPageTitle(displayBrowserState)}</strong>}
            </span>
          )}
          <div className="wbc-browser-window-actions" onPointerDown={function (event) { event.stopPropagation(); }}>
            {effectiveMode === "pip" ? (
              <button type="button" onClick={maximizeBrowserWindow} title={wbcT("workbenchChat.browserMaximize", "Maximize")} aria-label={wbcT("workbenchChat.browserMaximize", "Maximize")}>{WBC_ICONS.windowMaximize}</button>
            ) : (
              <React.Fragment>
                <span className="wbc-browser-action-group">
                  <button type="button" className="wbc-browser-split-action" onClick={function (event) { browserTabs.refresh(displayActiveBrowserTab, event); }} title={wbcT("browser.context.reload", "Reload")} aria-label={wbcT("browser.context.reload", "Reload")}>{FloatingBrowserIcon ? <FloatingBrowserIcon name="reload" size={15} /> : WBC_ICONS.retry}</button>
                  <button type="button" className={"wbc-browser-split-action" + (displayActiveBrowserTab.muted ? " active" : "")} onClick={function (event) { browserTabs.toggleMute(displayActiveBrowserTab, event); }} title={displayActiveBrowserTab.muted ? wbcT("browser.context.unmute", "Unmute") : wbcT("browser.context.mute", "Mute")} aria-label={displayActiveBrowserTab.muted ? wbcT("browser.context.unmute", "Unmute") : wbcT("browser.context.mute", "Mute")}>{FloatingBrowserIcon ? <FloatingBrowserIcon name={displayActiveBrowserTab.muted ? "muted" : "volume"} size={15} /> : null}</button>
                </span>
                <WbcBrowserRestoreButton available={browserPictureInPictureAvailable} onRestore={restoreBrowserWindow} className="wbc-browser-split-action wbc-browser-size-toggle is-maximized" icon={WBC_ICONS.windowCollapse} label={wbcT("workbenchChat.browserRestoreSize", "Restore")} title={wbcT("workbenchChat.browserRestoreSize", "Restore")} />
              </React.Fragment>
            )}
          </div>
        </div>
        {effectiveMode === "maximized" && !hasNativeTabPicker && maximizedPickerOpen && (
          <div className="wbc-side-agent-split-menu wbc-resource-picker-menu wbc-browser-picker-menu wbc-browser-maximized-menu open" role="listbox">
            {displayBrowserTabs.map(function (tab) {
              var selected = String(tab.id || "") === String(displayActiveBrowserTab.id || displayBrowserState.activeTabId || "");
              return <div key={tab.id} className={"wbc-browser-picker-row" + (selected ? " active" : "")} role="option" aria-selected={selected}><button type="button" className="wbc-browser-picker-select" onClick={function () { browserTabs.select(tab); }}><span className="wbc-browser-picker-favicon" aria-hidden="true"><span className="wbc-browser-picker-favicon-fallback">{WBC_SIDE_TAB_ICONS.browser}</span>{tab.favicon ? <img key={tab.favicon} src={tab.favicon} alt="" draggable="false" onLoad={function (event) { event.currentTarget.dataset.loaded = "true"; }} onError={function (event) { event.currentTarget.hidden = true; }} /> : null}</span><b>{tab.title || tab.url || wbcT("workbenchChat.browserWindowTitle", "Browser")}</b></button><span className="wbc-browser-picker-actions"><button type="button" onClick={function (event) { browserTabs.refresh(tab, event); }} aria-label={wbcT("browser.context.reload", "Reload")}>{FloatingBrowserIcon ? <FloatingBrowserIcon name="reload" size={14} /> : WBC_ICONS.retry}</button><button type="button" className={tab.muted ? "active" : ""} onClick={function (event) { browserTabs.toggleMute(tab, event); }} aria-label={tab.muted ? wbcT("browser.context.unmute", "Unmute") : wbcT("browser.context.mute", "Mute")}>{FloatingBrowserIcon ? <FloatingBrowserIcon name={tab.muted ? "muted" : "volume"} size={14} /> : null}</button><button type="button" onClick={function (event) { browserTabs.close(tab, event); }} aria-label={wbcT("browser.context.closeTab", "Close tab")} title={wbcT("browser.context.closeTab", "Close tab")}>{WBC_ICONS.x}</button></span></div>;
            })}
          </div>
        )}
      </div>
      <div className="wbc-browser-window-content">
        {workbenchServices.browser().ViewportPanel
          ? React.createElement(workbenchServices.browser().ViewportPanel, {
              browserState: browserState || {},
              browserSessionId: browserSessionId || "",
              roundId: (browserState && browserState.roundId) || "",
              onTakeoverComplete: onTakeoverComplete,
              hideTabStrip: effectiveMode === "maximized",
              hideReload: effectiveMode === "maximized",
              hideMute: effectiveMode === "maximized",
            })
          : <p className="workbench-muted">{wbcT("chat.side.browserUnavailable", "Browser view is unavailable.")}</p>}
        {effectiveMode === "maximized" && !hasNativeChatOverlay && (
          <div className="wbc-browser-fullscreen-chat">
            {fullscreenChat.statusVisible && (
              <div className={"wbc-browser-fullscreen-status" + (fullscreenChat.completedReply ? " completed" : "")} role="status" aria-live="polite">
                <span className="wbc-browser-fullscreen-status-dot" aria-hidden="true" />
                <span>{fullscreenChat.statusText}</span>
              </div>
            )}
            <form className="wbc-browser-fullscreen-composer" onSubmit={fullscreenChat.submit}>
              <input
                type="text"
                value={fullscreenChat.draft}
                onChange={function (event) { fullscreenChat.setDraft(event.target.value); }}
                placeholder={running
                  ? wbcT("workbenchChat.browserChatPlaceholderRunning", "Add an instruction…")
                  : wbcT("workbenchChat.browserChatPlaceholder", "Tell Agent what to do in the browser…")}
                aria-label={wbcT("workbenchChat.browserChatInput", "Browser Agent instruction")}
              />
              <button
                type="submit"
                className={running && !fullscreenChat.draft.trim() ? "stop" : ""}
                disabled={!running && !fullscreenChat.draft.trim()}
                title={running && !fullscreenChat.draft.trim()
                  ? wbcT("workbenchChat.stop", "Stop")
                  : (running
                    ? wbcT("workbenchChat.sendGuidance", "Send guidance")
                    : wbcT("workbenchChat.send", "Send"))}
              >
                {running && !fullscreenChat.draft.trim() ? WBC_ICONS.stop : WBC_ICONS.send}
              </button>
            </form>
          </div>
        )}
      </div>
      {effectiveMode === "pip" && React.createElement(
        workbenchServices.shell().ColResizer,
        { trackGutter: true, surfaceId: "browser" }
      )}
      {effectiveMode === "pip" && ["n", "s"].map(function (direction) {
        return <div
          key={direction}
          className={"wbc-browser-resize-handle " + direction}
          aria-hidden="true"
          onPointerDown={function (event) { beginInteraction(event, "resize", direction); }}
        />;
      })}
    </section>
  );
  if (effectiveMode === "maximized" && window.ReactDOM && typeof window.ReactDOM.createPortal === "function") {
    // Keep the maximized browser inside the Workbench theme scope. Portaling
    // directly to <body> drops the --wb-* custom properties, which makes the
    // picker background transparent and lets the address bar show through.
    var workbenchPortalRoot = document.querySelector(".workbench-shell") || document.body;
    return window.ReactDOM.createPortal(browserWindow, workbenchPortalRoot);
  }
  return browserWindow;
}

// One stable layout box per transcript entry.  Browser avoidance is applied to
// this wrapper so the existing child alignment stays intact: user bubbles keep
// hugging the lane's right edge and assistant content keeps its left edge.
function wbcNavigationPreview(value) {
  return String(value ?? "").trim();
}

function wbcUserMessageNavigationMeta(message) {
  var msg = message || {};
  var prefix = wbcT("workbenchChat.navigation.you", "You");
  var contentPreview = wbcNavigationPreview(msg.content || "");
  var attachments = Array.isArray(msg.attachments) ? msg.attachments : [];
  var attachmentTypes = [];
  attachments.forEach(function (file) {
    var type = wbcAttachmentTypeLabel(file);
    if (type && attachmentTypes.indexOf(type) === -1) attachmentTypes.push(type);
  });
  var attachmentPreview = attachmentTypes.slice(0, 2).join(" · ");
  if (attachmentTypes.length === 1 && attachments.length > 1) attachmentPreview += " × " + attachments.length;
  if (attachmentTypes.length > 2) attachmentPreview += " · +" + (attachmentTypes.length - 2);
  var preview = contentPreview || attachmentPreview || prefix;
  return {
    role: "user",
    label: contentPreview ? prefix + ": " + preview : preview,
    text: preview,
  };
}

function WbcThreadItem({ children, navigation, className }) {
  var nav = navigation || null;
  return (
    <div
      className={"wbc-thread-item" + (className ? " " + className : "")}
      data-wbc-thread-item="true"
      data-wbc-nav-item={nav ? "true" : undefined}
      data-wbc-nav-role={nav ? nav.role : undefined}
      data-wbc-nav-label={nav ? nav.label : undefined}
      data-wbc-nav-text={nav ? nav.text : undefined}
    >
      {children}
    </div>
  );
}

export function WbcScrollToBottomButton({ onClick }) {
  var label = wbcT("workbenchChat.navigation.backToBottom", "Back to latest message");
  return (
    <button type="button" className="wbc-scroll-to-bottom" onClick={onClick} title={label} aria-label={label}>
      <span aria-hidden="true">{WBC_ICONS.chevronsRight}</span>
    </button>
  );
}

export function wbcScrollThreadToBottom(thread) {
  var reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  thread.scrollTo({ top: thread.scrollHeight, behavior: reducedMotion ? "auto" : "smooth" });
}

export function wbcShouldStickToConversationBottom(wasSticking, previousScrollTop, scrollTop, scrollHeight, clientHeight) {
  var currentTop = Number(scrollTop) || 0;
  var previousTop = Number(previousScrollTop);
  var hasPreviousTop = previousScrollTop !== null
    && previousScrollTop !== undefined
    && Number.isFinite(previousTop);
  var bottomDistance = Math.max(0, (Number(scrollHeight) || 0) - currentTop - (Number(clientHeight) || 0));
  if (bottomDistance > 0 && hasPreviousTop && currentTop < previousTop) return false;
  // Allow rounding at the bottom, but a stationary event after an upward
  // gesture must not reacquire the tail merely because it is within 2px.
  if (bottomDistance === 0 || (bottomDistance <= 2 && hasPreviousTop && currentTop > previousTop)) return true;
  return wasSticking === true;
}

function wbcSyncAgentCursorRunning(isRunning) {
  try {
    if (window.CyreneUI.has("uiSurface")) {
      workbenchServices.uiSurface().setAgentRunning(isRunning === true);
    }
  } catch (error) {}
  var cursorBridge = window.cyrene && window.cyrene.agentCursor;
  if (cursorBridge && typeof cursorBridge.setRunning === "function") {
    cursorBridge.setRunning(isRunning === true).catch(function () {});
  }
}

function useWbcConversationRuntime(composerChat, runtimeEngine, summaryOnly = false) {
  var runtimeChatId = String(composerChat && composerChat.id || "");
  var [runtimeState, setRuntimeState] = useWbcState(function () {
    var initial = runtimeEngine && runtimeEngine.get ? runtimeEngine.get(runtimeChatId) : null;
    return { chatId: runtimeChatId, value: initial || null };
  });
  useWbcEffect(function () {
    if (!runtimeEngine || !runtimeEngine.subscribe || !runtimeChatId) return undefined;
    function applyRuntimeSnapshot(snapshot) {
      var next = snapshot[runtimeChatId] || null;
      setRuntimeState(function (current) {
        return current.chatId === runtimeChatId && current.value === next
          ? current
          : { chatId: runtimeChatId, value: next };
      });
    }
    applyRuntimeSnapshot(runtimeEngine.snapshot());
    var subscribe = summaryOnly ? runtimeEngine.subscribeSummary : runtimeEngine.subscribe;
    return subscribe(applyRuntimeSnapshot);
  }, [runtimeEngine, runtimeChatId, summaryOnly]);
  return runtimeEngine && runtimeEngine.get
    ? (runtimeState.chatId === runtimeChatId ? runtimeState.value : runtimeEngine.get(runtimeChatId))
    : null;
}

function useWbcConversationProjection(chat, runtime, retryClearingMessageIds) {
  var chatMessages = chat && Array.isArray(chat.messages) ? chat.messages : [];
  var runtimeUserMessages = runtime && runtime.userMessages;
  var runtimeSegments = runtime && runtime.segments;
  var runtimeActivities = runtime && runtime.activities;
  var runtimeNotifications = runtime && runtime.notifications;
  var runtimeStartedAt = runtime && runtime.startedAt;
  var runtimeFinalizing = !!(runtime && runtime.finalizing);
  var runtimeHasReplyText = !!(runtime && runtime.text);
  var runtimeReplyRenderKey = String(runtime && runtime.replyRenderKey || "");
  var durableMessages = useWbcMemo(function () {
    var reconciled = wbcReconcileLiveUserMessages(chatMessages, runtimeUserMessages);
    if (!runtimeReplyRenderKey) return reconciled;
    return reconciled.filter(function (message) {
      return String(message && message.replyRenderKey || "") !== runtimeReplyRenderKey;
    });
  }, [chatMessages, runtimeUserMessages, runtimeReplyRenderKey]);
  var reasoningStatus = wbcCapabilityStatus(chat, "output", "reasoning");
  var showReasoningPlaceholder = !wbcHasAgentCapabilitySnapshot(chat)
    || reasoningStatus === "supported"
    || reasoningStatus === "degraded";
  var runtimeTimeline = useWbcMemo(function () {
    return wbcRuntimeSegmentMessages(runtime).concat(wbcRuntimeTimelineMessages(runtime, { showReasoningPlaceholder }));
  }, [runtimeSegments, runtimeActivities, runtimeNotifications, runtimeStartedAt, runtimeFinalizing, runtimeHasReplyText, runtime?.chatId, runtime?.pendingQuestion, runtime?.reconnecting, showReasoningPlaceholder]);
  const cardReplyText = !runtime?.timeline && runtime?.text?.includes("::card[") ? runtime.text : "";
  var retryClearingKey = Array.isArray(retryClearingMessageIds) ? retryClearingMessageIds.map(String).join("\u0000") : "";
  var retryClearingIds = useWbcMemo(function () {
    return new Set(retryClearingKey ? retryClearingKey.split("\u0000") : []);
  }, [retryClearingKey]);
  var messages = useWbcMemo(function () {
    var transcript = runtime && runtime.timeline
      ? wbcProjectTranscript(chatMessages, runtime)
      : wbcProjectRuntimeTranscript(durableMessages, runtimeTimeline);
    if (cardReplyText) transcript = [...transcript, legacyCardReply(runtime)];
    return presentConversationMessages(transcript, chat?.id, runtime?.timeline);
  }, [durableMessages, runtimeTimeline, cardReplyText, chat?.id, runtime?.streamDone, runtime && runtime.timeline, runtime && runtime.pendingQuestion, runtime && runtime.reconnecting]);
  var activityTraceKeys = useWbcMemo(function () {
    var keys = new Set();
    messages.forEach(function (message) {
      if (!wbcIsActivityMessage(message)) return;
      var trace = message.runtimeActivity ? message.runtimeActivity.progress : message.trace;
      var key = wbcTraceDedupeKey(trace);
      if (key) keys.add(key);
    });
    return keys;
  }, [messages]);
  var latestAssistantReply = useWbcMemo(function () {
    for (var index = durableMessages.length - 1; index >= 0; index -= 1) {
      var durableMessage = durableMessages[index] || {};
      var durableContent = String(durableMessage.content || "").trim();
      if (durableMessage.role !== "assistant" || !durableContent) continue;
      return {
        id: String(durableMessage.id || durableMessage.createdAt || ("assistant-" + index)),
        text: durableContent,
      };
    }
    return { id: "", text: "" };
  }, [durableMessages]);
  var lastMessageIds = useWbcMemo(function () {
    var assistant = "";
    var user = "";
    for (var index = messages.length - 1; index >= 0; index -= 1) {
      if (messages[index].role === "user") {
        if (!user) user = String(messages[index].id || "");
      } else if (!assistant && !messages[index].pluginView) {
        assistant = String(messages[index].id || "");
      }
      if (user && assistant) break;
    }
    return { assistant: assistant, user: user };
  }, [messages]);
  var runtimeDurationEnd = runtimeFinalizing ? runtime && runtime.lastEventAt : 0;
  var displayMessages = useWbcMemo(function () {
    return wbcGroupConsecutiveActivityMessages(messages, runtime);
  }, [messages, runtimeStartedAt, runtimeFinalizing, runtimeDurationEnd]);
  return {
    activityTraceKeys: activityTraceKeys,
    displayMessages: displayMessages,
    durableMessages: durableMessages,
    lastAssistantId: lastMessageIds.assistant,
    lastUserId: lastMessageIds.user,
    latestAssistantReplyId: latestAssistantReply.id,
    latestAssistantReplyText: latestAssistantReply.text,
    messages: messages,
    retryClearingIds: retryClearingIds,
    runtimeFinalizing: runtimeFinalizing,
  };
}

function wbcRenderHistoryMessage(msg, context) {
  var renderKey = String(msg?.replyRenderKey || msg?.id || (msg?.historyOrdinal != null ? "history-row-" + msg.historyOrdinal : ""));
  var historyOpenFile = context.onOpenFile ? context.openHistoryFile : context.onOpenFile;
  var retryClearing = msg && msg.activityGroup
    ? msg.activities.some(function (activityMessage) {
        return context.retryClearingIds.has(String(activityMessage && activityMessage.id || ""));
      })
    : context.retryClearingIds.has(String(msg && msg.id || ""));
  if (msg.pluginView) return <WbcInlinePluginView key={renderKey} view={msg.pluginView} />;
  if (msg.activityGroup) {
    return (
      <WbcThreadItem key={renderKey} className={retryClearing ? "retry-clearing" : ""}>
        <WbcHistoryActivityGroup group={msg} onOpenFile={historyOpenFile} />
      </WbcThreadItem>
    );
  }
  var canRetryAssistant = !context.running && String(msg.id || "") === context.lastAssistantId;
  var canRetryUser = !context.running && msg.role === "user" && String(msg.id || "") === context.lastUserId;
  var canEdit = !context.running
    && msg.role === "user"
    && !!context.onEditMessage
    && (!wbcChatAgent(context.chat) || wbcIsBuiltinAgent(wbcChatAgent(context.chat)) || wbcCapabilityEnabled(context.chat, "session", "fork", { strictUnknown: true }));
  var isActiveQuestion = !!(
    msg.questionPrompt
    && context.chat.pendingQuestion
    && String(context.chat.pendingQuestion.id || "") === String(msg.questionId || "")
  );
  if (msg.runtimeHeartbeat) return null;
  if (msg.runtimeContinuation) {
    return <WbcContinuationIndicator key={renderKey} immediate={Boolean(msg.runtimeInitial)} className={retryClearing ? "retry-clearing" : ""} />;
  }
  if (msg.modelStatusCard) {
    return <WbcThreadItem key={renderKey} className={retryClearing ? "retry-clearing" : ""}><WbcModelStatusMessage msg={msg} /></WbcThreadItem>;
  }
  if (msg.runtimeNotification || msg.notificationCard) {
    return <WbcThreadItem key={renderKey} className={retryClearing ? "retry-clearing" : ""}><WbcAgentNotification notice={msg.notification} /></WbcThreadItem>;
  }
  if (wbcIsActivityMessage(msg)) {
    var activity = msg.runtimeActivity || {
      id: msg.id,
      reasoning: msg.reasoning || "",
      reasoningActive: msg.reasoningActive,
      progress: Array.isArray(msg.trace) ? msg.trace : [],
    };
    var activityEntries = Array.isArray(activity.progress) ? activity.progress : [];
    if (msg.timelineVersion !== 1 && !msg.runtimeActivityActive && activityEntries.length === 0 && !String(activity.reasoning || "").trim()) return null;
    return (
      <WbcThreadItem key={renderKey} className={retryClearing ? "retry-clearing" : ""}>
        <WbcLiveActivityCard
          activity={activity}
          active={msg.timelineVersion === 1 ? msg.status === "running" : !!msg.runtimeActivityActive}
          hasReplyText={!!msg.runtimeActivityHasReplyText}
          live={!!msg.runtimeActivity || msg.timelineVersion === 1 && msg.status === "running"}
          onOpenFile={historyOpenFile}
        />
      </WbcThreadItem>
    );
  }
  if (isActiveQuestion) {
    return <WbcThreadItem key={renderKey} className={retryClearing ? "retry-clearing" : ""}><WbcQuestionPrompt pending={context.chat.pendingQuestion} onAnswer={context.onAnswer ? context.answerHistoryQuestion : context.onAnswer} busy={context.running} trace={msg.trace} /></WbcThreadItem>;
  }
  if (
    msg.role !== "user"
    && !msg.assistantCard
    && !String(msg.content || "").trim()
    && !(Array.isArray(msg.attachments) && msg.attachments.length)
    && !(Array.isArray(msg.referenceAttachments) && msg.referenceAttachments.length)
    && !(Array.isArray(msg.reference_attachments) && msg.reference_attachments.length)
  ) return null;
  var messageTraceKey = wbcTraceDedupeKey(msg.trace);
  var visibleMessage = messageTraceKey && context.activityTraceKeys.has(messageTraceKey)
    ? { ...msg, trace: [] }
    : msg;
  return (
    <WbcThreadItem key={renderKey} navigation={msg.role === "user" ? wbcUserMessageNavigationMeta(msg) : null} className={retryClearing ? "retry-clearing" : ""}>
      {msg.role === "user"
        ? <WbcUserMessage msg={visibleMessage} onOpenFile={historyOpenFile} onEditMessage={context.onEditMessage ? context.editHistoryMessage : context.onEditMessage} canEdit={canEdit} onRetryMessage={canRetryUser && context.onRetryMessage ? context.retryHistoryMessage : null} />
        : <WbcAssistantMessage msg={visibleMessage} onOpenFile={historyOpenFile} onRetryMessage={canRetryAssistant && context.onRetryMessage ? context.retryHistoryMessage : null} chatId={String(context.chat && context.chat.id || "")} />}
    </WbcThreadItem>
  );
}

function useWbcComposerReserveHeight(mainRef, chatId, localSurface) {
  useWbcEffect(function () {
    var main = mainRef.current;
    if (!main) return undefined;
    var page = localSurface ? main : (main.closest(".wbc-page") || main);
    var composer = main.querySelector(":scope > .wbc-composer");
    if (!page || !composer) return undefined;
    var resizeRaf = 0;
    var lastHeight = 0;
    function commit() {
      resizeRaf = 0;
      var height = Math.ceil(composer.getBoundingClientRect().height);
      if (height <= 0 || height === lastHeight) return;
      lastHeight = height;
      page.style.setProperty("--wbc-composer-reserve-height", height + "px");
    }
    function schedule() {
      if (resizeRaf) return;
      resizeRaf = requestAnimationFrame(commit);
    }
    commit();
    var observer = typeof ResizeObserver === "function" ? new ResizeObserver(schedule) : null;
    if (observer) observer.observe(composer);
    window.addEventListener("resize", schedule);
    return function () {
      if (observer) observer.disconnect();
      window.removeEventListener("resize", schedule);
      if (resizeRaf) cancelAnimationFrame(resizeRaf);
      page.style.removeProperty("--wbc-composer-reserve-height");
    };
  }, [chatId, localSurface]);
}

class WbcFloatingBrowserAlignment {
  constructor(mainRef) {
    this.mainRef = mainRef;
    this.raf = 0;
    this.nativeBoundsRaf = 0;
    this.nativeBoundsCommitRaf = 0;
    this.observer = null;
    this.align = this.align.bind(this);
    this.schedule = this.schedule.bind(this);
    this.onBrowserLayout = this.onBrowserLayout.bind(this);
    this.onRightResize = this.onRightResize.bind(this);
  }

  dispatchNativeBounds() {
    window.dispatchEvent(new CustomEvent("workbench:browser-layout", {
      detail: { source: "pip-context-panel-alignment" },
    }));
  }

  publishNativeBounds(deferUntilMounted) {
    if (this.nativeBoundsRaf) cancelAnimationFrame(this.nativeBoundsRaf);
    if (this.nativeBoundsCommitRaf) cancelAnimationFrame(this.nativeBoundsCommitRaf);
    if (!deferUntilMounted) {
      this.dispatchNativeBounds();
      return;
    }
    this.nativeBoundsRaf = requestAnimationFrame(function () {
      this.nativeBoundsRaf = 0;
      this.nativeBoundsCommitRaf = requestAnimationFrame(function () {
        this.nativeBoundsCommitRaf = 0;
        this.dispatchNativeBounds();
      }.bind(this));
    }.bind(this));
  }

  align(forceNativeSync, immediateNativeSync) {
    this.raf = 0;
    if (!this.paneCard.isConnected || !this.sideCard.isConnected || !this.floating.isConnected) return;
    var sideRect = this.sideCard.getBoundingClientRect();
    var paneRect = this.paneCard.getBoundingClientRect();
    var alignedWidth = Math.round(sideRect.width);
    var maximumHeight = Math.max(0, Math.floor(paneRect.bottom - sideRect.bottom - 12));
    var alignedHeight = Math.min(Math.round(alignedWidth * 3 / 4), maximumHeight);
    var userHeight = parseFloat(this.floating.style.getPropertyValue("--wbc-browser-pip-user-height")) || 0;
    var userOffsetY = parseFloat(this.floating.style.getPropertyValue("--wbc-browser-pip-user-offset-y")) || 0;
    if (userHeight > maximumHeight) {
      userHeight = maximumHeight;
      this.floating.style.setProperty("--wbc-browser-pip-user-height", userHeight + "px");
    }
    var renderedHeight = userHeight || alignedHeight;
    var minimumOffsetY = sideRect.bottom + 12 + renderedHeight - paneRect.bottom;
    var boundedOffsetY = Math.min(0, Math.max(minimumOffsetY, userOffsetY));
    if (boundedOffsetY !== userOffsetY) {
      userOffsetY = boundedOffsetY;
      this.floating.style.setProperty("--wbc-browser-pip-user-offset-y", userOffsetY + "px");
    }
    var currentWidth = parseFloat(this.floating.style.getPropertyValue("--wbc-browser-pip-aligned-width")) || 0;
    var currentHeight = parseFloat(this.floating.style.getPropertyValue("--wbc-browser-pip-aligned-height")) || 0;
    if (currentWidth !== alignedWidth) this.floating.style.setProperty("--wbc-browser-pip-aligned-width", alignedWidth + "px");
    if (!userHeight && currentHeight !== alignedHeight) this.floating.style.setProperty("--wbc-browser-pip-aligned-height", alignedHeight + "px");
    var floatingRect = this.floating.getBoundingClientRect();
    var currentX = parseFloat(this.floating.style.getPropertyValue("--wbc-browser-pip-align-x")) || 0;
    var currentY = parseFloat(this.floating.style.getPropertyValue("--wbc-browser-pip-align-y")) || 0;
    var nextX = Math.round(currentX + sideRect.left - floatingRect.left);
    var nextY = Math.round(currentY + paneRect.bottom + userOffsetY - floatingRect.bottom);
    var geometryChanged = currentWidth !== alignedWidth
      || (!userHeight && currentHeight !== alignedHeight)
      || Math.round(currentX) !== nextX
      || Math.round(currentY) !== nextY;
    if (geometryChanged) {
      this.floating.style.setProperty("--wbc-browser-pip-align-x", nextX + "px");
      this.floating.style.setProperty("--wbc-browser-pip-align-y", nextY + "px");
    }
    if (geometryChanged || forceNativeSync) this.publishNativeBounds(!immediateNativeSync);
  }

  schedule() {
    if (this.raf) cancelAnimationFrame(this.raf);
    this.raf = requestAnimationFrame(function () { this.align(false); }.bind(this));
  }

  onBrowserLayout(event) {
    if (event && event.detail && event.detail.source === "pip-context-panel-alignment") return;
    this.schedule();
  }

  onRightResize(event) {
    var phase = event && event.detail && event.detail.phase;
    this.align(phase === "end", true);
  }

  start() {
    var main = this.mainRef.current;
    var page = main && main.closest(".wbc-page");
    this.paneCard = main && main.closest(".wbc-pane-card");
    this.sideCard = page && page.querySelector(":scope > .wbc-side .wbc-side-card");
    this.floating = main && main.querySelector(".wbc-browser-window.pip");
    if (!this.paneCard || !this.sideCard || !this.floating) return false;
    this.align(true);
    this.observer = typeof ResizeObserver === "function" ? new ResizeObserver(this.schedule) : null;
    if (this.observer) {
      this.observer.observe(this.sideCard);
      this.observer.observe(this.paneCard);
    }
    window.addEventListener("workbench:browser-layout", this.onBrowserLayout);
    window.addEventListener("workbench:right-resize", this.onRightResize);
    window.addEventListener("resize", this.schedule);
    return true;
  }

  stop() {
    if (this.raf) cancelAnimationFrame(this.raf);
    if (this.nativeBoundsRaf) cancelAnimationFrame(this.nativeBoundsRaf);
    if (this.nativeBoundsCommitRaf) cancelAnimationFrame(this.nativeBoundsCommitRaf);
    if (this.observer) this.observer.disconnect();
    window.removeEventListener("workbench:browser-layout", this.onBrowserLayout);
    window.removeEventListener("workbench:right-resize", this.onRightResize);
    window.removeEventListener("resize", this.schedule);
    this.floating.style.removeProperty("--wbc-browser-pip-aligned-width");
    this.floating.style.removeProperty("--wbc-browser-pip-aligned-height");
    this.floating.style.removeProperty("--wbc-browser-pip-align-x");
    this.floating.style.removeProperty("--wbc-browser-pip-align-y");
  }
}

function useWbcFloatingBrowserAlignment(mainRef, active, revision) {
  useWbcLayoutEffect(function () {
    if (!active) return undefined;
    var alignment = new WbcFloatingBrowserAlignment(mainRef);
    if (!alignment.start()) return undefined;
    return function () { alignment.stop(); };
  }, [active, revision]);
}

function wbcRenderConversationTimeline(renderedHistory, runtime, onOpenFile, chatId) {
  if (runtime && (runtime.timeline || runtime.text?.includes("::card["))) return renderedHistory;
  if (!runtime || (!runtime.text && !(runtime.artifacts && runtime.artifacts.length))) {
    return renderedHistory;
  }
  // Legacy replies are rendered outside the transcript projection. Insert
  // them before its stable run-status row, keeping that same keyed element.
  var last = renderedHistory[renderedHistory.length - 1];
  var hasStatusRow = last && last.key === "runtime_continuation_" + String(runtime.chatId || "chat");
  var history = hasStatusRow ? renderedHistory.slice(0, -1) : renderedHistory;
  return history.concat([
    <WbcThreadItem key={String(runtime.replyRenderKey)}>
      <WbcAssistantMessage
        msg={{ role: "assistant" }}
        liveRuntime={runtime}
        onOpenFile={onOpenFile}
        chatId={String(chatId || "")}
      />
    </WbcThreadItem>,
  ], hasStatusRow ? [last] : []);
}

// Keep token-level state below the conversation shell. This fragment adds no
// wrapper so thread-item observers and scroll anchoring keep their DOM contract.
function WbcConversationMessages({ chat, composerChat, runtimeEngine, retryClearingMessageIds, onAnswer, onEditMessage, onOpenFile, onOpenBoost, onRetryMessage }) {
  var chatId = composerChat && composerChat.id;
  var runtime = useWbcConversationRuntime(composerChat, runtimeEngine);
  var running = !!runtime;
  var projection = useWbcConversationProjection(chat, runtime, retryClearingMessageIds);
  var messages = projection.messages;
  var retryClearingIds = projection.retryClearingIds;
  var displayMessages = useBoostTimeline(chatId, projection.displayMessages);
  var activityTraceKeys = projection.activityTraceKeys;
  var lastAssistantId = projection.lastAssistantId;
  var lastUserId = projection.lastUserId;
  var historyActionsRef = useWbcRef({});
  historyActionsRef.current = { onAnswer: onAnswer, onEditMessage: onEditMessage, onOpenFile: onOpenFile, onRetryMessage: onRetryMessage };
  var answerHistoryQuestion = useWbcCallback(function () {
    var callback = historyActionsRef.current.onAnswer;
    if (callback) return callback.apply(null, arguments);
  }, []);
  var editHistoryMessage = useWbcCallback(function () {
    var callback = historyActionsRef.current.onEditMessage;
    if (callback) return callback.apply(null, arguments);
  }, []);
  var openHistoryFile = useWbcCallback(function () {
    var callback = historyActionsRef.current.onOpenFile;
    if (callback) return callback.apply(null, arguments);
  }, []);
  var retryHistoryMessage = useWbcCallback(function () {
    var callback = historyActionsRef.current.onRetryMessage;
    if (callback) return callback.apply(null, arguments);
  }, []);
  var renderedHistory = useWbcMemo(function () {
    return displayMessages.map(function (msg) {
      return renderBoostTimelineItem(msg, chatId, onOpenBoost, WbcThreadItem) || wbcRenderHistoryMessage(msg, {
        activityTraceKeys: activityTraceKeys,
        answerHistoryQuestion: answerHistoryQuestion,
        chat: chat,
        editHistoryMessage: editHistoryMessage,
        lastAssistantId: lastAssistantId,
        lastUserId: lastUserId,
        onAnswer: onAnswer,
        onEditMessage: onEditMessage,
        onOpenFile: onOpenFile,
        onRetryMessage: onRetryMessage,
        openHistoryFile: openHistoryFile,
        retryClearingIds: retryClearingIds,
        retryHistoryMessage: retryHistoryMessage,
        running: running,
      });
    });
  }, [displayMessages, retryClearingIds, running, lastAssistantId, lastUserId, chat, chatId, activityTraceKeys, !!onAnswer, !!onEditMessage, !!onOpenFile, !!onRetryMessage, onOpenBoost, answerHistoryQuestion, editHistoryMessage, openHistoryFile, retryHistoryMessage]);
  var renderedTimeline = wbcRenderConversationTimeline(renderedHistory, runtime, onOpenFile, chatId);
  var pendingQuestionId = String(chat && chat.pendingQuestion && chat.pendingQuestion.id || "");
  var pendingQuestionInTimeline = useWbcMemo(function () {
    if (!pendingQuestionId) return false;
    return messages.some(function (msg) {
      return msg.questionPrompt && String(msg.questionId || "") === pendingQuestionId;
    });
  }, [messages, pendingQuestionId]);

  return <React.Fragment>
    {renderedTimeline}
    {chat && chat.pendingQuestion && chat.pendingQuestion.id && (!runtime || wbcIsLiveAgentRequest(chat.pendingQuestion)) && !pendingQuestionInTimeline && (
      <WbcThreadItem><WbcQuestionPrompt pending={chat.pendingQuestion} onAnswer={onAnswer} busy={running && !wbcIsLiveAgentRequest(chat.pendingQuestion)} /></WbcThreadItem>
    )}
  </React.Fragment>;
}

function wbcMainSurfaceOptions(surface, composerChat) {
  var secondary = Boolean(surface);
  var cfg = surface || {};
  return {
    secondary: secondary,
    rootTag: secondary ? "aside" : "main",
    className: "wbc-main" + (cfg.className ? " " + cfg.className : ""),
    ariaLabel: cfg.ariaLabel || undefined,
    header: cfg.header || null,
    stageClass: "wbc-thread-stage" + (secondary ? " wbc-chat-split-stage" : ""),
    emptyTitle: cfg.emptyTitle || wbcT("workbenchChat.emptyTitle", "Start a new chat"),
    emptyBody: cfg.emptyBody || wbcT("workbenchChat.emptyBody", "Conversations are bound to the current workspace, so the agent can read and work with project context."),
    composerKey: cfg.composerKey || ("main-composer:" + String(composerChat && composerChat.id || "new")),
    draftNamespace: cfg.composerDraftNamespace,
    excludeClientCommands: cfg.composerExcludeClientCommands,
    autoFocus: Boolean(cfg.composerAutoFocus),
    placeholder: cfg.composerPlaceholder,
    leadingAttachment: cfg.composerLeadingAttachment || null,
  };
}

function wbcChatSupportsFork(chat) {
  return !wbcChatAgent(chat) || wbcIsBuiltinAgent(wbcChatAgent(chat));
}

function WbcMain({ project, chat, chatSummary, loading, runtimeEngine, error, errorKind, onRetry, onSend, onGuidance, onInterrupt, onClientCommand, onAnswer, onRetryMessage, onRetryClearAnimationEnd, retryClearingMessageIds, onEditMessage, onDeleteMessages, onForkFromMessage, onAskSelection, onConversationContextMenu, onRename, onDelete, onOpenFile, onOpenBoost, onOpenDroppedChat, sideVisible, sidePanelTabExpanded, onToggleSide, browserState, browserSessionId, browserVisible, browserWindowMode, onBrowserMaximize, onBrowserRestore, onBrowserTakeoverComplete, splitOpen, draftAgent, onDraftAgentChange, onSwitchAgent, onOpenAgentDetail, surface }) {
  // The lightweight list item already contains every Composer preference.
  // Keep using it while the full transcript hydrates so switching chats never
  // paints a temporary "new chat" Composer with global/default settings.
  var composerChat = chat || chatSummary || null;
  var surfaceCfg = wbcMainSurfaceOptions(surface, composerChat);
  var isSecondary = surfaceCfg.secondary;
  var RootTag = surfaceCfg.rootTag;
  // Composer, browser surfaces and layout only observe semantic transitions.
  var runtime = useWbcConversationRuntime(composerChat, runtimeEngine, true);
  var running = !!runtime;
  var mainRef = useWbcRef(null);
  var stageRef = useWbcRef(null);
  var scrollRef = useWbcRef(null);
  var selectionMenuRef = useWbcRef(null);
  var stickRef = useWbcRef(true);
  var lastObservedScrollTopRef = useWbcRef(null);
  var [showScrollToBottom, setShowScrollToBottom] = useWbcState(false);
  var [selectionMenu, setSelectionMenu] = useWbcState(null);
  var [chatDropActive, setChatDropActive] = useWbcState(false);
  var [browserSuppressedForSide, setBrowserSuppressedForSide] = useWbcState(false);
  var avoidanceRafRef = useWbcRef(0);
  var stickyRestoreRafRef = useWbcRef(0);
  var traceDisclosureRafRef = useWbcRef(0);
  var avoidanceScrollingRef = useWbcRef(false);
  var avoidanceScrollTimerRef = useWbcRef(null);
  // ResizeObserver reports the height changes caused by our own PiP lane
  // classes. Treating those reports like fresh external layout changes creates
  // a remove/re-add/restore loop which is especially visible at scrollTop=0.
  var avoidanceApplyingRef = useWbcRef(false);
  var avoidanceApplyingRafRef = useWbcRef(0);

  useWbcEffect(function () {
    if (!isSecondary) wbcSyncAgentCursorRunning(running === true);
  }, [running, isSecondary]);

  useWbcEffect(function () {
    return function () {
      if (!isSecondary) wbcSyncAgentCursorRunning(false);
    };
  }, [isSecondary]);
  const history = useHistoryWindow(chat, scrollRef, stickRef, runtime?.retryTruncateAfterMessageId);
  const visibleChat = useWbcMemo(() => chat && history.messages !== chat.messages
    ? {...chat, messages:history.messages} : chat, [chat, history.messages]);
  var projection = useWbcConversationProjection(visibleChat, runtime, retryClearingMessageIds);
  var messages = projection.messages;
  var latestAssistantReplyId = projection.latestAssistantReplyId;
  var latestAssistantReplyText = projection.latestAssistantReplyText;

  var resizeAvoidanceRef = useMainTranscriptResize(scrollRef, mainRef, stickRef, chat && chat.id);

  useWbcComposerReserveHeight(mainRef, composerChat && composerChat.id, isSecondary);

  // Expanded side-panel content owns the whole right-side corridor below the
  // conversation card, leaving no room for a floating browser there. Hide the
  // PiP outright while a side tab is open instead of compressing it into a
  // sliver or letting it overlap the panel.
  useWbcEffect(function () {
    setBrowserSuppressedForSide(
      !!(sidePanelTabExpanded && browserVisible && (browserWindowMode === "pip" || browserWindowMode === "minimized"))
    );
  }, [sidePanelTabExpanded, browserVisible, browserWindowMode]);

  var floatingBrowserVisible = browserVisible && !browserSuppressedForSide;

  useWbcFloatingBrowserAlignment(
    mainRef,
    sideVisible && floatingBrowserVisible && browserWindowMode === "pip",
    chat && chat.id
  );

  // Content can finish reflowing one frame after a message/ PiP resize. A
  // scrollHeight change does not emit a scroll event, so the synchronous
  // bottom restoration alone can still leave the live tail a few pixels above
  // the real bottom. Re-assert it after layout settles, but only while the
  // reader has not intentionally left the live tail.
  var scheduleStickyViewportRestore = useWbcCallback(function () {
    if (!stickRef.current || stickyRestoreRafRef.current) return;
    stickyRestoreRafRef.current = requestAnimationFrame(function () {
      stickyRestoreRafRef.current = 0;
      var thread = scrollRef.current;
      if (!thread || !stickRef.current) return;
      thread.scrollTop = thread.scrollHeight;
      setShowScrollToBottom(false);
    });
  }, []);

  var applyBrowserAvoidance = useWbcCallback(function (preserveViewport) {
    var stage = stageRef.current;
    var thread = scrollRef.current;
    if (!stage || !thread) return;
    var browserWindow = stage.querySelector(".wbc-browser-window.pip")
      || stage.querySelector(".wbc-browser-restore-float");
    var avoidedItems = thread.querySelectorAll(":scope > [data-wbc-thread-item]:is(.wbc-browser-avoid-left, .wbc-browser-avoid-right)");
    // Sidebar transitions resize the stage every frame. Without a PiP or a
    // lane left to clear, there is no avoidance work: do not enumerate the
    // transcript, touch its styles, or force layout through scroll metrics.
    // The resize observers independently preserve the live-tail position.
    if (!browserWindow && !avoidedItems.length) return;
    // Frozen offscreen rows keep their measured height; only live rows can
    // intersect the PiP. Recompute all rows when the resize protection ends.
    var items = Array.prototype.slice.call(thread.querySelectorAll(":scope > [data-wbc-thread-item]:not([data-wbc-resize-frozen])"));
    if (!items.length) return;
    avoidanceApplyingRef.current = true;
    if (avoidanceApplyingRafRef.current) cancelAnimationFrame(avoidanceApplyingRafRef.current);
    avoidanceApplyingRafRef.current = requestAnimationFrame(function () {
      avoidanceApplyingRafRef.current = 0;
      avoidanceApplyingRef.current = false;
    });

    // Preserve the reader's visual anchor across text reflow.  At the live tail
    // the bottom is the anchor; in scrollback it is the first visible entry.
    var anchorNode = null;
    var anchorOffset = 0;
    if (preserveViewport && !stickRef.current) {
      var anchorTarget = thread.scrollTop;
      var anchorLow = 0, anchorHigh = items.length;
      while (anchorLow < anchorHigh) {
        var anchorMid = Math.floor((anchorLow + anchorHigh) / 2);
        var anchorItem = items[anchorMid];
        if (anchorItem.offsetTop + anchorItem.offsetHeight <= anchorTarget) anchorLow = anchorMid + 1;
        else anchorHigh = anchorMid;
      }
      anchorNode = items[Math.min(anchorLow, items.length - 1)] || null;
      if (anchorNode) anchorOffset = anchorNode.offsetTop - thread.scrollTop;
    }

    function restoreViewport() {
      if (!preserveViewport) return;
      if (stickRef.current) {
        thread.scrollTop = thread.scrollHeight;
      } else if (anchorNode && anchorNode.isConnected) {
        thread.scrollTop = Math.max(0, anchorNode.offsetTop - anchorOffset);
      }
    }

    avoidedItems.forEach(function (item) {
      item.classList.remove("wbc-browser-avoid-left", "wbc-browser-avoid-right");
      item.style.removeProperty("--wbc-browser-avoid-start");
      item.style.removeProperty("--wbc-browser-avoid-end");
    });
    restoreViewport();

    if (!browserWindow) return;
    var browserRect = browserWindow.getBoundingClientRect();
    var threadRect = thread.getBoundingClientRect();
    var threadStyles = getComputedStyle(thread);
    var paddingLeft = parseFloat(threadStyles.paddingLeft) || 0;
    var paddingRight = parseFloat(threadStyles.paddingRight) || 0;
    var areaLeft = threadRect.left + paddingLeft;
    var areaWidth = Math.max(0, thread.clientWidth - paddingLeft - paddingRight);
    var gap = 14;
    var plan = wbcBrowserAvoidancePlan(areaLeft, areaWidth, browserRect.left, browserRect.width, gap);
    if (!plan) return;

    // Adding a lane can make a long entry taller and move later entries under
    // the fixed PiP.  Grow the avoided set monotonically for a few cheap passes
    // until no newly intersecting entry appears; never remove one mid-pass.
    for (var pass = 0; pass < 5; pass++) {
      var contentTop = thread.scrollTop + browserRect.top - threadRect.top - gap;
      var contentBottom = thread.scrollTop + browserRect.bottom - threadRect.top + gap;
      var low = 0, high = items.length;
      while (low < high) {
        var mid = Math.floor((low + high) / 2);
        var candidate = items[mid];
        if (candidate.offsetTop + candidate.offsetHeight <= contentTop) low = mid + 1;
        else high = mid;
      }
      var changed = false;
      for (var index = low; index < items.length; index++) {
        var item = items[index];
        if (item.offsetTop >= contentBottom) break;
        var expectedClass = plan.side === "left" ? "wbc-browser-avoid-left" : "wbc-browser-avoid-right";
        if (item.classList.contains(expectedClass)) continue;
        item.classList.add(expectedClass);
        item.style.setProperty("--wbc-browser-avoid-start", Math.round(plan.start) + "px");
        item.style.setProperty("--wbc-browser-avoid-end", Math.round(plan.end) + "px");
        changed = true;
      }
      if (!changed) break;
      restoreViewport();
    }
    scheduleStickyViewportRestore();
  }, [scheduleStickyViewportRestore]);

  var scheduleBrowserAvoidance = useWbcCallback(function () {
    if (avoidanceRafRef.current) return;
    avoidanceRafRef.current = requestAnimationFrame(function () {
      avoidanceRafRef.current = 0;
      // Width changes while a wheel/trackpad gesture is active alter message
      // heights and fight the browser's scroll position. Keep the current lane
      // assignment stable until the gesture settles, then recompute once. Once
      // it has settled, preserve either the live-tail bottom or the reader's
      // first visible entry because the narrower lane can increase row height.
      if (avoidanceScrollingRef.current) return;
      applyBrowserAvoidance(true);
    });
  }, [applyBrowserAvoidance]);
  resizeAvoidanceRef.current = scheduleBrowserAvoidance;

  // Moving toward older messages immediately releases the live-tail anchor,
  // even within the small bottom tolerance. Re-enable it only at the bottom.
  function onWheel(event) {
    if (event.deltaY < 0 && !event.ctrlKey) stickRef.current = false;
  }

  function onScroll() {
    var el = scrollRef.current;
    if (!el) return;
    stickRef.current = wbcShouldStickToConversationBottom(
      stickRef.current,
      lastObservedScrollTopRef.current,
      el.scrollTop,
      el.scrollHeight,
      el.clientHeight
    );
    lastObservedScrollTopRef.current = el.scrollTop;
    setShowScrollToBottom(!stickRef.current);
    if (!stickRef.current && stickyRestoreRafRef.current) {
      cancelAnimationFrame(stickyRestoreRafRef.current);
      stickyRestoreRafRef.current = 0;
    }
    // A wheel/trackpad gesture owns both scrollTop and the visible message
    // anchor. Do not change avoided message widths during the gesture: their
    // height reflow would make the transcript jump in the opposite direction.
    avoidanceScrollingRef.current = true;
    if (avoidanceScrollTimerRef.current) clearTimeout(avoidanceScrollTimerRef.current);
    avoidanceScrollTimerRef.current = setTimeout(function () {
      avoidanceScrollTimerRef.current = null;
      avoidanceScrollingRef.current = false;
      scheduleBrowserAvoidance();
    }, 120);
  }

  useWbcEffect(function () {
    var el = scrollRef.current;
    if (el && stickRef.current) {
      el.scrollTop = el.scrollHeight;
      scheduleStickyViewportRestore();
    }
  }, [messages.length, runtime && runtime.progress.length, runtime && runtime.activities && runtime.activities.length, runtime && runtime.segments && runtime.segments.length]);

  useWbcEffect(function () {
    stickRef.current = true;
    setShowScrollToBottom(false);
    var el = scrollRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
      lastObservedScrollTopRef.current = el.scrollTop;
    }
    scheduleStickyViewportRestore();
    scheduleBrowserAvoidance();
  }, [chat && chat.id]);

  useWbcEffect(function () {
    var stage = stageRef.current;
    var thread = scrollRef.current;
    if (!stage || !thread) return undefined;
    function syncBottomAfterLayout() {
      if (stickRef.current) {
        scheduleStickyViewportRestore();
        return;
      }
      // Collapsing details can bring the bottom back to a stationary viewport
      // without a scroll event. Ignore intermediate animation and frozen rows.
      if (thread.wbcDisclosureActive || thread.wbcResizeActive || !thread.clientHeight) return;
      if (thread.scrollTop + thread.clientHeight < thread.scrollHeight) return;
      lastObservedScrollTopRef.current = thread.scrollTop;
      stickRef.current = true;
      setShowScrollToBottom(false);
    }
    function onTranscriptResize() {
      if (avoidanceApplyingRef.current) return;
      if (document.body.classList.contains("wbc-resizing-side-agent")) return;
      syncBottomAfterLayout();
      scheduleBrowserAvoidance();
    }
    var observedItems = typeof WeakSet === "function" ? new WeakSet() : null;
    var resizeObserver = typeof ResizeObserver === "function"
      ? new ResizeObserver(onTranscriptResize)
      : null;
    function observeItems() {
      if (!resizeObserver) return;
      thread.querySelectorAll(":scope > [data-wbc-thread-item]").forEach(function (item) {
        if (observedItems && observedItems.has(item)) return;
        if (observedItems) observedItems.add(item);
        resizeObserver.observe(item);
      });
    }
    observeItems();
    if (resizeObserver) resizeObserver.observe(stage);
    var mutationObserver = typeof MutationObserver === "function"
      ? new MutationObserver(function (records) {
          observeItems();
          // Removing an entire row need not resize any remaining row.
          if (records.some(record => record.removedNodes.length)) syncBottomAfterLayout();
          else scheduleStickyViewportRestore();
          scheduleBrowserAvoidance();
        })
      : null;
    if (mutationObserver) mutationObserver.observe(thread, { childList: true });
    function preserveTraceDisclosureAnchor(event) {
      var detail = event && event.detail || {};
      var anchor = detail.anchor;
      if (!anchor || !anchor.isConnected) return;
      var anchorTop = anchor.getBoundingClientRect().top;
      // Expanding a disclosure is an explicit reading action. Release the
      // live-tail lock before ResizeObserver sees the taller row; otherwise
      // sticky-bottom restoration scrolls to the new bottom and makes the
      // details look as though they opened upward above the clicked summary.
      if (detail.expanding) {
        stickRef.current = false;
        setShowScrollToBottom(true);
      }
      if (stickyRestoreRafRef.current) {
        cancelAnimationFrame(stickyRestoreRafRef.current);
        stickyRestoreRafRef.current = 0;
      }
      if (traceDisclosureRafRef.current) cancelAnimationFrame(traceDisclosureRafRef.current);
      traceDisclosureRafRef.current = requestAnimationFrame(function () {
        traceDisclosureRafRef.current = requestAnimationFrame(function () {
          traceDisclosureRafRef.current = 0;
          if (!anchor.isConnected) return;
          thread.scrollTop += anchor.getBoundingClientRect().top - anchorTop;
          lastObservedScrollTopRef.current = thread.scrollTop;
        });
      });
    }
    thread.addEventListener("workbench:trace-disclosure", preserveTraceDisclosureAnchor);
    thread.addEventListener("workbench:transcript-resize-end", syncBottomAfterLayout);
    window.addEventListener("workbench:browser-layout", scheduleBrowserAvoidance);
    window.addEventListener("resize", scheduleBrowserAvoidance);
    scheduleBrowserAvoidance();
    return function () {
      if (avoidanceRafRef.current) cancelAnimationFrame(avoidanceRafRef.current);
      avoidanceRafRef.current = 0;
      if (avoidanceApplyingRafRef.current) cancelAnimationFrame(avoidanceApplyingRafRef.current);
      avoidanceApplyingRafRef.current = 0;
      avoidanceApplyingRef.current = false;
      if (stickyRestoreRafRef.current) cancelAnimationFrame(stickyRestoreRafRef.current);
      stickyRestoreRafRef.current = 0;
      avoidanceScrollingRef.current = false;
      if (avoidanceScrollTimerRef.current) clearTimeout(avoidanceScrollTimerRef.current);
      avoidanceScrollTimerRef.current = null;
      if (traceDisclosureRafRef.current) cancelAnimationFrame(traceDisclosureRafRef.current);
      traceDisclosureRafRef.current = 0;
      if (resizeObserver) resizeObserver.disconnect();
      if (mutationObserver) mutationObserver.disconnect();
      thread.removeEventListener("workbench:trace-disclosure", preserveTraceDisclosureAnchor);
      thread.removeEventListener("workbench:transcript-resize-end", syncBottomAfterLayout);
      window.removeEventListener("workbench:browser-layout", scheduleBrowserAvoidance);
      window.removeEventListener("resize", scheduleBrowserAvoidance);
    };
  }, [scheduleBrowserAvoidance, scheduleStickyViewportRestore, project && project.id]);

  useWbcEffect(function () {
    scheduleBrowserAvoidance();
  }, [messages.length, runtime && runtime.progress && runtime.progress.length, runtime && runtime.activities && runtime.activities.length, browserVisible, browserWindowMode, sideVisible]);

  var { selectionMenu, selectionMenuRef, askAboutSelection } = useSideChatSelection({
    enabled: !!onAskSelection,
    threadRef: scrollRef,
    chatId: chat && chat.id,
    onAskSelection: onAskSelection,
  });

  function followOnSubmit(callback) {
    return callback && ((...args) => {
      history.followLatest();
      setShowScrollToBottom(false);
      return callback(...args);
    });
  }
  const sendFromThread = followOnSubmit(onSend);
  const answerFromThread = followOnSubmit(onAnswer);
  const guideFromThread = followOnSubmit(onGuidance);

  function scrollToConversationBottom() {
    var el = scrollRef.current;
    if (!el) return;
    stickRef.current = true;
    setShowScrollToBottom(false);
    lastObservedScrollTopRef.current = el.scrollTop;
    wbcScrollThreadToBottom(el);
    scheduleStickyViewportRestore();
  }

  function handleChatDragEnter(event) {
    if (!onOpenDroppedChat || !wbcHasChatDrag(event)) return;
    event.preventDefault();
    setChatDropActive(true);
  }

  function handleChatDragOver(event) {
    if (!onOpenDroppedChat || !wbcHasChatDrag(event)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
    setChatDropActive(true);
  }

  function handleChatDragLeave(event) {
    if (event.currentTarget.contains(event.relatedTarget)) return;
    setChatDropActive(false);
  }

  function handleChatDrop(event) {
    if (!onOpenDroppedChat || !wbcHasChatDrag(event)) return;
    event.preventDefault();
    event.stopPropagation();
    setChatDropActive(false);
    var payload = wbcReadChatDrag(event);
    if (payload && onOpenDroppedChat) onOpenDroppedChat(payload.id);
  }

  var selectionMenuPortal = (
    <WbcSideChatSelectionMenu menu={selectionMenu} menuRef={selectionMenuRef} onAsk={askAboutSelection} />
  );

  if (!project && !isSecondary) {
    return <main className="wbc-main"><div className="workbench-empty">{wbcT("workbenchChat.noProject", "Select a project first.")}</div></main>;
  }

  return (
    <RootTag
      ref={mainRef}
      className={surfaceCfg.className + (chatDropActive ? " chat-drop-active" : "")}
      aria-label={surfaceCfg.ariaLabel}
      onDragEnter={handleChatDragEnter}
      onDragOver={handleChatDragOver}
      onDragLeave={handleChatDragLeave}
      onDrop={handleChatDrop}
    >
      {surfaceCfg.header}
      {chatDropActive && (
        <div className="wbc-chat-open-drop-hint" role="status">
          {wbcT("workbenchChat.dropToOpen", "Release to open this conversation")}
        </div>
      )}
      {error && <WbcErrorNotice message={error} kind={errorKind} onRetry={onRetry} retryBlockedReason={errorKind === "message" && running ? wbcT("workbenchChat.error.retryWaiting", "Waiting for the run to end") : ""} onDiagnose={() => openDoctor(failureScope(project, chat, error))} />}
      <WbcMessageActionsProvider projectId={project && project.id} chatId={composerChat && composerChat.id} displayMessages={projection.displayMessages} running={running}
        canFork={wbcChatSupportsFork(chat)} onDeleteMessages={onDeleteMessages} onForkFromMessage={onForkFromMessage} onAskSelection={onAskSelection}>
      <div
        className={surfaceCfg.stageClass + (browserWindowMode === "maximized" ? " browser-window-maximized" : "")}
        ref={stageRef}
      >
      <div
        className={"wbc-thread" + (messages.length ? " wbc-thread-messages" : "")}
        data-cyrene-revision-volatile="true"
        ref={scrollRef}
        tabIndex={0}
        onScroll={onScroll}
        onWheel={onWheel}
        onAnimationEnd={function (event) {
          if (event.animationName === "wbc-retry-output-clear" && onRetryClearAnimationEnd) {
            onRetryClearAnimationEnd();
          }
        }}
        onContextMenu={onConversationContextMenu}
      >
        {loading && (!chat || (isSecondary && !Array.isArray(chat.messages))) && (
          <div className="wbc-empty-thread wbc-loading-thread" role="status">
            <span className="wbc-spinner" aria-hidden="true"></span>
            <b>{wbcT("workbenchChat.loadingConversation", "Loading conversation…")}</b>
          </div>
        )}
        {messages.length === 0 && !runtime && !loading && !error && (
          <div className="wbc-empty-thread">
            <div className="wbc-empty-icon">{WBC_ICONS.chat}</div>
            <b>{surfaceCfg.emptyTitle}</b>
            <p>{surfaceCfg.emptyBody}</p>
          </div>
        )}
        <WbcConversationMessages
          chat={visibleChat}
          composerChat={composerChat}
          runtimeEngine={runtimeEngine}
          retryClearingMessageIds={retryClearingMessageIds}
          onAnswer={answerFromThread}
          onEditMessage={onEditMessage}
          onOpenFile={onOpenFile}
          onOpenBoost={onOpenBoost}
          onRetryMessage={onRetryMessage}
        />
      </div>
      <WbcConversationNavigator threadRef={scrollRef} chatId={chat && chat.id} messagesRevision={projection.durableMessages} />
      {selectionMenuPortal}
      {!isSecondary && (
        <div className="wbc-browser-movement-region">
          <WbcBrowserFloatingSurface
            browserState={browserState}
            browserSessionId={browserSessionId}
            visible={floatingBrowserVisible}
            mode={browserWindowMode}
            composerDocked={!sideVisible}
            runtime={runtime}
            running={running}
            latestAssistantReplyId={latestAssistantReplyId}
            latestAssistantReplyText={latestAssistantReplyText}
            onSend={sendFromThread}
            onGuidance={guideFromThread}
            onInterrupt={onInterrupt}
            onMaximize={onBrowserMaximize}
            onRestore={onBrowserRestore}
            onTakeoverComplete={onBrowserTakeoverComplete}
          />
        </div>
      )}
      </div>
      <WbcComposer
        key={surfaceCfg.composerKey}
        chat={composerChat}
        project={project}
        runtime={runtime}
        running={running}
        error={error}
        errorKind={errorKind}
        draftNamespace={surfaceCfg.draftNamespace}
        excludeClientCommands={surfaceCfg.excludeClientCommands}
        autoFocus={surfaceCfg.autoFocus}
        placeholder={surfaceCfg.placeholder}
        leadingAttachment={surfaceCfg.leadingAttachment}
        topOverlay={showScrollToBottom ? (
          <WbcScrollToBottomButton onClick={scrollToConversationBottom} />
        ) : null}
        onSend={sendFromThread}
        onAnswer={answerFromThread}
        onGuidance={guideFromThread}
        onInterrupt={onInterrupt}
        onClientCommand={onClientCommand}
        draftAgent={draftAgent}
        onDraftAgentChange={onDraftAgentChange}
        onSwitchAgent={onSwitchAgent}
        onOpenAgentDetail={onOpenAgentDetail}
      />
      </WbcMessageActionsProvider>
    </RootTag>
  );
}

function wbcQuestionOptionValue(option) {
  if (typeof option === "string") return option;
  // Agent-defined permission options submit their original option id
  // (handoff §11.1); never re-map by localized label or index. Legacy string
  // options and label-only objects keep their historical behavior.
  return String(
    option
    && (
      option.optionId
      || option.id
      || option.label
      || option.title
      || option.value
      || option.description
    )
    || ""
  ).trim();
}

function wbcQuestionOptionLabel(option) {
  return String(option && (option.label || option.title) || wbcQuestionOptionValue(option));
}

function wbcIsLiveAgentRequest(pending) {
  var kind = String(pending && pending.kind || "");
  return kind === "permission.requested" || kind === "elicitation.requested";
}

function wbcPermissionOptionLabel(option, index, total) {
  return permissionOptionLabel(option, index, total, function (key, fallback) {
    return wbcT(key, fallback);
  });
}

function wbcPermissionQuestionText(pending) {
  var i18n = workbenchServices.i18n();
  return i18n.permissionQuestionText(pending, i18n.getLang());
}

function wbcVoiceQuestionText(pending) {
  var question = pending && typeof pending === "object" ? pending : {};
  var kind = String(question.kind || "");
  var isPermission = kind === "permission.requested"
    || workbenchServices.model().isPermissionQuestionKind(kind, question.options);
  var text = String(isPermission
    ? wbcPermissionQuestionText(question)
    : (question.text || wbcT("workbenchChat.questionFallback", "Agent needs your confirmation to continue."))).trim();
  var options = Array.isArray(question.options) ? question.options : [];
  var optionText = options.map(function (option, index) {
    if (isPermission) return wbcPermissionOptionLabel(option, index, options.length);
    return wbcQuestionOptionLabel(option);
  }).filter(Boolean).join("。 ");
  return [text, optionText].filter(Boolean).join("。 ");
}

function wbcElicitationFields(pending) {
  var question = pending && typeof pending === "object" ? pending : {};
  var schema = question.schema && typeof question.schema === "object" ? question.schema : {};
  var properties = schema.properties && typeof schema.properties === "object" ? schema.properties : {};
  var required = new Set(Array.isArray(schema.required) ? schema.required.map(String) : []);
  var fields = [];
  Object.keys(properties).slice(0, 50).forEach(function (name) {
    var item = properties[name];
    if (!item || typeof item !== "object") return;
    var type = Array.isArray(item.type) ? item.type.find(function (value) { return value !== "null"; }) : item.type;
    type = String(type || (Array.isArray(item.enum) ? "string" : "string"));
    if (["string", "number", "integer", "boolean"].indexOf(type) < 0 && !Array.isArray(item.enum)) return;
    var enumNames = Array.isArray(item.enumNames) ? item.enumNames : (Array.isArray(item["x-enumNames"]) ? item["x-enumNames"] : []);
    fields.push({
      name: String(name),
      title: String(item.title || name),
      description: String(item.description || ""),
      type: type,
      inputType: type === "number" || type === "integer" ? "number" : (String(item.format || "") === "password" ? "password" : "text"),
      required: required.has(String(name)),
      defaultValue: item.default,
      placeholder: String(item.placeholder || item.examples && item.examples[0] || ""),
      minimum: item.minimum,
      maximum: item.maximum,
      minLength: item.minLength,
      maxLength: item.maxLength,
      enumValues: (Array.isArray(item.enum) ? item.enum : []).map(function (value, index) {
        return { value: value, label: String(enumNames[index] != null ? enumNames[index] : value) };
      }),
    });
  });
  (Array.isArray(question.fields) ? question.fields : []).slice(0, 50).forEach(function (item, index) {
    if (!item || typeof item !== "object") return;
    var name = String(item.name || item.id || ("field_" + index));
    if (fields.some(function (field) { return field.name === name; })) return;
    var choices = Array.isArray(item.options) ? item.options : (Array.isArray(item.enum) ? item.enum : []);
    var type = String(item.type || (choices.length ? "string" : "string")).toLowerCase();
    fields.push({
      name: name,
      title: String(item.label || item.title || name),
      description: String(item.description || item.help || ""),
      type: type,
      inputType: type === "number" || type === "integer" ? "number" : (type === "password" ? "password" : "text"),
      required: item.required === true,
      defaultValue: item.defaultValue != null ? item.defaultValue : item.default,
      placeholder: String(item.placeholder || ""),
      minimum: item.minimum,
      maximum: item.maximum,
      minLength: item.minLength,
      maxLength: item.maxLength,
      enumValues: choices.map(function (choice) {
        if (choice && typeof choice === "object") return { value: choice.value != null ? choice.value : choice.id, label: String(choice.label || choice.name || choice.value || choice.id || "") };
        return { value: choice, label: String(choice) };
      }),
    });
  });
  return fields;
}

function wbcElicitationInitialValues(fields) {
  var values = {};
  (fields || []).forEach(function (field) {
    if (field.defaultValue != null) values[field.name] = field.defaultValue;
    else if (field.type === "boolean") values[field.name] = false;
    else if (field.required && field.enumValues.length) values[field.name] = field.enumValues[0].value;
    else values[field.name] = "";
  });
  return values;
}

function wbcValidateElicitationForm(fields, values) {
  var errors = {};
  var normalized = {};
  (fields || []).forEach(function (field) {
    var raw = values[field.name];
    var empty = raw == null || raw === "";
    if (field.required && empty) {
      errors[field.name] = wbcT("workbenchChat.elicitationRequired", "This field is required.");
      return;
    }
    if (empty && !field.required) return;
    if (field.type === "number" || field.type === "integer") {
      var numeric = Number(raw);
      if (!Number.isFinite(numeric) || (field.type === "integer" && !Number.isInteger(numeric))) {
        errors[field.name] = field.type === "integer" ? wbcT("workbenchChat.elicitationInteger", "Enter a whole number.") : wbcT("workbenchChat.elicitationNumber", "Enter a valid number.");
        return;
      }
      if (field.minimum != null && numeric < Number(field.minimum)) errors[field.name] = wbcT("workbenchChat.elicitationMinimum", "Value must be at least {value}.", { value: field.minimum });
      if (field.maximum != null && numeric > Number(field.maximum)) errors[field.name] = wbcT("workbenchChat.elicitationMaximum", "Value must be at most {value}.", { value: field.maximum });
      normalized[field.name] = numeric;
      return;
    }
    var text = String(raw);
    if (field.minLength != null && text.length < Number(field.minLength)) errors[field.name] = wbcT("workbenchChat.elicitationMinLength", "Enter at least {value} characters.", { value: field.minLength });
    if (field.maxLength != null && text.length > Number(field.maxLength)) errors[field.name] = wbcT("workbenchChat.elicitationMaxLength", "Enter no more than {value} characters.", { value: field.maxLength });
    normalized[field.name] = field.type === "boolean" ? raw === true : raw;
  });
  return { valid: Object.keys(errors).length === 0, errors: errors, values: normalized };
}

// A paused chat run awaiting the user's answer to a permission elevation or a
// clarification (ask_user). Renders the question + option buttons inline at the
// bottom of the thread; each answer resumes the same round server-side.

export { useWbcComposerReserveHeight, WbcConversationMessages, WbcMain, WbcThreadItem, wbcElicitationFields, wbcElicitationInitialValues, wbcIsLiveAgentRequest, wbcPermissionOptionLabel, wbcPermissionQuestionText, wbcQuestionOptionLabel, wbcQuestionOptionValue, wbcSelectionTextRect, wbcValidateElicitationForm, wbcVoiceQuestionText }
