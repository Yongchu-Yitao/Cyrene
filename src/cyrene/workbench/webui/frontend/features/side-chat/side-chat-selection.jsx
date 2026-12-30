import { WBC_ICONS, useWbcEffect, useWbcRef, useWbcState, wbcT } from "../../workbench-chat.jsx"
import { readPortalTheme, useBrowserOverlayGuard } from "../../shared/overlay/anchored-popover.jsx"
import { WbcPluginMenuItems } from "../chat/plugin-chat-extensions.jsx"

var SELECTION_MENU_ESTIMATED_HEIGHT = 48;
var SELECTION_MENU_MARGIN = 10;
var SELECTION_MENU_EDGE_PAD = 92;

function wbcSelectionTextRect(range) {
  if (!range) return null;
  var rects = typeof range.getClientRects === "function" ? range.getClientRects() : null;
  var fragments = [];
  for (var i = 0; rects && i < rects.length; i += 1) {
    var fragment = rects[i];
    if (!fragment || fragment.width <= 0 || fragment.height <= 0) continue;
    fragments.push(fragment);
  }
  if (!fragments.length && typeof range.getBoundingClientRect === "function") {
    var fallback = range.getBoundingClientRect();
    if (fallback && (fallback.width > 0 || fallback.height > 0)) fragments.push(fallback);
  }
  if (!fragments.length) return null;
  var left = fragments[0].left, top = fragments[0].top;
  var right = fragments[0].right, bottom = fragments[0].bottom;
  for (var j = 1; j < fragments.length; j += 1) {
    left = Math.min(left, fragments[j].left);
    top = Math.min(top, fragments[j].top);
    right = Math.max(right, fragments[j].right);
    bottom = Math.max(bottom, fragments[j].bottom);
  }
  return { left: left, top: top, right: right, bottom: bottom, width: right - left, height: bottom - top };
}

function selectionPlacement(rect, thread) {
  var winHeight = Number(window.innerHeight) || 800;
  var bottomLimit = winHeight - 16;
  var composer = thread && thread.closest ? thread.closest(".wbc-main") : null;
  var composerEl = composer && composer.querySelector ? composer.querySelector(":scope > .wbc-composer") : null;
  if (composerEl && typeof composerEl.getBoundingClientRect === "function") {
    var composerRect = composerEl.getBoundingClientRect();
    if (composerRect.top > 0) bottomLimit = Math.min(bottomLimit, composerRect.top - 8);
  }
  var fitsBelow = rect.bottom + SELECTION_MENU_MARGIN + SELECTION_MENU_ESTIMATED_HEIGHT <= bottomLimit;
  if (fitsBelow) {
    return { top: rect.bottom + SELECTION_MENU_MARGIN, placement: "below" };
  }
  return {
    top: Math.max(66, rect.top - SELECTION_MENU_MARGIN - SELECTION_MENU_ESTIMATED_HEIGHT),
    placement: "above",
  };
}

function selectionSourceMessageId(range, thread) {
  var node = range && range.commonAncestorContainer;
  if (node && node.nodeType === 3) node = node.parentElement;
  if (!node || typeof node.closest !== "function") return "";
  var carrier = node.closest("[data-message-id]");
  if (!carrier || (thread && !thread.contains(carrier))) return "";
  return String(carrier.getAttribute("data-message-id") || "");
}

function selectionIntersectsThread(selection, range, thread) {
  if (selection.anchorNode && thread.contains(selection.anchorNode)) return true;
  if (selection.focusNode && thread.contains(selection.focusNode)) return true;
  return typeof range.intersectsNode === "function" && range.intersectsNode(thread);
}

function readThreadSelection(thread) {
  var selection = window.getSelection && window.getSelection();
  if (!selection || selection.isCollapsed || !selection.rangeCount || !thread) return null;
  var range = selection.getRangeAt(0);
  if (!selectionIntersectsThread(selection, range, thread)) return null;
  var text = String(selection.toString() || "").trim().slice(0, 12000);
  if (!text) return null;
  var rect = wbcSelectionTextRect(range);
  if (!rect) return null;
  var placed = selectionPlacement(rect, thread);
  var winWidth = Number(window.innerWidth) || 1200;
  return {
    text: text,
    sourceMessageId: selectionSourceMessageId(range, thread),
    left: Math.max(SELECTION_MENU_EDGE_PAD, Math.min(winWidth - SELECTION_MENU_EDGE_PAD, rect.left + rect.width / 2)),
    top: placed.top,
    placement: placed.placement,
    portalTheme: readPortalTheme(),
  };
}

function useSideChatSelection({ enabled, threadRef, chatId, onAskSelection }) {
  var [selectionMenu, setSelectionMenu] = useWbcState(null);
  var selectionMenuRef = useWbcRef(null);
  var frameRef = useWbcRef(0);

  useWbcEffect(function () {
    var thread = threadRef && threadRef.current;
    if (!enabled || !thread || !onAskSelection) {
      setSelectionMenu(null);
      return undefined;
    }
    function syncSelection() {
      frameRef.current = 0;
      setSelectionMenu(readThreadSelection(thread));
    }
    function scheduleSync() {
      if (frameRef.current) return;
      frameRef.current = requestAnimationFrame(syncSelection);
    }
    function handlePointerUp(event) {
      if (selectionMenuRef.current && selectionMenuRef.current.contains(event.target)) return;
      scheduleSync();
    }
    function handleSelectionChange() {
      var selection = window.getSelection && window.getSelection();
      if (!selection || selection.isCollapsed) {
        setSelectionMenu(null);
        return;
      }
      scheduleSync();
    }
    function handleKeyUp(event) {
      if (event.key === "Escape") { setSelectionMenu(null); return; }
      if (event.shiftKey || event.key.indexOf("Arrow") >= 0) scheduleSync();
    }
    function closeOutside(event) {
      if (selectionMenuRef.current && selectionMenuRef.current.contains(event.target)) return;
      setSelectionMenu(null);
    }
    function closeMenu() { setSelectionMenu(null); }

    document.addEventListener("pointerup", handlePointerUp);
    document.addEventListener("selectionchange", handleSelectionChange);
    document.addEventListener("keyup", handleKeyUp);
    document.addEventListener("pointerdown", closeOutside, true);
    thread.addEventListener("scroll", closeMenu, { passive: true });
    window.addEventListener("resize", closeMenu);
    return function () {
      if (frameRef.current) cancelAnimationFrame(frameRef.current);
      frameRef.current = 0;
      document.removeEventListener("pointerup", handlePointerUp);
      document.removeEventListener("selectionchange", handleSelectionChange);
      document.removeEventListener("keyup", handleKeyUp);
      document.removeEventListener("pointerdown", closeOutside, true);
      thread.removeEventListener("scroll", closeMenu);
      window.removeEventListener("resize", closeMenu);
    };
  }, [enabled, chatId, onAskSelection]);

  function askAboutSelection() {
    if (!selectionMenu || !onAskSelection) return;
    var payload = { text: selectionMenu.text, sourceMessageId: selectionMenu.sourceMessageId || "" };
    setSelectionMenu(null);
    var selection = window.getSelection && window.getSelection();
    if (selection && typeof selection.removeAllRanges === "function") selection.removeAllRanges();
    onAskSelection(payload.text, { sourceMessageId: payload.sourceMessageId });
  }

  function closeSelectionMenu() {
    setSelectionMenu(null);
  }

  return {
    selectionMenu: selectionMenu,
    selectionMenuRef: selectionMenuRef,
    askAboutSelection: askAboutSelection,
    closeSelectionMenu: closeSelectionMenu,
  };
}

function WbcSideChatSelectionMenu({ menu, menuRef, onAsk, onClose }) {
  useBrowserOverlayGuard(Boolean(menu));
  if (!menu || typeof ReactDOM === "undefined" || !document.body) return null;
  var portalTheme = menu.portalTheme || readPortalTheme();
  return ReactDOM.createPortal((
    <div
      className="wb-item-context-layer wbc-selection-menu-layer"
      style={portalTheme}
      data-cyrene-context-menu="true"
    >
      <div
        ref={menuRef}
        className={"wb-item-context-menu wbc-selection-menu " + menu.placement}
        style={Object.assign({}, portalTheme, { left: menu.left + "px", top: menu.top + "px" })}
        role="menu"
        aria-label={wbcT("workbenchChat.selection.actions", "Selection actions")}
        onContextMenu={function (event) { event.preventDefault(); }}
      >
        <button
          type="button"
          role="menuitem"
          onMouseDown={function (event) { event.preventDefault(); }}
          onClick={onAsk}
        >
          {WBC_ICONS.chat}
          <span>{wbcT("workbenchChat.selection.askInSidebar", "Ask in sidebar")}</span>
        </button>
        <WbcPluginMenuItems location="selection_menu" context={menu} onClose={onClose} className="wbc-selection-plugin-btn" />
      </div>
    </div>
  ), document.body);
}

export { WbcSideChatSelectionMenu, useSideChatSelection, wbcSelectionTextRect }
