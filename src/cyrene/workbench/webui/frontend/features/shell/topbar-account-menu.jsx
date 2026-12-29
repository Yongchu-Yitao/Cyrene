import { workbenchServices } from "../../shared/runtime/services.jsx"
import { wbSetBrowserOverlayObscured } from "../../shared/browser/overlays.jsx"

var { useEffect: useWbEffect, useRef: useWbRef, useState: useWbState } = React;

function ThemeModeIcon({ mode }) {
  if (mode === "light") {
    return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>;
  }
  if (mode === "dark") {
    return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8Z" /></svg>;
  }
  return <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 3a9 9 0 0 1 0 18Z" fill="currentColor" stroke="none" /></svg>;
}

function WorkbenchAvatarPopoverBody({ tools, userName, avatarNode, theme, closing, onToggleTheme, onOpenPage, onSettings, onOpenHelp, onClose, t }) {
  function run(action) {
    onClose();
    if (typeof action === "function") action();
  }
  var modes = [
    { id: "light", label: t("workbench.theme.lightShort", "Light"), title: t("workbench.theme.light") },
    { id: "dark", label: t("workbench.theme.darkShort", "Dark"), title: t("workbench.theme.dark") },
    { id: "system", label: t("workbench.theme.systemShort", "System"), title: t("workbench.theme.system") },
  ];
  return (
    <div className={"workbench-account-menu workbench-avatar-popover" + (closing ? " is-closing" : "")} role="menu" aria-label={t("rail.profile")}>
      <button type="button" role="menuitem" className="workbench-avatar-popover-profile" onClick={function () { run(function () { onOpenPage && onOpenPage("profile"); }); }}>
        <span className="workbench-avatar-popover-pic" aria-hidden="true">{avatarNode}</span>
        <span className="workbench-avatar-popover-copy"><b>{userName}</b><small>{t("rail.profile")}</small></span>
        <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m6 3.5 4.5 4.5L6 12.5" /></svg>
      </button>
      <div className="workbench-avatar-theme-switch" role="group" aria-label={t("workbench.theme.system")}>
        {modes.map(function (item) {
          var selected = theme === item.id;
          return (
            <button key={item.id} type="button" className={"workbench-avatar-theme-opt" + (selected ? " active" : "")} aria-pressed={selected} title={item.title} onClick={function () { onToggleTheme && onToggleTheme(item.id); }}>
              <ThemeModeIcon mode={item.id} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </div>
      <div className="workbench-session-menu-separator" />
      {tools && (
        <>
          <div className="workbench-avatar-tools" onClickCapture={function (event) {
            if (event.currentTarget.contains(event.target) && event.target.closest("button")) onClose();
          }}>
            {tools}
          </div>
          <div className="workbench-session-menu-separator" />
        </>
      )}
      <button type="button" role="menuitem" className="workbench-avatar-menu-item" onClick={function () { run(function () { onSettings && onSettings(); }); }}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2Z" /><circle cx="12" cy="12" r="3" /></svg>
        <span>{t("settings.title")}</span>
      </button>
      <button type="button" role="menuitem" className="workbench-avatar-menu-item" onClick={function () { run(onOpenHelp); }}>
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9.5" /><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3" /><path d="M12 17h.01" /></svg>
        <span>{t("help.title")}</span>
      </button>
    </div>
  );
}

function renderAvatarNode(profileSvc, model, user, size) {
  return profileSvc && profileSvc.Avatar
    ? React.createElement(profileSvc.Avatar, { user: user, size: size })
    : <span className="workbench-avatar">{model.initials(user && user.name)}</span>;
}

function WorkbenchAvatarMenu({ tools, user, activePage, theme, onToggleTheme, onOpenPage, onSettings, onOpenHelp, t }) {
  var [menuState, setMenuState] = useWbState("closed");
  var rootRef = useWbRef(null);
  var closeTimerRef = useWbRef(0);
  var model = workbenchServices.model();
  var profileSvc = workbenchServices.profile();
  var userName = String(user && user.name || t("rail.profile"));
  var buttonAvatarNode = renderAvatarNode(profileSvc, model, user, 36);
  var popoverAvatarNode = renderAvatarNode(profileSvc, model, user, 32);
  var visible = menuState !== "closed";
  var isOpen = menuState === "open";

  function closeMenu() {
    if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    var reduced = typeof window !== "undefined" && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
      closeTimerRef.current = 0;
      setMenuState("closed");
      return;
    }
    setMenuState(function (cur) { return cur === "closed" ? "closed" : "closing"; });
    closeTimerRef.current = setTimeout(function () {
      closeTimerRef.current = 0;
      setMenuState("closed");
    }, 150);
  }

  function toggleMenu() {
    if (isOpen) { closeMenu(); return; }
    if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    closeTimerRef.current = 0;
    setMenuState("open");
  }

  useWbEffect(function () {
    return function () {
      if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
    };
  }, []);

  useWbEffect(function () {
    if (!isOpen) return undefined;
    function onPointer(event) {
      if (rootRef.current && !rootRef.current.contains(event.target)) closeMenu();
    }
    function onKey(event) { if (event.key === "Escape") closeMenu(); }
    window.addEventListener("resize", closeMenu);
    // Drawer gestures can cancel the compatibility mousedown on blank space.
    document.addEventListener("pointerdown", onPointer, true);
    document.addEventListener("keydown", onKey);
    return function () {
      window.removeEventListener("resize", closeMenu);
      document.removeEventListener("pointerdown", onPointer, true);
      document.removeEventListener("keydown", onKey);
    };
  }, [isOpen]);

  useWbEffect(function () {
    if (!visible) return undefined;
    wbSetBrowserOverlayObscured(1);
    return function () { wbSetBrowserOverlayObscured(-1); };
  }, [visible]);

  return (
    <div className={"workbench-avatar-anchor" + (isOpen ? " open" : "")} ref={rootRef}>
      <button
        type="button"
        data-tour="topbar_help"
        className={"workbench-avatar-btn" + (activePage === "profile" || isOpen ? " active" : "")}
        title={t("rail.profile")}
        aria-label={t("rail.profile")}
        aria-haspopup="menu"
        aria-expanded={isOpen}
        onClick={toggleMenu}
      >
        {buttonAvatarNode}
      </button>
      {visible ? (
        <WorkbenchAvatarPopoverBody
          tools={tools}
          userName={userName}
          avatarNode={popoverAvatarNode}
          theme={theme}
          closing={menuState === "closing"}
          onToggleTheme={onToggleTheme}
          onOpenPage={onOpenPage}
          onSettings={onSettings}
          onOpenHelp={onOpenHelp}
          onClose={closeMenu}
          t={t}
        />
      ) : null}
    </div>
  );
}

export { WorkbenchAvatarMenu };
