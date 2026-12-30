import { workbenchServices } from "../runtime/services.jsx"
import { BrowserTabUrlMenuItems } from "../file-context-menu/surface-helpers.jsx"
import { hasLiveBrowserReplacement, isLaunchScreenActive, shouldHideBrowserSurface, subscribeBrowserContainerMotion } from "./surface-geometry.mjs"

// Cyrene UI — live browser viewport (M2 screencast + S3 user control)
// Renders the agent's browser screencast (via the /ws/browser WebSocket) plus a
// ribbon describing the latest action. The user can TAKE CONTROL of the live
// view: mouse/keyboard events are forwarded over the same socket and injected
// into the headless page via CDP, so the user drives the very session the agent
// uses — no native window needed. For sites that fingerprint headless (e.g.
// CAPTCHA) a native-window escape hatch (/api/browser/takeover) is offered.
// The agent-initiated login takeover card (M3, browser_request_takeover) still
// appears when the backend emits browser_takeover_request.

function BrowserViewportPanel(props) {
  if (window.cyrene && window.cyrene.browser) {
    return React.createElement(ElectronBrowserViewportPanel, props);
  }
  return React.createElement(ScreencastBrowserViewportPanel, props);
}

function browserErrorText(err, key, fallback) {
  var raw = String((err && err.message) || err || "").trim();
  if (raw) {
    var fallbackKeys = {
      "browser action failed": "browser.error.actionFailed",
      "capture failed": "browser.error.captureFailed",
      "browser unavailable": "browser.error.unavailable",
    };
    if (fallbackKeys[raw.toLowerCase()]) {
      key = fallbackKeys[raw.toLowerCase()];
      raw = "";
    }
  }
  if (raw) {
    try {
      var api = workbenchServices.api();
      if (api && typeof api.errorText === "function") return api.errorText(err);
    } catch (e) {}
    return raw;
  }
  try {
    return workbenchServices.i18n().t(key, null, fallback);
  } catch (e) {
    return fallback;
  }
}

function browserLabel(key, fallback) {
  try { return workbenchServices.i18n().t(key, null, fallback); } catch (e) { return fallback; }
}

function BrowserIcon({ name, size }) {
  size = size || 16;
  var common = {
    viewBox: "0 0 24 24",
    width: size,
    height: size,
    fill: "none",
    stroke: "currentColor",
    strokeWidth: "2",
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": "true",
  };
  if (name === "back") return <svg {...common}><path d="m15 18-6-6 6-6" /></svg>;
  if (name === "forward") return <svg {...common}><path d="m9 18 6-6-6-6" /></svg>;
  if (name === "reload") return <svg {...common}><path d="M19.5 12a7.5 7.5 0 1 1-7.5-7.5c2.1 0 4.1.83 5.62 2.28L19.5 8.6" /><path d="M19.5 4.4v4.2h-4.2" /></svg>;
  if (name === "go") return <svg {...common}><path d="M5 12h14" /><path d="m13 6 6 6-6 6" /></svg>;
  if (name === "plus") return <svg {...common}><path d="M12 5v14" /><path d="M5 12h14" /></svg>;
  if (name === "close") return <svg {...common}><path d="M18 6 6 18" /><path d="m6 6 12 12" /></svg>;
  if (name === "volume") return <svg {...common}><path d="M11 5.5 6.5 9H3.5v6h3l4.5 3.5V5.5Z" /><path d="M15.2 9.1a4.2 4.2 0 0 1 0 5.8" /><path d="M17.8 6.8a7.4 7.4 0 0 1 0 10.4" /></svg>;
  if (name === "muted") return <svg {...common}><path d="M11 5.5 6.5 9H3.5v6h3l4.5 3.5V5.5Z" /><path d="m16 9.5 4.5 5" /><path d="m20.5 9.5-4.5 5" /></svg>;
  if (name === "microphone") return <svg {...common}><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5.5 10.5a6.5 6.5 0 0 0 13 0M12 17v4M9 21h6" /></svg>;
  if (name === "fullscreen") return <svg {...common}><path d="M8 3H3v5M16 3h5v5M8 21H3v-5M21 16v5h-5" /></svg>;
  return null;
}

function ElectronBrowserViewportPanel({ roundId, browserSessionId, onClose, browserState, desiredTabId, zoomEnabled = true, resizeEdgeHintEnabled = false, hideTabStrip = false, hideReload = false, hideMute = false, splitChrome = false }) {
  browserState = browserState || workbenchServices.data().state.browser;
  const bridge = window.cyrene && window.cyrene.browser;
  const electronSessionId = String(browserSessionId || (browserState && browserState.sessionId) || "").trim();
  const hostRef = React.useRef(null);
  const surfaceRef = React.useRef(null);
  const addressRef = React.useRef(null);
  const boundsRafRef = React.useRef(0);
  const lastBoundsRef = React.useRef("");
  const resizeEdgeHintActiveRef = React.useRef(false);
  const overlayObscuredRef = React.useRef(false);
  const overlayPreviewTokenRef = React.useRef(0);
  const overlayPreviewRef = React.useRef(null);
  const splitEntranceTokenRef = React.useRef(0);
  const windowInteractionRef = React.useRef(false);
  const interactionPreviewTokenRef = React.useRef(0);
  const interactionPreviewMountedRef = React.useRef(false);
  const interactionKindRef = React.useRef("");
  const modeTargetBoundsRef = React.useRef(null);
  const modeTargetPreviewRef = React.useRef(null);
  const modePreparedRef = React.useRef(false);
  const tabMenuPreviewTokenRef = React.useRef(0);
  const [state, setState] = React.useState({ tabs: [], activeTabId: "", activeTab: null });
  const [address, setAddress] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  const [interactionPreview, setInteractionPreview] = React.useState(null);
  const [tabMenuPreview, setTabMenuPreview] = React.useState(null);
  const [overlayPreview, setOverlayPreview] = React.useState(null);
  const [splitEntrancePreview, setSplitEntrancePreview] = React.useState(null);
  const [tabContextMenu, setTabContextMenu] = React.useState(null);

  const active = state.activeTab || null;
  const tabs = Array.isArray(state.tabs) ? state.tabs : [];
  const videoFullscreen = state.videoFullscreen || {};
  const videoFullscreenActive = videoFullscreen.active === true;

  function refreshState() {
    if (!bridge || typeof bridge.getState !== "function") return;
    bridge.getState(electronSessionId).then(function (next) {
      if (next && next.ok !== false && String(next.sessionId || "") === electronSessionId) setState(next);
    }).catch(function () {});
  }

  React.useEffect(function () {
    refreshState();
    if (!bridge || typeof bridge.onState !== "function") return undefined;
    return bridge.onState(function (next) {
      if (next && next.ok !== false && String(next.sessionId || "") === electronSessionId) setState(next);
    });
  }, [electronSessionId]);

  React.useEffect(function () {
    if (!tabContextMenu && !tabMenuPreview) return undefined;
    function close() { closeTabContextMenu(); }
    function onKeyDown(event) { if (event.key === "Escape") close(); }
    window.addEventListener("resize", close);
    window.addEventListener("scroll", close, true);
    document.addEventListener("keydown", onKeyDown);
    return function () {
      window.removeEventListener("resize", close);
      window.removeEventListener("scroll", close, true);
      document.removeEventListener("keydown", onKeyDown);
      scheduleBounds();
    };
  }, [!!tabContextMenu || !!tabMenuPreview]);

  React.useEffect(function () {
    if (!bridge || typeof bridge.setContext !== "function") return undefined;
    setState({ sessionId: electronSessionId, tabs: [], activeTabId: "", activeTab: null });
    const rid = String(roundId || (browserState && browserState.roundId) || "").trim();
    let cancelled = false;
    bridge.setContext({ sessionId: electronSessionId, roundId: rid }).then(async function (next) {
      if (cancelled || !next || next.ok === false || next.sessionId !== electronSessionId) return;
      if (desiredTabId && next.activeTabId !== desiredTabId && next.tabs?.some(tab => tab.id === desiredTabId)) {
        next = await bridge.activateTab({ sessionId: electronSessionId, tabId: desiredTabId });
      }
      if (!cancelled && next?.ok !== false && next?.sessionId === electronSessionId) setState(next);
    }).catch(function (err) { if (!cancelled) setError(browserErrorText(err, "browser.error.actionFailed", "Browser action failed")); });
    return function () { cancelled = true; };
  }, [electronSessionId, desiredTabId, roundId, browserState && browserState.roundId]);

  React.useEffect(function () {
    const nextUrl = (active && active.url) || "";
    setAddress(nextUrl === "about:blank" ? "" : nextUrl);
  }, [active && active.id, active && active.url]);

  function sendBounds(visible) {
    if (!bridge || typeof bridge.setBounds !== "function") return Promise.resolve(false);
    const node = surfaceRef.current;
    const rect = node ? node.getBoundingClientRect() : null;
    if (shouldHideBrowserSurface(visible, overlayObscuredRef.current, windowInteractionRef.current, node, rect, window)) {
      if (lastBoundsRef.current === "hidden") return Promise.resolve(true);
      lastBoundsRef.current = "hidden";
      return bridge.setBounds({ sessionId: electronSessionId, visible: false }).then(function () {
        return true;
      }).catch(function () {
        lastBoundsRef.current = "";
        return false;
      });
    }
    const browserWindow = node.closest(".wbc-browser-window");
    const borderRadius = 0;
    const pageCornerRadius = browserWindow && browserWindow.classList.contains("pip")
      ? 8
      : (browserWindow && browserWindow.classList.contains("maximized") ? 12 : 0);
    const payload = {
      sessionId: electronSessionId,
      visible: true,
      x: rect.left,
      y: rect.top,
      width: Math.max(0, rect.width),
      height: Math.max(0, rect.height),
      borderRadius: borderRadius,
      pageCornerRadius: pageCornerRadius,
      zoomEnabled: zoomEnabled !== false,
      resizeEdgeHintEnabled: resizeEdgeHintEnabled === true,
      // A PiP -> portal/maximized handoff remounts this renderer surface. The
      // previous owner may have left Electron in a prepared (hidden) bounds
      // transition after its event listeners unmounted. Every newly measured
      // visible surface is authoritative, so let it cancel that stale state
      // and reveal the existing WebContentsView immediately.
      forceVisible: true,
      resizeEdgeHintActive: resizeEdgeHintActiveRef.current,
    };
    const signature = [
      electronSessionId,
      Math.round(rect.left),
      Math.round(rect.top),
      Math.round(rect.width),
      Math.round(rect.height),
      borderRadius,
      pageCornerRadius,
      resizeEdgeHintActiveRef.current,
    ].join(":");
    if (lastBoundsRef.current === signature) return Promise.resolve(true);
    lastBoundsRef.current = signature;
    return bridge.setBounds(payload).then(function () {
      return true;
    }).catch(function () {
      if (lastBoundsRef.current === signature) lastBoundsRef.current = "";
      return false;
    });
  }

  function scheduleBounds() {
    if (boundsRafRef.current) cancelAnimationFrame(boundsRafRef.current);
    boundsRafRef.current = requestAnimationFrame(function () {
      boundsRafRef.current = 0;
      sendBounds(true);
    });
  }

  function restoreNativeAfterPreview() {
    const node = surfaceRef.current;
    if (!bridge || typeof bridge.setBounds !== "function" || !node) return Promise.resolve(false);
    const token = overlayPreviewTokenRef.current;
    const current = () => token === overlayPreviewTokenRef.current && surfaceRef.current === node;
    const rect = node.getBoundingClientRect();
    if (shouldHideBrowserSurface(true, overlayObscuredRef.current, windowInteractionRef.current, node, rect, window)) {
      return sendBounds(false).then(() => false);
    }
    const browserWindow = node.closest(".wbc-browser-window");
    const pageCornerRadius = browserWindow && browserWindow.classList.contains("pip")
      ? 8
      : (browserWindow && browserWindow.classList.contains("maximized") ? 12 : 0);
    const payload = {
      sessionId: electronSessionId, visible: true, x: rect.left, y: rect.top,
      width: Math.max(0, rect.width), height: Math.max(0, rect.height), borderRadius: 0,
      pageCornerRadius, zoomEnabled: zoomEnabled !== false,
      resizeEdgeHintEnabled: resizeEdgeHintEnabled === true, resizeEdgeHintActive: resizeEdgeHintActiveRef.current,
    };
    lastBoundsRef.current = "";
    // Warm the compositor at the target size while the renderer snapshot is
    // still visible. Commit resolves only after Electron has observed a live
    // frame, so removing the snapshot cannot expose a transient white surface.
    function restoreCurrentBounds() {
      if (!current()) return false;
      lastBoundsRef.current = "";
      return sendBounds(true);
    }
    return bridge.setBounds({ ...payload, transition: "prepare" }).then(function (prepared) {
      if (!current() || prepared?.superseded) return false;
      if (prepared && prepared.transitionPrepared) {
        return bridge.setBounds({ ...payload, transition: "commit", transitionToken: prepared.transitionToken });
      }
      return restoreCurrentBounds();
    }).catch(restoreCurrentBounds);
  }

  function finishWindowInteraction(token) {
    const node = surfaceRef.current;
    if (!bridge || typeof bridge.setBounds !== "function" || !node || overlayObscuredRef.current || isLaunchScreenActive(document)) {
      windowInteractionRef.current = false;
      interactionPreviewMountedRef.current = false;
      setInteractionPreview(null);
      lastBoundsRef.current = "";
      scheduleBounds();
      return;
    }
    const rect = node.getBoundingClientRect();
    const browserWindow = node.closest(".wbc-browser-window");
    const borderRadius = 0;
    const pageCornerRadius = browserWindow && browserWindow.classList.contains("pip")
      ? 8
      : (browserWindow && browserWindow.classList.contains("maximized") ? 12 : 0);
    const signature = [
      electronSessionId,
      Math.round(rect.left),
      Math.round(rect.top),
      Math.round(rect.width),
      Math.round(rect.height),
      borderRadius,
      pageCornerRadius,
      resizeEdgeHintActiveRef.current,
    ].join(":");
    bridge.setBounds({
      sessionId: electronSessionId,
      visible: true,
      transition: true,
      x: rect.left,
      y: rect.top,
      width: Math.max(0, rect.width),
      height: Math.max(0, rect.height),
      borderRadius: borderRadius,
      pageCornerRadius: pageCornerRadius,
      zoomEnabled: zoomEnabled !== false,
      resizeEdgeHintEnabled: resizeEdgeHintEnabled === true,
      resizeEdgeHintActive: resizeEdgeHintActiveRef.current,
    }).then(function () {
      if (interactionPreviewTokenRef.current !== token) return;
      lastBoundsRef.current = signature;
      windowInteractionRef.current = false;
      interactionPreviewMountedRef.current = false;
      setInteractionPreview(null);
      scheduleBounds();
    }).catch(function () {
      if (interactionPreviewTokenRef.current !== token) return;
      lastBoundsRef.current = "";
      windowInteractionRef.current = false;
      interactionPreviewMountedRef.current = false;
      setInteractionPreview(null);
      scheduleBounds();
    });
  }

  function commitPreparedModeTransition(token) {
    const target = modeTargetBoundsRef.current;
    if (!bridge || typeof bridge.setBounds !== "function" || !target || overlayObscuredRef.current || isLaunchScreenActive(document)) {
      modePreparedRef.current = false;
      finishWindowInteraction(token);
      return;
    }
    bridge.setBounds({
      ...target,
      sessionId: electronSessionId,
      visible: true,
      transition: "commit",
      transitionToken: modeTargetPreviewRef.current?.transitionToken,
      zoomEnabled: zoomEnabled !== false,
      resizeEdgeHintEnabled: resizeEdgeHintEnabled === true,
    }).then(function () {
      if (interactionPreviewTokenRef.current !== token) return;
      modePreparedRef.current = false;
      modeTargetBoundsRef.current = null;
      modeTargetPreviewRef.current = null;
      lastBoundsRef.current = "";
      windowInteractionRef.current = false;
      interactionPreviewMountedRef.current = false;
      setInteractionPreview(null);
      scheduleBounds();
    }).catch(function () {
      if (interactionPreviewTokenRef.current !== token) return;
      modePreparedRef.current = false;
      modeTargetBoundsRef.current = null;
      modeTargetPreviewRef.current = null;
      lastBoundsRef.current = "";
      windowInteractionRef.current = false;
      interactionPreviewMountedRef.current = false;
      setInteractionPreview(null);
      scheduleBounds();
    });
  }

  function publishModeTargetReady(previewToken, fallback) {
    if (!windowInteractionRef.current
      || interactionPreviewTokenRef.current !== previewToken) return;
    window.dispatchEvent(new CustomEvent("workbench:browser-transition-target-ready", {
      detail: { sessionId: electronSessionId, fallback: fallback === true },
    }));
  }

  function prepareModeTargetFrame(previewToken) {
    var target = modeTargetBoundsRef.current;
    if (!bridge || typeof bridge.setBounds !== "function" || !target) {
      publishModeTargetReady(previewToken, true);
      return;
    }
    bridge.setBounds({
      ...target,
      sessionId: electronSessionId,
      visible: true,
      transition: "prepare",
      zoomEnabled: zoomEnabled !== false,
      resizeEdgeHintEnabled: resizeEdgeHintEnabled === true,
    }).then(function (result) {
      if (!windowInteractionRef.current
        || interactionPreviewTokenRef.current !== previewToken) return;
      if (!result || result.ok === false || !result.pngBase64) {
        publishModeTargetReady(previewToken, true);
        return;
      }
      var targetSrc = "data:image/png;base64," + result.pngBase64;
      var decodedImage = new Image();
      decodedImage.src = targetSrc;
      var decoded = typeof decodedImage.decode === "function"
        ? decodedImage.decode().catch(function () {})
        : new Promise(function (resolve) {
            decodedImage.onload = resolve;
            decodedImage.onerror = resolve;
          });
      Promise.resolve(decoded).then(function () {
        if (!windowInteractionRef.current
          || interactionPreviewTokenRef.current !== previewToken) return;
        modePreparedRef.current = true;
        // Do not mount the target bitmap yet. Mounting it while the shell is
        // still PiP makes the page visibly rescale before the window changes.
        // The parent commits this pending bitmap and the target shell together
        // inside one ReactDOM.flushSync transaction.
        modeTargetPreviewRef.current = {
          token: previewToken,
          transitionToken: result.transitionToken,
          phase: "target",
          kind: "mode",
          src: targetSrc,
        };
        publishModeTargetReady(previewToken, false);
      });
    }).catch(function () {
      publishModeTargetReady(previewToken, true);
    });
  }

  function publishInteractionPreviewFallback(previewToken) {
    if (!windowInteractionRef.current
      || interactionPreviewTokenRef.current !== previewToken) return;
    windowInteractionRef.current = false;
    interactionPreviewMountedRef.current = false;
    setInteractionPreview(null);
    lastBoundsRef.current = "";
    window.dispatchEvent(new CustomEvent("workbench:browser-window-preview-ready", {
      detail: { sessionId: electronSessionId, fallback: true },
    }));
    if (interactionKindRef.current === "mode") {
      window.dispatchEvent(new CustomEvent("workbench:browser-transition-target-ready", {
        detail: { sessionId: electronSessionId, fallback: true },
      }));
    }
    scheduleBounds();
  }

  // DOM commit is not enough: a data-URL <img> can still be undecoded, and a
  // layout effect runs before that commit has painted. Wait for load/decode and
  // two animation frames so at least one complete proxy frame has reached the
  // renderer compositor before hiding Electron's native WebContentsView.
  function onInteractionPreviewLoad(event) {
    var preview = interactionPreview;
    if (!preview) return;
    if (preview.phase === "target") return;
    var previewToken = preview.token;
    var imageNode = event && event.currentTarget;
    var decoded = imageNode && typeof imageNode.decode === "function"
      ? imageNode.decode().catch(function () {})
      : Promise.resolve();
    Promise.resolve(decoded).then(function () {
      requestAnimationFrame(function () {
        requestAnimationFrame(function () {
          if (!windowInteractionRef.current
            || interactionPreviewTokenRef.current !== previewToken) return;
          interactionPreviewMountedRef.current = true;
          Promise.resolve(sendBounds(false)).then(function (hidden) {
            if (!windowInteractionRef.current
              || interactionPreviewTokenRef.current !== previewToken) return;
            if (!hidden) {
              publishInteractionPreviewFallback(previewToken);
              return;
            }
            if (preview.kind === "mode") {
              prepareModeTargetFrame(previewToken);
              return;
            }
            window.dispatchEvent(new CustomEvent("workbench:browser-window-preview-ready", {
              detail: { sessionId: electronSessionId },
            }));
          });
        });
      });
    });
  }

  function onInteractionPreviewError() {
    var previewToken = interactionPreview && interactionPreview.token;
    if (previewToken == null) return;
    publishInteractionPreviewFallback(previewToken);
  }

  function closeTabContextMenu() {
    tabMenuPreviewTokenRef.current += 1;
    setTabContextMenu(null);
    setTabMenuPreview(null);
  }

  function onTabMenuPreviewLoad(event) {
    var preview = tabMenuPreview;
    if (!preview) return;
    var previewToken = preview.token;
    var imageNode = event && event.currentTarget;
    var decoded = imageNode && typeof imageNode.decode === "function"
      ? imageNode.decode().catch(function () {})
      : Promise.resolve();
    Promise.resolve(decoded).then(function () {
      requestAnimationFrame(function () {
        requestAnimationFrame(function () {
          if (!tabMenuPreview || tabMenuPreviewTokenRef.current !== previewToken) return;
          Promise.resolve(sendBounds(false)).then(function (hidden) {
            if (!hidden || tabMenuPreviewTokenRef.current !== previewToken) return;
            setTabContextMenu(preview.menu);
          });
        });
      });
    });
  }

  function onTabMenuPreviewError() {
    closeTabContextMenu();
    setError(browserLabel("browser.context.previewFailed", "Could not open the tab menu."));
  }

  React.useEffect(function () {
    const node = hostRef.current;
    const rootNode = node && node.closest ? node.closest(".browser-view.native") : null;
    const splitMotion = node && node.closest ? node.closest(".wbc-side-agent-split-motion") : null;
    const surface = surfaceRef.current;
    let splitEntranceTimer = 0;
    let splitEntranceActive = !!splitMotion;
    const splitEntranceToken = splitEntranceTokenRef.current + 1;
    splitEntranceTokenRef.current = splitEntranceToken;
    const ro = typeof ResizeObserver !== "undefined" && node ? new ResizeObserver(function () {
      // The native page sits outside the renderer layout tree, so it must keep
      // receiving the split's live rectangle while the divider is dragged.
      // Other heavy split content can pause during this gesture; Electron's
      // setBounds path already coalesces these updates to a safe ~30fps.
      if (!splitEntranceActive) scheduleBounds();
    }) : null;
    if (ro && node) ro.observe(node);
    if (ro && surface) ro.observe(surface);

    // WebContentsView is composed outside the renderer and cannot inherit the
    // split card's transform. Following that transform with IPC bounds updates
    // produces a visibly stepped page. Keep one captured frame inside the
    // animated card, hide the native view during the slide, then attach it once
    // at the final rectangle.
    if (splitMotion) {
      windowInteractionRef.current = true;
      if (bridge && typeof bridge.screenshot === "function") {
        bridge.screenshot({
          sessionId: electronSessionId,
          highResolution: false,
          targetWidth: 0,
          targetHeight: 0,
        }).then(function (result) {
          if (splitEntranceTokenRef.current !== splitEntranceToken) return;
          if (!result || result.ok === false || !result.pngBase64) return;
          const src = "data:image/png;base64," + result.pngBase64;
          const decodedImage = new Image();
          decodedImage.src = src;
          const decoded = typeof decodedImage.decode === "function"
            ? decodedImage.decode().catch(function () {})
            : Promise.resolve();
          Promise.resolve(decoded).then(function () {
            if (splitEntranceTokenRef.current !== splitEntranceToken) return;
            const mountPreview = function () { setSplitEntrancePreview({ token: splitEntranceToken, src: src }); };
            if (window.ReactDOM && typeof window.ReactDOM.flushSync === "function") {
              window.ReactDOM.flushSync(mountPreview);
            } else {
              mountPreview();
            }
            requestAnimationFrame(function () {
              requestAnimationFrame(function () {
                if (splitEntranceTokenRef.current !== splitEntranceToken) return;
                if (bridge && typeof bridge.setBounds === "function") {
                  bridge.setBounds({ sessionId: electronSessionId, visible: false }).catch(function () {});
                }
              });
            });
          });
        }).catch(function () {});
      }
      splitEntranceTimer = setTimeout(function () {
        if (splitEntranceTokenRef.current !== splitEntranceToken) return;
        splitEntranceActive = false;
        splitEntranceTokenRef.current += 1;
        windowInteractionRef.current = false;
        lastBoundsRef.current = "";
        Promise.resolve(restoreNativeAfterPreview()).finally(function () {
          requestAnimationFrame(function () {
            requestAnimationFrame(function () { setSplitEntrancePreview(null); });
          });
        });
      }, 540);
    } else {
      splitEntranceActive = false;
      scheduleBounds();
    }
    const unbindMotion = subscribeBrowserContainerMotion(node, function () { lastBoundsRef.current = ""; scheduleBounds(); });
    window.addEventListener("resize", scheduleBounds);
    return function () {
      if (boundsRafRef.current) cancelAnimationFrame(boundsRafRef.current);
      if (splitEntranceTimer) clearTimeout(splitEntranceTimer);
      splitEntranceActive = false;
      if (splitEntranceTokenRef.current === splitEntranceToken) splitEntranceTokenRef.current += 1;
      windowInteractionRef.current = false;
      if (ro) ro.disconnect();
      unbindMotion();
      window.removeEventListener("resize", scheduleBounds);
      // PiP and split view hand the same native WebContentsView to each other.
      // Delay hiding by one frame and skip it when the replacement surface is
      // already mounted, otherwise the old owner can blank the new view.
      requestAnimationFrame(function () {
        if (!hasLiveBrowserReplacement(document, rootNode, electronSessionId)) sendBounds(false);
      });
    };
  }, [electronSessionId]);

  React.useEffect(function () {
    let pendingReady = null;
    function finishPreview(token) {
      if (token !== overlayPreviewTokenRef.current || !pendingReady) return;
      const ready = pendingReady;
      pendingReady = null;
      ready();
    }
    function onBrowserObscured(event) {
      const detail = event && event.detail || {};
      const targetSessionId = String(detail.sessionId || "");
      if (targetSessionId && targetSessionId !== electronSessionId) return;
      const obscured = !!detail.obscured;
      const previewRequested = obscured && detail.preview === true;
      pendingReady = typeof detail.onReady === "function" ? detail.onReady : null;
      const token = overlayPreviewTokenRef.current + 1;
      overlayPreviewTokenRef.current = token;
      if (obscured) {
        if (boundsRafRef.current) {
          cancelAnimationFrame(boundsRafRef.current);
          boundsRafRef.current = 0;
        }
        if (!previewRequested || !bridge || typeof bridge.screenshot !== "function") {
          overlayObscuredRef.current = true;
          sendBounds(false).finally(() => finishPreview(token));
          return;
        }
        if (typeof detail.onCaptureStarted === "function") detail.onCaptureStarted();
        // Native WebContentsView is always above renderer DOM. Capture its
        // current frame, mount that frame in the renderer, and only then hide
        // the native view. The dropdown can now sit above the page without the
        // browser body flashing white.
        bridge.screenshot({
          sessionId: electronSessionId,
          highResolution: false,
          targetWidth: 0,
          targetHeight: 0,
        }).then(function (result) {
          if (overlayPreviewTokenRef.current !== token) return;
          if (!result || result.ok === false || !result.pngBase64) throw new Error("capture failed");
          const src = "data:image/png;base64," + result.pngBase64;
          const decodedImage = new Image();
          decodedImage.src = src;
          const decoded = typeof decodedImage.decode === "function"
            ? decodedImage.decode().catch(function () {})
            : Promise.resolve();
          return Promise.resolve(decoded).then(function () {
            if (overlayPreviewTokenRef.current !== token) return;
            const mountPreview = function () {
              const preview = { token: token, src: src };
              overlayPreviewRef.current = preview;
              setOverlayPreview(preview);
            };
            if (window.ReactDOM && typeof window.ReactDOM.flushSync === "function") {
              window.ReactDOM.flushSync(mountPreview);
            } else {
              mountPreview();
            }
            requestAnimationFrame(function () {
              requestAnimationFrame(function () {
                if (overlayPreviewTokenRef.current !== token) return;
                overlayObscuredRef.current = true;
                sendBounds(false).finally(() => finishPreview(token));
              });
            });
          });
        }).catch(function () {
          if (overlayPreviewTokenRef.current !== token) return;
          overlayObscuredRef.current = true;
          sendBounds(false).finally(() => finishPreview(token));
        });
        return;
      }
      overlayObscuredRef.current = false;
      Promise.resolve(overlayPreviewRef.current ? restoreNativeAfterPreview() : sendBounds(true)).finally(function () {
        requestAnimationFrame(function () {
          requestAnimationFrame(function () {
            if (overlayPreviewTokenRef.current === token) {
              overlayPreviewRef.current = null;
              setOverlayPreview(null);
            }
          });
        });
      });
    }
    window.addEventListener("workbench:browser-obscured", onBrowserObscured);
    return function () {
      overlayPreviewTokenRef.current += 1;
      window.removeEventListener("workbench:browser-obscured", onBrowserObscured);
      // If the accepting viewport unmounted during capture the window still
      // needs its native guard, even though it has no frame left to paint.
      if (pendingReady) pendingReady();
    };
  }, [electronSessionId]);

  React.useEffect(function () {
    function onResizeHint(event) {
      resizeEdgeHintActiveRef.current = !!(event && event.detail && event.detail.active);
      lastBoundsRef.current = "";
      scheduleBounds();
    }
    window.addEventListener("workbench:right-resize-hint", onResizeHint);
    return function () {
      window.removeEventListener("workbench:right-resize-hint", onResizeHint);
    };
  }, [electronSessionId]);

  React.useEffect(function () {
    function onWorkbenchRightResize() {
      // Keep the native WebContentsView live while the context rail changes.
      // Hiding it at drag start made the shell resize first and the page catch
      // up only after release, which looked like delayed/blank content.
      scheduleBounds();
    }
    window.addEventListener("workbench:right-resize", onWorkbenchRightResize);
    return function () {
      window.removeEventListener("workbench:right-resize", onWorkbenchRightResize);
    };
  }, [electronSessionId]);

  // Floating browser windows can move without changing the native host's own
  // dimensions. ResizeObserver cannot see that translation, so the workbench
  // publishes an explicit layout event while a window is dragged or resized.
  React.useEffect(function () {
    function onBrowserLayout(event) { if (event && event.detail && event.detail.force) lastBoundsRef.current = ""; scheduleBounds(); }
    function onSplitResizeEnd() { lastBoundsRef.current = ""; scheduleBounds(); }
    window.addEventListener("workbench:browser-layout", onBrowserLayout);
    window.addEventListener("workbench:split-resize-end", onSplitResizeEnd);
    window.addEventListener("cyrene:launch-screen-hidden", onSplitResizeEnd);
    return function () {
      window.removeEventListener("workbench:browser-layout", onBrowserLayout);
      window.removeEventListener("workbench:split-resize-end", onSplitResizeEnd);
      window.removeEventListener("cyrene:launch-screen-hidden", onSplitResizeEnd);
    };
  }, [electronSessionId]);

  // A native WebContentsView is not part of the renderer's transform tree. If
  // it stays attached while the PiP shell moves, it remains at the old hit-test
  // position and can steal the pointer stream from the renderer. Use the
  // committed bitmap proxy for drag, resize, and mode changes; the layout
  // effect above hides the native view only after that proxy is paint-ready.
  React.useEffect(function () {
    function onModeTargetPreviewCommit(event) {
      var detail = event && event.detail || {};
      if (String(detail.sessionId || "") !== electronSessionId) return;
      var pending = modeTargetPreviewRef.current;
      if (!pending || !windowInteractionRef.current) return;
      setInteractionPreview(pending);
      interactionPreviewMountedRef.current = true;
    }

    function onBrowserWindowInteraction(event) {
      var detail = event && event.detail || {};
      if (String(detail.sessionId || "") !== electronSessionId) return;
      var activeInteraction = detail.active === true;
      var token = interactionPreviewTokenRef.current + 1;
      interactionPreviewTokenRef.current = token;
      if (!activeInteraction) {
        // A very short gesture can end before capture + React commit. In that
        // case the native view was never hidden, so just move it to the final
        // bounds instead of starting an unnecessary detach/reattach cycle.
        if (!interactionPreviewMountedRef.current) {
          windowInteractionRef.current = false;
          interactionPreviewMountedRef.current = false;
          setInteractionPreview(null);
          lastBoundsRef.current = "";
          scheduleBounds();
          return;
        }
        // Keep the bitmap proxy mounted until Electron confirms that Chromium
        // has produced a frame at the final PiP/fullscreen bounds.
        if (modePreparedRef.current && interactionKindRef.current === "mode") {
          commitPreparedModeTransition(token);
        } else {
          finishWindowInteraction(token);
        }
        return;
      }
      windowInteractionRef.current = true;
      interactionPreviewMountedRef.current = false;
      interactionKindRef.current = String(detail.kind || "");
      modeTargetBoundsRef.current = detail.targetBounds || null;
      modeTargetPreviewRef.current = null;
      modePreparedRef.current = false;
      setInteractionPreview(null);
      if (!bridge || typeof bridge.screenshot !== "function") {
        publishInteractionPreviewFallback(token);
        return;
      }
      bridge.screenshot({
        sessionId: electronSessionId,
        // capturePage returns the current WebContentsView surface at its real
        // compositor size. Supplying CDP target dimensions here produces a
        // page-sized white canvas with a tiny viewport in the corner.
        highResolution: false,
        targetWidth: 0,
        targetHeight: 0,
      }).then(function (result) {
        if (!windowInteractionRef.current || interactionPreviewTokenRef.current !== token) return;
        if (result && result.ok !== false && result.pngBase64) {
          setInteractionPreview({
            token: token,
            phase: "source",
            kind: String(detail.kind || ""),
            src: "data:image/png;base64," + result.pngBase64,
          });
          return;
        }
        windowInteractionRef.current = false;
        interactionPreviewMountedRef.current = false;
        lastBoundsRef.current = "";
        window.dispatchEvent(new CustomEvent("workbench:browser-window-preview-ready", {
          detail: { sessionId: electronSessionId, fallback: true },
        }));
        scheduleBounds();
      }).catch(function () {
        if (!windowInteractionRef.current || interactionPreviewTokenRef.current !== token) return;
        windowInteractionRef.current = false;
        interactionPreviewMountedRef.current = false;
        lastBoundsRef.current = "";
        window.dispatchEvent(new CustomEvent("workbench:browser-window-preview-ready", {
          detail: { sessionId: electronSessionId, fallback: true },
        }));
        scheduleBounds();
      });
    }
    window.addEventListener("workbench:browser-transition-commit-preview", onModeTargetPreviewCommit);
    window.addEventListener("workbench:browser-window-interaction", onBrowserWindowInteraction);
    return function () {
      interactionPreviewTokenRef.current += 1;
      windowInteractionRef.current = false;
      interactionPreviewMountedRef.current = false;
      interactionKindRef.current = "";
      modeTargetBoundsRef.current = null;
      modeTargetPreviewRef.current = null;
      modePreparedRef.current = false;
      window.removeEventListener("workbench:browser-transition-commit-preview", onModeTargetPreviewCommit);
      window.removeEventListener("workbench:browser-window-interaction", onBrowserWindowInteraction);
    };
  }, [electronSessionId]);

  React.useEffect(function () {
    scheduleBounds();
  }, [electronSessionId, state.activeTabId, tabs.length]);

  function run(action) {
    setBusy(true);
    setError("");
    return Promise.resolve()
      .then(action)
      .then(function (next) {
        if (next && next.ok === false) setError(browserErrorText(next.error, "browser.error.actionFailed", "The browser action failed. Please retry."));
        else if (next && Array.isArray(next.tabs)) setState(next);
        return next;
      })
      .catch(function (e) { setError(browserErrorText(e, "browser.error.actionFailed", "The browser action failed. Please retry.")); })
      .finally(function () { setBusy(false); scheduleBounds(); });
  }

  function createTab(url) {
    return run(function () { return bridge.createTab({ sessionId: electronSessionId, url: url || "about:blank", activate: true }); });
  }

  function navigate() {
    const url = (addressRef.current ? addressRef.current.value : address).trim();
    if (!url) return createTab("about:blank");
    run(function () { return bridge.navigate({ sessionId: electronSessionId, url: url }); });
  }

  function onAddressKeyDown(e) {
    if (e.key === "Enter") {
      e.preventDefault();
      navigate();
    }
  }

  function openTabContextMenu(tab, event) {
    event.preventDefault();
    event.stopPropagation();
    var token = tabMenuPreviewTokenRef.current + 1;
    tabMenuPreviewTokenRef.current = token;
    var menu = {
      tab: tab,
      left: Math.max(8, Math.min(event.clientX, window.innerWidth - 210 - 8)),
      top: Math.max(8, Math.min(event.clientY, window.innerHeight - 116 - 8)),
    };
    setError("");
    setTabContextMenu(null);
    if (!bridge || typeof bridge.screenshot !== "function") {
      setError(browserLabel("browser.context.previewFailed", "Could not open the tab menu."));
      return;
    }
    bridge.screenshot({ sessionId: electronSessionId, tabId: state.activeTabId || "" }).then(function (result) {
      if (tabMenuPreviewTokenRef.current !== token) return;
      if (!result || result.ok === false || !result.pngBase64) throw new Error(result && result.error || "capture failed");
      setTabMenuPreview({
        token: token,
        src: "data:image/png;base64," + result.pngBase64,
        menu: menu,
      });
    }).catch(function () {
      if (tabMenuPreviewTokenRef.current !== token) return;
      closeTabContextMenu();
      setError(browserErrorText(null, "browser.error.captureFailed", "The browser preview could not be captured. Please retry."));
    });
  }

  function runForTab(tab, action) {
    closeTabContextMenu();
    return run(function () {
      var activate = tab.id === state.activeTabId
        ? Promise.resolve()
        : bridge.activateTab({ sessionId: electronSessionId, tabId: tab.id });
      return activate.then(action);
    });
  }

  return (
    <div className={"browser-view native" + (splitChrome ? " split-chrome" : "")} data-tour="browser_viewport" data-browser-session-id={electronSessionId}>
      {!hideTabStrip && <div className="browser-tabs-strip">
        {tabs.map(function (tab) {
          return (
            <button key={tab.id} type="button" data-cyrene-context-menu="true" className={"browser-tab" + (tab.id === state.activeTabId ? " active" : "")} onClick={function () { run(function () { return bridge.activateTab({ sessionId: electronSessionId, tabId: tab.id }); }); }} onContextMenu={function (event) { openTabContextMenu(tab, event); }} title={(tab.title || tab.url || browserLabel("browser.title", "Browser")) + (tab.audible ? " · " + browserLabel("browser.audible", "Playing audio") : "")}>
              <span className="browser-tab-title">{tab.title || tab.url || browserLabel("browser.newTab", "New tab")}</span>
              {tab.audible && <span className="browser-tab-audio" aria-hidden="true"><BrowserIcon name="volume" size={13} /></span>}
              <span
                className="browser-tab-close"
                role="button"
                tabIndex={-1}
                onClick={function (e) { e.stopPropagation(); run(function () { return bridge.closeTab({ sessionId: electronSessionId, tabId: tab.id }); }); }}
                title={browserLabel("browser.context.close", "Close tab")}
              ><BrowserIcon name="close" size={12} /></span>
            </button>
          );
        })}
        <button type="button" className="browser-icon-btn" onClick={function () { createTab("about:blank"); }} title={browserLabel("browser.newTab", "New tab")}><BrowserIcon name="plus" /></button>
        {onClose && <button type="button" className="browser-icon-btn" onClick={onClose} title={browserLabel("browser.closePanel", "Close panel")}><BrowserIcon name="close" /></button>}
      </div>}
      {tabContextMenu && (
        <div className="wb-item-context-layer">
          <div className="wb-item-context-scrim" onPointerDown={closeTabContextMenu} />
          <div
            className="wb-item-context-menu browser-tab-context-menu"
            role="menu"
            aria-label={tabContextMenu.tab.title || tabContextMenu.tab.url || browserLabel("browser.title", "Browser")}
            style={{ left: tabContextMenu.left + "px", top: tabContextMenu.top + "px" }}
            onContextMenu={function (event) { event.preventDefault(); }}
          >
            <button type="button" role="menuitem" onClick={function () { var tab = tabContextMenu.tab; runForTab(tab, function () { return bridge.reload(electronSessionId); }); }}>
              <BrowserIcon name="reload" size={15} />{browserLabel("browser.context.reload", "Reload")}
            </button>
            <button type="button" role="menuitem" onClick={function () { var tab = tabContextMenu.tab; runForTab(tab, function () { return bridge.setMuted({ sessionId: electronSessionId, muted: !tab.muted }); }); }}>
              <BrowserIcon name={tabContextMenu.tab.muted ? "volume" : "muted"} size={15} />{tabContextMenu.tab.muted ? browserLabel("browser.context.unmute", "Unmute") : browserLabel("browser.context.mute", "Mute")}
            </button>
            <BrowserTabUrlMenuItems tab={tabContextMenu.tab} closeMenu={closeTabContextMenu} label={browserLabel} />
            <div className="wb-item-context-separator" />
            <button type="button" role="menuitem" className="danger" onClick={function () { var tab = tabContextMenu.tab; closeTabContextMenu(); run(function () { return bridge.closeTab({ sessionId: electronSessionId, tabId: tab.id }); }); }}>
              <BrowserIcon name="close" size={15} />{browserLabel("browser.context.close", "Close tab")}
            </button>
          </div>
        </div>
      )}
      <div className="browser-nav-bar">
        <button type="button" className="browser-icon-btn" disabled={!active || !active.canGoBack || busy} onClick={function () { run(function () { return bridge.goBack(electronSessionId); }); }} title={browserLabel("browser.nav.back", "Back")}><BrowserIcon name="back" /></button>
        <button type="button" className="browser-icon-btn" disabled={!active || !active.canGoForward || busy} onClick={function () { run(function () { return bridge.goForward(electronSessionId); }); }} title={browserLabel("browser.nav.forward", "Forward")}><BrowserIcon name="forward" /></button>
        {!hideReload && <button type="button" className="browser-icon-btn" disabled={!active || busy} onClick={function () { run(function () { return bridge.reload(electronSessionId); }); }} title={browserLabel("browser.context.reload", "Reload")}><BrowserIcon name="reload" /></button>}
        <input ref={addressRef} className="browser-address" value={address} onChange={function (e) { setAddress(e.target.value); }} onKeyDown={onAddressKeyDown} placeholder="https://example.com" />
        <button type="button" className="browser-icon-btn browser-go-btn" disabled={busy} onClick={navigate} title={browserLabel("browser.nav.go", "Go")}><BrowserIcon name="go" /></button>
        {!hideMute && <button type="button" className={"browser-icon-btn" + (active && active.muted ? " muted" : "")} disabled={!active} onClick={function () { run(function () { return bridge.setMuted({ sessionId: electronSessionId, muted: !(active && active.muted) }); }); }} title={active && active.muted ? browserLabel("browser.context.unmute", "Unmute") : browserLabel("browser.context.mute", "Mute")}>
          <BrowserIcon name={active && active.muted ? "muted" : "volume"} />
        </button>}
      </div>
      {error && <div className="browser-error">{error}</div>}
      <div ref={hostRef} className={"browser-native-host" + (interactionPreview || tabMenuPreview || overlayPreview || splitEntrancePreview ? " is-previewing" : "")}>
        <div ref={surfaceRef} className="browser-native-surface">
          {interactionPreview && (
            <img
              className="browser-native-preview"
              src={interactionPreview.src}
              onLoad={onInteractionPreviewLoad}
              onError={onInteractionPreviewError}
              alt=""
              aria-hidden="true"
            />
          )}
          {tabMenuPreview && (
            <img
              className="browser-native-preview"
              src={tabMenuPreview.src}
              onLoad={onTabMenuPreviewLoad}
              onError={onTabMenuPreviewError}
              alt=""
              aria-hidden="true"
            />
          )}
          {overlayPreview && (
            <img
              className="browser-native-preview"
              src={overlayPreview.src}
              alt=""
              aria-hidden="true"
            />
          )}
          {splitEntrancePreview && (
            <img
              className="browser-native-preview"
              src={splitEntrancePreview.src}
              alt=""
              aria-hidden="true"
            />
          )}
          {!tabs.length && (
            <div className="browser-empty">
              <button type="button" className="wb-btn primary" onClick={function () { createTab("about:blank"); }}>{browserLabel("browser.open", "Open browser")}</button>
            </div>
          )}
        </div>
      </div>
      {videoFullscreenActive && (
        <div className="browser-video-fullscreen-overlay" role="status" aria-live="polite">
          <span className="browser-video-fullscreen-icon" aria-hidden="true"><BrowserIcon name="fullscreen" size={24} /></span>
          <strong>{browserLabel("browser.fullscreen.active", "Playing in full screen")}</strong>
          <span>{videoFullscreen.external ? browserLabel("browser.fullscreen.external", "The video is playing in a separate full-screen window") : browserLabel("browser.fullscreen.embedded", "The video is playing full-screen in Cyrene")}</span>
        </div>
      )}
    </div>
  );
}

function ScreencastBrowserViewportPanel({ roundId, onClose, onTakeoverComplete, browserState, browserSessionId }) {
  const dataStore = workbenchServices.data();
  dataStore.useVersion();
  const browser = browserState || (dataStore.state.browser || {});
  const imgRef = React.useRef(null);
  const stageRef = React.useRef(null);
  const sinkRef = React.useRef(null);      // hidden textarea: keyboard + IME sink
  const composingRef = React.useRef(false); // mid IME composition
  const wsRef = React.useRef(null);
  const moveTsRef = React.useRef(0);
  const objectUrlRef = React.useRef("");
  const [connected, setConnected] = React.useState(false);
  const [error, setError] = React.useState("");
  const [frameUrl, setFrameUrl] = React.useState("");
  const [controlling, setControlling] = React.useState(false);
  const [nativeBusy, setNativeBusy] = React.useState(false);
  // Single source of truth in the shared DATA, so the native-window state stays
  // correct across panel remounts (tab switches) and SSE updates (browser_frame
  // / takeover_cancelled clear it). useDataVersion() re-renders on every bump.
  const nativeWindow = !!browser.userWindow;
  function setNativeWindow(open) {
    const state = dataStore.state;
    state.browser = state.browser || {};
    state.browser.userWindow = open;
    const chatId = String(browserSessionId || browser.sessionId || "").trim();
    if (chatId) {
      state.browserByChat = state.browserByChat || {};
      state.browserByChat[chatId] = {
        ...(state.browserByChat[chatId] || {}),
        userWindow: open,
        sessionId: chatId,
      };
    }
    dataStore.bump();
  }
  const [takeoverSubmitting, setTakeoverSubmitting] = React.useState(false);
  const [takeoverError, setTakeoverError] = React.useState("");

  // ---- screencast socket (also the user-control channel) -----------------
  React.useEffect(function () {
    let closed = false;
    let retry = null;

    function connect() {
      try {
        const proto = location.protocol === "https:" ? "wss:" : "ws:";
        const ws = new WebSocket(proto + "//" + location.host + "/ws/browser");
        wsRef.current = ws;
        ws.binaryType = "arraybuffer";
        ws.onopen = function () {
          if (!closed) {
            setConnected(true); setError("");
            try {
              ws.send(JSON.stringify({
                type: "context",
                sessionId: String(browserSessionId || browser.sessionId || ""),
                roundId: String(roundId || browser.roundId || ""),
              }));
            } catch (e) {}
          }
        };
        ws.onmessage = function (ev) {
          if (typeof ev.data !== "string") {
            const img = imgRef.current;
            if (!img) return;
            const blob = ev.data instanceof Blob ? ev.data : new Blob([ev.data], { type: "image/jpeg" });
            const nextUrl = URL.createObjectURL(blob);
            const prevUrl = objectUrlRef.current;
            objectUrlRef.current = nextUrl;
            img.src = nextUrl;
            if (prevUrl) URL.revokeObjectURL(prevUrl);
            return;
          }
          let msg;
          try { msg = JSON.parse(ev.data); } catch (e) { return; }
          if (msg.type === "error") {
            setError(browserErrorText(msg.error, "browser.error.unavailable", "The browser view is unavailable."));
            closed = true;
            try { ws.close(); } catch (e) {}
            return;
          }
          if (msg.type === "frame") {
            if (msg.url) setFrameUrl(msg.url);
          }
        };
        ws.onclose = function () {
          if (wsRef.current === ws) wsRef.current = null;
          if (closed) return;
          setConnected(false);
          retry = setTimeout(connect, 1500);
        };
        ws.onerror = function () { try { ws.close(); } catch (e) {} };
      } catch (e) { /* ignore */ }
    }
    connect();

    return function () {
      closed = true;
      if (retry) clearTimeout(retry);
      const ws = wsRef.current;
      if (ws) {
        try { ws.send(JSON.stringify({ type: "control", on: false })); } catch (e) {}
        try { ws.close(); } catch (e) {}
      }
      wsRef.current = null;
      if (objectUrlRef.current) {
        URL.revokeObjectURL(objectUrlRef.current);
        objectUrlRef.current = "";
      }
    };
  }, [browserSessionId, roundId]);

  function sendWs(obj) {
    const ws = wsRef.current;
    if (ws && ws.readyState === 1) {
      try { ws.send(JSON.stringify(obj)); return true; } catch (e) {}
    }
    return false;
  }

  // ---- user live-control: forward mouse/keyboard to the headless page ----
  function modsOf(e) {
    return (e.altKey ? 1 : 0) | (e.ctrlKey ? 2 : 0) | (e.metaKey ? 4 : 0) | (e.shiftKey ? 8 : 0);
  }
  function buttonOf(e) {
    return e.button === 2 ? "right" : e.button === 1 ? "middle" : "left";
  }
  // Map a DOM event to viewport CSS pixels. The screencast frame is the viewport
  // at scale 1 (maxWidth/maxHeight == viewport), so the JPEG's natural size maps
  // 1:1 to CDP Input coordinates regardless of how the panel scales the <img>.
  function toViewport(e) {
    const img = imgRef.current;
    if (!img || !img.naturalWidth) return null;
    const rect = img.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const x = (e.clientX - rect.left) / rect.width * img.naturalWidth;
    const y = (e.clientY - rect.top) / rect.height * img.naturalHeight;
    if (x < 0 || y < 0 || x > img.naturalWidth || y > img.naturalHeight) return null;
    return { x: Math.round(x), y: Math.round(y) };
  }

  function focusSink() {
    const sink = sinkRef.current;
    if (!sink) return;
    try { sink.focus({ preventScroll: true }); } catch (e) { try { sink.focus(); } catch (e2) {} }
  }

  function startControl() {
    if (!connected || error) return;
    setControlling(true);
    sendWs({ type: "control", on: true });
    setTimeout(focusSink, 0);
  }
  function stopControl() {
    setControlling(false);
    sendWs({ type: "control", on: false });
  }

  // Non-passive wheel listener so we can preventDefault and forward scrolling.
  React.useEffect(function () {
    if (!controlling) return undefined;
    const el = stageRef.current;
    if (!el) return undefined;
    function onWheel(e) {
      e.preventDefault();
      const pt = toViewport(e);
      if (!pt) return;
      sendWs({ type: "mouse", event: "mouseWheel", x: pt.x, y: pt.y, deltaX: e.deltaX, deltaY: e.deltaY, modifiers: modsOf(e) });
    }
    el.addEventListener("wheel", onWheel, { passive: false });
    return function () { el.removeEventListener("wheel", onWheel); };
  }, [controlling]);

  function onMouseDown(e) {
    if (!controlling) return;
    e.preventDefault();
    if (!composingRef.current) focusSink(); // keep keyboard captured after clicking the page
    const pt = toViewport(e); if (!pt) return;
    sendWs({ type: "mouse", event: "mousePressed", x: pt.x, y: pt.y, button: buttonOf(e), clickCount: e.detail || 1, modifiers: modsOf(e) });
  }
  function onMouseUp(e) {
    if (!controlling) return;
    e.preventDefault();
    const pt = toViewport(e); if (!pt) return;
    sendWs({ type: "mouse", event: "mouseReleased", x: pt.x, y: pt.y, button: buttonOf(e), clickCount: e.detail || 1, modifiers: modsOf(e) });
  }
  function onMouseMove(e) {
    if (!controlling) return;
    const now = Date.now();
    if (now - moveTsRef.current < 33) return; // throttle ~30fps
    moveTsRef.current = now;
    const pt = toViewport(e); if (!pt) return;
    sendWs({ type: "mouse", event: "mouseMoved", x: pt.x, y: pt.y, button: "none", modifiers: modsOf(e) });
  }
  function onContextMenu(e) {
    if (controlling) e.preventDefault();
  }

  // Keyboard + IME flow through a hidden, focused <textarea> sink. Printable keys
  // and IME composition are delivered as committed text via Input.insertText (the
  // only way CJK/IME characters get through); "special" keys and shortcuts are
  // forwarded as raw key events so Enter/Backspace/arrows/Ctrl-combos keep their
  // semantics. isComposing-guarded so pinyin keystrokes never leak as Latin.
  function isSpecialKey(e) {
    if (e.ctrlKey || e.metaKey || e.altKey) return true;
    return !(e.key && e.key.length === 1);
  }
  function onSinkKeyDown(e) {
    if (!controlling) return;
    if (e.isComposing || e.keyCode === 229) return; // IME building a candidate
    if (!isSpecialKey(e)) return;                    // printable → onSinkInput sends it
    e.preventDefault();
    sendWs({ type: "key", event: "keyDown", key: e.key, code: e.code, keyCode: e.keyCode || e.which || 0, modifiers: modsOf(e) });
  }
  function onSinkKeyUp(e) {
    if (!controlling) return;
    if (e.isComposing) return;
    if (!isSpecialKey(e)) return;
    e.preventDefault();
    sendWs({ type: "key", event: "keyUp", key: e.key, code: e.code, keyCode: e.keyCode || e.which || 0, modifiers: modsOf(e) });
  }
  function onSinkInput(e) {
    if (!controlling) return;
    const ne = e.nativeEvent || {};
    if (ne.isComposing || composingRef.current) return; // mid-composition → wait for end
    const it = ne.inputType || "";
    if ((it === "insertText" || it === "insertFromPaste") && ne.data) {
      sendWs({ type: "text", text: ne.data });
    }
    if (sinkRef.current) sinkRef.current.value = "";
  }
  function onSinkCompositionStart() { composingRef.current = true; }
  function onSinkCompositionEnd(e) {
    composingRef.current = false;
    const data = (e && e.data) || (e.nativeEvent && e.nativeEvent.data) || "";
    if (data) sendWs({ type: "text", text: data });
    if (sinkRef.current) sinkRef.current.value = "";
  }

  // ---- native-window escape hatch (sites that block headless) -----------
  function openNativeWindow() {
    if (nativeBusy) return;
    setNativeBusy(true);
    setTakeoverError("");
    stopControl();
    fetch("/api/browser/takeover", { method: "POST" })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (d) {
        if (d && d.ok) setNativeWindow(true);
        else setTakeoverError(browserErrorText(d && d.error, "browser.error.openWindowFailed", "Could not open the browser window."));
      })
      .catch(function (e) { setTakeoverError(browserErrorText(e, "browser.error.openWindowFailed", "Could not open the browser window.")); })
      .finally(function () { setNativeBusy(false); });
  }
  function closeNativeWindow() {
    if (nativeBusy) return;
    setNativeBusy(true);
    fetch("/api/browser/release", { method: "POST" })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function () { setNativeWindow(false); })
      .catch(function () {})
      .finally(function () { setNativeBusy(false); });
  }

  // ---- agent-initiated login takeover (M3) ------------------------------
  const takeover = browser.takeover || {};
  const completeLabel = browserLabel("browser.takeover.completeLogin", "I completed sign-in");

  function completeTakeover() {
    if (takeoverSubmitting) return;
    setTakeoverSubmitting(true);
    setTakeoverError("");

    if (typeof onTakeoverComplete === "function") {
      Promise.resolve(onTakeoverComplete({
        questionId: takeover.questionId || "",
        selectedOption: completeLabel,
        text: completeLabel,
      })).catch(function (e) {
        setTakeoverError(browserErrorText(e, "browser.error.submitFailed", "Could not submit the browser action. Please retry."));
      }).finally(function () {
        setTakeoverSubmitting(false);
      });
      return;
    }

    if (!takeover.questionId) {
      setTakeoverError(browserLabel("browser.takeover.missingQuestion", "The sign-in confirmation question is missing. Confirm from the chat composer."));
      setTakeoverSubmitting(false);
      return;
    }

    fetch("/api/workbench/chats/" + encodeURIComponent(String(browserSessionId || "")) + "/answer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question_id: takeover.questionId,
        answer: completeLabel,
        selected_option: completeLabel,
        stream: false,
      }),
    }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json().catch(function () { return {}; });
    }).then(function () {
      workbenchServices.data().refreshSessions();
    }).catch(function (e) {
      setTakeoverError(browserErrorText(e, "browser.error.submitFailed", "Could not submit the browser action. Please retry."));
    }).finally(function () {
      setTakeoverSubmitting(false);
    });
  }

  // ---- render ------------------------------------------------------------
  const url = frameUrl || browser.url || "";
  const title = browser.title || "";
  const action = browser.action || "";
  const target = browser.target || "";
  const actionLabel = !action ? "" :
    action === "navigate" ? browserLabel("browser.activity.navigate", "Navigated to {target}").replace("{target}", url || "") :
    action === "click" ? browserLabel("browser.activity.click", "Clicked {target}").replace("{target}", target || "") :
    action === "type" ? browserLabel("browser.activity.type", "Typed into {target}").replace("{target}", target || "") : action;

  const showControls = !error && !takeover.pending && !nativeWindow;
  return (
    <div className="browser-view screencast">
      <div className="browser-view-bar">
        <span className={"browser-status-dot " + (connected ? "running" : "queued")}></span>
        <span className="browser-view-title" title={url}>
          {title ? (title + " — ") : ""}{url || browserLabel("browser.title", "Browser")}
        </span>
        {showControls && (controlling ? (
          <React.Fragment>
            <button type="button" className="browser-text-btn active" onClick={stopControl} title={browserLabel("browser.control.returnHint", "Return control to the Agent")}>{browserLabel("browser.control.exit", "Exit control")}</button>
            <button type="button" className="browser-text-btn" onClick={openNativeWindow} disabled={nativeBusy} title={browserLabel("browser.nativeWindow.hint", "Use a separate browser window for verification or anti-bot checks")}>{browserLabel("browser.nativeWindow.action", "Separate window")}</button>
          </React.Fragment>
        ) : (
          <button type="button" className="browser-text-btn active" onClick={startControl} disabled={!connected} title={browserLabel("browser.control.takeoverHint", "Control the browser directly in this panel")}>{browserLabel("browser.control.takeover", "Take control")}</button>
        ))}
        {onClose && <button type="button" className="browser-icon-btn compact" onClick={onClose} title={browserLabel("browser.closePanel", "Close panel")}><BrowserIcon name="close" size={14} /></button>}
      </div>

      <div
        ref={stageRef}
        className={"browser-stage" + (controlling ? " controlling" : "")}
        onMouseDown={onMouseDown}
        onMouseUp={onMouseUp}
        onMouseMove={onMouseMove}
        onContextMenu={onContextMenu}
      >
        {controlling && (
          <textarea
            ref={sinkRef}
            defaultValue=""
            onKeyDown={onSinkKeyDown}
            onKeyUp={onSinkKeyUp}
            onInput={onSinkInput}
            onCompositionStart={onSinkCompositionStart}
            onCompositionEnd={onSinkCompositionEnd}
            autoCapitalize="off"
            autoCorrect="off"
            autoComplete="off"
            spellCheck={false}
            tabIndex={-1}
            aria-hidden="true"
            style={{ position: "absolute", top: 0, left: 0, width: 1, height: 1, opacity: 0, padding: 0, margin: 0, border: 0, resize: "none", pointerEvents: "none", overflow: "hidden", whiteSpace: "nowrap", zIndex: 1 }}
          />
        )}
        {error ? (
          <div className="browser-state-card">
            {browserLabel("browser.liveUnavailable", "Live browser view unavailable: {error}").replace("{error}", error)}
            <div className="browser-state-note">{browserLabel("browser.retryBackend", "Check the backend logs or restart Cyrene, then try again.")}</div>
          </div>
        ) : nativeWindow ? (
          <div className="browser-state-card wide">
            <div className="browser-state-title">{browserLabel("browser.nativeWindow.opened", "Opened in a separate browser window")}</div>
            <div className="browser-state-copy">{browserLabel("browser.nativeWindow.instructions", "Complete login or verification in the browser window, then return to the embedded view.")}</div>
            <button type="button" className="wb-btn primary" onClick={closeNativeWindow} disabled={nativeBusy} style={{ minWidth: 132 }}>
              {nativeBusy ? browserLabel("browser.nativeWindow.returning", "Returning…") : browserLabel("browser.nativeWindow.return", "Return to embedded view")}
            </button>
            {takeoverError && <div className="browser-error-text">{takeoverError}</div>}
          </div>
        ) : takeover.pending ? (
          <div className="browser-state-card wide browser-takeover">
            <div className="browser-state-title">{browserLabel("browser.takeover.waiting", "Waiting for you to sign in…")}</div>
            {takeover.reason && <div className="browser-state-copy">{takeover.reason}</div>}
            <div className="browser-state-url">{takeover.url || url}</div>
            <div className="browser-state-copy">{browserLabel("browser.takeover.instructions", "Complete sign-in in the browser window, then return here to continue.")}</div>
            <button
              type="button"
              className="wb-btn primary"
              onClick={completeTakeover}
              disabled={takeoverSubmitting}
              style={{ minWidth: 132 }}
            >
              {takeoverSubmitting ? browserLabel("browser.takeover.continuing", "Continuing…") : completeLabel}
            </button>
            {takeoverError && <div className="browser-error-text">{takeoverError}</div>}
          </div>
        ) : (
          <img ref={imgRef} alt={browserLabel("browser.frameAlt", "Browser view")} draggable={false} className="browser-frame-img" />
        )}
      </div>

      {controlling && !error && !takeover.pending && !nativeWindow ? (
        <div className="browser-view-action active">
          {browserLabel("browser.control.activeNotice", "● You are controlling the browser directly (Agent browser actions are paused) — clicks, scrolling, and typing affect the page")}
        </div>
      ) : actionLabel && !error && !takeover.pending && !nativeWindow && (
        <div className="browser-view-action">
          {actionLabel}
        </div>
      )}
    </div>
  );
}

window.CyreneUI.browser = window.CyreneUI.register("browser", {
  ViewportPanel: BrowserViewportPanel,
  Icon: BrowserIcon,
});
