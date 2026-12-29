// Portalled right-click context menu for Terminal island, Plugin Menu island,
// individual Plugin topbar islands, and unified Topbar display settings.

import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbSetBrowserOverlayObscured } from "../../shared/browser/overlays.jsx"
import { pluginLocalizedField } from "../../platform/plugins.jsx"
import { TopbarVisibilityStore, useTopbarVisibility } from "./topbar-visibility-store.jsx"
import { resolveIslandPreferredWidth } from "./topbar-plugin-island-budget.mjs"
import { readTopbarPortalTheme } from "./topbar-presentation.jsx"

var useCtxEffect = React.useEffect;
var useCtxState = React.useState;

function openTopbarContextMenu(event, detail) {
  if (event && typeof event.preventDefault === "function") event.preventDefault();
  if (event && typeof event.stopPropagation === "function") event.stopPropagation();
  var payload = Object.assign({
    x: event ? event.clientX : 8,
    y: event ? event.clientY : 44,
    portalTheme: readTopbarPortalTheme(),
  }, detail || {});
  window.dispatchEvent(new CustomEvent("workbench:topbar-context-menu", { detail: payload }));
}

function clampContextMenuPos(clientX, clientY, estimatedW, estimatedH) {
  var w = estimatedW || 228;
  var h = estimatedH || 240;
  var left = Math.max(8, Math.min(Number(clientX) || 8, window.innerWidth - w - 8));
  var top = Math.max(8, Math.min(Number(clientY) || 44, window.innerHeight - h - 8));
  return { left: Math.round(left), top: Math.round(top) };
}

var CTX_ICON_PATHS = {
  hide: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
      <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
      <path d="m1 1 22 22" />
    </svg>
  ),
  plus: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 5v14M5 12h14" />
    </svg>
  ),
  sliders: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M4 6h16M4 12h16M4 18h16" />
      <circle cx="9" cy="6" r="2" fill="var(--wb-flyout-bg, var(--wb-card-bg))" />
      <circle cx="15" cy="12" r="2" fill="var(--wb-flyout-bg, var(--wb-card-bg))" />
      <circle cx="11" cy="18" r="2" fill="var(--wb-flyout-bg, var(--wb-card-bg))" />
    </svg>
  ),
  settings: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1Z" />
    </svg>
  ),
  dot: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="7" />
      <circle cx="12" cy="12" r="2.2" fill="currentColor" stroke="none" />
    </svg>
  ),
  full: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="3" y="7" width="18" height="10" rx="5" />
      <path d="M8 12h8" />
    </svg>
  ),
  reset: (
    <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
      <path d="M3 3v5h5" />
    </svg>
  ),
};

function WorkbenchCtxIcon({ name }) {
  return CTX_ICON_PATHS[name] || null;
}

function WorkbenchCtxCheckIcon({ checked }) {
  return (
    <span className={"workbench-topbar-ctx-check" + (checked ? " is-checked" : "")} aria-hidden="true">
      {checked ? (
        <svg viewBox="0 0 16 16" width="10" height="10" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round">
          <path d="m3.2 8.4 3 3L12.8 4.8" />
        </svg>
      ) : null}
    </span>
  );
}

function WorkbenchCtxTerminalItems({ onClose, onCreateTerminal, onSwitchToSettings, t }) {
  return (
    <>
      <button type="button" role="menuitem" onClick={function () { TopbarVisibilityStore.setShowTerminal(false); onClose(); }}>
        <WorkbenchCtxIcon name="hide" />
        <span>{t("workbench.topbarMenu.hideTerminal", "Hide Terminal")}</span>
      </button>
      {onCreateTerminal ? (
        <button type="button" role="menuitem" onClick={function () { onClose(); onCreateTerminal(); }}>
          <WorkbenchCtxIcon name="plus" />
          <span>{t("terminal.new", "New terminal")}</span>
        </button>
      ) : null}
      <div className="wb-item-context-separator" role="separator" />
      <button type="button" role="menuitem" onClick={onSwitchToSettings}>
        <WorkbenchCtxIcon name="sliders" />
        <span>{t("workbench.topbarMenu.displaySettings", "Topbar display settings…")}</span>
      </button>
    </>
  );
}

function WorkbenchCtxPluginMenuItems({ onClose, onOpenSettings, onSwitchToSettings, t }) {
  return (
    <>
      <button type="button" role="menuitem" onClick={function () { TopbarVisibilityStore.setShowPlugins(false); onClose(); }}>
        <WorkbenchCtxIcon name="hide" />
        <span>{t("workbench.topbarMenu.hidePluginMenu", "Hide Plugin Menu")}</span>
      </button>
      {onOpenSettings ? (
        <button type="button" role="menuitem" onClick={function () { onClose(); onOpenSettings("plugins"); }}>
          <WorkbenchCtxIcon name="settings" />
          <span>{t("workbench.runtimeDock.managePlugins", "Plugin settings")}</span>
        </button>
      ) : null}
      <div className="wb-item-context-separator" role="separator" />
      <button type="button" role="menuitem" onClick={onSwitchToSettings}>
        <WorkbenchCtxIcon name="sliders" />
        <span>{t("workbench.topbarMenu.displaySettings", "Topbar display settings…")}</span>
      </button>
    </>
  );
}

function WorkbenchCtxPluginIslandItems({ slot, visibility, onClose, onSwitchToSettings, t }) {
  var key = String(slot && slot.key || "");
  var currentWidth = resolveIslandPreferredWidth(slot, visibility && visibility.widthOverrides);
  var nextWidth = currentWidth === "dot" ? "full" : "dot";
  var widthLabel = nextWidth === "dot"
    ? t("workbench.topbarMenu.switchToDot", "Switch to compact dot")
    : t("workbench.topbarMenu.switchToFull", "Switch to full pill");
  return (
    <>
      <button type="button" role="menuitem" onClick={function () { TopbarVisibilityStore.setIslandWidth(key, nextWidth); onClose(); }}>
        <WorkbenchCtxIcon name={nextWidth} />
        <span>{widthLabel}</span>
      </button>
      <button type="button" role="menuitem" onClick={function () { TopbarVisibilityStore.setIslandHidden(key, true); onClose(); }}>
        <WorkbenchCtxIcon name="hide" />
        <span>{t("workbench.topbarMenu.hidePluginIsland", "Hide this plugin island")}</span>
      </button>
      <div className="wb-item-context-separator" role="separator" />
      <button type="button" role="menuitem" onClick={onSwitchToSettings}>
        <WorkbenchCtxIcon name="sliders" />
        <span>{t("workbench.topbarMenu.displaySettings", "Topbar display settings…")}</span>
      </button>
    </>
  );
}

function hasVisibilityCustomizations(visibility) {
  if (!visibility) return false;
  if (!visibility.showTerminal || !visibility.showPlugins) return true;
  if (Object.keys(visibility.hiddenIslands || {}).length > 0) return true;
  return Object.keys(visibility.widthOverrides || {}).length > 0;
}

function WorkbenchCtxTopbarSettingsItems({ visibility, topbarIslands, onClose, t }) {
  var list = Array.isArray(topbarIslands) ? topbarIslands : [];
  var hiddenMap = visibility && visibility.hiddenIslands || {};
  var widthMap = visibility && visibility.widthOverrides || {};
  var dirty = hasVisibilityCustomizations(visibility);

  return (
    <>
      <div className="workbench-topbar-ctx-title">{t("workbench.topbarMenu.displaySettingsTitle", "Topbar display")}</div>
      <button
        type="button"
        role="menuitemcheckbox"
        aria-checked={visibility.showTerminal}
        onClick={function () { TopbarVisibilityStore.setShowTerminal(!visibility.showTerminal); }}
      >
        <WorkbenchCtxCheckIcon checked={visibility.showTerminal} />
        <span>{t("terminal.title", "Terminal")}</span>
      </button>
      <button
        type="button"
        role="menuitemcheckbox"
        aria-checked={visibility.showPlugins}
        onClick={function () { TopbarVisibilityStore.setShowPlugins(!visibility.showPlugins); }}
      >
        <WorkbenchCtxCheckIcon checked={visibility.showPlugins} />
        <span>{t("workbench.topbarMenu.pluginMenuItem", "Plugin Menu")}</span>
      </button>
      {list.length > 0 ? (
        <>
          <div className="wb-item-context-separator" role="separator" />
          <div className="workbench-topbar-ctx-title">{t("workbench.topbarMenu.pluginIslandsTitle", "Plugin islands")}</div>
          {list.map(function (decl) {
            var key = String(decl && decl.key || (decl.pack_id + "/" + decl.id));
            var visible = !hiddenMap[key];
            var title = pluginLocalizedField(decl, "title") || String(decl.id || key);
            var mode = String(widthMap[key] || decl.width || "full");
            var modeLabel = mode === "dot"
              ? t("workbench.topbarMenu.widthDot", "Dot")
              : t("workbench.topbarMenu.widthFull", "Pill");
            return (
              <button
                key={key}
                type="button"
                role="menuitemcheckbox"
                aria-checked={visible}
                onClick={function () { TopbarVisibilityStore.setIslandHidden(key, visible); }}
              >
                <WorkbenchCtxCheckIcon checked={visible} />
                <span className="workbench-topbar-ctx-label">{title}</span>
                <span className="workbench-topbar-ctx-tag">{modeLabel}</span>
              </button>
            );
          })}
        </>
      ) : null}
      {dirty ? (
        <>
          <div className="wb-item-context-separator" role="separator" />
          <button type="button" role="menuitem" onClick={function () { TopbarVisibilityStore.reset(); onClose(); }}>
            <WorkbenchCtxIcon name="reset" />
            <span>{t("workbench.topbarMenu.restoreDefaults", "Restore defaults")}</span>
          </button>
        </>
      ) : null}
    </>
  );
}

function renderTopbarCtxBody(menu, visibility, topbarIslands, onClose, switchToSettings, onCreateTerminal, onOpenSettings, t) {
  if (menu.kind === "terminal") {
    return <WorkbenchCtxTerminalItems onClose={onClose} onCreateTerminal={onCreateTerminal} onSwitchToSettings={switchToSettings} t={t} />;
  }
  if (menu.kind === "plugin-menu") {
    return <WorkbenchCtxPluginMenuItems onClose={onClose} onOpenSettings={onOpenSettings} onSwitchToSettings={switchToSettings} t={t} />;
  }
  if (menu.kind === "plugin-island") {
    return <WorkbenchCtxPluginIslandItems slot={menu.slot} visibility={visibility} onClose={onClose} onSwitchToSettings={switchToSettings} t={t} />;
  }
  return <WorkbenchCtxTopbarSettingsItems visibility={visibility} topbarIslands={topbarIslands} onClose={onClose} t={t} />;
}

function WorkbenchTopbarContextMenu({ menu, visibility, topbarIslands, onClose, onSwitchKind, onCreateTerminal, onOpenSettings, t }) {
  useCtxEffect(function () {
    if (!menu) return undefined;
    wbSetBrowserOverlayObscured(1);
    function onKey(event) { if (event.key === "Escape") onClose(); }
    window.addEventListener("resize", onClose);
    document.addEventListener("keydown", onKey);
    return function () {
      wbSetBrowserOverlayObscured(-1);
      window.removeEventListener("resize", onClose);
      document.removeEventListener("keydown", onKey);
    };
  }, [!!menu]);

  if (!menu || typeof ReactDOM === "undefined") return null;
  var portalTheme = menu.portalTheme || readTopbarPortalTheme();
  var pos = clampContextMenuPos(menu.x, menu.y, 232, menu.kind === "topbar" ? 280 : 164);
  var style = Object.assign({}, portalTheme, { left: pos.left + "px", top: pos.top + "px" });
  var switchToSettings = function () { onSwitchKind("topbar"); };

  return ReactDOM.createPortal((
    <div className="workbench-session-menu-portal workbench-topbar-ctx-portal" style={portalTheme} data-cyrene-context-menu="true">
      <div
        className="wb-item-context-scrim workbench-topbar-ctx-scrim"
        onPointerDown={onClose}
        onContextMenu={function (event) { event.preventDefault(); onClose(); }}
      />
      <div
        className="wb-item-context-menu workbench-topbar-context-menu"
        role="menu"
        aria-label={t("workbench.topbarMenu.displaySettingsTitle", "Topbar display")}
        style={style}
        onContextMenu={function (event) { event.preventDefault(); }}
      >
        {renderTopbarCtxBody(menu, visibility, topbarIslands, onClose, switchToSettings, onCreateTerminal, onOpenSettings, t)}
      </div>
    </div>
  ), document.body);
}

function shouldIgnoreTopbarBlankContextMenu(target) {
  if (!target || typeof target.closest !== "function") return false;
  return !!(
    target.closest('[data-cyrene-context-menu="true"]')
    || target.closest(".workbench-session-menu-portal")
    || target.closest(".workbench-top-project-menu")
    || target.closest(".workbench-avatar-menu")
    || target.closest(".workbench-notif-popover")
  );
}

function WorkbenchTopbarContextHost({ topbarRef, activePage, onOpenPage, onSettings, t }) {
  var [menu, setMenu] = useCtxState(null);
  var [topbarIslands, setTopbarIslands] = useCtxState(function () {
    var snap = workbenchServices.plugins().snapshot();
    return Array.isArray(snap && snap.topbarIslands) ? snap.topbarIslands : [];
  });
  var visibility = useTopbarVisibility();

  useCtxEffect(function () {
    return workbenchServices.plugins().subscribe(function (snap) {
      setTopbarIslands(Array.isArray(snap && snap.topbarIslands) ? snap.topbarIslands : []);
    });
  }, []);

  useCtxEffect(function () {
    function onCustomOpen(event) {
      var detail = event && event.detail;
      if (!detail || !detail.kind) return;
      setMenu(detail);
    }
    window.addEventListener("workbench:topbar-context-menu", onCustomOpen);
    return function () { window.removeEventListener("workbench:topbar-context-menu", onCustomOpen); };
  }, []);

  useCtxEffect(function () {
    var node = topbarRef && topbarRef.current;
    if (!node) return undefined;
    function onContextMenu(event) {
      if (event.defaultPrevented || shouldIgnoreTopbarBlankContextMenu(event.target)) return;
      event.preventDefault();
      setMenu({
        kind: "topbar",
        x: event.clientX,
        y: event.clientY,
        portalTheme: readTopbarPortalTheme(),
      });
    }
    node.addEventListener("contextmenu", onContextMenu);
    return function () { node.removeEventListener("contextmenu", onContextMenu); };
  }, [topbarRef]);

  function handleCreateTerminal() {
    if (activePage !== "chat" && onOpenPage) onOpenPage("chat");
    var detail = { type: "create-terminal", side: "right" };
    var evt = new CustomEvent("workbench:runtime-dock-action", { detail: detail, cancelable: true });
    window.dispatchEvent(evt);
    if (!evt.defaultPrevented) window.__cyrenePendingRuntimeAction = detail;
  }

  return (
    <WorkbenchTopbarContextMenu
      menu={menu}
      visibility={visibility}
      topbarIslands={topbarIslands}
      onClose={function () { setMenu(null); }}
      onSwitchKind={function (kind) { setMenu(function (cur) { return cur ? Object.assign({}, cur, { kind: kind }) : cur; }); }}
      onCreateTerminal={handleCreateTerminal}
      onOpenSettings={onSettings}
      t={t}
    />
  );
}

export { WorkbenchTopbarContextMenu, WorkbenchTopbarContextHost, openTopbarContextMenu, clampContextMenuPos };
