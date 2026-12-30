// Shared anchored popover lifecycle, browser-overlay occlusion guard, and
// portal shell. Centralizes the 150ms closing transition, Escape/resize/scrim
// dismissal, and native Electron WebContentsView occlusion management.

import { wbSetBrowserOverlayObscured } from "../browser/overlays.jsx"
import { isReducedMotion } from "../runtime/platform.mjs"

var { useEffect: usePopEffect, useRef: usePopRef, useState: usePopState } = React;

var PORTAL_THEME_VARS = [
  "--wb-surface", "--wb-panel-2", "--wb-card-bg", "--wb-card-bg-strong", "--wb-line", "--wb-line-2",
  "--wb-text", "--wb-muted", "--wb-faint",
  "--wb-control-bg", "--wb-control-hover-bg", "--wb-row-hover-bg",
  "--wb-flyout-bg", "--wb-flyout-surface-bg", "--wb-flyout-border", "--wb-flyout-radius", "--wb-flyout-shadow",
  "--wb-card-rim-border", "--wb-card-rim-shadow",
  "--wb-green", "--wb-amber", "--wb-red", "--wb-accent", "--wb-accent-text", "--wb-ui-font-scale", "--wb-font",
];

function readPortalTheme() {
  var portalTheme = {};
  var source = typeof document !== "undefined" ? document.querySelector(".workbench-shell") : null;
  if (!source || typeof getComputedStyle !== "function") return portalTheme;
  var computed = getComputedStyle(source);
  PORTAL_THEME_VARS.forEach(function (name) {
    portalTheme[name] = computed.getPropertyValue(name);
  });
  portalTheme.fontFamily = computed.fontFamily;
  return portalTheme;
}

function readTopbarBottom(rect) {
  var topbar = typeof document !== "undefined" ? document.querySelector(".workbench-topbar") : null;
  if (topbar && typeof topbar.getBoundingClientRect === "function") {
    var bottom = Math.round(topbar.getBoundingClientRect().bottom);
    if (bottom > 0) return bottom;
  }
  return rect ? Math.round(rect.bottom + 8) : 58;
}

function resolveAnchorRect(anchorEl) {
  if (anchorEl && typeof anchorEl.getBoundingClientRect === "function") {
    return anchorEl.getBoundingClientRect();
  }
  return { left: 16, right: 48, top: 0, bottom: 48, width: 32, height: 48 };
}

function resolveAlignedLeft(rect, width, align) {
  if (align === "right") return rect.right - width;
  if (align === "left") return rect.left;
  return rect.left + rect.width / 2 - width / 2;
}

function computeAnchoredBounds(anchorEl, options) {
  var opts = options || {};
  var rect = resolveAnchorRect(anchorEl);
  var winW = typeof window !== "undefined" ? window.innerWidth : 1280;
  var winH = typeof window !== "undefined" ? window.innerHeight : 800;
  var width = Math.min(Number(opts.width) || 340, winW - 16);
  var rawLeft = resolveAlignedLeft(rect, width, opts.align || "center");
  var left = Math.max(8, Math.min(rawLeft, winW - width - 8));
  var pad = Number(opts.originPad) || 20;
  var originX = Math.max(pad, Math.min(width - pad, Math.round(rect.left + rect.width / 2 - left)));
  var rawTop = opts.topbarSnap === false ? Math.round(rect.bottom + (opts.gap || 8)) : readTopbarBottom(rect);
  return {
    left: Math.round(left),
    top: Math.min(winH - 16, rawTop),
    originX: originX,
    width: Math.round(width),
    portalTheme: readPortalTheme(),
  };
}

function useBrowserOverlayGuard(active) {
  usePopEffect(function () {
    if (!active) return undefined;
    wbSetBrowserOverlayObscured(1);
    return function () { wbSetBrowserOverlayObscured(-1); };
  }, [Boolean(active)]);
}

function useAnchoredPopover(options) {
  var opts = options || {};
  var closeMs = Number(opts.closeMs) || 150;
  var [menu, setMenu] = usePopState(null);
  var timerRef = usePopRef(0);

  function clearTimer() {
    if (!timerRef.current) return;
    clearTimeout(timerRef.current);
    timerRef.current = 0;
  }

  usePopEffect(function () { return clearTimer; }, []);

  function close() {
    clearTimer();
    if (isReducedMotion()) {
      setMenu(null);
      return;
    }
    setMenu(function (cur) { return cur ? Object.assign({}, cur, { closing: true }) : cur; });
    timerRef.current = setTimeout(function () {
      timerRef.current = 0;
      setMenu(null);
    }, closeMs);
  }

  function open(anchorEl, extra, anchorOpts) {
    clearTimer();
    var bounds = computeAnchoredBounds(anchorEl, Object.assign({}, opts, anchorOpts || {}));
    setMenu(Object.assign({}, bounds, extra || {}, { closing: false }));
  }

  function patch(updater) {
    setMenu(function (cur) {
      if (!cur) return cur;
      return typeof updater === "function" ? updater(cur) : Object.assign({}, cur, updater);
    });
  }

  var isOpen = Boolean(menu && !menu.closing);
  return {
    menu: menu,
    isOpen: isOpen,
    isVisible: Boolean(menu),
    open: open,
    close: close,
    patch: patch,
    setMenu: setMenu,
  };
}

function AnchoredPopoverPortal(props) {
  var menu = props.menu;
  var onClose = props.onClose;
  var closeRef = usePopRef(onClose);
  closeRef.current = onClose;
  useBrowserOverlayGuard(Boolean(menu));

  usePopEffect(function () {
    if (!menu) return undefined;
    function handleClose() { if (closeRef.current) closeRef.current(); }
    function onKey(event) { if (event.key === "Escape") handleClose(); }
    window.addEventListener("resize", handleClose);
    document.addEventListener("keydown", onKey);
    return function () {
      window.removeEventListener("resize", handleClose);
      document.removeEventListener("keydown", onKey);
    };
  }, [Boolean(menu)]);

  if (!menu || typeof ReactDOM === "undefined") return null;
  var portalCls = "workbench-session-menu-portal " + String(props.portalClassName || "") + (menu.closing ? " is-closing" : "");
  var defaultOrigin = Number(props.defaultOriginX) || Math.round((menu.width || 340) / 2);
  var boxStyle = Object.assign({}, menu.portalTheme || {}, {
    left: menu.left,
    top: menu.top,
    transformOrigin: (menu.originX || defaultOrigin) + "px 0px",
  }, props.dialogStyle || {});

  return ReactDOM.createPortal((
    <div className={portalCls.trim()} style={menu.portalTheme}>
      <div className="workbench-session-menu-scrim" onPointerDown={onClose} />
      <div
        className={props.dialogClassName || "workbench-popover-dialog"}
        role={props.role || "dialog"}
        aria-label={props.ariaLabel}
        style={boxStyle}
      >
        {props.children}
      </div>
    </div>
  ), document.body);
}

export {
  AnchoredPopoverPortal,
  computeAnchoredBounds,
  readPortalTheme,
  readTopbarBottom,
  useAnchoredPopover,
  useBrowserOverlayGuard,
}
