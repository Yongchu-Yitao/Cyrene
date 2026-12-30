// Geometry and container-motion guards for the native WebContentsView surface.
// Keeps Electron from receiving offscreen or mid-swap coordinates that can
// strand both the page view and an anchored tab picker outside the viewport.

export function isLaunchScreenActive(doc) {
  if (!doc) return false;
  const root = doc.documentElement;
  if (root && root.dataset && root.dataset.launchScreen === "active") return true;
  if (typeof doc.getElementById === "function" && doc.getElementById("cyrene-launch-screen")) return true;
  return false;
}

export function isBrowserSurfaceMoving(node) {
  return Boolean(node && node.closest && node.closest("[data-pane-swap-moving]"));
}

export function isBrowserSurfaceOffscreen(rect, viewportWidth, viewportHeight) {
  if (!rect || rect.width <= 8 || rect.height <= 8) return true;
  if (viewportWidth > 0 && viewportHeight > 0) {
    if (rect.right <= 8 || rect.left >= viewportWidth - 8) return true;
    if (rect.bottom <= 8 || rect.top >= viewportHeight - 8) return true;
  }
  return false;
}

export function shouldHideBrowserSurface(visible, obscured, interacting, node, rect, win) {
  if (!visible || obscured || interacting || !node) return true;
  const doc = (node && node.ownerDocument) || (win && win.document) || null;
  if (isLaunchScreenActive(doc)) return true;
  if (isBrowserSurfaceMoving(node)) return true;
  const vw = win ? Number(win.innerWidth) || 0 : 0;
  const vh = win ? Number(win.innerHeight) || 0 : 0;
  return isBrowserSurfaceOffscreen(rect, vw, vh);
}

export function hasLiveBrowserReplacement(doc, rootNode, sessionId) {
  if (!doc || typeof doc.querySelectorAll !== "function") return false;
  const candidates = doc.querySelectorAll(".browser-view.native[data-browser-session-id]");
  return Array.prototype.slice.call(candidates).some(function (candidate) {
    if (candidate === rootNode) return false;
    if (candidate.closest && candidate.closest(".wbc-pane-swap-ghost")) return false;
    return String(candidate.getAttribute("data-browser-session-id") || "") === sessionId;
  });
}

export function subscribeBrowserContainerMotion(node, onSettled) {
  if (!node || typeof node.closest !== "function" || typeof onSettled !== "function") {
    return function () {};
  }
  const paneCard = node.closest(".wbc-pane-card");
  const paneColumn = node.closest(".wbc-pane-column");
  const paneLayout = node.closest(".wbc-pane-layout");
  const cleanups = [];

  if (paneCard && typeof paneCard.addEventListener === "function") {
    const onAnimationEnd = function (event) {
      if (event && event.target === paneCard) onSettled();
    };
    paneCard.addEventListener("animationend", onAnimationEnd);
    cleanups.push(function () { paneCard.removeEventListener("animationend", onAnimationEnd); });
  }

  for (const target of [paneColumn, paneLayout]) {
    if (!target || typeof target.addEventListener !== "function") continue;
    const onTransitionEnd = function (event) {
      if (!event || event.target !== target) return;
      if (event.propertyName === "grid-template-columns" || event.propertyName === "grid-template-rows") {
        onSettled();
      }
    };
    target.addEventListener("transitionend", onTransitionEnd);
    cleanups.push(function () { target.removeEventListener("transitionend", onTransitionEnd); });
  }

  return function () {
    for (const cleanup of cleanups) cleanup();
  };
}
